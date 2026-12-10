# -*- coding: utf-8 -*-
"""CLI 单测：参数解析与临时 profile，不触网。"""
from crawlkit.cli import _adhoc_profile, build_parser


def test_parser_has_expected_subcommands():
    p = build_parser()
    # 直接解析各子命令，确认注册齐全（argparse 会在未知子命令时报错）
    a = p.parse_args(["search", "-q", "x", "--provider", "github", "--limit", "5"])
    assert a.func.__name__ == "cmd_search" and a.query == "x"
    a = p.parse_args(["doctor"])
    assert a.func.__name__ == "cmd_doctor"
    a = p.parse_args(["export", "-s", "linuxdo", "-o", "x.json"])
    assert a.func.__name__ == "cmd_export"
    a = p.parse_args(["run", "-s", "linuxdo", "--mode", "anon"])
    assert a.mode == "anon"


def test_search_defaults_to_no_site():
    a = build_parser().parse_args(["search", "-q", "x"])
    assert a.site is None and a.mode is None and a.save is False


def test_adhoc_profile_modes():
    assert _adhoc_profile("anon")["engine"] == "http"
    assert _adhoc_profile("auth")["engine"] == "bsk"
    assert _adhoc_profile(None)["engine"] == "auto"
    # cf_url 只对 bsk 合法，不能塞给 http
    assert "engine_opts" not in _adhoc_profile("anon")
