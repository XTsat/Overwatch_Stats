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
    resolve_at_targets,
    resolve_pair_targets,
    resolve_target,
    send_progress,
    user_is_privileged,
)


class _Event:
    def __init__(self, user_id="1001", group_id="2002", at=None, bot_id="onebot", pm=6, at_list=None, text=""):
        self.user_id = user_id
        self.group_id = group_id
        self.at = at
        self.at_list = list(at_list or [])
        self.text = text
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


# ── 一次 @ 两个人：同玩 / 对比 ─────────────────────────────────────
# ev.at 只是最后一个被 @ 的人，双目标必须读 ev.at_list，否则「@甲 @乙」只会拿到乙。

@pytest.fixture
def bound(monkeypatch):
    """装一张「谁绑了什么」的表，替换掉 autouse 的「一律没绑定」。"""
    table: dict[str, str] = {}

    async def _get(user_id, _bot_id):
        return table.get(str(user_id))

    monkeypatch.setattr(acc_db, "get_current_bnet", _get)
    return table


def test_pair_from_two_ats(bound) -> None:
    bound.update({"5555": "甲#1234", "6666": "乙#5678"})
    ev = _Event(at="6666", at_list=["5555", "6666"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert error is None
    assert players == ["甲#1234", "乙#5678"], "顺序要跟 @ 的先后一致"


def test_pair_explicit_id_first_then_at(bound) -> None:
    bound.update({"5555": "甲#1234"})
    ev = _Event(at="5555", at_list=["5555"])
    players, error = asyncio.run(resolve_pair_targets(ev, ["丙#0001"], usage="u"))
    assert error is None
    assert players == ["丙#0001", "甲#1234"]


def test_pair_single_at_pairs_with_self(bound) -> None:
    """只 @ 一个人时补上自己，与「ow同玩 玩家#1234」的老行为一致。"""
    bound.update({"5555": "甲#1234", "1001": "我#0001"})
    ev = _Event(at="5555", at_list=["5555"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert error is None
    assert players == ["我#0001", "甲#1234"]


def test_pair_reports_which_at_is_unbound(bound) -> None:
    bound.update({"5555": "甲#1234"})
    ev = _Event(at="7777", at_list=["5555", "7777"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert players == []
    assert error and "第 2 个" in error and "绑定" in error


def test_pair_rejects_more_than_two_ats(bound) -> None:
    bound.update({"5555": "甲#1234", "6666": "乙#5678", "7777": "丙#0003"})
    ev = _Event(at="7777", at_list=["5555", "6666", "7777"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert players == []
    assert error and "最多" in error


def test_pair_rejects_explicit_ids_plus_ats(bound) -> None:
    bound.update({"5555": "甲#1234"})
    ev = _Event(at="5555", at_list=["5555"])
    players, error = asyncio.run(resolve_pair_targets(ev, ["A#123", "B#456"], usage="u"))
    assert players == []
    assert error and "二选一" in error


def test_pair_rejects_same_person(bound) -> None:
    bound.update({"5555": "我#0001", "1001": "我#0001"})
    ev = _Event(at="5555", at_list=["5555"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert players == []
    assert error and "同一个人" in error


def test_pair_rejects_two_ats_on_same_account(bound) -> None:
    """两个 @ 挂同一个战网时不能悄悄退化成「自己 + 他」。"""
    bound.update({"5555": "甲#1234", "6666": "甲#1234"})
    ev = _Event(at="6666", at_list=["5555", "6666"])
    players, error = asyncio.run(resolve_pair_targets(ev, [], usage="u"))
    assert players == []
    assert error and "同一个战网账号" in error


def test_pair_needs_two_when_nobody_at(bound) -> None:
    bound.update({"1001": "我#0001"})
    players, error = asyncio.run(resolve_pair_targets(_Event(), [], usage="ow同玩 A#1 B#2"))
    assert players == []
    assert error and "ow同玩 A#1 B#2" in error


def test_single_target_rejects_multiple_ats(bound) -> None:
    bound.update({"5555": "甲#1234", "6666": "乙#5678"})
    ev = _Event(at="6666", at_list=["5555", "6666"])
    target, error = asyncio.run(resolve_target(ev, ""))
    assert target is None
    assert error and "只能 @ 一个人" in error


def test_duplicate_ats_count_once(bound) -> None:
    bound.update({"5555": "甲#1234"})
    ev = _Event(at="5555", at_list=["5555", "5555"])
    target, error = asyncio.run(resolve_target(ev, ""))
    assert (target, error) == ("甲#1234", None)


def test_at_targets_accepts_bare_at_without_at_list(bound) -> None:
    """有的适配器只给 ev.at：不能因为 at_list 空就解析不出人。"""
    bound.update({"5555": "甲#1234"})
    targets, error = asyncio.run(resolve_at_targets(_Event(at="5555")))
    assert (targets, error) == (["甲#1234"], None)


def test_sameplay_payload_uses_two_at_players(bound, monkeypatch) -> None:
    from owstats.commands import players as cmd

    bound.update({"5555": "甲#1234", "6666": "乙#5678"})
    calls: dict[str, object] = {}

    async def _render(_bot, _ev, endpoint, payload, **_kwargs):
        calls["endpoint"] = endpoint
        calls["payload"] = payload
        return True

    monkeypatch.setattr(cmd, "render", _render)
    ev = _Event(at="6666", at_list=["5555", "6666"])
    asyncio.run(cmd.ow_sameplay(_Bot(), ev))
    assert calls["endpoint"] == "/dashen-sameplay/image"
    assert calls["payload"] == {"player1_bnet_id": "甲#1234", "player2_bnet_id": "乙#5678"}


def test_compare_accepts_two_ats_with_hero(bound, monkeypatch) -> None:
    from owstats.commands import info as cmd

    bound.update({"5555": "甲#1234", "6666": "乙#5678"})
    calls: dict[str, object] = {}

    async def _render(_bot, _ev, endpoint, payload, **_kwargs):
        calls["endpoint"] = endpoint
        calls["payload"] = payload
        return True

    monkeypatch.setattr(cmd, "render", _render)
    ev = _Event(at="6666", at_list=["5555", "6666"], text="猎空")
    asyncio.run(cmd.ow_hero_compare(_Bot(), ev))
    payload = calls["payload"]
    assert calls["endpoint"] == "/dashen-hero-compare/image"
    assert payload["player1"] == "甲#1234"
    assert payload["player2"] == "乙#5678"
    assert payload["hero"] == "猎空"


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
