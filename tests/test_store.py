# -*- coding: utf-8 -*-
"""存储层单测：三张表 + 检索结果表的读写与幂等。"""
from crawlkit.store import Store


def _topic(site="t", tid=1, **kw):
    rec = {"site": site, "id": tid, "title": "标题", "created_at": "2026-12-01T00:00:00Z",
           "views": 10, "replies": 3, "likes": 1, "cat": "latest", "slug": "s",
           "tags": "a,b", "body": "正文", "body_len": 2, "fetched_at": "2026-12-01T01:00:00Z"}
    rec.update(kw)
    return rec


def test_upsert_topic_is_idempotent(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        st.upsert_topic(_topic())
        st.upsert_topic(_topic(title="新标题"))
        st.commit()
        rows = st.topics("t")
        assert len(rows) == 1
        assert rows[0]["title"] == "新标题"


def test_upsert_topic_keeps_body_when_new_record_lacks_it(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        st.upsert_topic(_topic())
        st.upsert_topic({"site": "t", "id": 1, "title": "只有列表元数据"})
        st.commit()
        assert st.topics("t")[0]["body"] == "正文"


def test_entities_and_stats(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        st.upsert_topic(_topic())
        st.upsert_entity("t", "key", "sk-abc", "sk-abc", 1, "标题", "2026-12-01T00:00:00Z")
        st.commit()
        assert st.entities("t", "key")[0]["value"] == "sk-abc"
        s = st.stats("t")
        assert s["topics"] == 1


def test_hits_upsert_by_url(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        hit = {"provider": "github", "url": "https://github.com/a/b",
               "title": "a/b", "snippet": "x", "meta": {"stars": 1}}
        st.upsert_hit("t", hit, query="q1")
        hit2 = dict(hit, title="a/b (renamed)", meta={"stars": 9})
        st.upsert_hit("t", hit2, query="q2")
        st.commit()
        rows = st.hits("t", "github")
        assert len(rows) == 1
        assert rows[0]["title"] == "a/b (renamed)"
        assert rows[0]["query"] == "q2"


def test_export_shape(tmp_path):
    with Store(tmp_path / "t.sqlite") as st:
        st.upsert_topic(_topic())
        st.upsert_hit("t", {"provider": "web", "url": "https://a.test", "title": "a"}, "q")
        st.commit()
        data = st.export("t")
    assert set(data) == {"site", "exported_at", "topics", "entities", "repo_meta", "hits"}
    assert len(data["topics"]) == 1 and len(data["hits"]) == 1
