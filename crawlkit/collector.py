# -*- coding: utf-8 -*-
"""采集层：列表 → 正文。只认 profile 声明，不认具体站点。

两个不能改的细节（都踩过）：
1. HTML 转文本必须先把 <a href> 换成 [url] 再剥标签，否则链接全丢
   —— 曾经因此把 26 个 GitHub 仓库误统计成 12 个。
2. 批量抓正文时每批别超过 ~12 条：bsk 单次 RPC 30s 超时会整批返回 None。
"""
from __future__ import annotations

import html
import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from .engines import EngineError

MAX_BATCH_HINT = 12


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cutoff_iso(days: int | None) -> str | None:
    if not days:
        return None
    dt = datetime.now(timezone.utc) - timedelta(days=int(days))
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def html_to_text(cooked: str, max_chars: int = 0) -> str:
    """把 Discourse 的 cooked HTML 转成可读文本，**保留链接与图片地址**。"""
    if not cooked:
        return ""
    s = re.sub(r'<a\b[^>]*?href="([^"]+)"[^>]*>', r' [\1] ', cooked, flags=re.S)
    s = re.sub(r'<img\b[^>]*?src="([^"]+)"[^>]*>', r' [img:\1] ', s, flags=re.S)
    s = re.sub(r'<br\s*/?>', '\n', s)
    s = re.sub(r'</(p|div|li|h[1-6]|blockquote|pre)>', '\n', s)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = html.unescape(s)
    s = re.sub(r'[ \t\u00a0\u3000]+', ' ', s)
    s = re.sub(r'\n\s*\n\s*\n+', '\n\n', s).strip()
    return s[:max_chars] if max_chars else s


def _tags(v) -> str:
    """Discourse 的 tags 可能是 ["a"] 也可能是 [{"id":1,"name":"a"}]，两种都得吃。"""
    if not isinstance(v, list):
        return ""
    out = []
    for t in v:
        if isinstance(t, dict):
            name = t.get("name") or t.get("id")
        else:
            name = t
        if name not in (None, ""):
            out.append(str(name))
    return ",".join(out)


def _norm_topic(t: dict, cat: str | None, base: str) -> dict:
    slug = t.get("slug") or ""
    return {
        "id": t.get("id"),
        "title": t.get("title") or t.get("fancy_title") or "",
        "created_at": (t.get("created_at") or "")[:19] + "Z" if t.get("created_at") else None,
        "views": t.get("views"),
        "replies": t.get("posts_count") or t.get("reply_count"),
        "likes": t.get("like_count"),
        "cat": cat,
        "slug": slug,
        "tags": _tags(t.get("tags")),
        "url": f"{base}/t/{slug}/{t.get('id')}" if slug else f"{base}/t/{t.get('id')}",
    }


def _parse_list(payload: dict, kind: str) -> tuple[list[dict], bool]:
    if kind in ("category", "latest"):
        tl = payload.get("topic_list") or {}
        return (tl.get("topics") or []), bool(tl.get("more_topics_url"))
    # search
    topics = payload.get("topics") or []
    more = bool(((payload.get("grouped_search_result") or {}).get("more_full_page_results")))
    return topics, more


def _match_prefilter(t: dict, pf: dict) -> bool:
    """一条 topic 值不值得抓正文。pf 为空则全抓。

    列表阶段的元数据（标题/tags/回复数/浏览数）是白送的，正文才贵 ——
    每条正文一次 bsk 往返 + 每 12 条一次 CF 刷新，所以先在便宜的层筛。
    """
    if not pf:
        return True
    cat = (t.get("cat") or "").lower()
    if cat and cat in [c.lower() for c in (pf.get("always_cats") or [])]:
        return True
    if int(t.get("replies") or 0) >= int(pf.get("min_replies") or 10 ** 9):
        return True
    if int(t.get("views") or 0) >= int(pf.get("min_views") or 10 ** 9):
        return True
    hay = ((t.get("title") or "") + " " + (t.get("tags") or "")).lower()
    return any(k.lower() in hay for k in (pf.get("keywords") or []) if k)


