#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用解析器 —— 用共享清单（sources/registry.yaml 导出的 registry.json）替代手写 parser
------------------------------------------------------------
原为 nuwa-pod 的 registry_parser.py，随 1.4.0 收编进 crawlkit 包，API 不变：

    from crawlkit.registry_parser import load_registry, parse_items, fetch_json

它和 crawlkit/jsonapi.py 是同一套路径语义的两份出口：
- crawlkit/jsonapi.py     按 kind: json 源把行写进 topics 表（供 brief/report 用）
- crawlkit/registry_parser.py  把同一份清单解析成时序条目（供 daemon 用）
两边都读 sources/registry.yaml，解析结果天然对齐。

路径语法与 crawlkit 的 kind: json 完全一致，两边解析结果因此天然对齐：
    a.b.c        逐层下钻
    a.b[0].c     数组下标
    ["a","b"]    依次尝试，取第一个非空的

用法（在 daemon.py 里）：
    from crawlkit.registry_parser import load_registry, parse_items
    REG = load_registry("registry.json")
    items = parse_items(REG["douyin_hot"], payload)

生成 registry.json：
    cd ../crawlkit && python -m crawlkit sources export -o ../nuwa-pod/registry.json
"""
import json
import os
import re
import urllib.request

_INDEX_RE = re.compile(r"\[(\d+)\]")


def load_registry(path):
    """读清单，返回 {code: source} 便于按 code 取。"""
    with open(path, encoding="utf-8") as f:
        reg = json.load(f)
    return {s["code"]: s for s in reg.get("sources") or []}


def dig(obj, path):
    """按路径取值，取不到返回 None（不抛异常：字段缺失是常态）。"""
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


def dig_any(obj, paths):
    if isinstance(paths, str):
        return dig(obj, paths)
    for p in paths or []:
        v = dig(obj, p)
        if v not in (None, "", [], {}):
            return v
    return None


def pick(obj, spec):
    """取一个字段：spec 是路径字符串，或 {path, template} / {path, fallback}。"""
    if isinstance(spec, str):
        v = dig(obj, spec)
    elif isinstance(spec, dict):
        v = dig_any(obj, spec.get("path"))
        tmpl = spec.get("template")
        if tmpl and v not in (None, ""):
            v = tmpl.replace("{value}", str(v))
        if v in (None, "") and spec.get("fallback"):
            v = dig_any(obj, spec["fallback"])
    else:
        v = None
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    return "" if v is None else str(v).strip()


def to_int(v):
    """热榜数值常带「1.5万」「2亿」这类中文单位。"""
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
        if unit == "亿":
            num *= 100_000_000
        elif unit in "万wW":
            num *= 10_000
        return int(num)
    return None


def clean(s, limit=500):
    if s is None:
        return None
    s = str(s).strip()
    return s[:limit] if s else None


def parse_items(src, payload):
    """按清单声明把一个源的响应解析成统一条目列表。

    产出字段与 collector.ingest 期望的一致：
      item_key / title / url / author / cover / hot_value / hot_text / tag / extra
    """
    items = dig_any(payload, src.get("items") or "")
    if not isinstance(items, (list, tuple)):
        return []
    fields = src.get("fields") or {}
    key_field = src.get("key") or "title"

    out = []
    for obj in items:
        if not isinstance(obj, dict):
            continue
        row = {name: pick(obj, spec) for name, spec in fields.items()}
        title = row.get("title") or row.get("word") or row.get("name") or ""
        if not title:
            continue
        # item_key 决定去重：优先用业务主键（bvid/word），拿不到才退回标题。
        # 不能用列表下标 —— 榜单换序后下标变了，同一件事会被当成新条目。
        key = row.get(key_field) or title
        out.append({
            "item_key": clean(key, 200),
            "title": clean(title, 500),
            "url": clean(row.get("link") or row.get("url"), 500),
            "author": clean(row.get("up") or row.get("author")),
            "cover": clean(row.get("cover"), 500),
            "hot_value": to_int(row.get("hot") or row.get("hot_value")),
            "hot_text": clean(row.get("hot_text")),
            "tag": clean(row.get("tag") or row.get("label")),
            "extra": {k: v for k, v in row.items()
                      if k not in ("title", "word", "name", "link", "url", "up",
                                   "author", "cover", "hot", "hot_value",
                                   "hot_text", "tag", "label") and v},
        })
    return out


def fetch_json(url, referer, timeout=20, retries=3, ua=None):
    """返回 (http_status, obj)。失败抛 RuntimeError，带最后一次原因。"""
    import time
    hdr = {"User-Agent": ua or ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 (KHTML, like Gecko) "
                                "Chrome/131.0.0.0 Safari/537.36"),
           "Referer": referer,
           "Accept": "application/json, text/plain, */*",
           "Accept-Language": "zh-CN,zh;q=0.9"}
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:
            last = repr(e)[:120]
        if i < retries - 1:
            time.sleep(3 * (i + 1))
    raise RuntimeError(last or "unknown")


def run_source(src, ua=None):
    """抓一个源并解析，返回 (http_status, items)。"""
    st, payload = fetch_json(src["url"], src.get("referer") or
                             "/".join(src["url"].split("/")[:3]) + "/", ua=ua)
    return st, parse_items(src, payload)


if __name__ == "__main__":
    # 自测：不连库，只验证清单能读、源能抓、能解析出条目
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "registry.json"
    reg = load_registry(path)
    only = sys.argv[2:] or list(reg)
    for code in only:
        src = reg.get(code)
        if not src:
            print("%-16s 清单里没有" % code)
            continue
        try:
            st, items = run_source(src)
            print("%-16s HTTP %s  %d 条  例: %s" % (
                code, st, len(items),
                (items[0]["title"][:30] if items else "-")))
        except Exception as e:
            print("%-16s FAIL %s" % (code, str(e)[:90]))
