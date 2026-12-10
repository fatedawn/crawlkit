# -*- coding: utf-8 -*-
"""命令行入口。

    python -m crawlkit sites                       # 有哪些站点
    python -m crawlkit fetch  --site linuxdo --days 7
    python -m crawlkit extract --site linuxdo
    python -m crawlkit report --site linuxdo -o out.md
    python -m crawlkit run    --site linuxdo --days 7            # 一条龙
    python -m crawlkit stats  --site linuxdo
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from .collector import collect
from .config import DATA_DIR, ROOT, db_path, list_profiles, load_profile
from .engines import EngineError, build_engine, probe_anon
from .enrich import enrich_repos
from .extract import extract_all
from .render import render
from .search import PROVIDERS, SearchError, run_search
from .store import Store

REPORTS_DIR = ROOT / "reports"


def _open(args):
    prof = load_profile(args.site)
    store = Store(db_path(prof))
    return prof, store


def cmd_sites(args) -> int:
    names = list_profiles()
    if not names:
        print(f"没有站点 profile，往 {ROOT / 'sites'} 里放 YAML")
        return 1
    for n in names:
        try:
            p = load_profile(n)
            print(f"{n:14s} {p['engine']:5s} {p['base_url']}")
        except SystemExit as e:
            print(f"{n:14s} (加载失败) {e}")
    return 0


def cmd_fetch(args) -> int:
    prof, store = _open(args)
    engine = build_engine(prof, mode=getattr(args, "mode", None))
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[fetch] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    res = collect(engine, store, prof, days=args.days, max_topics=args.max_topics,
                  skip_existing=not args.force, list_only=args.list_only)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["fail"] == 0 else 1


def cmd_extract(args) -> int:
    prof, store = _open(args)
    res = extract_all(store, prof)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_report(args) -> int:
    prof, store = _open(args)
    md = render(store, prof, days=args.days, top_posts=args.top_posts)
    store.close()
    if args.out:
        from pathlib import Path
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"已写 {out}  ({len(md)} 字符)")
    else:
        print(md)
    return 0


def cmd_run(args) -> int:
    prof, store = _open(args)
    engine = build_engine(prof, mode=getattr(args, "mode", None))
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[run] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    fetched = collect(engine, store, prof, days=args.days, max_topics=args.max_topics,
                      skip_existing=not args.force)
    extracted = extract_all(store, prof)
    md = render(store, prof, days=args.days, top_posts=args.top_posts)
    out = args.out
    if not out:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out = str(REPORTS_DIR / f"{prof['name']}-{datetime.now():%Y%m%d-%H%M}.md")
    from pathlib import Path
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(md, encoding="utf-8")
    store.close()
    print(json.dumps({"fetch": fetched, "extract": extracted, "report": out},
                     ensure_ascii=False, indent=1))
    return 0 if fetched["fail"] == 0 else 1


def cmd_enrich(args) -> int:
    prof, store = _open(args)
    res = enrich_repos(store, prof, limit=args.limit, interval=args.interval)
    store.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_stats(args) -> int:
    prof, store = _open(args)
    print(json.dumps(store.stats(prof["name"]), ensure_ascii=False, indent=1))
    store.close()
    return 0


def _adhoc_profile(mode: str | None) -> dict:
    """没有 site 也能检索（GitHub / 网页搜索），用一份临时 profile。"""
    kind = (mode or "auto").lower()
    prof = {"name": "adhoc", "base_url": "https://duckduckgo.com",
            "engine": "http" if kind == "anon" else "bsk" if kind == "auth" else "auto",
            "detail": {}}
    if kind == "auth":            # cf_url 只对 bsk 有效，别塞给 http
        prof["engine_opts"] = {"cf_url": "/"}
    return prof


def cmd_search(args) -> int:
    prof = load_profile(args.site) if args.site else _adhoc_profile(args.mode)
    if args.provider == "discourse" and not args.site:
        print("[search] discourse 检索必须给 --site", file=sys.stderr)
        return 2
    mode = args.mode or (prof.get("engine") if args.site else "anon")
    engine = build_engine(prof, mode=mode)
    try:
        engine.ensure()
    except EngineError as e:
        print(f"[search] 引擎初始化失败: {e}", file=sys.stderr)
        return 2
    try:
        res = run_search(prof, engine, args.query, provider=args.provider,
                         limit=args.limit, days=args.days,
                         token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    except (SearchError, EngineError) as e:
        print(f"[search] 失败: {e}", file=sys.stderr)
        return 1

    if args.save:
        store = Store(db_path({**prof, "name": args.site or "adhoc"}))
        for h in res["hits"]:
            store.upsert_hit(prof.get("name") or "adhoc", h, query=args.query)
        for t in res["topics"]:      # discourse 命中可直接进采集管道
            if t.get("id"):
                store.upsert_topic({**t, "site": args.site, "fetched_at": res["fetched_at"]})
        store.commit()
        store.close()
        res["saved_to"] = str(db_path({**prof, "name": args.site or "adhoc"}))

    out = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        from pathlib import Path
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(out, encoding="utf-8")
        print(f"已写 {p}（{res['count']} 条命中）")
    else:
        print(out)
    return 0


def cmd_doctor(args) -> int:
    """环境自检：报告「现在能走哪条通道」，不写库、不改任何状态。"""
    from . import __version__
    info: dict = {"crawlkit": __version__, "python": sys.version.split()[0],
                  "yaml": None, "bsk": None, "browsers": None,
                  "profiles": {}, "data_dir": str(DATA_DIR)}
    try:
        import yaml
        info["yaml"] = getattr(yaml, "__version__", "ok")
    except Exception as e:
        info["yaml"] = f"缺失: {e}"

    exe = shutil.which("bsk")
    info["bsk"] = {"path": exe}
    if exe:
        try:
            p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
            info["bsk"]["version"] = (p.stdout or p.stderr).strip()[:80]
        except Exception as e:
            info["bsk"]["version"] = f"调用失败: {e}"
        try:
            p = subprocess.run([exe, "browsers", "--json"], capture_output=True,
                               text=True, timeout=30)
            browsers = json.loads((p.stdout or "").strip() or "[]")
            info["browsers"] = [{"id": b.get("instance_id") or b.get("browser_name"),
                                 "browser": b.get("browser_name"),
                                 "sessions": b.get("session_count"),
                                 "ext": b.get("extension_version"),
                                 "unresponsive": b.get("unresponsive")}
                                for b in (browsers if isinstance(browsers, list) else [])]
        except Exception as e:
            info["browsers"] = f"查询失败: {e}"

    for name in list_profiles():
        try:
            prof = load_profile(name)
        except SystemExit as e:
            info["profiles"][name] = {"error": str(e)}
            continue
        ok, why = probe_anon(prof["base_url"], str(prof.get("probe_path") or "/latest.json"))
        info["profiles"][name] = {"base_url": prof["base_url"],
                                  "engine": prof.get("engine"),
                                  "anon_ok": ok, "anon_note": why}
    print(json.dumps(info, ensure_ascii=False, indent=1))
    return 0


def cmd_export(args) -> int:
    prof, store = _open(args)
    data = store.export(prof["name"])
    store.close()
    from pathlib import Path
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"out": str(out), "topics": len(data["topics"]),
                      "entities": len(data["entities"]), "hits": len(data["hits"])},
                     ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crawlkit", description="配置驱动的多站爬虫 + 报告")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp):
        sp.add_argument("--site", "-s", required=True, help="站点 profile 名（sites/*.yaml）")
        sp.add_argument("--days", "-d", type=int, default=None, help="只保留最近 N 天的帖子")
        sp.add_argument("--top-posts", type=int, default=40, help="报告里列多少帖子（0=全量）")
        sp.add_argument("--mode", choices=["auto", "auth", "anon"], default=None,
                        help="通道：auth=登录态浏览器，anon=纯 HTTP，auto=先匿名探一次（默认取 profile）")

    sp = sub.add_parser("sites", help="列出可用站点 profile")
    sp.set_defaults(func=cmd_sites)

    sp = sub.add_parser("fetch", help="抓列表与正文")
    add_common(sp)
    sp.add_argument("--max-topics", type=int, default=None, help="本次最多抓多少条正文")
    sp.add_argument("--force", action="store_true", help="已有正文的也重抓")
    sp.add_argument("--list-only", action="store_true", help="只抓列表元数据，不抓正文（先量级再定阈值）")
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("extract", help="从正文里重算实体")
    add_common(sp)
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("report", help="渲染 Markdown 报告")
    add_common(sp)
    sp.add_argument("--out", "-o", default=None, help="输出文件；不写则打印到 stdout")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("run", help="fetch + extract + report 一条龙")
    add_common(sp)
    sp.add_argument("--max-topics", type=int, default=None)
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--out", "-o", default=None)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("enrich", help="给仓库补 GitHub 档案（描述/star/活跃度）")
    add_common(sp)
    sp.add_argument("--limit", type=int, default=None, help="本次最多补几个（省 GitHub 限额）")
    sp.add_argument("--interval", type=float, default=0.8, help="请求间隔秒")
    sp.set_defaults(func=cmd_enrich)

    sp = sub.add_parser("stats", help="看库里的存量")
    add_common(sp)
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("search", help="检索（Discourse / GitHub / 网页），支持登录态与匿名两种通道")
    sp.add_argument("--site", "-s", default=None, help="站点 profile 名；discourse 检索必填")
    sp.add_argument("-q", "--query", required=True, help="检索词")
    sp.add_argument("--provider", choices=list(PROVIDERS), default=None,
                    help="检索源，默认按 profile 推断（有 Discourse 站就用 discourse）")
    sp.add_argument("--limit", type=int, default=20, help="最多返回多少条")
    sp.add_argument("--days", "-d", type=int, default=None, help="只保留最近 N 天")
    sp.add_argument("--mode", choices=["auto", "auth", "anon"], default=None,
                    help="通道：auth=登录态浏览器，anon=纯 HTTP，auto=先匿名探一次")
    sp.add_argument("--save", action="store_true",
                    help="命中落库；discourse 的 topics 会同时入库，可接着跑 fetch")
    sp.add_argument("--out", "-o", default=None, help="结果写文件（默认打印到 stdout）")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("doctor", help="环境自检：bsk / 扩展 / 各站匿名可达性")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("export", help="把整站数据导成 JSON（交接 / 备份）")
    add_common(sp)
    sp.add_argument("--out", "-o", required=True, help="输出 JSON 路径")
    sp.set_defaults(func=cmd_export)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
