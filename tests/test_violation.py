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


def test_admin_ban_applies_to_every_bot() -> None:
    """管理员按用户 ID 封禁，写入的是 ``*:<uid>`` 键——任何 Bot 上都该命中。

    曾经管理员写的键是 ``<uid>|<cmd>``、这里查的是 ``<bot>:<uid>|<cmd>``，
    两边永远对不上，``ow封禁`` 等于没做。
    """
    violation.ban_user("1001", "单局")
    assert violation.check_ban(_Ev(bot_id="onebot"), "单局")[0]
    assert violation.check_ban(_Ev(bot_id="another"), "单局")[0]
    assert not violation.check_ban(_Ev(), "今日")[0]


def test_unban_user_removes_admin_entry() -> None:
    violation.ban_user("1001", "单局")
    assert violation.unban_user("1001", "单局")
    assert not violation.unban_user("1001", "单局")
    assert not violation.check_ban(_Ev(), "单局")[0]


def test_list_bans_hides_wildcard_prefix() -> None:
    violation.ban_user("1001", "单局")
    assert ("1001", "单局") in violation.list_bans()


def test_auto_ban_still_wins_over_admin_ban() -> None:
    """同一条指令既有本 Bot 记录又有全局记录时，用本 Bot 的更精确记录。"""
    violation.ban_user("1001", "单局")
    ev = _Ev()
    bans = violation._load()
    bans["onebot:1001|单局"] = int(time.time())
    violation._save(bans)
    assert violation.check_ban(ev, "单局")[0]
