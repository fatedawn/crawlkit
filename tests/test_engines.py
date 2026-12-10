# -*- coding: utf-8 -*-
"""引擎层单测：模式解析 + 匿名探测判据。不启动浏览器、不联网。"""
import io
import urllib.error

import pytest

from crawlkit.engines import (AutoEngine, BskEngine, HttpEngine, build_engine,
                              probe_anon)


class _FakeResp(io.BytesIO):
    def __init__(self, body: bytes, status=200, ctype="application/json"):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Type": ctype}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _prof(**kw):
    base = {"name": "t", "base_url": "https://x.test", "detail": {}}
    base.update(kw)
    return base


def test_mode_aliases():
    assert isinstance(build_engine(_prof(), mode="anon"), HttpEngine)
    assert isinstance(build_engine(_prof(), mode="auth"), BskEngine)
    assert isinstance(build_engine(_prof()), AutoEngine)
    assert isinstance(build_engine(_prof(engine="http")), HttpEngine)
    assert isinstance(build_engine(_prof(engine="bsk")), BskEngine)


def test_engine_kind_is_labelled():
    assert build_engine(_prof(), mode="anon").kind == "anon"
    assert build_engine(_prof(), mode="auth").kind == "auth"


def test_unknown_mode_rejected():
    with pytest.raises(SystemExit):
        build_engine(_prof(), mode="telepathy")


def test_bad_engine_opts_rejected():
    with pytest.raises(SystemExit):
        build_engine(_prof(engine="http", engine_opts={"cf_every": 3}), mode="anon")


def test_cf_nested_opts_allowed_for_bsk():
    e = build_engine(_prof(engine="bsk", engine_opts={"cf": {"cf_every": 5}}), mode="auth")
    assert isinstance(e, BskEngine) and e.cf_every == 5


def test_probe_anon_accepts_json(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _FakeResp(b'{"ok":1}'))
    ok, why = probe_anon("https://x.test")
    assert ok and "200" in why


def test_probe_anon_rejects_challenge(monkeypatch):
    body = b"<html><head><title>Just a moment...</title></head></html>"
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: _FakeResp(body, ctype="text/html"))
    ok, why = probe_anon("https://x.test")
    assert not ok and "挑战" in why


def test_probe_anon_reports_http_error(monkeypatch):
    def boom(*a, **k):
        raise urllib.error.HTTPError("https://x.test", 403, "Forbidden", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", boom)
    ok, why = probe_anon("https://x.test")
    assert not ok and "403" in why


def test_probe_anon_reports_transport_error(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("timed out")
    monkeypatch.setattr("urllib.request.urlopen", boom)
    ok, why = probe_anon("https://x.test")
    assert not ok and "TimeoutError" in why


def test_auto_engine_picks_anon_when_reachable(monkeypatch):
    monkeypatch.setattr("crawlkit.engines.probe_anon", lambda *a, **k: (True, "200 JSON"))
    e = AutoEngine(_prof(engine="auto")).ensure()
    assert e.mode == "anon"
    assert isinstance(e._engine, HttpEngine)


def test_auto_engine_falls_back_to_auth(monkeypatch):
    monkeypatch.setattr("crawlkit.engines.probe_anon", lambda *a, **k: (False, "HTTP 403"))
    e = AutoEngine(_prof(engine="auto"))
    monkeypatch.setattr(BskEngine, "ensure", lambda self: "sid")
    e.ensure()
    assert e.mode == "auth"
    assert isinstance(e._engine, BskEngine)
