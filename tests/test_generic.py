# -*- coding: utf-8 -*-
"""通用 DOM 通道单测：不启浏览器、不联网。

覆盖三件事：
1. 字段配置的两种写法都能归一
2. 行 id 稳定（同一 URL 跨天复用同一条记录）
3. 翻页地址拼接（?page=N / 自定义参数 / 模板）
"""
from crawlkit.generic import _abs, _join_row, _norm_fields, _page_url, _row_id


def test_norm_fields_accepts_shorthand_and_full():
    f = _norm_fields({"title": "h2 a", "link": {"sel": "h2 a", "attr": "href"}})
    assert f["title"] == {"sel": "h2 a"}
    assert f["link"]["attr"] == "href"


def test_norm_fields_rejects_missing_sel():
    try:
        _norm_fields({"x": {"attr": "href"}})
    except SystemExit as e:
        assert "缺 sel" in str(e)
    else:
        raise AssertionError("缺 sel 应当报错")


def test_row_id_is_stable_and_case_insensitive():
    a = _row_id("https://Example.com/x/1", "")
    b = _row_id("https://example.com/x/1", "")
    assert a == b and a > 0
    # 不同 URL 必须给出不同 id，否则会互相覆盖
    assert _row_id("https://example.com/x/2", "") != a


def test_row_id_falls_back_to_position():
    assert _row_id("", "https://s/p#0#3") > 0


def test_join_row_skips_empty_and_private():
    body = _join_row({"title": "A", "up": "", "_row": "x", "link": "https://a/b"})
    assert "title: A" in body and "link: https://a/b" in body
    assert "up" not in body and "_row" not in body


def test_page_url_appends_param():
    src = {"url": "/c/welfare/36"}
    assert _page_url("https://linux.do", src, 2) == "https://linux.do/c/welfare/36?page=2"


def test_page_url_respects_existing_query():
    src = {"url": "/questions?tab=Newest"}
    assert _page_url("https://so.com", src, 1).endswith("?tab=Newest&page=1")


def test_page_url_custom_param_and_template():
    assert _page_url("https://a.com", {"url": "/l", "page_param": "p"}, 3).endswith("?p=3")
    assert _page_url("https://a.com", {"page_tpl": "/list/{page}.html"}, 4) == \
        "https://a.com/list/4.html"


def test_abs_joins_relative_link():
    assert _abs("https://github.com/trending", "/a/b") == "https://github.com/a/b"
    assert _abs("https://x.com", "") == "https://x.com"
