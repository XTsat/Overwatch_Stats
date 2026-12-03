"""``ow账号`` 指令：一行一个账号（战网 + 大神），切换只按账号走。"""

from __future__ import annotations

import asyncio

import pytest

from owstats import accounts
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
def env(fake_table, monkeypatch):
    rows = fake_table(accounts.OverwatchAccount)
    sent: list[str] = []

    async def _send_text(bot, ev, text):
        sent.append(text)

    monkeypatch.setattr(acc, "send_text", _send_text)
    return rows, sent


def _run(text=""):
    asyncio.run(acc.ow_accounts(_Bot(), _Ev(text)))


def _make_two() -> None:
    """甲#1234（有凭据，当前）+ 乙#5678（有凭据）。"""
    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(accounts.add_bnet("1001", "onebot", "乙#5678"))
    asyncio.run(accounts.set_default("1001", "onebot", 2))
    asyncio.run(accounts.save_credential("1001", "onebot", 222, "B"))
    asyncio.run(accounts.set_default("1001", "onebot", 1))


def test_list_shows_account_rows(env) -> None:
    _rows, sent = env
    _make_two()

    _run()
    body = sent[-1]
    assert "甲#1234" in body and "← 当前" in body
    assert "111" in body and "token ✅" in body
    assert "乙#5678" in body and "222" in body


def test_list_marks_missing_credential(env) -> None:
    _rows, sent = env

    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    _run()
    assert "还没登录大神" in sent[-1]


def test_list_shows_unbound_account(env) -> None:
    _rows, sent = env

    asyncio.run(accounts.save_credential("1001", "onebot", 111, "T"))  # 先扫码后绑定
    _run()
    assert "未绑定战网" in sent[-1] and "111" in sent[-1]


def test_empty_state(env) -> None:
    _rows, sent = env

    _run()
    assert "ow绑定" in sent[-1]


def test_switch_moves_current_and_season(env) -> None:
    rows, sent = env
    _make_two()

    _run("2")
    assert [row.is_default for row in rows] == [0, 1]
    assert "乙#5678" in sent[-1]
    current = asyncio.run(accounts.get_current("1001", "onebot"))
    assert current is not None and current.role_id == 222

    # 序号不随切换重排：再切回 1 仍是甲
    _run("1")
    assert [row.is_default for row in rows] == [1, 0]
    assert "甲#1234" in sent[-1]


def test_switch_out_of_range(env) -> None:
    _rows, sent = env

    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    _run("9")
    assert "序号超出范围" in sent[-1]


def test_logout_clears_credential_only(env) -> None:
    rows, sent = env
    _make_two()

    _run("退登 2")
    assert [(row.uid, row.role_id) for row in rows] == [("甲#1234", "111"), ("乙#5678", "")]
    assert "已退出" in sent[-1]


def test_logout_account_without_credential(env) -> None:
    _rows, sent = env

    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    _run("退登 1")
    assert "没有登录过大神" in sent[-1]


def test_delete_removes_whole_account(env) -> None:
    rows, sent = env
    _make_two()

    _run("删 1")
    assert [row.uid for row in rows] == ["乙#5678"]
    assert "已删除账号" in sent[-1]


def test_delete_promotes_next(env) -> None:
    rows, _sent = env
    _make_two()

    _run("删 1")  # 删掉当前账号甲
    assert rows[0].is_default == 1


def test_usage_hints(env) -> None:
    _rows, sent = env

    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    _run("乱写")
    assert "用法" in sent[-1]
