# -*- coding: utf-8 -*-
"""增强层：给抠出来的仓库补 GitHub 档案。

为什么单独一层：`extract` 只负责从帖子里抠出 `owner/name` 这个坐标，
它不知道项目是干嘛的。发帖人写的推广语在正文里，项目真正的定位在 GitHub 上
—— 两边拼起来才算「这是个什么项目」。

三条取数路径，按可靠性降级：

1. `ungh.cc` —— 公开的 GitHub API 代理，免鉴权、基本无限额，字段够用
   （描述 / star / fork / 最后推送时间）。
2. `api.github.com` —— 官方接口。匿名只有 60 次/小时，而且限额按出口 IP 算，
   这台机器出口是共享 IP（66.90.98.36），实测经常一上来就已经耗尽。
3. `github.com/{owner}/{repo}` 的 HTML —— 最后兜底，只能拿到 `<meta description>`，
   拿不到 star。GitHub 新版的 star 数是 React 内嵌 JSON 渲染的，正则抓不到，别白费劲。

抓过的仓库跳过（`known_repos`），所以重复调用不会白白烧限额；按「被多少帖子提到」
倒序补，先保证热门项目有档案。
"""
from __future__ import annotations

import gzip
import json
import os
import re
import time
import urllib.error
import urllib.request

from .collector import now_iso

UNGH = "https://ungh.cc"
GITHUB_API = "https://api.github.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
META_DESC = re.compile(r'<meta name="description" content="([^"]*)"')


def _http(url: str, headers: dict, timeout: int = 25) -> tuple[int, str, dict]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            return r.status, raw.decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, "", dict(e.headers or {})
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}", {}


def _from_ungh(slug: str) -> dict | None:
    st, body, _ = _http(f"{UNGH}/repos/{slug}", {"User-Agent": "crawlkit/0.1"})
    if st != 200:
        return None
    try:
        repo = (json.loads(body) or {}).get("repo") or {}
    except Exception:
        return None
    if not repo:
        return None
    return {
        "full_name": repo.get("repo") or slug,
        "description": repo.get("description"),
        "stars": repo.get("stars"),
        "forks": repo.get("forks"),
        "language": None,          # ungh 不提供语言，留给官方接口
        "pushed_at": (repo.get("pushedAt") or "")[:19] or None,
        "created_at": (repo.get("createdAt") or "")[:10] or None,
        "archived": 0,
        "homepage": None,
        "topics": None,
        "license": None,
    }


def _from_api(slug: str, token: str | None) -> dict | None:
    hdr = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    st, body, headers = _http(f"{GITHUB_API}/repos/{slug}", hdr)
    if st == 301:  # 仓库改名/转移，Location 里是新地址，跟一次
        loc = (headers.get("Location") or "").replace(GITHUB_API, "")
        if loc:
            st, body, _ = _http(f"{GITHUB_API}{loc}", hdr)
    if st != 200:
        return None
    try:
        d = json.loads(body)
    except Exception:
        return None
    lic = d.get("license") or {}
    return {
        "full_name": d.get("full_name"),
        "description": d.get("description"),
        "stars": d.get("stargazers_count"),
        "forks": d.get("forks_count"),
        "language": d.get("language"),
        "pushed_at": (d.get("pushed_at") or "")[:19] or None,
        "created_at": (d.get("created_at") or "")[:10] or None,
        "archived": 1 if d.get("archived") else 0,
        "homepage": d.get("homepage") or None,
        "topics": ",".join(d.get("topics") or []) or None,
        "license": lic.get("spdx_id") if isinstance(lic, dict) else None,
    }


def _from_html(slug: str) -> dict | None:
    st, body, _ = _http(f"https://github.com/{slug}",
                        {"User-Agent": UA, "Accept": "text/html",
                         "Accept-Language": "en-US,en;q=0.9"})
    if st != 200:
        return None
    m = META_DESC.search(body)
    if not m:
        return None
    desc = m.group(1).strip()
    # GitHub 会在描述后面拼一句「Contribute to x/y development by creating an account」
    desc = re.split(r"\s+Contribute to\s", desc)[0].strip() or None
    return {"full_name": slug, "description": desc, "stars": None, "forks": None,
            "language": None, "pushed_at": None, "created_at": None,
            "archived": 0, "homepage": None, "topics": None, "license": None}


def fetch_repo(slug: str, token: str | None = None) -> tuple[dict | None, str | None]:
    """三路降级取仓库档案。返回 (记录, 错误说明)。"""
    for fn in (lambda: _from_ungh(slug),
               lambda: _from_api(slug, token),
               lambda: _from_html(slug)):
        try:
            rec = fn()
        except Exception:
            rec = None
        if rec:
            return rec, None
    return None, "三路都取不到（ungh / api / html）"


def enrich_repos(store, prof: dict, limit: int | None = None,
                 interval: float = 0.5, log=print) -> dict:
    """给 store 里的 repo 实体补 GitHub 档案。返回统计。"""
    site = prof["name"]
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    # 同一个仓库可能出现在多个帖子里：按出现次数倒序，先补热门的
    counts: dict[str, int] = {}
    display: dict[str, str] = {}
    for e in store.entities(site, "repo"):
        k = (e["norm"] or "").strip()
        if not k or "/" not in k:
            continue
        owner, _, name = k.partition("/")
        if not owner or not name or "/" in name:
            continue
        counts[k] = counts.get(k, 0) + 1
        display.setdefault(k, (e["value"] or k))
    if not counts:
        log("[enrich] 库里没有仓库实体，先跑 extract")
        return {"queued": 0, "ok": 0, "err": 0, "skipped": 0}

    known = set(store.known_repos(site))
    todo = [k for k in sorted(counts, key=lambda x: (-counts[x], x)) if k not in known]
    skipped = len(counts) - len(todo)
    if limit:
        todo = todo[:int(limit)]
    log(f"[enrich] 仓库 {len(counts)} 个，已有档案 {skipped}，本次补 {len(todo)}")
    log("[enrich] 顺序：ungh.cc → api.github.com → 网页 meta（前两个都挂了才降级）")

    ok = err = 0
    for i, k in enumerate(todo, 1):
        rec, why = fetch_repo(display[k], token)
        row = {"repo": k, "fetched_at": now_iso(), **(rec or {})}
        if rec:
            ok += 1
            row["err"] = None
            log(f"[enrich] {i}/{len(todo)} {k} ★{rec.get('stars')} "
                f"{(rec.get('description') or '')[:50]}")
        else:
            err += 1
            row["err"] = why
            log(f"[enrich] {i}/{len(todo)} {k} 失败: {why}")
        store.upsert_repo_meta(site, row)
        store.commit()
        time.sleep(interval)

    store.commit()
    return {"queued": len(todo), "ok": ok, "err": err, "skipped": skipped}
