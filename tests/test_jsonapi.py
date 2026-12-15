# -*- coding: utf-8 -*-
"""通用 JSON 接口通道单测：不联网、不起浏览器。

覆盖：
1. 路径表达式（下钻、数组下标、多候选）
2. 字段取值（路径 / 模板 / fallback）
3. 数值解析（中文单位）
4. 行 id 稳定性（榜单换序不能变 id，否则去重失效）
"""
from crawlkit.jsonapi import _as_int, _dig, _dig_any, _pick, _row_id


def test_dig_plain_and_nested():
    obj = {"data": {"list": [{"title": "A"}]}}
    assert _dig(obj, "data")["list"][0]["title"] == "A"
    assert _dig(obj, "data.list[0].title") == "A"


def test_dig_missing_returns_none():
    obj = {"a": 1}
    assert _dig(obj, "b") is None
    assert _dig(obj, "a.b") is None
    assert _dig(obj, "a[3]") is None


def test_dig_any_takes_first_non_empty():
    obj = {"data": {"realtime": [1, 2]}}
    assert _dig_any(obj, ["data.band_list", "data.realtime"]) == [1, 2]
    assert _dig_any(obj, "data.realtime") == [1, 2]
    assert _dig_any(obj, ["nope"]) is None


def test_pick_path_and_template():
    row = {"word": "热榜词"}
    assert _pick(row, "word") == "热榜词"
    got = _pick(row, {"path": "word",
                      "template": "https://s.weibo.com/weibo?q={value}"})
    assert got == "https://s.weibo.com/weibo?q=热榜词"


def test_pick_fallback_when_missing():
    row = {"bvid": "BV1xx"}
    got = _pick(row, {"path": "link", "fallback": ["bvid"]})
    assert got == "BV1xx"


def test_pick_empty_for_missing():
    assert _pick({"a": 1}, "b") == ""
    assert _pick({"a": None}, "a") == ""


def test_as_int_plain_and_units():
    assert _as_int("1234") == 1234
    assert _as_int("1,234") == 1234
    assert _as_int("1.5万") == 15000
    assert _as_int("2亿") == 200_000_000
    assert _as_int("") is None
    assert _as_int("不是数字") is None


def test_row_id_stable_across_reorder():
    """榜单换序不能让 id 变 —— 否则每次抓都算新行，去重直接失效。"""
    a = _row_id({"bvid": "BV1abc", "title": "x"}, "u", 0)
    b = _row_id({"bvid": "BV1abc", "title": "x"}, "u", 99)
    assert a == b


def test_row_id_differs_by_business_key():
    assert _row_id({"bvid": "BV1"}, "u", 0) != _row_id({"bvid": "BV2"}, "u", 0)


def test_row_id_falls_back_to_link():
    assert _row_id({"link": "https://a/b"}, "u", 0) == _row_id({"link": "https://a/b"}, "u", 5)
