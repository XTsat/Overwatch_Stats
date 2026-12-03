"""``ow赛季`` 的归属逻辑：只用**当前账号**的凭据。

账号 = 战网 + 挂在它上面的大神凭据，所以「切账号」等于「切赛季」。
这条测试锁住用户报过的 bug：以前取全局配置/第一条凭据，不管谁问都查同一个人。
"""

from __future__ import annotations

import asyncio

import pytest

from owstats import accounts
from owstats.commands import summary


class _Ev:
    def __init__(self, user_id="1001", bot_id="onebot", text="", group_id="", at=None):
        self.user_id = user_id
        self.bot_id = bot_id
        self.text = text
        self.group_id = group_id
        self.at = at
        self.user_pm = 6
        self.bot_self_id = ""


class _Bot:
    async def send(self, *args, **kwargs):
        return None


@pytest.fixture()
def _capture(monkeypatch):
    """拦掉真实发送与出图，只记录 render 收到的 payload。"""
    texts: list[str] = []
    rendered: list[tuple] = []

    async def _fake_send_text(bot, ev, text):
        texts.append(text)

    async def _fake_render(bot, ev, endpoint, payload, **kwargs):
        rendered.append((endpoint, payload))
        return True

    monkeypatch.setattr(summary, "send_text", _fake_send_text)
    monkeypatch.setattr(summary, "render", _fake_render)
    monkeypatch.setattr(summary, "maintenance_message", lambda ev: None)
    return texts, rendered


def _patch_accounts(monkeypatch, by_user: dict[str, accounts.Account], all_items=None):
    async def _current(user_id, bot_id):
        return by_user.get(str(user_id))

    async def _list(user_id, bot_id):
        return list(all_items or by_user.values())

    monkeypatch.setattr(summary.acc_db, "get_current", _current, raising=False)
    monkeypatch.setattr(summary.acc_db, "list_accounts", _list, raising=False)


def _run(ev):
    asyncio.run(summary.ow_season(_Bot(), ev))


def test_no_account_hints_binding(monkeypatch, _capture) -> None:
    texts, rendered = _capture
    _patch_accounts(monkeypatch, {})

    _run(_Ev())
    assert rendered == []
    assert texts and "ow绑定" in texts[0]


def test_account_without_bnet(monkeypatch, _capture) -> None:
    texts, rendered = _capture
    _patch_accounts(monkeypatch, {"1001": accounts.Account("1001", "onebot", bnet_id="", role_id=111, token="T")})

    _run(_Ev())
    assert rendered == []
    assert "还没绑定战网" in texts[0]


def test_account_without_credential_suggests_switch(monkeypatch, _capture) -> None:
    texts, rendered = _capture
    current = accounts.Account("1001", "onebot", bnet_id="甲#1234", is_default=True)
    other = accounts.Account("1001", "onebot", bnet_id="乙#5678", role_id=222, token="T")
    _patch_accounts(monkeypatch, {"1001": current}, all_items=[current, other])

    _run(_Ev())
    assert rendered == []
    assert "ow扫码" in texts[0] and "ow账号 2" in texts[0]


def test_account_without_token(monkeypatch, _capture) -> None:
    texts, rendered = _capture
    _patch_accounts(monkeypatch, {"1001": accounts.Account("1001", "onebot", bnet_id="甲#1234", role_id=111)})

    _run(_Ev())
    assert rendered == []
    assert "111" in texts[0] and "token" in texts[0]


def test_each_user_uses_own_account(monkeypatch, _capture) -> None:
    """两个用户各自登录，各自查自己的 role_id —— 这是修复的核心。"""
    _texts, rendered = _capture
    _patch_accounts(
        monkeypatch,
        {
            "1001": accounts.Account("1001", "onebot", bnet_id="甲#1234", role_id=111, token="TOKEN-A", is_default=True),
            "1002": accounts.Account("1002", "onebot", bnet_id="乙#5678", role_id=222, token="TOKEN-B", is_default=True),
        },
    )

    _run(_Ev(user_id="1001"))
    _run(_Ev(user_id="1002"))

    assert [payload["role_id"] for _endpoint, payload in rendered] == [111, 222]
    assert [payload["token"] for _endpoint, payload in rendered] == ["TOKEN-A", "TOKEN-B"]
    assert all(endpoint == "/dashen-summary/season/image" for endpoint, _p in rendered)


def test_season_argument_passed(monkeypatch, _capture) -> None:
    _texts, rendered = _capture
    _patch_accounts(
        monkeypatch,
        {"1001": accounts.Account("1001", "onebot", bnet_id="甲#1234", role_id=111, token="T")},
    )

    _run(_Ev(text="23"))
    assert rendered[0][1] == {"token": "T", "role_id": 111, "season": 23}