def iter_topics(engine, prof: dict, days: int | None = None, log=print):
    """遍历 profile 声明的所有列表源，产出归一化的 topic 记录。"""
    base = prof["base_url"]
    cut = cutoff_iso(days)
    for src in prof.get("list_sources") or []:
        kind = (src.get("kind") or "category").lower()
        if kind == "category":
            slug, cid = src.get("slug"), src.get("id")
            if not slug or not cid:
                log(f"[list] 跳过缺 slug/id 的分类源: {src}")
                continue
            pages = int(src.get("pages", 1))
            for page in range(pages):
                path = f"/c/{slug}/{cid}.json?page={page}"
                try:
                    payload = engine.fetch_json(path)
                except EngineError as e:
                    log(f"[list] {path} 失败: {e}")
                    continue
                topics, more = _parse_list(payload, "category")
                fresh = [t for t in topics if not cut or (t.get("created_at") or "") >= cut]
                log(f"[list] /c/{slug} p{page}: {len(topics)} 条，其中 {len(fresh)} 条在 {days or '∞'} 天内")
                for t in fresh:
                    yield _norm_topic(t, slug, base)
                if not more:
                    break
        elif kind == "latest":
            # 全局最新流：比逐个分类翻页省得多，一页 30 条覆盖所有分类。
            # 注意它是按「最后活动」排序而非创建时间，被顶起来的老帖也会出现，
            # 所以时间过滤后继续翻页、不能一遇到过期就停。
            pages = int(src.get("pages", 1))
            for page in range(pages):
                path = f"/latest.json?no_definitions=true&page={page}"
                try:
                    payload = engine.fetch_json(path)
                except EngineError as e:
                    log(f"[list] {path} 失败: {e}")
                    continue
                topics, more = _parse_list(payload, "latest")
                fresh = [t for t in topics if not cut or (t.get("created_at") or "") >= cut]
                log(f"[list] /latest p{page}: {len(topics)} 条，其中 {len(fresh)} 条达标")
                for t in fresh:
                    yield _norm_topic(t, src.get("cat") or "latest", base)
                if not more or not topics:
                    break
        elif kind == "search":
            pages = int(src.get("pages", 1))
            for q in src.get("queries") or []:
                enc = urllib.parse.quote(q)
                for page in range(pages):
                    path = f"/search.json?q={enc}%20order%3Alatest&page={page}"
                    try:
                        payload = engine.fetch_json(path)
                    except EngineError as e:
                        log(f"[list] {path} 失败: {e}")
                        continue
                    topics, more = _parse_list(payload, "search")
                    fresh = [t for t in topics if not cut or (t.get("created_at") or "") >= cut]
                    log(f"[list] search「{q}」p{page}: {len(topics)} 条，{len(fresh)} 条达标")
                    for t in fresh:
                        yield _norm_topic(t, src.get("cat") or f"search:{q}", base)
                    if not more:
                        break
        else:
            log(f"[list] 未知列表源类型 {kind}，跳过")


def _detail_opts(prof: dict) -> tuple[str, int, int]:
    d = prof.get("detail") or {}
    return ((d.get("url_tpl") or "/t/{id}.json"),
            int(d.get("posts", 5)), int(d.get("max_chars", 14000)))


def _parse_detail(payload: dict, tid: int, n_posts: int, max_chars: int) -> dict:
    stream = (payload.get("post_stream") or {}).get("posts") or []
    chunks = []
    for p in stream[:n_posts]:
        txt = html_to_text(p.get("cooked") or "")
        if txt:
            chunks.append(txt)
    body = " ||| ".join(chunks)[:max_chars]
    return {
        "id": payload.get("id") or tid,
        "title": payload.get("title") or "",
        "created_at": (payload.get("created_at") or "")[:19] + "Z" if payload.get("created_at") else None,
        "views": payload.get("views"),
        "replies": payload.get("posts_count"),
        "likes": payload.get("like_count"),
        "slug": payload.get("slug") or "",
        "tags": _tags(payload.get("tags")),
        "body": body,
        "body_len": len(body),
    }


def fetch_detail(engine, prof: dict, tid: int) -> dict:
    """抓一条帖子的正文（前 N 楼拼起来）。"""
    tpl, n_posts, max_chars = _detail_opts(prof)
    return _parse_detail(engine.fetch_json(tpl.format(id=tid)), tid, n_posts, max_chars)


