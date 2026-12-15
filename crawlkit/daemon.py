#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""常驻时序采集器（daemon）—— 把「采集→落库→出报告」里的常驻一环补上。

crawlkit 的 brief 是一次性报告：抓一次、落 topics、出 Markdown，回答「现在有什么」。
daemon 是它的常驻补位：按 sources/registry.yaml 里每个源的 interval_s 定时抓，
把每一轮快照和每条热点的排名轨迹写进 SQLite，回答「这条从第 3 名掉到第 17 名」。

存储语义和 crawlkit 的 topics 分开（独立 data/ranking.sqlite），三张表：

    snapshot             一轮抓取快照（http_status / ok / cost_ms / err）
    item                 每个热点的累积档案（best_rank / seen_count 等）
    item_rank            某轮快照里该热点的名次与热度（排名轨迹）

用法：
    python -m crawlkit daemon --once --only weibo_hot    # 只跑一轮
    python -m crawlkit daemon                             # 常驻，按各源 interval 调度
    python -m crawlkit daemon --list                      # 列出清单里的源
    python -m crawlkit trend -s weibo_hot -n 8            # 出某源最近 N 轮排名变化

不依赖 PostgreSQL（nuwa 原实现是 psycopg2 + crawl schema），
也不依赖登录态浏览器——共享清单里标了 engine: auto 的源（微博/知乎）
在匿名拿不到时会失败并记录，由 crawlkit brief 走登录态兜底，daemon 不强求。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import registry_parser as rp

