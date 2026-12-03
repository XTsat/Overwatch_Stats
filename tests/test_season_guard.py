"""``ow赛季`` 的归属逻辑：只能查提问者自己的大神账号。

这条测试锁住用户报的那个 bug：以前从插件配置取 ``accounts[0]``，
多个大神账号时不管谁问都查第一个人的赛季，而且没登录的人也能查。
"""

from __future__ import annotations

import asyncio

import pytest

from owstats import dashen
from owstats.commands import summary


class _Ev:
    """够用的 Event 替身。"""

    def __init__(self, user_id="1001", bot_id="onebot", text="", group_id="", at=None):
        self.user_id = user_id
        self.bot_id = bot_id
        self.text = text
        self.group_id = group_id
        self.at = at
        self.user_pm = 6
        self.bot_self_id = ""


class _Bot:
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, message, **kwargs):
        self.sent.append(str(message))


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


def _run(ev):
    return asyncio.run(summary.ow_season(_Bot(), ev))


def test_season_refuses_when_not_logged_in(monkeypatch, _capture) -> None:
    texts, rendered = _capture

    async def _none(user_id, bot_id):
        return None

    monkeypatch.setattr(dashen, "get_credential", _none)
    _run(_Ev())
    assert rendered == []
    assert texts and "ow扫码" in texts[0]


def test_season_refuses_without_token(monkeypatch, _capture) -> None:
    texts, rendered = _capture

    async def _no_token(user_id, bot_id):
        return dashen.DashenCredential(user_id, bot_id, 123, "")

    monkeypatch.setattr(dashen, "get_credential", _no_token)
    _run(_Ev())
    assert rendered == []
    assert texts and "123" in texts[0] and "token" in texts[0]


def test_season_uses_own_credential(monkeypatch, _capture) -> None:
    """两个用户各自登录，各自查自己的 role_id —— 这是修复的核心。"""
    _texts, rendered = _capture
    store = {
        "1001": dashen.DashenCredential("1001", "onebot", 111, "TOKEN-A"),
        "1002": dashen.DashenCredential("1002", "onebot", 222, "TOKEN-B"),
    }

    async def _get(user_id, bot_id):
        return store.get(user_id)

    monkeypatch.setattr(dashen, "get_credential", _get)

    _run(_Ev(user_id="1001"))
    _run(_Ev(user_id="1002"))

    assert [payload["role_id"] for _endpoint, payload in rendered] == [111, 222]
    assert [payload["token"] for _endpoint, payload in rendered] == ["TOKEN-A", "TOKEN-B"]
    assert all(endpoint == "/dashen-summary/season/image" for endpoint, _p in rendered)


def test_season_passes_season_argument(monkeypatch, _capture) -> None:
    _texts, rendered = _capture

    async def _get(user_id, bot_id):
        return dashen.DashenCredential(user_id, bot_id, 111, "T")

    monkeypatch.setattr(dashen, "get_credential", _get)
    _run(_Ev(text="23"))
    assert rendered[0][1] == {"token": "T", "role_id": 111, "season": 23}
