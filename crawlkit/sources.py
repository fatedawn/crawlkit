# -*- coding: utf-8 -*-
"""共享源清单：一份声明，两个执行器。

nuwa-pod 是「常驻定时抓 + 存排名时序」，crawlkit 是「抓一次 + 落库 + 出报告」。
两边的源清单原来各写一份，现在统一到 sources/registry.yaml，这里负责：

    load_registry()        读清单
    to_site_profiles()     转成 crawlkit 的 sites/*.yaml 结构
    to_registry_json()     转成 nuwa collector 能直接吃的 JSON（含通用 parser 配置）
    to_sql()               生成 nuwa 的 source 表 upsert 语句

为什么不做成「共享数据库」：两边存储语义根本不同 ——
crawlkit 的 topics 是「一帖一行、重复抓覆盖」，回答「现在有什么」；
nuwa 的 snapshot+item_rank 是「每轮一行、留排名轨迹」，回答「从第3名掉到第17名」。
强行合并要么丢时序、要么丢去重。共享的只有「源怎么声明」这一层。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "sources" / "registry.yaml"


class RegistryError(SystemExit):
    pass


def load_registry(path: str | Path | None = None) -> dict:
    p = Path(path) if path else REGISTRY_PATH
    if not p.exists():
        raise RegistryError(f"找不到共享清单: {p}")
    with open(p, encoding="utf-8") as f:
        reg = yaml.safe_load(f) or {}
    srcs = reg.get("sources") or []
    if not srcs:
        raise RegistryError(f"{p} 里没有 sources")
    codes = [s.get("code") for s in srcs]
    dup = {c for c in codes if codes.count(c) > 1}
    if dup:
        raise RegistryError(f"清单里 code 重复: {sorted(dup)}")
    for s in srcs:
        if not s.get("code"):
            raise RegistryError(f"清单里有源缺 code: {s}")
        if not s.get("url"):
            raise RegistryError(f"源 {s['code']} 缺 url")
        s.setdefault("enabled", True)
        s.setdefault("interval_s", 300)
        s.setdefault("kind", "hotlist")
    reg["sources"] = srcs
    return reg


def get_source(reg: dict, code: str) -> dict:
    for s in reg.get("sources") or []:
        if s.get("code") == code:
            return s
    raise RegistryError(f"清单里没有源 {code}")


# ---------------------------------------------------------------- 转 crawlkit
def to_site_profile(src: dict) -> dict:
    """把一个清单源转成 crawlkit 的 profile（即 sites/<name>.yaml 的内容）。

    engine 默认 anon：这些是公开接口，能匿名就绝不起浏览器。
    声明了 engine: auto 的（微博、知乎）走「先探后升」。
    """
    url = src["url"]
    origin = "/".join(url.split("/")[:3])
    prof = {
        "name": src["code"].replace("_", "-"),
        "base_url": origin,
        "engine": src.get("engine") or "anon",
        "engine_opts": {"min_interval": float(src.get("min_interval") or 1.0)},
        "list_sources": [{
            "kind": "json",
            "cat": src.get("cat") or src.get("kind") or "list",
            "url": url,
            "items": src.get("items") or "",
            "fields": src.get("fields") or {},
        }],
        "report": {"title": src.get("name") or src["code"], "key_days": 1},
    }
    if prof["engine"] == "auto":
        # auto 需要探针端点。probe_path 要的是「相对 base_url 的路径」或完整 URL，
        # 而 base_url 已经是接口所在的域，所以这里取路径部分，避免拼成
        # https://weibo.comhttps://weibo.com/... 这种废地址。
        path = url[len(origin):] if url.startswith(origin) else url
        prof["probe_path"] = path or "/"
    return prof



def to_site_profiles(reg: dict, only: list[str] | None = None) -> dict[str, dict]:
    want = set(only) if only else None
    out = {}
    for s in reg["sources"]:
        if want and s["code"] not in want:
            continue
        out[s["code"].replace("_", "-")] = to_site_profile(s)
    return out


def write_site_profiles(reg: dict, sites_dir: str | Path, only=None,
                        dry_run: bool = False) -> list[str]:
    """把清单写进 sites/ 目录。只写清单里有的站，不删别的文件。"""
    d = Path(sites_dir)
    written = []
    for name, prof in to_site_profiles(reg, only).items():
        p = d / f"{name}.yaml"
        header = (
            f"# 由 sources/registry.yaml 生成（源 code: {prof['list_sources'][0]['url']}）\n"
            f"# 改这里没用 —— 改 registry.yaml 后跑 `python -m crawlkit sources sync`\n"
        )
        text = header + yaml.safe_dump(prof, allow_unicode=True, sort_keys=False)
        written.append(str(p))
        if not dry_run:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    return written


# ------------------------------------------------------------------ 转 nuwa
def to_registry_json(reg: dict) -> dict:
    """给 nuwa collector 用的 JSON：每条含 url/referer/items/fields/key。

    nuwa 拿到这个就不用再为每个源写 parser —— 通用 parser 按 items+fields 取数，
    和 crawlkit 走的是同一套语义，两个执行器的解析结果因此天然一致。
    """
    out = []
    for s in reg["sources"]:
        if not s.get("enabled", True):
            continue
        out.append({
            "code": s["code"],
            "name": s.get("name") or s["code"],
            "url": s["url"],
            "referer": s.get("referer") or "/".join(s["url"].split("/")[:3]) + "/",
            "kind": s.get("kind") or "hotlist",
            "interval_s": int(s.get("interval_s") or 300),
            "items": s.get("items") or "",
            "fields": s.get("fields") or {},
            "key": s.get("key") or "title",
        })
    return {"version": reg.get("version") or 1, "sources": out}


def write_registry_json(reg: dict, out_path: str | Path) -> str:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(to_registry_json(reg), ensure_ascii=False, indent=1),
                 encoding="utf-8")
    return str(p)


def _sql_str(v) -> str:
    if v is None:
        return "NULL"
    return "'" + str(v).replace("'", "''") + "'"


def to_sql(reg: dict) -> str:
    """生成 nuwa crawl.source 的 upsert 语句。

    用 ON CONFLICT (code) 而不是 INSERT：清单是唯一真相，
    库里已有的源要跟着清单改，不能留下旧 url。
    """
    lines = ["-- 由 crawlkit sources export 生成，勿手改",
             "-- 用法: psql -f registry.sql", ""]
    for s in reg["sources"]:
        lines.append(
            "INSERT INTO crawl.source (code, name, url, kind, enabled, interval_s, note)\n"
            f"VALUES ({_sql_str(s['code'])}, {_sql_str(s.get('name') or s['code'])}, "
            f"{_sql_str(s['url'])}, {_sql_str(s.get('kind') or 'hotlist')}, "
            f"{'true' if s.get('enabled', True) else 'false'}, "
            f"{int(s.get('interval_s') or 300)}, {_sql_str(s.get('note'))})\n"
            "ON CONFLICT (code) DO UPDATE SET\n"
            "  name = EXCLUDED.name, url = EXCLUDED.url, kind = EXCLUDED.kind,\n"
            "  enabled = EXCLUDED.enabled, interval_s = EXCLUDED.interval_s,\n"
            "  note = EXCLUDED.note;\n"
        )
    return "\n".join(lines)
