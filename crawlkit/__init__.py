# -*- coding: utf-8 -*-
"""crawlkit —— 配置驱动的多站采集器，一套代码支持登录态与非登录态两条通道。

设计目标：
  1. 新增一个网站 = 加一份 YAML，不改代码；
  2. 能匿名就绝不启浏览器，被拦下来才借已登录的真实浏览器；
  3. 采集 / 提取 / 报告三段解耦，改规则不用重抓。
"""
__version__ = "1.0.0"

from .config import DATA_DIR, ROOT, db_path, list_profiles, load_profile  # noqa: F401
from .engines import (AutoEngine, BskEngine, EngineError, HttpEngine,  # noqa: F401
                      build_engine, probe_anon)
from .search import PROVIDERS, SearchError, run_search  # noqa: F401
from .store import Store  # noqa: F401

__all__ = [
    "ROOT", "DATA_DIR", "db_path", "list_profiles", "load_profile", "Store",
    "BskEngine", "HttpEngine", "AutoEngine", "EngineError", "build_engine", "probe_anon",
    "PROVIDERS", "SearchError", "run_search", "__version__",
]
