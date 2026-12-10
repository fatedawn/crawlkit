# -*- coding: utf-8 -*-
"""检索层：把「搜一个词」抽象出来，和「抓一个站」分开。

三种 provider，各自能跑在两种通道上：

    provider     anon（纯 HTTP）              auth（借已登录浏览器）
    ----------   -------------------------   ---------------------------
    discourse    公开 Discourse /search.json  穿 CF / 读登录后才可见的帖
    github       公开 REST 搜索（有速率限制）   同一接口，但可带 token 提额
    web          DuckDuckGo html 端点         页面内 fetch，绕开匿名限流

`mode=auto` 时由引擎自己决定走哪条路（见 engines.AutoEngine）。检索层只
负责「怎么问、怎么解析」，不判断该不该登录。
"""
from __future__ import annotations

import base64
import gzip
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from .collector import html_to_text, now_iso
from .engines import EngineError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
GITHUB_API = "https://api.github.com"
DDG_HTML = "https://html.duckduckgo.com/html/"
BING_HTML = "https://www.bing.com/search"

# 两个搜索引擎，各有各的用武之地：
# @ ddg  匿名能出结果（但经常被 202 反爬拦），结构简单，适合脚本
# @ bing 真实浏览器里稳定（页面内就有结果），链接是 ck/a 跳转壳，要解码
WEB_ENGINES = ("ddg", "bing")

PROVIDERS = ("discourse", "github", "web")


class SearchError(RuntimeError):
    pass


@dataclass
class Hit:
    """一条检索结果。字段刻意做扁，方便直接落库 / 导出 JSON。"""
    provider: str
    title: str
    url: str
    snippet: str = ""
    created_at: str | None = None
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "title": self.title, "url": self.url,
                "snippet": self.snippet, "created_at": self.created_at, "meta": self.meta}


# ---------------------------------------------------------------- HTTP 小工具

