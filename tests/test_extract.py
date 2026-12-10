# -*- coding: utf-8 -*-
"""提取层单测：规则执行器 + base64 二次扫描 + 图片地址剔除。"""
import base64

from crawlkit.extract import extract_all
from crawlkit.store import Store

PROF = {
    "name": "t",
    "extract": {
        "base64_scan": False,
        "ignore": ["github.com/sponsors"],
        "rules": [
            {"kind": "key", "name": "sk", "pattern": r"sk-[A-Za-z0-9]{8,}"},
            {"kind": "repo", "name": "github",
             "pattern": r"https?://github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)",
             "template": "{1}/{2}"},
            {"kind": "domain", "name": "host",
             "pattern": r"(?<![\w.\-])([a-z0-9][a-z0-9\-]{0,62}\.(?:com|io|ai))(?![\w.\-])"},
        ],
    },
}


def _seed(store, body, tid=1):
    store.upsert_topic({"site": "t", "id": tid, "title": "帖子", "body": body,
                        "body_len": len(body), "created_at": "2026-12-01T00:00:00Z"})


def test_extract_rules(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        _seed(st, "领 key: sk-abcdefgh12345 项目 https://github.com/foo/bar 好用")
        st.commit()
        res = extract_all(st, PROF, log=lambda *a: None)
        vals = {e["value"] for e in st.entities("t")}
    assert "sk-abcdefgh12345" in vals
    assert "foo/bar" in vals
    assert res["by_kind"].get("key") == 1


def test_img_urls_do_not_leak_into_domains(tmp_path):
    """html_to_text 会把图片变成 [img:URL]，不剔除就会把图床域名当实体。"""
    with Store(tmp_path / "t.sqlite") as st:
        _seed(st, "[img:https://imgur.com/abc.png] 正文 example.com")
        st.commit()
        extract_all(st, PROF, log=lambda *a: None)
        vals = {e["value"] for e in st.entities("t")}
    assert "imgur.com" not in vals
    assert "example.com" in vals


def test_ignore_list_applies(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        _seed(st, "赞助 https://github.com/sponsors/foo 与 https://github.com/real/repo")
        st.commit()
        extract_all(st, PROF, log=lambda *a: None)
        vals = {e["value"] for e in st.entities("t", "repo")}
    assert "real/repo" in vals
    assert not any("sponsors" in v for v in vals)


def test_base64_second_pass(tmp_path):
    payload = base64.b64encode("key sk-ZZZZ9999yyyy 在此".encode()).decode()
    prof = {**PROF, "extract": {**PROF["extract"], "base64_scan": True}}
    with Store(tmp_path / "t.sqlite") as st:
        _seed(st, f"看这段 {payload} 自己解")
        st.commit()
        res = extract_all(st, prof, log=lambda *a: None)
        vals = {e["value"] for e in st.entities("t")}
    assert "sk-ZZZZ9999yyyy" in vals
    assert res["base64_hits"] >= 1


def test_broken_regex_is_skipped(tmp_path):
    prof = {**PROF, "extract": {"rules": [{"kind": "bad", "pattern": "([unclosed"}]}}
    with Store(tmp_path / "t.sqlite") as st:
        _seed(st, "随便")
        st.commit()
        res = extract_all(st, prof, log=lambda *a: None)   # 不应抛异常
    assert res["topics"] == 1
