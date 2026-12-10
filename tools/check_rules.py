# -*- coding: utf-8 -*-
"""规则自检：编译检查 + 在人工样本上验证命中 + 统计真实正文里的命中。

改完 sites/*.yaml 的 extract 规则后跑一遍，比抓一轮网快得多：
    python tools/check_rules.py
"""
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crawlkit.config import db_path, load_profile  # noqa: E402

prof = load_profile("linuxdo")
rules = prof["extract"]["rules"]

SAMPLE = ("看看这个 https://pan.quark.cn/s/abc123 和 https://github.com/foo/bar "
          "key: sk-abcdefghijklmnopqrstuvwxyz1234567890 "
          "cdk https://cdk.linux.do/receive/4c4f1cdf-fe45-4773-82d2-55b89c514860 "
          "域名 api.deepseek.com/v1 还有 xxx.top")

print("=== 规则在人工样本上的表现")
for r in rules:
    flags = re.I if r.get("ignore_case") else 0
    try:
        rx = re.compile(r["pattern"], flags)
    except re.error as e:
        print(f"{r['name']:<14} COMPILE FAIL {e}")
        continue
    hits = [m.group(0)[:70] for m in rx.finditer(SAMPLE)]
    print(f"{r['name']:<14} {len(hits)} {hits}")

print()
print("=== 真实 body 上的命中")
import sqlite3
c = sqlite3.connect(str(db_path(prof)))
rows = list(c.execute("select id,body from topics where site='linuxdo' and body_len>0"))
print("bodies:", len(rows))
for r in rules:
    rx = re.compile(r["pattern"], re.I if r.get("ignore_case") else 0)
    total, per = 0, []
    for tid, body in rows:
        n = len(list(rx.finditer(body or "")))
        if n:
            total += n
            per.append((tid, n))
    print(f"{r['name']:<14} {total}  {per[:5]}")

print()
print("=== 最长那篇 body 的节选（看链接长什么样）")
tid, body = max(rows, key=lambda x: len(x[1] or ""))
print("tid", tid, "len", len(body))
print(body[:700])
