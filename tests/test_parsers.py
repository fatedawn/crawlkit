# -*- coding: utf-8 -*-
"""解析层单测：全是纯函数，不联网。"""
from crawlkit.collector import html_to_text, _tags
from crawlkit.search import _bing_url, _ddg_url, _parse_bing, _parse_ddg


def test_html_to_text_keeps_links():
    """链接必须变成 [url] —— 早期版本直接剥标签，26 个仓库被统计成 12 个。"""
    html = '<p>看 <a href="https://github.com/a/b">这个项目</a> 很好</p>'
    txt = html_to_text(html)
    assert "https://github.com/a/b" in txt
    assert "这个项目" in txt


def test_html_to_text_keeps_images_and_unescapes():
    txt = html_to_text('<div>a &amp; b<br><img src="https://x.test/i.png"></div>')
    assert "a & b" in txt
    assert "[img:https://x.test/i.png]" in txt
    assert "\n" in txt


def test_html_to_text_max_chars():
    assert len(html_to_text("<p>" + "x" * 500 + "</p>", max_chars=50)) == 50


def test_tags_both_shapes():
    assert _tags(["a", "b"]) == "a,b"
    assert _tags([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]) == "a,b"
    assert _tags(None) == ""
    assert _tags([{"id": 3}]) == "3"


def test_ddg_url_unwraps_redirect():
    href = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&rut=x"
    assert _ddg_url(href) == "https://example.com/a"


def test_bing_url_decodes_base64_shell():
    # u=a1 + base64url("https://example.com/x")
    href = "https://www.bing.com/ck/a?u=a1aHR0cHM6Ly9leGFtcGxlLmNvbS94&amp;ntb=1"
    assert _bing_url(href) == "https://example.com/x"


def test_parse_ddg_extracts_title_url_snippet():
    html = ('<a rel="nofollow" class="result__a" href="//d/l/?uddg=https%3A%2F%2Fa.test">'
            '标题 A</a><a class="result__snippet">摘要 A</a>')
    hits = _parse_ddg(html, 5)
    assert hits and hits[0].url == "https://a.test" and hits[0].title == "标题 A"
    assert hits[0].snippet == "摘要 A"


def test_parse_bing_extracts_items():
    html = ('<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1aHR0cHM6Ly9iLnRlc3Q=">'
            'B 标题</a></h2><p>B 摘要</p></li>')
    hits = _parse_bing(html, 5)
    assert hits and hits[0].url == "https://b.test" and hits[0].snippet == "B 摘要"
