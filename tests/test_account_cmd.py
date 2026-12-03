"""``ow账号`` 指令：列账号、切当前账号、退出某条大神登录。

用内存表跑真实实现（不是纯 mock），确保「列表里的序号」和「切换用的序号」是同一套。
"""

from __future__ import annotations

import asyncio

import pytest

from owstats import binding, dashen
from owstats.commands import account as acc


class _Ev:
    def __init__(self, text="", user_id="1001", bot_id="onebot"):
        self.text = text
        self.user_id = user_id
        self.bot_id = bot_id
        self.group_id = ""
        self.at = None
        self.user_pm = 6
        self.bot_self_id = ""


class _Bot:
    async def send(self, *args, **kwargs):
        return None


@pytest.fixture()
def tables(fake_table, monkeypatch):
    """真实 binding/dashen 实现 + 内存表；只拦 send_text 收集回复。"""
    bnet_rows = fake_table(binding.OverwatchBind)
    cred_rows = fake_table(dashen.OverwatchDashen)
    sent: list[str] = []

    async def _send_text(bot, ev, text):
        sent.append(text)

    monkeypatch.setattr(acc, "send_text", _send_text)
    return bnet_rows, cred_rows, sent


def _run(text=""):
    asyncio.run(acc.ow_accounts(_Bot(), _Ev(text)))


def test_list_shows_both_sides(tables) -> None:
    _bnet, _cred, sent = tables

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(dashen.save_credential("1001", "onebot", 111, "T"))

    _run()
    body = sent[-1]
    assert "甲#1234" in body and "当前" in body
    assert "111" in body and "token ✅" in body


def test_empty_state_hints_binding(tables) -> None:
    _bnet, _cred, sent = tables

    _run()
    assert "ow绑定" in sent[-1]


def test_switch_moves_both_tables(tables) -> None:
    bnet_rows, cred_rows, sent = tables

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678"))
    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1001", "onebot", 222, "B"))

    _run("2")

    assert [row.is_default for row in bnet_rows] == [0, 1]
    assert [row.is_default for row in cred_rows] == [0, 1]
    assert "乙#5678" in sent[-1] and "222" in sent[-1]


def test_switch_out_of_range(tables) -> None:
    _bnet, _cred, sent = tables

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    _run("9")
    assert "序号超出范围" in sent[-1]


def test_switch_only_one_side_exists(tables) -> None:
    """只绑了两个战网、只有一个大神凭据时，切到 2 只切战网，并说明情况。"""
    _bnet, _cred, sent = tables

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678"))
    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))

    _run("2")
    assert "战网【乙#5678】" in sent[-1]
    assert "大神凭据没有第 2 个" in sent[-1]


def test_logout_removes_one_credential(tables) -> None:
    _bnet, cred_rows, sent = tables

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1001", "onebot", 222, "B"))

    _run("退登 1")
    assert [row.uid for row in cred_rows] == ["222"]
    assert "已退出" in sent[-1]


def test_logout_requires_index_with_reason(tables) -> None:
    _bnet, _cred, sent = tables

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    _run("退登")
    assert "ow账号 退登 序号" in sent[-1]


def test_bad_argument_hints_usage(tables) -> None:
    _bnet, _cred, sent = tables

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    _run("乱写")
    assert "用法" in sent[-1]
