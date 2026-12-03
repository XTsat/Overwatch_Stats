"""违规封禁的单元测试。"""

from __future__ import annotations

import json
import time

import pytest

from owstats import violation


class _Ev:
    def __init__(self, user_id="1001", bot_id="onebot"):
        self.user_id = user_id
        self.bot_id = bot_id


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(violation, "BAN_FILE", tmp_path / "bans.json")
    monkeypatch.setattr(violation, "_cache", None)
    yield
    monkeypatch.setattr(violation, "_cache", None)


def test_not_banned_by_default() -> None:
    assert violation.check_ban(_Ev(), "单局") == (False, 0)


def test_ban_then_check() -> None:
    ev = _Ev()
    violation.ban(ev, "单局")
    banned, remain = violation.check_ban(ev, "单局")
    assert banned
    assert 0 < remain <= violation.BAN_SECONDS


def test_ban_is_scoped_to_user_and_command() -> None:
    ev = _Ev()
    violation.ban(ev, "单局")
    assert not violation.check_ban(ev, "今日")[0]
    assert not violation.check_ban(_Ev(user_id="other"), "单局")[0]


def test_unban_removes_entry() -> None:
    ev = _Ev()
    violation.ban(ev, "单局")
    assert violation.unban(ev, "单局")
    assert not violation.unban(ev, "单局")
    assert not violation.check_ban(ev, "单局")[0]


def test_expired_ban_is_cleared(monkeypatch) -> None:
    ev = _Ev()
    violation.ban(ev, "单局")
    bans = violation._load()
    key = "onebot:1001|单局"
    bans[key] = int(time.time()) - violation.BAN_SECONDS - 1
    violation._save(bans)
    assert not violation.check_ban(ev, "单局")[0]


def test_list_bans_reports_active_entries() -> None:
    ev = _Ev()
    violation.ban(ev, "单局")
    items = violation.list_bans()
    assert ("onebot:1001", "单局") in items


def test_ban_file_is_valid_json() -> None:
    violation.ban(_Ev(), "单局")
    data = json.loads(violation.BAN_FILE.read_text(encoding="utf-8"))
    assert "onebot:1001|单局" in data
