# -*- coding: utf-8 -*-
"""命令行入口。

    python -m crawlkit sites                       # 有哪些站点
    python -m crawlkit fetch  --site linuxdo --days 7
    python -m crawlkit extract --site linuxdo
    python -m crawlkit report --site linuxdo -o out.md
    python -m crawlkit run    --site linuxdo --days 7            # 一条龙
    python -m crawlkit stats  --site linuxdo
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .collector import collect
from .config import DATA_DIR, ROOT, db_path, list_profiles, load_profile
from .engines import EngineError, build_engine, probe_anon
from .enrich import enrich_repos
from .extract import extract_all
from .render import render
from .search import PROVIDERS, SearchError, run_search
from .store import Store

REPORTS_DIR = ROOT / "reports"


def _open(args):
    prof = load_profile(args.site)
    store = Store(db_path(prof))
    return prof, store


def cmd_sites(args) -> int:
    names = list_profiles()
    if not names:
        print(f"没有站点 profile，往 {ROOT / 'sites'} 里放 YAML")
        return 1
    for n in names:
        try:
            p = load_profile(n)
            print(f"{n:14s} {p['engine']:5s} {p['base_url']}")
        except SystemExit as e:
            print(f"{n:14s} (加载失败) {e}")
    return 0


def cmd_fetch(args) -> int:
    prof, store = _open(args)
    engine = build_engine(prof, mode=getattr(args, "mode", None))
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[fetch] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    res = collect(engine, store, prof, days=args.days, max_topics=args.max_topics,
                  skip_existing=not args.force, list_only=args.list_only)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["fail"] == 0 else 1


def cmd_extract(args) -> int:
    prof, store = _open(args)
    res = extract_all(store, prof)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_report(args) -> int:
    prof, store = _open(args)
    md = render(store, prof, days=args.days, top_posts=args.top_posts)
    store.close()
    if args.out:
        from pathlib import Path
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"已写 {out}  ({len(md)} 字符)")
    else:
        print(md)
    return 0


def cmd_run(args) -> int:
    prof, store = _open(args)
    engine = build_engine(prof, mode=getattr(args, "mode", None))
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[run] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    fetched = collect(engine, store, prof, days=args.days, max_topics=args.max_topics,
                      skip_existing=not args.force)
    extracted = extract_all(store, prof)
    md = render(store, prof, days=args.days, top_posts=args.top_posts)
    out = args.out
    if not out:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out = str(REPORTS_DIR / f"{prof['name']}-{datetime.now():%Y%m%d-%H%M}.md")
    from pathlib import Path
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(md, encoding="utf-8")
    store.close()
    print(json.dumps({"fetch": fetched, "extract": extracted, "report": out},
                     ensure_ascii=False, indent=1))
    return 0 if fetched["fail"] == 0 else 1


def cmd_enrich(args) -> int:
    prof, store = _open(args)
    res = enrich_repos(store, prof, limit=args.limit, interval=args.interval)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_stats(args) -> int:
    prof, store = _open(args)
    print(json.dumps(store.stats(prof["name"]), ensure_ascii=False, indent=1))
    store.close()
    return 0


def _adhoc_profile(mode: str | None) -> dict:
    """没有 site 也能检索（GitHub / 网页搜索），用一份临时 profile。"""
    kind = (mode or "auto").lower()
    prof = {"name": "adhoc", "base_url": "https://duckduckgo.com",
            "engine": "http" if kind == "anon" else "bsk" if kind == "auth" else "auto",
            "detail": {}}
    if kind == "auth":            # cf_url 只对 bsk 有效，别塞给 http
        prof["engine_opts"] = {"cf_url": "/"}
    return prof


def cmd_search(args) -> int:
    prof = load_profile(args.site) if args.site else _adhoc_profile(args.mode)
    if args.provider == "discourse" and not args.site:
        print("[search] discourse 检索必须给 --site", file=sys.stderr)
        return 2
    mode = args.mode or (prof.get("engine") if args.site else "anon")
    engine = build_engine(prof, mode=mode)
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[search] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    try:
        res = run_search(prof, engine, args.query, provider=args.provider,
                         limit=args.limit, days=args.days,
                         token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    except (SearchError, EngineError) as e:
        print(f"[search] 失败: {e}", file=sys.stderr)
        return 1

    if args.save:
        store = Store(db_path({**prof, "name": args.site or "adhoc"}))
        for h in res["hits"]:
            store.upsert_hit(prof.get("name") or "adhoc", h, query=args.query)
        for t in res["topics"]:      # discourse 命中可直接进采集管道
            if t.get("id"):
                store.upsert_topic({**t, "site": args.site, "fetched_at": res["fetched_at"]})
        store.commit()
        store.close()
        res["saved_to"] = str(db_path({**prof, "name": args.site or "adhoc"}))

    out = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        from pathlib import Path
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(out, encoding="utf-8")
        print(f"已写 {p}（{res['count']} 条命中）")
    else:
        print(out)
    return 0


def cmd_doctor(args) -> int:
    """环境自检：报告「现在能走哪条通道」，不写库、不改任何状态。"""
    from . import __version__
    info: dict = {"crawlkit": __version__, "python": sys.version.split()[0],
                  "yaml": None, "bsk": None, "browsers": None,
                  "profiles": {}, "data_dir": str(DATA_DIR)}
    try:
        import yaml
        info["yaml"] = getattr(yaml, "__version__", "ok")
    except Exception as e:
        info["yaml"] = f"缺失: {e}"

    exe = shutil.which("bsk")
    info["bsk"] = {"path": exe}
    if exe:
        try:
            p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
            info["bsk"]["version"] = (p.stdout or p.stderr).strip()[:80]
        except Exception as e:
            info["bsk"]["version"] = f"调用失败: {e}"
        try:
            p = subprocess.run([exe, "browsers", "--json"], capture_output=True,
                               text=True, timeout=30)
            browsers = json.loads((p.stdout or "").strip() or "[]")
            info["browsers"] = [{"id": b.get("instance_id") or b.get("browser_name"),
                                 "browser": b.get("browser_name"),
                                 "sessions": b.get("session_count"),
                                 "ext": b.get("extension_version"),
                                 "unresponsive": b.get("unresponsive")}
                                for b in (browsers if isinstance(browsers, list) else [])]
        except Exception as e:
            info["browsers"] = f"查询失败: {e}"

    for name in list_profiles():
        try:
            prof = load_profile(name)
        except SystemExit as e:
            info["profiles"][name] = {"error": str(e)}
            continue
        ok, why = probe_anon(prof["base_url"], str(prof.get("probe_path") or "/latest.json"))
        info["profiles"][name] = {"base_url": prof["base_url"],
                                  "engine": prof.get("engine"),
                                  "anon_ok": ok, "anon_note": why}
    print(json.dumps(info, ensure_ascii=False, indent=1))
    return 0


def cmd_export(args) -> int:
    prof, store = _open(args)
    data = store.export(prof["name"])
    store.close()
    from pathlib import Path
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"out": str(out), "topics": len(data["topics"]),
                      "entities": len(data["entities"]), "hits": len(data["hits"])},
                     ensure_ascii=False))
    return 0


def cmd_brief(args) -> int:
    """一条命令跑完：抓所有源 → 生成简报。

    为什么单独做一个命令：日常不需要记住每个源的名字，
    也不想手动 fetch 九次再 digest 一次。
    """
    from .digest import build
    from .sources import load_registry, to_site_profile
    from .config import list_profiles

    reg = None
    try:
        reg = load_registry()
    except SystemExit:
        pass          # 没有清单也能跑，用现有 sites/*.yaml

    targets = []
    if reg:
        for s in reg["sources"]:
            if s.get("enabled", True):
                targets.append(s["code"].replace("_", "-"))
    else:
        targets = list_profiles()

    if args.only:
        want = {x.strip().replace("_", "-") for x in args.only.split(",")}
        targets = [t for t in targets if t in want]

    print(f"[brief] 共 {len(targets)} 个源", flush=True)
    ok = fail = 0
    for name in targets:
        try:
            prof = load_profile(name)
        except SystemExit as e:
            print(f"[brief] {name} 跳过: {e}", file=sys.stderr)
            continue
        try:
            engine = build_engine(prof, mode=getattr(args, "mode", None))
            engine.ensure()
            store = Store(db_path(prof))
            res = collect(engine, store, prof, max_topics=args.max_topics,
                          skip_existing=not args.force)
            store.close()
            print(f"[brief] {name}: {res['ok']} 条", flush=True)
            ok += 1
        except Exception as e:
            print(f"[brief] {name} 失败: {type(e).__name__}: {str(e)[:120]}",
                  file=sys.stderr)
            fail += 1

    text = build(DATA_DIR, top_per_source=args.per_source, headline=args.headline)
    out = Path(args.out or (DATA_DIR.parent / "reports" / "每日简报.md"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"[brief] 成功 {ok} 个源，失败 {fail} 个 → {out}")
    return 0 if fail == 0 else 1


def cmd_digest(args) -> int:
    """每日简报：把库里所有源汇成一页。"""
    from .digest import build
    text = build(DATA_DIR, top_per_source=args.per_source, headline=args.headline)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"已写 {p}  ({len(text)} 字符)")
    else:
        print(text)
    return 0


def cmd_sources(args) -> int:
    """共享源清单：list / sync / export。"""
    from .sources import (REGISTRY_PATH, load_registry, to_registry_json,
                          to_sql, write_registry_json, write_site_profiles)
    reg = load_registry(getattr(args, "registry", None))
    act = args.action
    if act == "list":
        print(f"清单: {REGISTRY_PATH}")
        for s in reg["sources"]:
            flag = "" if s.get("enabled", True) else "  [disabled]"
            print(f"{s['code']:14s} {s.get('kind') or 'hotlist':8s} "
                  f"{int(s.get('interval_s') or 300):4d}s  {s['url'][:70]}{flag}")
        return 0
    if act == "sync":
        written = write_site_profiles(reg, ROOT / "sites", only=args.only,
                                      dry_run=args.dry_run)
        for w in written:
            print(("将写 " if args.dry_run else "已写 ") + w)
        return 0
    if act == "export":
        if args.fmt == "sql":
            text = to_sql(reg)
        else:
            text = json.dumps(to_registry_json(reg), ensure_ascii=False, indent=1)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"已写 {args.out}")
        else:
            print(text)
        return 0
    return 1


def cmd_daemon(args) -> int:
    """常驻时序采集：转发给 daemon 模块，复用它的参数语义。"""
    from . import daemon
    argv = []
    if args.once:
        argv.append("--once")
    if args.only:
        argv.append("--only")
        argv.append(args.only)
    if args.list:
        argv.append("--list")
    if args.db:
        argv.append("--db")
        argv.append(args.db)
    return daemon.main(argv)


def cmd_trend(args) -> int:
    """看某源最近几轮的排名变动（daemon 的时序数据）。"""
    import sqlite3
    from .daemon import DB
    db = args.db or os.environ.get("CRAWLKIT_RANKING_DB", str(DB))
    if not os.path.exists(db):
        print(f"时序库不存在：{db}（先跑 python -m crawlkit daemon --once）")
        return 2
    conn = sqlite3.connect(db)
    # 取最近 n 轮快照里出现的每个 item 的轨迹
    snaps = [r[0] for r in conn.execute(
        "SELECT id FROM snapshot WHERE source_code=? ORDER BY at DESC LIMIT ?",
        (args.site, args.limit))]
    if not snaps:
        print(f"没有 {args.site} 的时序快照")
        conn.close()
        return 2
    conn.row_factory = sqlite3.Row
    print(f"== {args.site} 近期排名轨迹（共 {len(snaps)} 轮）==")
    rows = conn.execute(
        """SELECT i.item_key, i.title, i.hot_value,
                  ir.rank, ir.hot_value AS hot, s.at, s.id AS sid
           FROM item_rank ir
           JOIN item i ON i.id = ir.item_id
           JOIN snapshot s ON s.id = ir.snapshot_id
           WHERE s.source_code=? AND s.id IN (%s)
           ORDER BY i.best_rank LIMIT 30""" % ",".join("?" * len(snaps)),
        [args.site] + snaps).fetchall()
    # 按 title 聚合出每一轮的名次
    from collections import OrderedDict
    agg = OrderedDict()
    for r in rows:
        agg.setdefault(r["title"], {}).setdefault(r["sid"], []).append(r["rank"])
    if not agg:
        print("（无轨迹数据）")
    for title, by_snap in agg.items():
        by_snap = {sid: ranks[0] for sid, ranks in by_snap.items()}
        seq = " → ".join(str(by_snap.get(sid, "-")) for sid in snaps)
        print(f"  {str(title)[:24]:<26} {seq}")
    conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crawlkit", description="配置驱动的多站爬虫 + 报告")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp):
        sp.add_argument("--site", "-s", required=True, help="站点 profile 名（sites/*.yaml）")
        sp.add_argument("--days", "-d", type=int, default=None, help="只保留最近 N 天的帖子")
        sp.add_argument("--top-posts", type=int, default=40, help="报告里列多少帖子（0=全量）")
        sp.add_argument("--mode", choices=["auto", "auth", "anon"], default=None,
                        help="通道：auth=登录态浏览器，anon=纯 HTTP，auto=先匿名探一次（默认取 profile）")

    sp = sub.add_parser("sites", help="列出可用站点 profile")
    sp.set_defaults(func=cmd_sites)

    sp = sub.add_parser("fetch", help="抓列表与正文")
    add_common(sp)
    sp.add_argument("--max-topics", type=int, default=None, help="本次最多抓多少条正文")
    sp.add_argument("--force", action="store_true", help="已有正文的也重抓")
    sp.add_argument("--list-only", action="store_true", help="只抓列表元数据，不抓正文（先量级再定阈值）")
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("extract", help="从正文里重算实体")
    add_common(sp)
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("report", help="渲染 Markdown 报告")
    add_common(sp)
    sp.add_argument("--out", "-o", default=None, help="输出文件；不写则打印到 stdout")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("run", help="fetch + extract + report 一条龙")
    add_common(sp)
    sp.add_argument("--max-topics", type=int, default=None)
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--out", "-o", default=None)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("enrich", help="给仓库补 GitHub 档案（描述/star/活跃度）")
    add_common(sp)
    sp.add_argument("--limit", type=int, default=None, help="本次最多补几个（省 GitHub 限额）")
    sp.add_argument("--interval", type=float, default=0.8, help="请求间隔秒")
    sp.set_defaults(func=cmd_enrich)

    sp = sub.add_parser("stats", help="看库里的存量")
    add_common(sp)
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("search", help="检索（Discourse / GitHub / 网页），支持登录态与匿名两种通道")
    sp.add_argument("--site", "-s", default=None, help="站点 profile 名；discourse 检索必填")
    sp.add_argument("-q", "--query", required=True, help="检索词")
    sp.add_argument("--provider", choices=list(PROVIDERS), default=None,
                    help="检索源，默认按 profile 推断（有 Discourse 站就用 discourse）")
    sp.add_argument("--limit", type=int, default=20, help="最多返回多少条")
    sp.add_argument("--days", "-d", type=int, default=None, help="只保留最近 N 天")
    sp.add_argument("--mode", choices=["auto", "auth", "anon"], default=None,
                    help="通道：auth=登录态浏览器，anon=纯 HTTP，auto=先匿名探一次")
    sp.add_argument("--save", action="store_true",
                    help="命中落库；discourse 的 topics 会同时入库，可接着跑 fetch")
    sp.add_argument("--out", "-o", default=None, help="结果写文件（默认打印到 stdout）")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("doctor", help="环境自检：bsk / 扩展 / 各站匿名可达性")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("export", help="把整站数据导成 JSON（交接 / 备份）")
    add_common(sp)
    sp.add_argument("--out", "-o", required=True, help="输出 JSON 路径")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("brief", help="一条命令：抓所有源 + 生成每日简报")
    sp.add_argument("--only", default=None, help="只跑这些源（逗号分隔，可写 code 或 profile 名）")
    sp.add_argument("--per-source", type=int, default=8, help="简报里每个源列多少条")
    sp.add_argument("--headline", type=int, default=10, help="顶部头条多少条")
    sp.add_argument("--max-topics", type=int, default=None, help="每个源最多抓多少条")
    sp.add_argument("--force", action="store_true", help="已存在的也重抓")
    sp.add_argument("--mode", choices=["auto", "auth", "anon"], default=None)
    sp.add_argument("--out", "-o", default=None, help="简报输出路径")
    sp.set_defaults(func=cmd_brief)

    sp = sub.add_parser("digest", help="每日简报：所有源汇成一页（不用指定站点）")
    sp.add_argument("--per-source", type=int, default=8, help="每个源列多少条")
    sp.add_argument("--headline", type=int, default=10, help="顶部头条多少条")
    sp.add_argument("--out", "-o", default=None, help="写文件（默认打印到 stdout）")
    sp.set_defaults(func=cmd_digest)

    sp = sub.add_parser("sources", help="共享源清单（sources/registry.yaml）：list / sync / export")
    sp.add_argument("action", choices=["list", "sync", "export"],
                    help="list=看清单，sync=生成 sites/*.yaml，export=导出给 nuwa")
    sp.add_argument("--registry", default=None, help="清单路径（默认 sources/registry.yaml）")
    sp.add_argument("--only", nargs="*", default=None, help="只处理这些 code（sync 用）")
    sp.add_argument("--dry-run", action="store_true", help="只打印将写哪些文件")
    sp.add_argument("--fmt", choices=["json", "sql"], default="json",
                    help="export 的格式：json=给 nuwa collector，sql=source 表 upsert")
    sp.add_argument("--out", "-o", default=None, help="写文件（默认打印到 stdout）")
    sp.set_defaults(func=cmd_sources)

    sp = sub.add_parser("daemon", help="常驻时序采集：按清单 interval 定时抓，排名轨迹落 SQLite")
    sp.add_argument("--once", action="store_true", help="只跑一轮就退出")
    sp.add_argument("--only", default=None, help="逗号分隔的 source code")
    sp.add_argument("--list", action="store_true", help="列出清单里的源")
    sp.add_argument("--db", default=None, help="SQLite 路径（默认 data/ranking.sqlite）")
    sp.set_defaults(func=cmd_daemon)

    sp = sub.add_parser("trend", help="看某源最近几轮的排名变动（daemon 的时序数据）")
    sp.add_argument("--site", "-s", required=True, help="source code（registry 里的 code）")
    sp.add_argument("--limit", "-n", type=int, default=5, help="看最近几轮")
    sp.add_argument("--db", default=None, help="SQLite 路径（默认 data/ranking.sqlite）")
    sp.set_defaults(func=cmd_trend)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
