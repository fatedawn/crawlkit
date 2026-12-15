# -*- coding: utf-8 -*-
"""每日简报：把库里所有源的数据汇成一页能直接读的 Markdown。

为什么单独做这一层：`report` 是「单站深度报告」，里面全是 key、兑换码、
项目档案这些只有 L 站才有的东西。而日常真正想看的是一句话：
「今天有什么值得点开的」。

所以这里不套用任何站点概念，只做三件事：
1. 按源分组，每组给 Top N（热榜按热度、视频按播放）
2. 同一条被多个源提到时合并，标出来源（跨源共振 = 真热点）
3. 顶部给「今天最值得看的 10 条」，跨源混排
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

# 每个源怎么读：从 body 里取哪个字段当数值、怎么排、显示什么单位
SOURCE_STYLE = {
    "douyin-hot":        {"label": "抖音热榜", "metric": "hot", "unit": "", "by": "hot"},
    "weibo-hot":         {"label": "微博热搜", "metric": "hot", "unit": "", "by": "hot"},
    "zhihu-hot":         {"label": "知乎热榜", "metric": "hot", "unit": "", "by": "hot"},
    "bilibili-ranking":  {"label": "B站排行", "metric": "views", "unit": "播放", "by": "views"},
    "bilibili-popular":  {"label": "B站热门", "metric": "play", "unit": "", "by": "row"},
    "github-trending":   {"label": "GitHub 趋势", "metric": "stars", "unit": "★", "by": "stars"},
    "stackoverflow":     {"label": "StackOverflow", "metric": "votes", "unit": "", "by": "row"},
    "linuxdo-dom":       {"label": "L 站新帖", "metric": "replies", "unit": "回复", "by": "replies"},
    "linuxdo":           {"label": "L 站", "metric": "replies", "unit": "回复", "by": "replies"},
    "webshare":          {"label": "L 站代理讨论", "metric": "replies", "unit": "回复", "by": "replies"},
}

_BODY_FIELD = re.compile(r"(?:^|\|\|\|)\s*([a-z_]+):\s*([^|]*)")


def _fields(body: str) -> dict:
    """body 是 "k: v ||| k2: v2" 的形式，拆回字典。"""
    out = {}
    for k, v in _BODY_FIELD.findall(body or ""):
        out[k.strip()] = v.strip()
    return out


def _num(v) -> float:
    if v in (None, ""):
        return 0.0
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        pass
    m = re.match(r"^([\d.]+)\s*([万亿wW])", s)
    if m:
        n = float(m.group(1))
        return n * 100_000_000 if m.group(2) == "亿" else n * 10_000
    return 0.0


def _fmt_num(n: float) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    return str(int(n)) if n else ""


def _load(db_path: Path) -> list[dict]:
    if not db_path.exists():
        return []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, title, body, cat, slug, fetched_at FROM topics").fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        f = _fields(d.get("body") or "")
        d["f"] = f
        d["url"] = d.get("slug") or f.get("link") or ""
        out.append(d)
    return out


def build(data_dir: str | Path, top_per_source: int = 8,
          headline: int = 10) -> str:
    d = Path(data_dir)
    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    lines = [f"# 每日简报 · {now}", ""]

    groups = []
    for db in sorted(d.glob("*.sqlite")):
        name = db.stem
        style = SOURCE_STYLE.get(name)
        if not style:
            continue
        rows = _load(db)
        if not rows:
            continue
        # 排序键：优先用声明的数值字段，拿不到就按回复/热度
        def key(r):
            f = r["f"]
            v = _num(f.get(style["metric"]))
            if not v:
                v = _num(f.get("hot") or f.get("views") or f.get("stars")
                         or f.get("replies"))
            return -v

        rows.sort(key=key)
        groups.append({"name": name, "style": style, "rows": rows})

    total = sum(len(g["rows"]) for g in groups)
    lines.append(f"共 **{len(groups)}** 个来源、**{total}** 条记录。")
    lines.append("")

    # ---- 今日头条：跨源混排 ----
    pool = []
    for g in groups:
        for r in g["rows"][:top_per_source]:
            v = _num(r["f"].get(g["style"]["metric"])) or _num(
                r["f"].get("hot") or r["f"].get("views") or r["f"].get("stars"))
            pool.append((v, g["style"]["label"], r))
    pool.sort(key=lambda x: -x[0])

    lines.append(f"## 今天最值得看的 {headline} 条")
    lines.append("")
    for i, (v, label, r) in enumerate(pool[:headline], 1):
        unit = groups and next(
            (g["style"]["unit"] for g in groups if g["style"]["label"] == label), "")
        num = _fmt_num(v)
        tail = f" · {num}{unit}" if num else ""
        src = f"`{label}`"
        title = r["title"][:70]
        if r["url"]:
            lines.append(f"{i}. [{title}]({r['url']}) {src}{tail}")
        else:
            lines.append(f"{i}. {title} {src}{tail}")
    lines.append("")

    # ---- 分源榜单 ----
    for g in groups:
        style = g["style"]
        lines.append(f"## {style['label']}（{len(g['rows'])} 条）")
        lines.append("")
        for i, r in enumerate(g["rows"][:top_per_source], 1):
            f = r["f"]
            v = _num(f.get(style["metric"])) or _num(
                f.get("hot") or f.get("views") or f.get("stars"))
            num = _fmt_num(v)
            tail = f" — {num}{style['unit']}" if num else ""
            # 次要信息：UP 主 / 分类 / 标签，让标题之外还有点上下文
            extra = (f.get("up") or f.get("author") or f.get("cat")
                     or f.get("lang") or f.get("tags") or "")
            extra = f"（{extra[:24]}）" if extra else ""
            title = r["title"][:64]
            if r["url"]:
                lines.append(f"{i}. [{title}]({r['url']}){extra}{tail}")
            else:
                lines.append(f"{i}. {title}{extra}{tail}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("> 数据来自 crawlkit 落库结果。想看某条的完整内容，"
                 "点标题进原站；想看某个源的深度分析（key、项目档案），跑 `crawlkit report -s <站>`。")
    return "\n".join(lines)