def fetch_details(engine, prof: dict, tids: list[int], batch: int = 8,
                  log=print) -> dict[int, dict]:
    """批量抓正文：一次 evaluate 并发 batch 条。

    单条走一次 sync + evaluate 实测 17 秒；批量把 bsk 的进程与 observation
    开销摊平到 8 条上，是这一步唯一能接受的速率。整批失败时退回单条重试，
    避免一条坏数据带走 8 条。
    """
    tpl, n_posts, max_chars = _detail_opts(prof)
    out: dict[int, dict] = {}
    for i in range(0, len(tids), batch):
        chunk = tids[i:i + batch]
        paths = [tpl.format(id=t) for t in chunk]
        try:
            res = engine.fetch_many(paths)
        except EngineError as e:
            log(f"[detail] 批 {i // batch + 1} 失败，退回单条: {e}")
            res = []
            for t, p in zip(chunk, paths):
                try:
                    res.append({"s": 200, "b": engine.fetch_json(p)})
                except EngineError as e2:
                    res.append({"s": -2, "b": None})
                    log(f"[detail] {t} 单条也失败: {e2}")
        for tid, item in zip(chunk, res):
            if not isinstance(item, dict) or not item.get("b"):
                continue
            try:
                out[tid] = _parse_detail(item["b"], tid, n_posts, max_chars)
            except Exception as e:
                log(f"[detail] {tid} 解析失败: {type(e).__name__}: {e}")
    return out


def _is_generic_cat(cat: str | None) -> bool:
    """latest / search 不是真实分类，只是为了「有没有抓到」而填的占位。

    去重时它们必须让位给具体分类 —— 否则 latest 先跑一遍，
    所有帖子的 cat 都会被写成 latest，分类信息全丢。
    """
    return (not cat) or cat == "latest" or cat.startswith("search")


def collect(engine, store, prof: dict, days: int | None = None,
            max_topics: int | None = None, skip_existing: bool = True,
            list_only: bool = False,
            batch_hint: int = MAX_BATCH_HINT, log=print) -> dict:
    """列表 → 落库元数据 → 抓正文。返回统计。"""
    site = prof["name"]
    kinds = {(s.get("kind") or "").lower() for s in prof.get("list_sources") or []}
    # 通用 JSON 接口通道：一次请求出全量，没有详情阶段。
    if "json" in kinds:
        from .jsonapi import collect_json
        return collect_json(engine, store, prof, max_rows=max_topics,
                            skip_existing=skip_existing, log=log)
    # 非 Discourse 站走通用 DOM 通道：列表行自带全部字段，没有 detail 阶段。
    if "dom" in kinds:
        from .generic import collect_generic
        return collect_generic(engine, store, prof, max_rows=max_topics,
                               skip_existing=skip_existing, log=log)
    merged: dict[int, dict] = {}
    for t in iter_topics(engine, prof, days=days, log=log):
        tid = t.get("id")
        if not tid:
            continue
        if tid in merged:
            # 同一帖被多个源命中：保留有分类的那个
            if _is_generic_cat(merged[tid].get("cat")) and not _is_generic_cat(t.get("cat")):
                merged[tid]["cat"] = t["cat"]
            continue
        merged[tid] = t
    log(f"[list] 去重后 {len(merged)} 条")

    for t in merged.values():
        store.upsert_topic({**t, "site": site, "fetched_at": now_iso()})
    store.commit()
    if list_only:
        return {"listed": len(merged), "attempted": 0, "ok": 0, "fail": 0}

    ids = sorted(merged.keys(), reverse=True)
    if skip_existing:
        ids = [i for i in ids if not store.has_body(site, i)]
    pf = prof.get("prefilter") or {}
    if pf and ids:
        keep = [i for i in ids if _match_prefilter(merged[i], pf)]
        log(f"[prefilter] {len(ids)} → {len(keep)} 条（标题/标签关键词、回复数、分类白名单）")
        ids = keep
    if max_topics:
        ids = ids[:int(max_topics)]
    log(f"[detail] 待抓正文 {len(ids)} 条（每批 ≤{batch_hint}，bsk 单次 RPC 30s 上限）")

    ok = fail = 0
    step = min(batch_hint, 8)
    for i in range(0, len(ids), step):
        chunk = ids[i:i + step]
        got = fetch_details(engine, prof, chunk, batch=step, log=log)
        for tid in chunk:
            rec = got.get(tid)
            if rec:
                rec.update({k: v for k, v in merged[tid].items()
                            if k in ("cat", "url") and v})
                store.upsert_topic({**rec, "site": site, "fetched_at": now_iso()})
                ok += 1
            else:
                fail += 1
                log(f"[detail] {tid} 未取到正文")
        store.commit()
        log(f"[detail] 进度 {min(i + step, len(ids))}/{len(ids)}")
    store.commit()
    return {"listed": len(merged), "attempted": len(ids), "ok": ok, "fail": fail}
