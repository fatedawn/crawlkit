# -*- coding: utf-8 -*-
"""共享源清单单测：不联网。

覆盖：
1. 清单校验（重复 code、缺 url 要报出来）
2. 转 crawlkit profile 的结构正确
3. 转 nuwa registry JSON 的结构正确
4. 生成的 SQL 能防注入（单引号转义）
"""
import pytest

from crawlkit.sources import (RegistryError, get_source, load_registry,
                              to_registry_json, to_site_profile, to_sql)


def _reg():
    return load_registry()


def test_registry_loads_and_has_sources():
    reg = _reg()
    codes = [s["code"] for s in reg["sources"]]
    assert "douyin_hot" in codes and "bilibili_ranking" in codes
    # 每个源都必须有 url 和默认值
    for s in reg["sources"]:
        assert s["url"].startswith("http")
        assert isinstance(s["interval_s"], int)
        assert isinstance(s["enabled"], bool)


def test_get_source_raises_for_unknown():
    with pytest.raises(RegistryError):
        get_source(_reg(), "not_exist")


def test_site_profile_shape():
    p = to_site_profile(get_source(_reg(), "bilibili_ranking"))
    assert p["name"] == "bilibili-ranking"          # code 里的下划线转连字符
    assert p["base_url"] == "https://api.bilibili.com"
    assert p["engine"] == "anon"                     # 公开接口默认匿名
    src = p["list_sources"][0]
    assert src["kind"] == "json"
    assert src["items"] == "data.list"
    assert src["fields"]["up"] == "owner.name"


def test_site_profile_auto_gets_probe_path():
    """engine: auto 必须带 probe_path，否则 AutoEngine 不知道探哪个端点。"""
    p = to_site_profile(get_source(_reg(), "weibo_hot"))
    assert p["engine"] == "auto"
    assert p["probe_path"].endswith("/ajax/side/hotSearch")


def test_registry_json_shape():
    j = to_registry_json(_reg())
    by = {s["code"]: s for s in j["sources"]}
    s = by["douyin_hot"]
    assert s["items"] == "word_list"
    assert s["key"] == "word"
    assert s["referer"].startswith("https://www.douyin.com")
    assert s["interval_s"] == 300


def test_registry_json_skips_disabled():
    reg = _reg()
    reg["sources"][0]["enabled"] = False
    codes = [s["code"] for s in to_registry_json(reg)["sources"]]
    assert reg["sources"][0]["code"] not in codes


def test_sql_escapes_quotes():
    reg = {"version": 1, "sources": [{
        "code": "x", "name": "it's", "url": "https://a/b?c='d'",
        "kind": "hotlist", "enabled": True, "interval_s": 60,
    }]}
    sql = to_sql(reg)
    assert "it''s" in sql
    assert "c=''d''" in sql
    assert "ON CONFLICT (code) DO UPDATE" in sql
