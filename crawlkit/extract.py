# -*- coding: utf-8 -*-
"""提取层：按 profile 里声明的规则，从正文里抠出 key / 兑换码 / 仓库 / 域名。

规则写在 YAML，代码只做执行器。想加一类新实体，加一行规则即可：
    - kind: key
      pattern: 'sk-[A-Za-z0-9_\\-]{24,}'
    - kind: repo
      pattern: 'https?://github\\.com/([A-Za-z0-9_.\\-]+)/([A-Za-z0-9_.\\-]+)'
      template: '{1}/{2}'

base64 二次扫描是可选开关：帖子里常把 key 做一层 base64 再贴，
只对解码后仍是可打印文本的候选套用同一批规则，避免满屏误报。
"""
from __future__ import annotations

import base64
import re

from .collector import now_iso

B64_RE = re.compile(r"[A-Za-z0-9+/]{32,}={0,2}")
SAFE_B64_CHARS = re.compile(r"^[A-Za-z0-9+/=]+$")
# html_to_text 把 <img> 转成 [img:URL]；这些 URL 几乎全是图床/头像 CDN，
# 混进域名类实体会把「公益站」这类带上下文的规则带偏。
IMG_MARK = re.compile(r"\[img:[^\]]*\]")


def _fmt(m: re.Match, tmpl: str | None) -> str:
    if not tmpl:
        return (m.group(0) or "").strip()
    groups = [m.group(0)] + list(m.groups())
    try:
        return tmpl.format(*groups).strip()
    except (IndexError, KeyError, ValueError):
        return (m.group(0) or "").strip()


def _ignored(val: str, ignore: list[str]) -> bool:
    """ignore 里写的是「域名或域名/路径」，而实体可能是完整 URL、可能是 user/repo。

    所以两边都归一化再比：去掉 scheme、去掉开头的 www.、去尾斜杠。
    只看字面前缀会漏掉 https:// 开头的匹配（规则产出的是 URL，ignore 写的是域名）。
    """
    def norm(s: str) -> str:
        s = (s or "").strip().lower().rstrip("/")
        for pre in ("https://", "http://", "//"):
            if s.startswith(pre):
                s = s[len(pre):]
                break
        return s[4:] if s.startswith("www.") else s

    v = norm(val)
    return any(v == norm(i) or v.startswith(norm(i) + "/") for i in ignore if i)


def _b64_texts(body: str):
    """产出 (原始串, 解码文本)；只保留像可读文本的。"""
    for m in B64_RE.finditer(body):
        s = m.group(0).rstrip("=")
        if len(s) % 4 == 1:
            continue
        try:
            raw = base64.b64decode(s + "=" * (-len(s) % 4), validate=False)
            txt = raw.decode("utf-8")
        except Exception:
            continue
        printable = sum(ch.isprintable() for ch in txt) / max(1, len(txt))
        if len(txt) >= 8 and printable > 0.9:
            yield s, txt


def extract_all(store, prof: dict, log=print) -> dict:
    """重算某个站点全部实体。会先清空该站实体，保证结果可复现。"""
    site = prof["name"]
    cfg = dict(prof.get("extract") or {})
    rules = list(cfg.get("rules") or [])
    ignore = list(cfg.get("ignore") or [])
    base64_scan = bool(cfg.get("base64_scan"))

    compiled = []
    for r in rules:
        pat = r.get("pattern")
        if not pat:
            continue
        flags = re.I if r.get("ignore_case") else 0
        try:
            rx = re.compile(pat, flags)
        except re.error as e:
            log(f"[extract] 规则 {r.get('name') or pat} 正则无效，跳过: {e}")
            continue
        compiled.append((r.get("kind") or "misc", rx, r.get("template"), list(r.get("ignore") or [])))

    store.clear_entities(site)
    rows = store.topics(site, with_body_only=True)
    hits = 0

    def apply(text: str, tid: int, title: str, via_base64: str | None = None) -> None:
        nonlocal hits
        text = IMG_MARK.sub(" ", text or "")
        for kind, rx, tmpl, extra_ignore in compiled:
            for m in rx.finditer(text):
                val = _fmt(m, tmpl)
                if not val or len(val) < 3:
                    continue
                # ignore 要对「原始匹配」和「模板产出」都判一次：
                # 写 github.com/sponsors 的人想滤的是 URL，而实体值是 sponsors/foo，
                # 只比对实体值会让整条规则形同摆设。
                raw = m.group(0) or ""
                if (_ignored(val, ignore) or _ignored(val, extra_ignore)
                        or _ignored(raw, ignore) or _ignored(raw, extra_ignore)):
                    continue
                norm = val.lower()
                store.upsert_entity(site, kind, val, norm, tid,
                                    (title or "")[:200], now_iso())
                hits += 1

    b64_hits = 0
    for row in rows:
        body = row["body"] or ""
        apply(body, row["id"], row["title"])
        if base64_scan:
            for raw, txt in _b64_texts(body):
                before = hits
                apply(txt, row["id"], row["title"], via_base64=raw)
                b64_hits += hits - before

    store.commit()
    kinds = {}
    for e in store.entities(site):
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    log(f"[extract] 扫 {len(rows)} 帖，命中 {hits} 条（其中 base64 二次扫描 {b64_hits} 条）")
    return {"topics": len(rows), "hits": hits, "base64_hits": b64_hits, "by_kind": kinds}
