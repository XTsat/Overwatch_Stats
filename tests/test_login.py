"""网页一键登录的会话与提交逻辑测试。"""

from __future__ import annotations

import asyncio

import pytest

from owstats import config as cfg
from owstats.web import login


class _Request:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_sessions(monkeypatch):
    login._sessions.clear()
    written: dict[str, object] = {}
    monkeypatch.setattr(cfg.CONFIG, "set_config", lambda key, value: written.__setitem__(key, value) or True)
    monkeypatch.setattr(cfg, "get_config", lambda key: [] if key == "dashen_accounts" else None)
    yield written
    login._sessions.clear()


def test_page_ok_for_fresh_token() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_page(token))
    assert resp.status_code == 200
    assert token in resp.body.decode()


def test_page_gone_for_unknown_token() -> None:
    assert asyncio.run(login.ow_login_page("nope")).status_code == 410


def test_submit_writes_account(_reset_sessions) -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    assert resp.status_code == 200
    accounts = _reset_sessions["dashen_accounts"]
    assert accounts == [{"role_id": 42, "token": "T", "note": "网页一键登录"}]


def test_submit_is_one_shot(_reset_sessions) -> None:
    token = login.create_session("1001")
    first = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    second = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    assert first.status_code == 200
    assert second.status_code == 410


def test_submit_rejects_bad_role_id() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": "abc", "token": "T"})))
    assert resp.status_code == 400


def test_submit_rejects_empty_token() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 1, "token": "  "})))
    assert resp.status_code == 400


def test_expired_session_is_gone(monkeypatch) -> None:
    token = login.create_session("1001")
    login._sessions[token].created_at -= login._LOGIN_TTL + 1
    assert asyncio.run(login.ow_login_page(token)).status_code == 410
