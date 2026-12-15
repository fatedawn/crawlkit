# -*- coding: utf-8 -*-
"""通用 JSON 接口通道：站点直接给结构化数据，用路径表达式取字段。

为什么需要它：Discourse 通道只认 topic_list 那个固定结构，DOM 通道要渲染页面、
每条约 1.2s 且依赖浏览器。而热榜、开放 API、内部接口这类站，
一次 GET 就拿到干净 JSON —— 每条约 0.1s，比 DOM 快十倍，还不用起浏览器。

和另外两条通道的分工：
- kind: latest/category/search  → Discourse 专用结构（topic_list / post_stream）
- kind: json                   → 任意 JSON 接口，路径表达式声明取哪一段
- kind: dom                    → 没有接口、只能从渲染后的页面抠

实测（2026-12-14）：抖音热榜、B站排行榜匿名直连可用；
微博 403、知乎 401 —— 这两个配合 engine: auto 会升到登录态浏览器，
用页面内 fetch 带着已登录 cookie 打同一个接口，profile 不用改一行。

路径表达式（刻意做得极简，够用就行）：
    word_list              取字段
    data.list              逐层下钻
    data.replies[0].name   数组下标
    ["a", "b"]             依次尝试，取第一个非空的（各站字段名不统一时用）
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from .engines import EngineError

_INDEX_RE = re.compile(r"\[(\d+)\]")


def _dig(obj, path: str):
    """按路径表达式取值，取不到返回 None。

    支持 "a.b.c" 与 "a.b[0].c"。路径里出现非法片段就返回 None，
    不抛异常 —— 各家接口字段缺失是常态，一条坏字段不该带走整批。
    """
    if path in (None, "", "."):
        return obj
    cur = obj
    for part in str(path).split("."):
        if not part:
            continue
        m = _INDEX_RE.search(part)
        key = _INDEX_RE.sub("", part)
        if key:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(key)
        if m:
            idx = int(m.group(1))
            if not isinstance(cur, (list, tuple)) or idx >= len(cur):
                return None
            cur = cur[idx]
        if cur is None:
            return None
    return cur


def _dig_any(obj, paths):
    """依次尝试多个路径，返回第一个有内容的。字符串形式的单路径也接受。"""
    if isinstance(paths, str):
        return _dig(obj, paths)
    for p in paths or []:
        v = _dig(obj, p)
        if v not in (None, "", [], {}):
            return v
    return None


def _pick(obj, spec):
    """取一个字段值。spec 可以是路径字符串，也可以是 {path, template}。"""
    if isinstance(spec, str):
        v = _dig(obj, spec)
    elif isinstance(spec, dict):
        v = _dig_any(obj, spec.get("path"))
        tmpl = spec.get("template")
        if tmpl and v not in (None, ""):
            # 模板只做一层填充，值里带 {} 不会递归展开
            try:
                v = tmpl.replace("{value}", str(v))
            except Exception:
                pass
        # 取不到就用同层其它字段拼一个（比如榜单没有链接字段，只有 id）
        if v in (None, "") and spec.get("fallback"):
            v = _dig_any(obj, spec["fallback"])
    else:
        v = None
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    return "" if v is None else str(v).strip()


def _row_id(row: dict, url: str, idx: int) -> int:
    """稳定 id：优先用业务主键（bvid / aweme_id / word / title），其次 URL。

    不能用位置下标当 id 的一部分 —— 榜单每天换序，位置变了 id 就变，去重直接失效。
    位置只在「既没有业务主键也没有 URL」时兜底，那时本来也无法区分两行。
    """
    for key in ("bvid", "id", "aweme_id", "word", "title"):
        v = (row.get(key) or "").strip()
        if v:
            return int(hashlib.md5(f"{key}:{v}".encode("utf-8")).hexdigest()[:15], 16)
    link = (row.get("link") or url or "").strip()
    if link:
        return int(hashlib.md5(link.encode("utf-8")).hexdigest()[:15], 16)
    return int(hashlib.md5(f"idx:{idx}".encode("utf-8")).hexdigest()[:15], 16)



def _join_row(row: dict) -> str:
    return " ||| ".join(f"{k}: {v}" for k, v in row.items() if v and not k.startswith("_"))


def _norm_fields(fields: dict) -> dict:
    if not isinstance(fields, dict):
        raise SystemExit("json: fields 必须是 {字段名: 路径} 的形式")
    return fields


def _ensure_origin(engine, url: str, log=print) -> None:
    """登录态通道下，页面内 fetch 受同源限制，跨域接口会 Failed to fetch。

    所以取数前先把 tab 导航到接口所在的域。匿名通道（HttpEngine）没有 goto，
    它直接用 urllib 发请求、没有同源概念 —— 这种情况静默跳过。
    """
    if not hasattr(engine, "goto"):
        return
    origin = "/".join(url.split("/")[:3])
    try:
        engine.goto(origin + "/")
        time.sleep(0.8)
    except EngineError:
        pass
    except Exception as e:
        log(f"[json] 导航到 {origin} 失败（继续试）: {type(e).__name__}: {e}")


def iter_rows(engine, prof: dict, log=print):
    """按 profile 里的 json 源逐个取，产出归一化的行记录。"""
    base = prof["base_url"]
    for src in prof.get("list_sources") or []:
        if (src.get("kind") or "").lower() != "json":
            continue
        url = src.get("url") or "/"
        if not url.startswith("http"):
            url = base + url
        cat = src.get("cat") or ""
        fields = _norm_fields(src.get("fields") or {})
        items_path = src.get("items") or ""
        pages = int(src.get("pages") or 1)

        seen: set[int] = set()
        total = 0
        for page in range(pages):
            page_url = url.replace("{page}", str(page)) if "{page}" in url else url
            log(f"[json] {page_url}  items={items_path}")
            _ensure_origin(engine, page_url, log=log)
            try:
                payload = engine.fetch_json(page_url)
            except EngineError as e:
                log(f"[json] 取数失败: {e}")
                break

            items = _dig_any(payload, items_path) if items_path else payload
            if not isinstance(items, (list, tuple)):
                log(f"[json] items 路径 {items_path!r} 没取到数组"
                    f"（拿到 {type(items).__name__}），检查配置")
                break
            log(f"[json] p{page + 1}: {len(items)} 条")

            for i, obj in enumerate(items):
                if not isinstance(obj, dict):
                    continue
                row = {name: _pick(obj, spec) for name, spec in fields.items()}
                rid = _row_id(row, page_url, total + i)
                if rid in seen:
                    continue
                seen.add(rid)
                title = (row.get("title") or row.get("word") or row.get("name")
                         or f"{cat or 'item'} #{total + i + 1}")
                yield {
                    "id": rid,
                    "title": str(title)[:300],
                    "created_at": None,
                    "views": _as_int(row.get("views") or row.get("view")),
                    "replies": _as_int(row.get("replies") or row.get("comments")),
                    "likes": _as_int(row.get("likes") or row.get("hot")),
                    "cat": cat or None,
                    "slug": row.get("link") or "",
                    "tags": "",
                    "url": row.get("link") or page_url,
                    "body": _join_row(row),
                    "body_len": len(_join_row(row)),
                    "_row": row,
                }
                total += 1
            if pages > 1:
                time.sleep(float(src.get("wait") or 0.5))
        log(f"[json] 合计 {total} 条")


def _as_int(v):
    """热榜的数值常带「1234.5万」「1.2亿」这类中文单位，转成整数方便排序。"""
    if v in (None, ""):
        return None
    s = str(v).strip().replace(",", "")
    try:
        return int(float(s))
    except ValueError:
        pass
    m = re.match(r"^([\d.]+)\s*([万亿wW])", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        if unit in "亿":
            num *= 100_000_000
        elif unit in "万wW":
            num *= 10_000
        return int(num)
    return None


def collect_json(engine, store, prof: dict, max_rows: int | None = None,
                 skip_existing: bool = True, log=print) -> dict:
    """JSON 通道：一次请求出全量，没有详情阶段。"""
    site = prof["name"]
    n_ok = n_skip = 0
    for row in iter_rows(engine, prof, log=log):
        if skip_existing and store.has_body(site, row["id"]):
            n_skip += 1
            continue
        store.upsert_topic({**{k: v for k, v in row.items() if not k.startswith("_")},
                            "site": site, "fetched_at": _now()})
        n_ok += 1
        if max_rows and n_ok >= int(max_rows):
            log(f"[json] 到达 max_rows={max_rows}，停")
            break
    store.commit()
    log(f"[json] 入库 {n_ok} 条，跳过已存在 {n_skip} 条")
    return {"listed": n_ok + n_skip, "attempted": n_ok + n_skip, "ok": n_ok, "fail": 0}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
