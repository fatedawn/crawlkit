# -*- coding: utf-8 -*-
"""通用 DOM 列表通道：任意站点，靠 profile 里声明的 selector 取行。

为什么需要它：原来的 collector 只认 Discourse 的 topic_list JSON，
碰到 GitHub Trending / Amazon / YouTube / B站 这类没有 JSON API 的站就无从下手。
实测结论是「自动识别不可靠，手工 selector 全部能救回来」——
所以这里不做启发式猜测，只忠实执行 profile 里写死的 selector。

设计取舍：
- 行 selector + 字段 selector，两层，对应 Web Scraper 的 sitemap 概念
- 每行自带全部字段，不需要再抓详情页（列表页信息量已经够报告用）
- 无限滚动 / 翻页两种加载方式都支持，按 profile 声明
- id 用 URL 的 md5 前 15 位转 int，保证同一行跨天复用同一条记录
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse

from .engines import EngineError

# 单页提取脚本。字段值优先取属性（href/src），没有 attr 就取 innerText。
# 截断 300 字符：列表页字段本来就短，防个别人把整段正文塞进 desc。
_EXTRACT_JS = r"""
(() => {
  const cfg = %s;
  const rows = Array.from(document.querySelectorAll(cfg.row));
  const out = rows.map(r => {
    const o = {};
    for (const [k, f] of Object.entries(cfg.fields)) {
      const el = r.querySelector(f.sel);
      if (!el) { o[k] = ''; continue; }
      let v;
      if (f.attr === 'href' || f.attr === 'src') {
        v = el.getAttribute(f.attr) || '';
        if (v && f.absolute && !/^https?:/i.test(v)) {
          try { v = new URL(v, location.href).href; } catch (e) { /* 保持原样 */ }
        }
      } else if (f.attr) {
        v = el.getAttribute(f.attr) || '';
      } else {
        v = el.innerText || el.textContent || '';
      }
      o[k] = String(v).replace(/\s+/g, ' ').trim().slice(0, 300);
    }
    return o;
  });
  return {
    n: rows.length,
    rows: out,
    url: location.href,
    title: document.title,
    blocked: /Just a moment|Client Challenge|verify you are human|Access denied|Attention Required|Pardon Our Interruption|验证码拦截|请稍候|Prove your humanity/i.test(
      (document.body && document.body.innerText || '').slice(0, 3000))
  };
})()
"""

# 无限滚动：滚到底，等新内容进来，直到行数不再增长或到达上限。
# 实测 L 站福利区第 6 次滚动后不再增长，所以上限设 12 次足够。
_SCROLL_JS = r"""
(() => {
  window.scrollTo(0, document.body.scrollHeight);
  return document.body.scrollHeight;
})()
"""


def _norm_fields(fields: dict) -> dict:
    """字段配置归一：允许简写 `name: "css"` 或完整 `name: {sel, attr}`。"""
    out = {}
    for name, spec in (fields or {}).items():
        if isinstance(spec, str):
            out[name] = {"sel": spec}
        elif isinstance(spec, dict):
            if not spec.get("sel"):
                raise SystemExit(f"generic: 字段 {name} 缺 sel")
            out[name] = dict(spec)
        else:
            raise SystemExit(f"generic: 字段 {name} 的写法不认识（要 str 或 dict）")
    return out


def _row_id(url: str, fallback: str) -> int:
    """把 URL 变成稳定整数 id。同一行跨天复用同一条记录。

    优先取 URL 末尾的数字段（Discourse /t/slug/3356604、B站 BV 号这类天然唯一键），
    拿不到再退回 md5。这样报告里的 /t/{id} 链接能直接点开，而不是一串哈希。
    """
    key = (url or fallback or "").strip()
    if not key:
        return 0
    m = re.search(r"/(\d{4,})(?:[/?#]|$)", key)
    if m:
        return int(m.group(1))
    return int(hashlib.md5(key.lower().encode("utf-8")).hexdigest()[:15], 16)



def _abs(base: str, url: str) -> str:
    if not url:
        return base
    return urllib.parse.urljoin(base, url)


def _join_row(row: dict) -> str:
    """把一行拼成正文。报告和实体抽取都吃 body，列表字段全塞进去。"""
    parts = []
    for k, v in row.items():
        if v and not k.startswith("_"):
            parts.append(f"{k}: {v}")
    return " ||| ".join(parts)


def _extract(engine, cfg: dict, log=print) -> dict:
    js = _EXTRACT_JS % json.dumps(cfg, ensure_ascii=False)
    try:
        return engine.evaluate(js)
    except EngineError as e:
        log(f"[dom] 提取失败: {e}")
        return {}


def _wait_rows(engine, cfg: dict, timeout: float = 20.0, log=print) -> dict:
    """轮询到 row selector 命中为止。

    固定 sleep 不可靠：同一个 selector，第一次访问要 6 秒才渲染出来，
    第二次有缓存 4 秒就够 —— 实测 SO 因此整源 0 行。改成轮询，
    拿到行就立刻返回，拿不到才等到超时。
    """
    probe = "document.querySelectorAll(%s).length" % json.dumps(cfg["row"])
    t0 = time.time()
    delay = 0.8
    last = 0
    while time.time() - t0 < timeout:
        try:
            last = int(engine.evaluate(probe) or 0)
        except EngineError:
            last = 0
        if last > 0:
            if time.time() - t0 > 1.5:
                log(f"[dom] {last} 行就绪（等了 {time.time() - t0:.1f}s）")
            return _extract(engine, cfg, log=log)
        time.sleep(delay)
        delay = min(delay * 1.4, 3.0)
    log(f"[dom] 等 {timeout:.0f}s 仍无 {cfg['row']} 命中的行")
    return _extract(engine, cfg, log=log)



def _load_more(engine, src: dict, before: int, log=print) -> int:
    """按 profile 声明的方式加载更多，返回新的行数。

    scroll：无限滚动，滚到底等渲染（L 站 / YouTube / B站 这类）
    next  ：点下一页按钮（GitHub / StackOverflow 这类）
    都不声明就只抓当前页。
    """
    mode = (src.get("load") or "").lower()
    if mode == "scroll":
        waits = float(src.get("scroll_wait") or 2.0)
        max_scroll = int(src.get("max_scroll") or 12)
        n = before
        for i in range(max_scroll):
            engine.evaluate(_SCROLL_JS)
            time.sleep(waits)
            got = _extract(engine, src, log=log)
            cur = int(got.get("n") or 0)
            log(f"[dom] 滚动 {i + 1}: {cur} 行（上轮 {n}）")
            if cur <= n:
                break
            n = cur
        return n
    if mode == "next":
        sel = src.get("next")
        if not sel:
            log("[dom] load=next 但没写 next selector，停在当前页")
            return before
        js = (
            "(() => { const a = document.querySelector(%s);"
            " if (!a) return false; a.click(); return true; })()"
        ) % json.dumps(sel)
        if not engine.evaluate(js):
            log("[dom] 找不到下一页按钮，停")
            return before
        time.sleep(float(src.get("next_wait") or 3.0))
        return int((_extract(engine, src, log=log) or {}).get("n") or 0)
    return before


def _page_url(base_url: str, src: dict, page: int) -> str:
    """按 page_param 拼第 N 页地址。

    为什么优先用它而不是点「下一页」：Discourse 用虚拟滚动，滚到底不加载、
    也没有下一页按钮，但 ?page=N 是服务端支持的稳定入口（实测每页 30 条）。
    B站 / GitHub 这类有真实分页按钮的站用 load=next 更贴近用户行为，
    两者按 profile 选择，不硬编码。
    """
    url = _abs(base_url, src.get("url") or "/")
    tpl = src.get("page_tpl")
    if tpl:
        return _abs(base_url, tpl.format(page=page))
    key = src.get("page_param") or "page"
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{key}={page}"



def iter_rows(engine, prof: dict, log=print):
    """按 profile 里的 dom 源逐页产出归一化的行记录。"""
    base = prof["base_url"]
    for src in prof.get("list_sources") or []:
        if (src.get("kind") or "").lower() != "dom":
            continue
        if not src.get("row"):
            log("[dom] 缺 row selector，跳过")
            continue
        cfg = {
            "row": src["row"],
            "fields": _norm_fields(src.get("fields") or {}),
        }
        url = _abs(base, src.get("url") or "/")
        cat = src.get("cat") or ""
        pages = int(src.get("pages") or 1)
        # load 未声明但写了 pages>1：默认按 ?page=N 翻，这是最通用的服务端分页写法
        mode = (src.get("load") or "").lower()
        use_page_url = pages > 1 and mode in ("", "page")

        log(f"[dom] {url}  row={cfg['row']}" + (f"  pages={pages}" if pages > 1 else ""))
        if not use_page_url:
            try:
                engine.goto(url)
            except EngineError as e:
                log(f"[dom] 导航失败: {e}")
                continue
            time.sleep(float(src.get("wait") or 1.5))

        seen_urls: set[str] = set()
        total = 0
        for page in range(pages):
            if use_page_url:
                page_url = _page_url(base, src, page)
                try:
                    engine.goto(page_url)
                except EngineError as e:
                    log(f"[dom] 导航 p{page} 失败: {e}")
                    break
                time.sleep(float(src.get("wait") or 1.5))
                log(f"[dom] → p{page} {page_url}")
            got = _wait_rows(engine, cfg, timeout=float(src.get("timeout") or 20), log=log)

            if not got:
                break
            if got.get("blocked"):
                log(f"[dom] ⚠️ 被拦（{got.get('title', '')[:40]}），本页 0 行")
                break
            rows = got.get("rows") or []
            log(f"[dom] p{page + 1}: {len(rows)} 行")
            for i, row in enumerate(rows):
                link = row.get("link") or row.get("url") or ""
                link = _abs(got.get("url") or url, link) if link else ""
                rid = _row_id(link, f"{url}#{page}#{i}")
                if rid in seen_urls:
                    continue
                seen_urls.add(rid)
                title = (row.get("title") or row.get("name") or row.get("repo")
                         or row.get("text") or f"{cat or 'row'} #{i + 1}")
                yield {
                    "id": rid,
                    "title": str(title)[:300],
                    "created_at": None,
                    "views": None,
                    "replies": None,
                    "likes": None,
                    "cat": cat or None,
                    # slug 列放原始 URL：报告要按真实地址出链接，
                    # DOM 站的 id 是从 URL 抽的，反拼 /t/{id} 会得到打不开的假链接
                    "slug": link or url,
                    "tags": "",
                    "url": link or url,
                    "body": _join_row(row),
                    "body_len": len(_join_row(row)),
                    "_row": row,
                }
                total += 1
            if page + 1 < pages:
                _load_more(engine, src, len(rows), log=log)
            elif (src.get("load") or "").lower() == "scroll" and page == 0:
                # 无限滚动是「同一页往下长」，不是翻页：pages=1 时也必须滚。
                # 实测 B站 / L 站福利区都靠这个把 20 条扩到上百条。
                before = len(rows)
                _load_more(engine, src, before, log=log)
                got = _extract(engine, cfg, log=log)
                extra = got.get("rows") or []
                if len(extra) > before:
                    for i, row in enumerate(extra[before:], start=before):
                        link = row.get("link") or row.get("url") or ""
                        link = _abs(got.get("url") or url, link) if link else ""
                        rid = _row_id(link, f"{url}#scroll#{i}")
                        if rid in seen_urls:
                            continue
                        seen_urls.add(rid)
                        title = (row.get("title") or row.get("name") or row.get("repo")
                                 or row.get("text") or f"{cat or 'row'} #{i + 1}")
                        yield {
                            "id": rid,
                            "title": str(title)[:300],
                            "created_at": None,
                            "views": None,
                            "replies": None,
                            "likes": None,
                            "cat": cat or None,
                            "slug": link or url,
                            "tags": "",
                            "url": link or url,
                            "body": _join_row(row),
                            "body_len": len(_join_row(row)),
                            "_row": row,
                        }
                        total += 1
        log(f"[dom] 合计 {total} 行")


def collect_generic(engine, store, prof: dict, max_rows: int | None = None,
                    skip_existing: bool = True, log=print) -> dict:
    """通用通道：列表页直接出数据，不抓详情页。

    和 Discourse 通道的区别：那边列表只有元数据、正文要二次请求；
    这边列表行本身就带全部字段，所以没有 detail 阶段。
    """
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
            log(f"[dom] 到达 max_rows={max_rows}，停")
            break
    store.commit()
    log(f"[dom] 入库 {n_ok} 行，跳过已存在 {n_skip} 行")
    return {"listed": n_ok + n_skip, "attempted": n_ok + n_skip, "ok": n_ok, "fail": 0}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