def http_text(url: str, headers: dict | None = None, timeout: float = 20.0,
              data: bytes | None = None) -> tuple[int, str]:
    """取一段文本。返回 (status, body)；网络错误时 status=0。"""
    hdr = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    hdr.update(headers or {})
    req = urllib.request.Request(url, headers=hdr, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def _json_or_raise(status: int, body: str, what: str):
    if status == 403 or status == 429:
        raise SearchError(f"{what}: HTTP {status}（多半是速率限制 / 需要登录态）")
    if status != 200:
        raise SearchError(f"{what}: HTTP {status} {body[:160]}")
    try:
        return json.loads(body)
    except Exception as e:
        raise SearchError(f"{what}: 返回不是 JSON ({e}) {body[:120]}")


# ------------------------------------------------------------------ discourse

def search_discourse(engine, base_url: str, query: str, limit: int = 20,
                     days: int | None = None, log=print) -> tuple[list[Hit], list[dict]]:
    """检索一个 Discourse 站。返回 (hits, 可落库的 topics)。

    `/search.json` 的 page 参数无效（p0 与 p1 完全相同），所以只取一页；
    需要更多结果就换关键词，不要翻页白烧配额。
    """
    base = base_url.rstrip("/")
    path = f"/search.json?q={urllib.parse.quote(query)}"
    payload = engine.fetch_json(path)
    if not isinstance(payload, dict):
        raise SearchError("search.json 返回结构异常")

    topics = {int(t.get("id")): t for t in (payload.get("topics") or []) if t.get("id")}
    cut = None
    if days:
        cut = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")

    hits: list[Hit] = []
    for p in payload.get("posts") or []:
        tid = p.get("topic_id")
        t = topics.get(int(tid)) if tid else None
        created = (p.get("created_at") or (t or {}).get("created_at") or "")[:19]
        created = created + "Z" if created else None
        if cut and created and created < cut:
            continue
        slug = (t or {}).get("slug") or "-"
        num = p.get("post_number") or 1
        hits.append(Hit(
            provider="discourse",
            title=(t or {}).get("title") or p.get("topic_title") or f"topic {tid}",
            url=f"{base}/t/{slug}/{tid}/{num}",
            snippet=html_to_text(p.get("blurb") or "")[:300],
            created_at=created,
            meta={"topic_id": tid, "post_number": num,
                  "replies": (t or {}).get("posts_count"),
                  "views": (t or {}).get("views"),
                  "cat": (t or {}).get("category_id")},
        ))
        if len(hits) >= limit:
            break

    # 搜不到 posts（只有 topics）时，退回 topic 级别的结果
    if not hits:
        for tid, t in topics.items():
            hits.append(Hit(
                provider="discourse", title=t.get("title") or f"topic {tid}",
                url=f"{base}/t/{t.get('slug') or '-'}/{tid}",
                snippet="", created_at=(t.get("created_at") or "")[:19] + "Z" or None,
                meta={"topic_id": tid, "replies": t.get("posts_count") or t.get("reply_count"),
                      "views": t.get("views"), "cat": t.get("category_id")},
            ))
            if len(hits) >= limit:
                break

    rows = []
    for t in topics.values():
        rows.append({
            "id": t.get("id"),
            "title": t.get("title") or t.get("fancy_title") or "",
            "created_at": (t.get("created_at") or "")[:19] + "Z" if t.get("created_at") else None,
            "views": t.get("views"),
            "replies": t.get("posts_count") or t.get("reply_count"),
            "likes": t.get("like_count"),
            "cat": f"search:{query}",
            "slug": t.get("slug") or "",
            "tags": "",          # search.json 的 tags 形态不稳定，交给正文阶段补
            "url": f"{base}/t/{t.get('slug') or '-'}/{t.get('id')}",
        })
    log(f"[search:discourse] 「{query}」命中 {len(hits)} 条（{len(topics)} 个主题）")
    return hits, rows


# --------------------------------------------------------------------- github

def search_github(query: str, limit: int = 20, token: str | None = None,
                  days: int | None = None, sort: str = "stars",
                  log=print) -> list[Hit]:
    """GitHub 仓库检索。匿名 10 次/分钟、共享出口 IP 极易耗尽。"""
    q = query
    if days:
        since = (date.today() - timedelta(days=int(days))).isoformat()
        q = f"{query} pushed:>={since}"
    url = (f"{GITHUB_API}/search/repositories?q={urllib.parse.quote(q)}"
           f"&sort={sort}&order=desc&per_page={max(1, min(int(limit), 50))}")
    hdr = {"Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    status, body = http_text(url, hdr)
    data = _json_or_raise(status, body, "github search")
    hits = []
    for it in data.get("items") or []:
        hits.append(Hit(
            provider="github",
            title=it.get("full_name") or "",
            url=it.get("html_url") or "",
            snippet=(it.get("description") or "")[:300],
            created_at=(it.get("created_at") or "")[:10] or None,
            meta={"stars": it.get("stargazers_count"), "forks": it.get("forks_count"),
                  "language": it.get("language"), "pushed_at": (it.get("pushed_at") or "")[:19],
                  "topics": it.get("topics") or [], "archived": bool(it.get("archived"))},
        ))
    log(f"[search:github] 「{query}」命中 {len(hits)} 个仓库")
    return hits


# ------------------------------------------------------------------------ web

_DDG_A = re.compile(r'<a[^>]+class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_DDG_S = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)


def _ddg_url(href: str) -> str:
    """DDG 的结果链接是跳转壳，真地址在 uddg 参数里。"""
    if href.startswith("//"):
        href = "https:" + href
    qs = urllib.parse.urlparse(href).query
    real = urllib.parse.parse_qs(qs).get("uddg")
    return urllib.parse.unquote(real[0]) if real else href


def _parse_ddg(html: str, limit: int) -> list[Hit]:
    links = _DDG_A.findall(html)
    snippets = _DDG_S.findall(html)
    hits = []
    for i, (href, title) in enumerate(links[:limit]):
        hits.append(Hit(
            provider="web",
            title=html_to_text(title)[:200],
            url=_ddg_url(href),
            snippet=html_to_text(snippets[i])[:300] if i < len(snippets) else "",
        ))
    return hits


_BING_ITEM = re.compile(r'<li class="b_algo".*?(?=<li class="b_algo"|</ol>|\Z)', re.S)
_BING_H2 = re.compile(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_BING_P = re.compile(r'<p[^>]*>(.*?)</p>', re.S)


def _bing_url(href: str) -> str:
    """Bing 的结果链接是 ck/a 跳转壳：真地址在 u=a1<base64url> 里。

    HTML 里 & 被转义成 &amp;，不先还原就取不到 u 参数 —— 会原样返回跳转壳。
    """
    href = href.replace("&amp;", "&")
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    v = (qs.get("u") or [""])[0]
    if v.startswith("a1"):
        try:
            s = v[2:] + "=" * (-len(v[2:]) % 4)
            return base64.urlsafe_b64decode(s).decode("utf-8", "replace")
        except Exception:
            return href
    return href


def _parse_bing(html: str, limit: int) -> list[Hit]:
    hits = []
    for it in _BING_ITEM.findall(html)[:limit]:
        m = _BING_H2.search(it)
        if not m:
            continue
        p = _BING_P.search(it)
        hits.append(Hit(provider="web", title=html_to_text(m.group(2))[:200],
                        url=_bing_url(m.group(1)),
                        snippet=html_to_text(p.group(1))[:300] if p else ""))
    return hits


def search_web(query: str, limit: int = 20, engine=None, log=print,
               web_engine: str | None = None) -> list[Hit]:
    """网页检索，两条通道各配一个引擎。

    - 匿名（engine 为空）：HTTP 直取 DDG 的 html 端点。结构干净，但经常
      被 202 反爬拦 —— 拦了就是拦了，脚本侧没有绕的价值。
    - 登录态（engine 给了）：真实浏览器导航到 Bing 再读 DOM。

    为什么不用页面内 fetch：跨域。在 A 站页面里 fetch B 站会被同源策略
    直接拒（TypeError: Failed to fetch），换哪个搜索引擎都一样。
    """
    name = (web_engine or ("ddg" if engine is None else "bing")).lower()
    if name not in WEB_ENGINES:
        raise SearchError(f"未知 web 引擎: {name}（支持 {', '.join(WEB_ENGINES)}）")
    endpoint = DDG_HTML if name == "ddg" else BING_HTML
    parser = _parse_ddg if name == "ddg" else _parse_bing
    url = f"{endpoint}?q={urllib.parse.quote(query)}"

    if engine is not None and hasattr(engine, "goto"):
        try:
            engine.goto(url)
            time.sleep(1.5)                # 给结果页一点渲染时间
            html = engine.html()
        except EngineError as e:
            raise SearchError(f"web(auth) 打开结果页失败: {e}")
        if not html:
            raise SearchError("web(auth) 没读到页面内容")
    else:
        status, html = http_text(url, {"Accept": "text/html"})
        if status != 200:
            raise SearchError(f"web(anon) HTTP {status}（可试 --mode auth）")

    hits = parser(html, limit)
    if not hits:
        raise SearchError(f"{name} 没解析到结果：多半是被反爬页拦了（换 --mode auth / 换关键词）")
    log(f"[search:web:{name}] 「{query}」命中 {len(hits)} 条（{'登录态' if engine else '匿名'}）")
    return hits


# -------------------------------------------------------------------- dispatch

def run_search(prof: dict, engine, query: str, provider: str | None = None,
               limit: int = 20, days: int | None = None,
               token: str | None = None, log=print) -> dict:
    """按 provider 检索，返回可直接打印 / 落库的结构。

    provider 默认取 profile 的 search.provider；没有就按「有 base_url 的
    Discourse 站 → discourse，否则 web」推断，避免命令行必填。
    """
    provider = (provider or (prof.get("search") or {}).get("provider")
                or ("discourse" if (prof.get("base_url") and prof.get("detail")) else "web")).lower()
    if provider not in PROVIDERS:
        raise SearchError(f"未知 provider: {provider}（支持 {', '.join(PROVIDERS)}）")
    started = time.time()
    topics: list[dict] = []
    if provider == "discourse":
        if not prof.get("base_url"):
            raise SearchError("discourse 检索需要 profile 的 base_url")
        hits, topics = search_discourse(engine, prof["base_url"], query,
                                        limit=limit, days=days, log=log)
    elif provider == "github":
        hits = search_github(query, limit=limit, token=token, days=days, log=log)
    else:
        we = (prof.get("search") or {}).get("web_engine")
        mode = getattr(engine, "kind", None) or getattr(engine, "mode", None)
        if mode == "auth":
            hits = search_web(query, limit=limit, engine=engine, log=log, web_engine=we)
        elif mode == "anon":
            hits = search_web(query, limit=limit, engine=None, log=log, web_engine=we or "ddg")
        else:
            # auto：匿名先试，被反爬拦下再借登录态，全程不打扰用户
            try:
                hits = search_web(query, limit=limit, engine=None, log=log,
                                  web_engine=we or "ddg")
            except SearchError as e:
                log(f"[search:web] 匿名失败（{e}）→ 升登录态")
                engine.ensure()
                hits = search_web(query, limit=limit, engine=engine, log=log, web_engine=we)
    return {"provider": provider, "query": query, "count": len(hits),
            "elapsed_ms": int((time.time() - started) * 1000),
            "mode": getattr(engine, "mode", None) or getattr(engine, "kind", None),
            "hits": [h.to_dict() for h in hits], "topics": topics,
            "fetched_at": now_iso()}
