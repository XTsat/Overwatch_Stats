"""上下文工具测试：战网 ID 校验、目标解析优先级、维护拦截。"""

from __future__ import annotations

import asyncio

import pytest

from owstats import accounts as acc_db
from owstats import config as cfg
from owstats.context import (
    is_valid_bnet_id,
    maintenance_message,
    mode_filter_message,
    resolve_target,
    send_progress,
    user_is_privileged,
)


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


class _Bot:
    """记录 bot.send 的桩：只关心「发了什么」，不关心发送链路。"""

    def __init__(self) -> None:
        self.sent: list[object] = []

    async def send(self, message, **kwargs):
        self.sent.append(message)


def test_progress_default_style_is_none() -> None:
    """默认不提示：GsCore 发不了贴表情，所以默认不发中间消息。

    测试环境把 ``GsStrConfig`` 桩成万能对象，读不到 ``.data``，所以直接解析
    ``config.py`` 的源码拿默认值——这条断言防的是「默认值被改回 emoji」。
    """
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parent.parent / "owstats" / "config.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    default = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "progress_style":
                    default = value.args[2].value
    assert default == "none"


def test_send_progress_missing_config_sends_nothing(monkeypatch) -> None:
    """配置项缺失/为空时按 none 处理，不因为读不到配置就刷屏。"""
    from owstats.commands import group_config

    monkeypatch.setattr(cfg, "get_config", lambda key: None)
    monkeypatch.setattr(group_config, "get_group_option", lambda _gid, _key: True)
    bot = _Bot()
    asyncio.run(send_progress(bot, _Event(), "正在出图"))
    assert bot.sent == []


def test_send_progress_none_sends_nothing(monkeypatch) -> None:
    from owstats.commands import group_config

    monkeypatch.setattr(cfg, "get_config", lambda key: "none")
    monkeypatch.setattr(group_config, "get_group_option", lambda _gid, _key: True)
    bot = _Bot()
    asyncio.run(send_progress(bot, _Event(), "正在出图"))
    assert bot.sent == []


def test_send_progress_text_sends_plain_text(monkeypatch) -> None:
    from owstats.commands import group_config

    monkeypatch.setattr(cfg, "get_config", lambda key: "text")
    monkeypatch.setattr(group_config, "get_group_option", lambda _gid, _key: True)
    bot = _Bot()
    asyncio.run(send_progress(bot, _Event(), "正在出图"))
    assert bot.sent == ["正在出图"]


def test_send_progress_respects_group_switch(monkeypatch) -> None:
    from owstats.commands import group_config

    monkeypatch.setattr(cfg, "get_config", lambda key: "emoji")
    monkeypatch.setattr(group_config, "get_group_option", lambda _gid, _key: False)
    bot = _Bot()
    asyncio.run(send_progress(bot, _Event(), "正在出图"))
    assert bot.sent == []


# ── 模式关键词拦截 ────────────────────────────────────────────────
# 今日/昨日/本周/赛季/对局/单局 的后端接口没有 game_mode 参数，
# 「竞技」不含 # 会被当成非法战网 ID 丢掉，用户拿到全模式混算的图却以为筛过了。

def _mode_ev(text: str) -> _Event:
    ev = _Event()
    ev.text = text
    return ev


@pytest.mark.parametrize("text", ["竞技", "快速", " 竞技 "])
def test_mode_filter_blocks_known_keywords(text: str) -> None:
    message = mode_filter_message(_mode_ev(text), "今日总结", "混算")
    assert message is not None
    assert "不支持按模式筛选" in message
    assert "ow数据 竞技" in message


def test_mode_filter_accepts_english_keywords() -> None:
    assert mode_filter_message(_mode_ev("competitive"), "本周总结", "混算") is not None
    assert mode_filter_message(_mode_ev("QUICK"), "本周总结", "混算") is not None


def test_mode_filter_passes_plain_query() -> None:
    """没有模式关键词时照常放行（含战网 ID 与英雄名）。"""
    assert mode_filter_message(_mode_ev(""), "今日总结", "混算") is None
    assert mode_filter_message(_mode_ev("玩家A#1234"), "今日总结", "混算") is None
    assert mode_filter_message(_mode_ev("源氏 3"), "单局", "混算") is None


def test_mode_filter_does_not_block_other_words() -> None:
    """只认整词：昵称里带「竞技」不该被拦。"""
    assert mode_filter_message(_mode_ev("竞技场之王#1234"), "今日总结", "混算") is None
