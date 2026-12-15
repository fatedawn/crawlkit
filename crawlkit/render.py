# -*- coding: utf-8 -*-
"""渲染层：把库里的数据排成一份能直接读的 Markdown。

不改内容、不做判断 —— 只做聚合与排序。哪些 key 还能用、
哪个项目更值得看，得人（或 agent）看完原始帖再下结论。

三个容易搞错的地方：
1. 时间一律 UTC。帖子时间戳是 UTC，混本地时区会差出一天。
2. key 的时间窗比其它内容短得多（默认由 report.key_days 控制）：
   共享 key 几小时就废，列 30 天前的等于垃圾。
3. 「自荐」只是关键词命中，不是事实认定 —— 报告里标 `自荐` 而不是「自建」，
   让读的人自己去看帖子判断。
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone

from .collector import cutoff_iso

DEFAULT_KIND_TITLES = {
    "key": "Key / 令牌",
    "cdk": "兑换码 / CDK 链接",
    "repo": "GitHub 仓库",
    "charity": "公益站 / 免费服务",
    "domain": "站点域名",
    "url": "其它链接",
    "misc": "其它命中",
}

# 发帖人自己推广时常用的说法。只收明确的自我指认 ——
# 别把「开源」「欢迎试用」这类词当信号：任何引用他人项目的帖子都会写这些。
SELF_PROMO_HINTS = (
    "自荐", "我做", "我写", "我的项目", "个人项目", "求star", "求个star",
    "给个star", "点个star", "个人开发", "独立开发", "刚上线", "自己写的",
    "我开发", "本人开发",
)

# L 站「开源推广」帖开头有一段固定声明，几乎每篇都一字不差，
# 对「这个项目是干嘛的」零信息量，取推广语前要把它切掉。
BOILER_TAIL = re.compile(
    r"(以下为项目介绍正文内容[^\n]{0,90}"
    r"|接受社区和?佬友?监督[^\n]{0,20}"
    r"|接受社区监督[^\n]{0,20}"
    r"|AI\s*生成[、,，]?\s*润色内容[^\n]{0,60})")


def _strip_boilerplate(body: str) -> str:
    s = BOILER_TAIL.sub(" ", body or "")
    s = re.sub(r"\[img:[^\]]*\]", " ", s)
    return s


def _context_around(body: str, name: str, owner: str, width: int = 220) -> str:
    """取仓库名在正文里的前后文。

    直接拿正文前 240 字经常拿到寒暄或声明模板，抓不住重点；
    贴着仓库名取上下文，才是「这帖在介绍这个项目什么」。
    """
    s = _strip_boilerplate(body)
    low = s.lower()
    seg = ""
    for pat in (f"{owner}/{name}".lower(), name.lower()):
        if not pat:
            continue
        i = low.find(pat)
        if i >= 0:
            seg = s[max(0, i - width // 3): i + width]
            break
    if not seg:
        return ""
    # html_to_text 转出来的方括号残片：`[#p-24934498-h-13]` 引用标记、
    # `[屏幕截图_2026.png]` 图片名、以及成对却没带文字的裸 `[` `]`
    seg = re.sub(r"\[#p-\d+[^\]]*\]", "", seg)
    seg = re.sub(r"\[\s*[^\]]*\.(?:jpe?g|png|gif|webp)[^\]]*\]", "", seg, flags=re.I)
    seg = seg.replace("[", "").replace("]", "")
    seg = re.sub(r"https?://\S+", " ", seg)
    return re.sub(r"\s+", " ", seg).strip()


def _cell(s, limit: int = 0) -> str:
    s = str(s or "").replace("|", "\\|").replace("\n", " ").strip()
    if limit and len(s) > limit:
        s = s[: limit - 1] + "…"
    return s


def _kind_title(prof: dict, kind: str) -> str:
    kc = ((prof.get("report") or {}).get("kinds") or {}).get(kind) or {}
    return kc.get("title") or DEFAULT_KIND_TITLES.get(kind, kind)


def _promo_text(body: str, limit: int = 240) -> str:
    """从帖子正文里取一段「发帖人怎么介绍这东西」的话。

    先把 [img:...] 与纯链接清掉——它们在正文里是噪音，
    但保留 [标题](链接) 里的标题文字（html_to_text 已转成 [url] 形式，会一并去掉）。
    """
    s = re.sub(r"\[img:[^\]]*\]", " ", body or "")
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _is_self_promo(titles: list[str], bodies: list[str]) -> bool:
    # 只看标题和正文开头：介绍通常在头两段，往后翻容易撞到别人的项目
    hay = (" ".join(titles) + " " + " ".join(b[:800] for b in bodies)).lower()
    return any(h in hay for h in SELF_PROMO_HINTS)


def _repo_card(r: dict, topics: dict, meta: dict) -> dict:
    owner, _, short = (r["value"] or r["norm"]).partition("/")
    m = meta.get(r["norm"])
    tids = sorted(r["topics"].keys())
    titles = [r["topics"][t] or "" for t in tids]
    # 带上 topics 映射：卡片要按 topic id 拿真实 URL，
    # DOM 站的 id 是抽出来的，不能反拼 /t/{id}
    _topics = topics
    bodies = [(topics.get(t) or {}).get("body") or "" for t in tids]
    # 标题里点了名 = 这帖大概率就在说它；只出现在正文里的多半是顺手引用
    title_hit = bool(short) and any(short.lower() in (t or "").lower() for t in titles)
    promo = ""
    for b in bodies:
        p = _context_around(b, short, owner)
        if len(p) > 40:
            promo = p
            break
    return {
        "name": r["value"] or r["norm"], "owner": owner, "short": short,
        "meta": m, "tids": tids, "titles": titles,
        "stars": (m["stars"] if m is not None and m["stars"] is not None else -1),
        "self": _is_self_promo(titles, bodies),
        "title_hit": title_hit, "promo": promo,
        "_topics": _topics,
    }


def _repo_card_md(c: dict, base: str) -> list[str]:
    """单个项目卡：官方档案 + 帖子里的上下文 + 出处。"""
    m = c["meta"]
    flag = " `自荐`" if c["self"] else ""
    url = f"https://github.com/{c['name']}"
    if m is not None and m["full_name"]:
        url = f"https://github.com/{m['full_name']}"
    lines = [f"### [{c['name']}]({url}){flag}", ""]
    bits = []
    if m is not None and m["stars"] is not None:
        bits.append(f"★ {m['stars']}")
    if m is not None and m["forks"] is not None:
        bits.append(f"fork {m['forks']}")
    if m is not None and m["language"]:
        bits.append(m["language"])
    if m is not None and m["pushed_at"]:
        bits.append(f"最后提交 {m['pushed_at'][:10]}")
    if m is not None and m["archived"]:
        bits.append("**已归档**")
    if m is not None and m["license"]:
        bits.append(m["license"])
    if bits:
        lines.append("- " + " · ".join(bits))
    desc = (m["description"] if m is not None else None) or ""
    if desc:
        lines.append(f"- 官方描述：{_cell(desc, 200)}")
    elif m is not None and m["err"]:
        lines.append(f"- 官方描述：取不到（{_cell(m['err'], 60)}）")
    if c["promo"]:
        lines.append(f"- 帖子上下文：{_cell(c['promo'], 200)}")
    links = " / ".join(
        f"[{(c['titles'][i] or '帖')[:26]}]({_topic_url(c.get('_topics') or {}, t, base)})"
        for i, t in enumerate(sorted(c["tids"]))
    )
    if links:
        lines.append(f"- 出处：{links}")
    lines.append("")
    return lines


def _repo_section(store, prof: dict, rows: list[dict], base: str,
                  topics: dict, meta: dict) -> list[str]:
    """GitHub 项目区：先列「标题点了名的」，再列「正文里被引用的」。"""
    if not rows:
        return []
    cards = [_repo_card(r, topics, meta) for r in rows]
    for c in cards:
        c["primary"] = c["title_hit"] or c["self"]
    cards.sort(key=lambda c: (not c["primary"], not c["self"], -c["stars"], c["name"].lower()))
    primary = [c for c in cards if c["primary"]]
    cited = [c for c in cards if not c["primary"]]

    lines: list[str] = []
    if primary:
        lines.append(f"### 主角项目（{len(primary)}）")
        lines.append("")
        lines.append("> 标题点名或写明自荐的。`自荐` 只按「我做 / 求 star / 自荐」这类"
                     "自我指认判，不当事实认定。")
        lines.append("")
        for c in primary:
            lines.extend(_repo_card_md(c, base))
    if cited:
        lines.append(f"### 正文里被引用的其它仓库（{len(cited)}）")
        lines.append("")
        lines.append("> 帖子里顺手提到的工具/依赖，不一定是发帖人的东西。"
                     "star 高的多半是成熟项目。")
        lines.append("")
        for c in cited:
            lines.extend(_repo_card_md(c, base))
    return lines


def _group_entities(store, site: str, cut_by_kind: dict[str, str | None],
                    topic_created: dict[int, str]) -> dict[str, list[dict]]:
    grouped: dict[str, dict[str, dict]] = defaultdict(dict)
    for e in store.entities(site):
        cut = cut_by_kind.get(e["kind"])
        if cut and (topic_created.get(e["topic_id"]) or "") < cut:
            continue
        key = e["norm"]
        node = grouped[e["kind"]].setdefault(key, {
            "norm": key, "value": e["value"], "topics": {}, "seen_at": e["seen_at"],
        })
        node["topics"][e["topic_id"]] = e["topic_title"]
    out: dict[str, list[dict]] = {}
    for kind, items in grouped.items():
        rows = list(items.values())
        for r in rows:
            r["n_topics"] = len(r["topics"])
            r["newest_topic"] = max(r["topics"].keys()) if r["topics"] else 0
        rows.sort(key=lambda r: (-r["n_topics"], -r["newest_topic"]))
        out[kind] = rows
    return out


def _topic_url(topics: dict, tid, base: str) -> str:
    """按 topic id 拿真实 URL：DOM 站存在 slug 列，Discourse 站反拼 /t/{id}。"""
    r = topics.get(tid) or {}
    slug = (r.get("slug") or "")
    return slug if slug.startswith("http") else f"{base}/t/{tid}"


def _topic_link(prof: dict, r, base: str, label_len: int = 56) -> str:
    """帖子链接。Discourse 站用 /t/{id}，DOM 站用抓到的真实 URL。

    DOM 通道的 id 是从 URL 里抽出来的，反拼回 /t/{id} 会得到打不开的假链接；
    所以 DOM 站把原始 URL 存在 slug 列里，这里优先用它。
    """
    slug = (r["slug"] or "") if "slug" in r.keys() else ""
    if slug.startswith("http"):
        url = slug
    else:
        url = f"{base}/t/{r['id']}"
    return f"[{_cell(r['title'], label_len)}]({url})"



def render(store, prof: dict, days: int | None = None, top_posts: int = 40) -> str:
    site = prof["name"]
    rc = prof.get("report") or {}
    title = rc.get("title") or f"{site} 情报"
    base = prof["base_url"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    stats = store.stats(site)

    topic_rows = store.topics(site)
    topic_created = {r["id"]: (r["created_at"] or "") for r in topic_rows}
    topics = {r["id"]: dict(r) for r in topic_rows}

    # 每类实体可以有自己的时间窗：key 只留最近几天，其余按整体窗口
    cut_by_kind: dict[str, str | None] = {}
    key_days = rc.get("key_days")
    if key_days:
        cut_by_kind["key"] = cutoff_iso(int(key_days))

    grouped = _group_entities(store, site, cut_by_kind, topic_created)
    meta = store.repo_meta_map(site)

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    win = f"最近 {days} 天" if days else "全量"
    key_win = f"，Key 仅近 {key_days} 天" if key_days else ""
    lines.append(f"> 生成时间 {now} · 站点 `{base}` · 数据窗口 {win}{key_win} · "
                 f"库 `{store.path.name}`")
    lines.append("")

    # ---- 概要 ----
    lines.append("## 概要")
    lines.append("")
    lines.append(f"- 帖子 **{stats['topics']}** 条，其中 **{stats['with_body']}** 条已抓正文")
    if stats.get("newest"):
        lines.append(f"- 最新帖时间 {stats['newest']}")
    if stats["entities"]:
        parts = []
        for k, s in sorted(stats["entities"].items(),
                           key=lambda kv: list(DEFAULT_KIND_TITLES).index(kv[0])
                           if kv[0] in DEFAULT_KIND_TITLES else 99):
            kept = len(grouped.get(k) or [])
            tail = f"（窗口内 {kept}）" if kept != s["uniq"] else ""
            parts.append(f"{_kind_title(prof, k)} {s['uniq']} 个{tail}")
        lines.append("- 提取到：" + " / ".join(parts))
    lines.append("")

    # ---- 速览 ----
    # 正文上千行，先给一个三十秒能看完的入口：最热的项目 + 各类数量。
    repo_rows_all = grouped.get("repo") or []
    ranked = [r for r in repo_rows_all
              if meta.get(r["norm"]) is not None
              and meta[r["norm"]]["stars"] is not None]
    ranked.sort(key=lambda r: -(meta[r["norm"]]["stars"] or 0))
    key_n = len(grouped.get("key") or [])
    cdk_n = len(grouped.get("cdk") or [])
    charity_n = len([r for r in topic_rows if "公益" in (r["title"] or "")])
    lines.append("## 速览")
    lines.append("")
    if ranked[:10]:
        lines.append("**最热的开源项目**（按 star，完整列表见第一章）")
        lines.append("")
        lines.append("| 项目 | ★ | 一句话 |")
        lines.append("|---|---:|---|")
        for r in ranked[:10]:
            m = meta[r["norm"]]
            slug = m["full_name"] or r["norm"]
            lines.append(f"| [{r['value']}](https://github.com/{slug}) | {m['stars']} "
                         f"| {_cell(m['description'] or '', 44)} |")
        lines.append("")
    # 速览只列真正有内容的项。热榜/榜单类站点没有 key、兑换码、公益站这些概念，
    # 一律输出「0 个」等于噪音，所以数量为零就整行不出现。
    if key_n:
        lines.append(f"- **Key**：{key_n} 个（只留近 {key_days} 天，第二章）"
                     if key_days else f"- **Key**：{key_n} 个（第二章）")
    if cdk_n:
        lines.append(f"- **兑换码**：{cdk_n} 条领取链接（第三章）")
    if charity_n:
        lines.append(f"- **公益站**：{charity_n} 篇标题带「公益」的帖子（第四章）")
    if not (ranked[:10] or key_n or cdk_n or charity_n):
        lines.append(f"- 共 **{len(topic_rows)}** 条记录，无实体命中；明细见下方各章。")
    lines.append("")

    # ---- 一、GitHub 项目 ----
    repo_rows = grouped.get("repo") or []
    if repo_rows:
        lines.append(f"## 一、GitHub 项目（{len(repo_rows)}）")
        lines.append("")
        lines.extend(_repo_section(store, prof, repo_rows, base, topics, meta))

    # ---- 二、Key ----
    key_rows = grouped.get("key") or []
    if key_rows:
        scope = f"最近 {key_days} 天" if key_days else "全窗口"
        lines.append(f"## 二、Key / 令牌（{len(key_rows)}，{scope}）")
        lines.append("")
        lines.append("> 共享 key 通常几小时内被吊销。下表只做去重与出处，未做可用性验证；"
                     "base64 编码过的已在提取阶段解码。")
        lines.append("")
        lines.append("| 值 | 出现帖数 | 帖子 |")
        lines.append("|---|---:|---|")
        for r in key_rows:
            newest = r["newest_topic"]
            t = r["topics"].get(newest)
            created = (topic_created.get(newest) or "")[:10]
            link = f"[{_cell(t, 36)}]({base}/t/{newest}) {created}" if t else "-"
            lines.append(f"| `{_cell(r['value'], 160)}` | {r['n_topics']} | {link} |")
        lines.append("")

    # ---- 三、兑换码 ----
    cdk_rows = grouped.get("cdk") or []
    if cdk_rows:
        lines.append(f"## 三、兑换码 / CDK（{len(cdk_rows)}）")
        lines.append("")
        lines.append("| 链接 | 帖子 |")
        lines.append("|---|---|")
        for r in cdk_rows:
            newest = r["newest_topic"]
            t = r["topics"].get(newest)
            link = f"[{_cell(t, 36)}]({base}/t/{newest})" if t else "-"
            lines.append(f"| {_cell(r['value'], 120)} | {link} |")
        lines.append("")

    # ---- 四、公益站 ----
    charity_rows = grouped.get("charity") or []
    charity_posts = [r for r in topic_rows
                     if "公益" in (r["title"] or "")
                     and (r["created_at"] or "") >= (cutoff_iso(days) or "")]
    charity_posts.sort(key=lambda r: (-(r["replies"] or 0), -(r["views"] or 0)))
    if charity_rows or charity_posts:
        lines.append("## 四、公益站 / 免费服务")
        lines.append("")
        if charity_rows:
            lines.append("### 正文里抠得到的站点域名")
            lines.append("")
            lines.append("> 只收「公益」二字后面紧跟的那个地址。多数帖把入口放在图片或按钮里，"
                         "正文只剩「点这里」，所以数量很少 —— 下面的帖子清单才是主线索。")
            lines.append("")
            lines.append("| 域名 | 出现帖数 | 帖子 |")
            lines.append("|---|---:|---|")
            for r in charity_rows:
                newest = r["newest_topic"]
                t = r["topics"].get(newest)
                link = f"[{_cell(t, 36)}]({base}/t/{newest})" if t else "-"
                lines.append(f"| `{_cell(r['value'], 80)}` | {r['n_topics']} | {link} |")
            lines.append("")
        if charity_posts:
            lines.append(f"### 标题带「公益」的帖子（{len(charity_posts)}）")
            lines.append("")
            lines.append("| 回复 | 浏览 | 时间 | 标题 |")
            lines.append("|---:|---:|---|---|")
            for r in charity_posts:
                link = _topic_link(prof, r, base, 56)
                lines.append(f"| {r['replies'] or 0} | {r['views'] or 0} "
                             f"| {(r['created_at'] or '')[:10]} | {link} |")
            lines.append("")

    # ---- 五、高讨论帖 ----
    hot = [r for r in topic_rows if (r["created_at"] or "") >= (cutoff_iso(days) or "")]
    hot = sorted(hot, key=lambda r: (-(r["replies"] or 0), -(r["views"] or 0)))[:30]
    if hot:
        lines.append(f"## 五、高讨论帖（Top {len(hot)}，按回复数）")
        lines.append("")
        lines.append("| 回复 | 浏览 | 时间 | 标题 |")
        lines.append("|---:|---:|---|---|")
        for r in hot:
            link = _topic_link(prof, r, base, 56)
            lines.append(f"| {r['replies'] or 0} | {r['views'] or 0} "
                         f"| {(r['created_at'] or '')[:10]} | {link} |")
        lines.append("")

    # ---- 六、域名 ----
    dom_rows = grouped.get("domain") or []
    if dom_rows:
        lines.append(f"## 六、其它域名（{len(dom_rows)}）")
        lines.append("")
        lines.append("| 域名 | 出现帖数 | 帖子 |")
        lines.append("|---|---:|---|")
        for r in dom_rows:
            newest = r["newest_topic"]
            t = r["topics"].get(newest)
            link = f"[{_cell(t, 30)}]({base}/t/{newest})" if t else "-"
            lines.append(f"| `{_cell(r['value'], 70)}` | {r['n_topics']} | {link} |")
        lines.append("")

    # ---- 七、其余值得翻的帖子 ----
    # 按时间倒序铺一遍等于铺水帖（「终于 3 级了」「六级好难」）。
    # 改成先在标题里找干货信号，再按回复数排，并把高讨论榜里已列过的剔掉。
    VALUE_WORDS = ("白嫖", "免费", "福利", "开源", "教程", "经验", "避坑", "踩坑",
                   "额度", "注册", "试用", "反代", "中转", "部署", "自建", "实操",
                   "教程", "方案", "技巧", "配置")
    listed = {r["id"] for r in hot}
    pool = [r for r in topic_rows
            if (r["created_at"] or "") >= (cutoff_iso(days) or "")
            and r["id"] not in listed
            and any(w in (r["title"] or "") for w in VALUE_WORDS)]
    pool.sort(key=lambda r: (-(r["replies"] or 0), -(r["views"] or 0)))
    if top_posts:
        pool = pool[:top_posts]
    if pool:
        lines.append(f"## 七、其余值得翻的帖子（{len(pool)}）")
        lines.append("")
        lines.append("> 已经剔除高讨论榜里的，剩下的按「标题含白嫖/免费/部署/避坑等干货词」筛，"
                     "再按回复数排 —— 回复多说明有人试过、有反馈。")
        lines.append("")
        lines.append("| 回复 | 浏览 | 时间 | 标题 |")
        lines.append("|---:|---:|---|---|")
        for r in pool:
            link = _topic_link(prof, r, base, 62)
            lines.append(f"| {r['replies'] or 0} | {r['views'] or 0} "
                         f"| {(r['created_at'] or '')[:10]} | {link} |")
        lines.append("")

    # ---- 附录 ----
    lines.append("## 附录")
    lines.append("")
    lines.append(f"- profile：`{prof.get('_path', site + '.yaml')}`")
    lines.append(f"- 引擎：`{prof.get('engine')}`")
    lines.append(f"- 库文件：`{store.path}`")
    lines.append(f"- 复跑：`python -m crawlkit run --site {site}"
                 f"{(' --days ' + str(days)) if days else ''}`")
    lines.append("")
    lines.append("> 结论性判断（哪些可用、哪个值得看）不在本文件内 —— 报告只负责把证据摆齐。")
    lines.append("")
    return "\n".join(lines)
