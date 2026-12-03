"""上下文工具测试：战网 ID 校验、目标解析优先级、维护拦截。"""

from __future__ import annotations

import asyncio

import pytest

from owstats import accounts as acc_db
from owstats import config as cfg
from owstats.context import is_valid_bnet_id, maintenance_message, resolve_target, user_is_privileged


class _Event:
    def __init__(self, user_id="1001", group_id="2002", at=None, bot_id="onebot", pm=6):
        self.user_id = user_id
        self.group_id = group_id
        self.at = at
        self.bot_id = bot_id
        self.user_pm = pm


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    async def _none(_user_id, _bot_id):
        return None

    monkeypatch.setattr(acc_db, "get_current_bnet", _none)


def test_valid_bnet_formats() -> None:
    assert is_valid_bnet_id("玩家#12345")
    assert is_valid_bnet_id("Player＃1234")
    assert not is_valid_bnet_id("玩家")
    assert not is_valid_bnet_id("玩家#12")


def test_resolve_explicit_id_wins() -> None:
    target, error = asyncio.run(resolve_target(_Event(), "别人#9999"))
    assert (target, error) == ("别人#9999", None)


def test_resolve_bad_format_reports_error() -> None:
    target, error = asyncio.run(resolve_target(_Event(), "没有井号"))
    assert target is None
    assert error and "格式" in error


def test_resolve_at_without_binding() -> None:
    target, error = asyncio.run(resolve_target(_Event(at="5555"), ""))
    assert target is None
    assert error and "@" in error


def test_resolve_no_binding_hint() -> None:
    target, error = asyncio.run(resolve_target(_Event(), ""))
    assert target is None
    assert error and "绑定" in error


def test_maintenance_blocks_normal_user(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "get_config", lambda key: True if key == "maintenance_lock" else "维护中")
    assert maintenance_message(_Event()) == "维护中"


def test_maintenance_exempts_admin(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "get_config", lambda key: True if key == "maintenance_lock" else "维护中")
    assert maintenance_message(_Event(pm=0)) is None


def test_whitelisted_user_is_privileged(monkeypatch) -> None:
    def _get(key):
        if key == "whitelist_users":
            return ["1001"]
        if key == "whitelist_groups":
            return []
        return False

    monkeypatch.setattr(cfg, "get_config", _get)
    assert user_is_privileged(_Event())