# 数据与日志目录可被 CRAWLKIT_* 外置，与 crawlkit 其它命令一致
DATA = os.environ.get("CRAWLKIT_DATA", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
DB = os.path.join(DATA, "ranking.sqlite")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    id          INTEGER PRIMARY KEY,
    source_code TEXT NOT NULL,
    http_status INTEGER,
    item_count  INTEGER NOT NULL DEFAULT 0,
    ok          INTEGER NOT NULL DEFAULT 0,
    cost_ms     INTEGER,
    err         TEXT,
    at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS item (
    id          INTEGER PRIMARY KEY,
    source_code TEXT NOT NULL,
    item_key    TEXT NOT NULL,
    title       TEXT,
    url         TEXT,
    author      TEXT,
    cover       TEXT,
    hot_value   INTEGER,
    hot_text    TEXT,
    tag         TEXT,
    extra       TEXT,
    best_rank   INTEGER,
    first_seen  TEXT,
    last_seen   TEXT,
    seen_count  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(source_code, item_key)
);
CREATE TABLE IF NOT EXISTS item_rank (
    snapshot_id INTEGER NOT NULL,
    item_id     INTEGER NOT NULL,
    rank        INTEGER,
    hot_value   INTEGER,
    UNIQUE(snapshot_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_rank_snap   ON item_rank(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_item_code   ON item(source_code, item_key);
CREATE INDEX IF NOT EXISTS idx_snap_code   ON snapshot(source_code, at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_ts() -> float:
    return time.time()


def log(msg: str) -> None:
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def load_registry(path: str | None = None) -> dict:
    """从 sources/registry.yaml 读共享清单，返回 {code: {source, profile-ish}}。

    与 `crawlkit sources export` 不同：这里直接读 yaml 原文件，
    daemon 只关心 url / items / fields / interval / engine 这些声明字段，
    不依赖执行器侧的 profile 拼装。
    """
    import yaml
    p = path or os.environ.get(
        "CRAWLKIT_REGISTRY",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "sources", "registry.yaml"))
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    reg: dict = {}
    for s in data.get("sources") or []:
        if not s.get("enabled", True):
            continue
        reg[s["code"]] = s
    return reg


def _open_db(db: str = DB):
    os.makedirs(os.path.dirname(db), exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


def _fetch(url: str, referer: str | None, timeout: int = 20, retries: int = 3):
    """匿名拉取一个 URL 的 JSON。(http_status, obj)。失败抛 RuntimeError。"""
    hdr = {"User-Agent": UA,
           "Referer": referer or "/".join(url.split("/")[:3]) + "/",
           "Accept": "application/json, text/plain, */*",
           "Accept-Language": "zh-CN,zh;q=0.9"}
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            last = "HTTP %s %s" % (e.code, str(e.reason)[:60])
        except Exception as e:
            last = repr(e)[:120]
        if i < retries - 1:
            time.sleep(3 * (i + 1))
    raise RuntimeError(last or "unknown")


def ingest(conn: sqlite3.Connection, code: str, src: dict, items: list,
           http_status: int | None, cost_ms: int, err: str | None = None) -> tuple[int, int]:
    """写一轮快照 + upsert 条目 + 排名轨迹。返回 (snapshot_id, new_count)。"""
    ok = err is None
    now = _now()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO snapshot (source_code, http_status, item_count, ok, cost_ms, err, at)
           VALUES (?,?,?,?,?,?,?)""",
        (code, http_status, len(items), 1 if ok else 0, cost_ms,
         (err or "")[:500] if err else None, now))
    snap_id = cur.lastrowid

    new_cnt = 0
    if ok:
        for rank, it in enumerate(items, 1):
            key = (it.get("item_key") or "").strip()
            if not key:
                continue
            # 先查后插：已有则更新档案，没有则新建（item_id 即 item 行主键）
            row = cur.execute(
                "SELECT id FROM item WHERE source_code=? AND item_key=?",
                (code, key)).fetchone()
            if row:
                item_id = row[0]
                cur.execute(
                    """UPDATE item SET
                         last_seen=?, seen_count=seen_count+1,
                         title=COALESCE(?, item.title),
                         url=COALESCE(?, item.url),
                         author=COALESCE(?, item.author),
                         cover=COALESCE(?, item.cover),
                         hot_value=COALESCE(?, item.hot_value),
                         hot_text=COALESCE(?, item.hot_text),
                         tag=COALESCE(?, item.tag),
                         best_rank=MIN(COALESCE(item.best_rank,99999), ?)
                       WHERE id=?""",
                    (now, it.get("title"), it.get("url"), it.get("author"),
                     it.get("cover"), it.get("hot_value"), it.get("hot_text"),
                     it.get("tag"), rank, item_id))
            else:
                cur.execute(
                    """INSERT INTO item (source_code, item_key, title, url, author, cover,
                                          hot_value, hot_text, tag, extra, best_rank,
                                          first_seen, last_seen, seen_count)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                    (code, key, it.get("title"), it.get("url"), it.get("author"),
                     it.get("cover"), it.get("hot_value"), it.get("hot_text"),
                     it.get("tag"), json.dumps(it.get("extra") or {}, ensure_ascii=False),
                     rank, now, now))
                item_id = cur.lastrowid
                new_cnt += 1
            cur.execute(
                """INSERT INTO item_rank (snapshot_id, item_id, rank, hot_value)
                   VALUES (?,?,?,?)
                   ON CONFLICT(snapshot_id, item_id) DO NOTHING""",
                (snap_id, item_id, rank, it.get("hot_value")))
    conn.commit()
    return snap_id, new_cnt


def run_one(conn: sqlite3.Connection, code: str, src: dict) -> bool:
    """抓一个源并落库。返回是否成功（匿名可达）。"""
    url = src["url"]
    t0 = _utc_ts()
    try:
        st, payload = _fetch(url, src.get("referer"))
        items = rp.parse_items(src, payload)
        cost = int((_utc_ts() - t0) * 1000)
        if not items:
            raise RuntimeError("解析出 0 条")
        snap_id, new_cnt = ingest(conn, code, src, items, st, cost)
        log("[%s] ok %d 条 (新 %d) %dms" % (code, len(items), new_cnt, cost))
        return True
    except Exception as e:
        cost = int((_utc_ts() - t0) * 1000)
        msg = str(e)[:300]
        ingest(conn, code, src, [], None, cost, err=msg)
        log("[%s] FAIL %s" % (code, msg))
        return False


def cmd_list(reg: dict) -> None:
    for code, s in sorted(reg.items()):
        print("%-14s %-12s %5ds  %s" % (code, s.get("name") or "", s.get("interval_s") or 0, s["url"]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="crawlkit daemon", description="常驻时序采集")
    ap.add_argument("--once", action="store_true", help="只跑一轮就退出")
    ap.add_argument("--only", default=None, help="逗号分隔的 source code")
    ap.add_argument("--list", action="store_true", help="列出清单里的源")
    ap.add_argument("--db", default=DB, help="SQLite 路径（默认 %(default)s）")
    args = ap.parse_args(argv)

    reg = load_registry()
    if not reg:
        log("共享清单为空，检查 sources/registry.yaml 与 enabled 字段")
        return 2
    if args.list:
        cmd_list(reg)
        return 0

    conn = _open_db(args.db)
    only = set(x.strip() for x in args.only.split(",")) if args.only else None
    srcs = [(c, s) for c, s in reg.items() if not only or c in only]
    if not srcs:
        log("没有匹配 --only 的源")
        conn.close()
        return 2

    if args.once:
        log("=== 单轮采集，共 %d 个源 ===" % len(srcs))
        okc = 0
        for c, s in srcs:
            if run_one(conn, c, s):
                okc += 1
        conn.close()
        log("=== 完成 %d/%d（匿名不可达的源会 FAIL 并记录，由 brief 兜底）===" % (okc, len(srcs)))
        return 0 if okc == len(srcs) else 2

    log("=== 常驻采集器启动 ===")
    next_due: dict[str, float] = {}
    try:
        while True:
            for c, s in srcs:
                if _utc_ts() >= next_due.get(c, 0):
                    run_one(conn, c, s)
                    next_due[c] = _utc_ts() + int(s.get("interval_s") or 3600)
            time.sleep(5)
    except KeyboardInterrupt:
        log("收到中断，退出")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
