"""账号类 AI 工具：列表只读，切换必须二次确认。"""

from __future__ import annotations

import asyncio

from owstats import accounts
from owstats import ai_tools as tools


class _Ev:
    def __init__(self, user_id: str = "1001", bot_id: str = "onebot") -> None:
        self.user_id = user_id
        self.bot_id = bot_id
        self.group_id = ""
        self.at = None
        self.user_pm = 6


class _Ctx:
    """RunContext 的最小替身：工具只读 ``ctx.deps.ev``。"""

    def __init__(self) -> None:
        self.deps = type("Deps", (), {"ev": _Ev()})()


def _make_two() -> None:
    """甲#1234（有凭据，当前）+ 乙#5678（有凭据）。"""
    asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(accounts.add_bnet("1001", "onebot", "乙#5678"))
    asyncio.run(accounts.set_default("1001", "onebot", 2))
    asyncio.run(accounts.save_credential("1001", "onebot", 222, "B"))
    asyncio.run(accounts.set_default("1001", "onebot", 1))


def _defaults(rows) -> list[int]:
    return [row.is_default for row in rows]


def test_list_is_text_and_marks_current(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)
    _make_two()

    text = asyncio.run(tools.ow_my_accounts(_Ctx()))
    assert "甲#1234" in text and "← 当前" in text
    assert "乙#5678" in text and "role_id 111" in text
    assert "ow账号 删 序号" in text


def test_list_empty_points_to_bind(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)

    text = asyncio.run(tools.ow_my_accounts(_Ctx()))
    assert "ow绑定" in text and "ow扫码" in text


def test_switch_first_call_only_warns(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)
    _make_two()

    text = asyncio.run(tools.ow_switch_account(_Ctx(), 2))
    assert text.startswith("⚠️") and "确认" in text
    assert "乙#5678" in text
    assert _defaults(rows) == [1, 0], "未确认时不能动当前账号"


def test_switch_after_confirm_moves_current(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)
    _make_two()

    text = asyncio.run(tools.ow_switch_account(_Ctx(), 2, confirm=True))
    assert text.startswith("✅") and "乙#5678" in text
    assert _defaults(rows) == [0, 1]


def test_switch_rejects_out_of_range(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)
    _make_two()

    text = asyncio.run(tools.ow_switch_account(_Ctx(), 9, confirm=True))
    assert "序号超出范围" in text
    assert _defaults(rows) == [1, 0]


def test_switch_without_accounts(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)

    text = asyncio.run(tools.ow_switch_account(_Ctx(), 1, confirm=True))
    assert "ow绑定" in text


def test_bind_first_call_only_warns(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    text = asyncio.run(tools.ow_bind_bnet(_Ctx(), "甲#1234"))
    assert text.startswith("⚠️") and "甲#1234" in text
    assert rows == [], "未确认时不能写库"


def test_bind_after_confirm_adds_account(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    text = asyncio.run(tools.ow_bind_bnet(_Ctx(), "甲#1234", confirm=True))
    assert text.startswith("✅") and "甲#1234" in text
    assert [row.uid for row in rows] == ["甲#1234"]
    assert rows[0].is_default == 1


def test_bind_accepts_fullwidth_hash(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    asyncio.run(tools.ow_bind_bnet(_Ctx(), "甲＃1234", confirm=True))
    assert [row.uid for row in rows] == ["甲#1234"]


def test_bind_rejects_bad_id(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    text = asyncio.run(tools.ow_bind_bnet(_Ctx(), "没有数字", confirm=True))
    assert "格式不对" in text
    assert rows == []


def test_bind_duplicate_is_reported(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)
    asyncio.run(tools.ow_bind_bnet(_Ctx(), "甲#1234", confirm=True))

    text = asyncio.run(tools.ow_bind_bnet(_Ctx(), "甲#1234", confirm=True))
    assert "已经绑过" in text
