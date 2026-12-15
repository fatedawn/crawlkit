# -*- coding: utf-8 -*-
"""daemon（合并 nuwa 后的常驻时序采集）单测：registry 加载、解析、落库去重。

离线测试：不联网，用本地样本 JSON 验证 fetch/parse/ingest 链路。
"""
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from crawlkit import daemon
from crawlkit.registry_parser import parse_items


def _sample_source():
    return {
        "code": "bilibili_ranking",
        "url": "https://api.example/x",
        "kind": "video",
        "items": "data.list",
        "key": "bvid",
        "fields": {
            "title": "title",
            "up": "owner.name",
            "views": "stat.view",
            "bvid": "bvid",
            "link": {"path": "bvid", "template": "https://www.bilibili.com/video/{value}"},
        },
    }


def _payload():
    return {"data": {"list": [
        {"title": "视频A", "bvid": "BV1", "owner": {"name": "阿B"}, "stat": {"view": 1000}},
        {"title": "视频B", "bvid": "BV2", "owner": {"name": "阿C"}, "stat": {"view": 2000}},
        {"title": "视频C", "bvid": "BV3", "owner": {"name": "阿D"}, "stat": {"view": 3000}},
    ]}}


def test_parse_items_fields():
    items = parse_items(_sample_source(), _payload())
    assert len(items) == 3
    assert items[0]["item_key"] == "BV1"
    assert items[0]["url"] == "https://www.bilibili.com/video/BV1"
    assert items[1]["author"] == "阿C"


def test_ingest_snapshot_and_rank(tmp_path):
    db = str(tmp_path / "rank.sqlite")
    conn = daemon._open_db(db)
    src = _sample_source()
    items = parse_items(src, _payload())

    snap1, new1 = daemon.ingest(conn, src["code"], src, items, 200, 50)
    assert new1 == 3
    # 第二轮同一批数据（名次不变），不该新增
    snap2, new2 = daemon.ingest(conn, src["code"], src, items, 200, 40)
    assert new2 == 0

    n_snap = conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0]
    assert n_snap == 2
    # 轨迹表按快照记录名次
    ranks = conn.execute("SELECT rank, hot_value FROM item_rank").fetchall()
    assert len(ranks) == 6
    # best_rank 追踪：第一条视频 best_rank 保持 1
    br = conn.execute("SELECT best_rank FROM item WHERE item_key='BV1'").fetchone()[0]
    assert br == 1
    # seen_count 累加
    seen = conn.execute("SELECT seen_count FROM item WHERE item_key='BV2'").fetchone()[0]
    assert seen == 2
    conn.close()


def test_ingest_rank_change(tmp_path):
    """名次变动要产生新的轨迹记录，不是覆盖。"""
    db = str(tmp_path / "rank2.sqlite")
    conn = daemon._open_db(db)
    src = _sample_source()
    items = parse_items(src, _payload())
    # 第三轮把视频C顶到第1名
    moved = [items[2], items[0], items[1]]
    daemon.ingest(conn, src["code"], src, items, 200, 50)
    daemon.ingest(conn, src["code"], src, moved, 200, 40)
    # 视频C 应该有两条轨迹：rank 3 和 rank 1
    item_id = conn.execute("SELECT id FROM item WHERE item_key='BV3'").fetchone()[0]
    ranks = [r[0] for r in conn.execute(
        "SELECT rank FROM item_rank WHERE item_id=?", (item_id,))]
    assert sorted(ranks) == [1, 3]
    conn.close()


def test_dig_and_zhihu_units():
    """中文单位的数值与多候选路径。"""
    from crawlkit.registry_parser import dig_any, to_int
    payload = {"data": {"detail": [{"hot": "1.5万"}]}}
    assert to_int("1.5万") == 15000
    assert dig_any(payload, ["data.realtime", "data.detail"]) == payload["data"]["detail"]


def test_load_registry_missing_file(tmp_path):
    """清单缺失时 daemon 不应崩溃（回退空表）。"""
    reg = daemon.load_registry(str(tmp_path / "nope.yaml"))
    assert reg == {}
