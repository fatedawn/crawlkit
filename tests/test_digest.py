# -*- coding: utf-8 -*-
"""每日简报单测：补充知乎源样式校验。"""
from crawlkit.digest import SOURCE_STYLE, _fields, _fmt_num, _num


def test_every_style_has_metric_and_label():
    for name, st in SOURCE_STYLE.items():
        assert st.get("label"), f"{name} 缺 label"
        assert st.get("metric"), f"{name} 缺 metric"


def test_zhihu_style_present():
    assert SOURCE_STYLE["zhihu-hot"]["label"] == "知乎热榜"
    assert SOURCE_STYLE["zhihu-hot"]["metric"] == "hot"


def test_fields_split_body():
    body = "word: 热榜词 ||| hot: 1234 ||| link: https://a/b"
    f = _fields(body)
    assert f["word"] == "热榜词"
    assert f["hot"] == "1234"
    assert f["link"] == "https://a/b"


def test_num_plain_and_units():
    assert _num("1.5万") == 15000
    assert _num("2亿") == 200_000_000
    assert _num("") == 0.0


def test_fmt_num_readable():
    assert _fmt_num(1_220_000) == "122.0万"
    assert _fmt_num(200_000_000) == "2.0亿"
