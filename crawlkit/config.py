# -*- coding: utf-8 -*-
"""站点 profile 的加载与路径解析。

一个 profile 就是 sites/*.yaml 里的一份声明：哪个站、用哪个引擎、
抓哪些列表、正文怎么取、正文里用哪些规则抠实体。新增站点只加 YAML，不改代码。
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SITES_DIR = Path(os.environ.get("CRAWLKIT_SITES") or (ROOT / "sites"))
DATA_DIR = Path(os.environ.get("CRAWLKIT_DATA") or (ROOT / "data"))


def list_profiles() -> list[str]:
    if not SITES_DIR.is_dir():
        return []
    return sorted(p.stem for p in SITES_DIR.glob("*.yaml"))


def resolve_profile_path(name: str) -> Path:
    p = Path(name)
    if p.suffix in (".yaml", ".yml") or p.parent != Path("."):
        return p
    return SITES_DIR / f"{name}.yaml"


def load_profile(name: str) -> dict:
    path = resolve_profile_path(name)
    if not path.exists():
        avail = ", ".join(list_profiles()) or "(空)"
        raise SystemExit(f"找不到站点 profile: {path}\n可用站点: {avail}")
    with open(path, encoding="utf-8") as f:
        prof = yaml.safe_load(f) or {}
    prof.setdefault("name", path.stem)
    prof.setdefault("engine", "bsk")
    prof.setdefault("list_sources", [])
    prof.setdefault("detail", {})
    prof.setdefault("extract", {})
    base = str(prof.get("base_url") or "").rstrip("/")
    if not base:
        raise SystemExit(f"{path} 缺少 base_url")
    prof["base_url"] = base
    prof["_path"] = str(path)
    return prof


def db_path(prof: dict) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / f"{prof['name']}.sqlite"
