"""网页一键登录的会话与提交逻辑测试。"""

from __future__ import annotations

import asyncio

import pytest

from owstats.web import login


class _Request:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_sessions(monkeypatch):
    """凭据现在写进数据库（一人一条），这里把落库函数换成记录器。"""
    from owstats import accounts, pool

    login._sessions.clear()
    saved: list[tuple] = []

    async def _fake_persist(user_id, bot_id, role_id, token="", note=""):
        saved.append((user_id, bot_id, role_id, token, note))
        return accounts.LoginSave(created=True, bnet_id="甲#1234")

    monkeypatch.setattr(pool, "persist_login", _fake_persist)
    yield saved
    login._sessions.clear()


def test_page_ok_for_fresh_token() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_page(token))
    assert resp.status_code == 200
    assert token in resp.body.decode()


def test_page_gone_for_unknown_token() -> None:
    assert asyncio.run(login.ow_login_page("nope")).status_code == 410


def test_submit_writes_account_to_requester(_reset_sessions) -> None:
    """凭据必须落到**发起人**名下（user_id + bot_id），而不是全局一份。"""
    token = login.create_session("1001", "onebot")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    assert resp.status_code == 200
    assert _reset_sessions == [("1001", "onebot", 42, "T", "网页登录")]


def test_submit_is_one_shot(_reset_sessions) -> None:
    token = login.create_session("1001")
    first = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    second = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    assert first.status_code == 200
    assert second.status_code == 410


def test_submit_rejects_bad_role_id() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": "abc", "token": "T"})))
    assert resp.status_code == 400


def test_submit_rejects_empty_token() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 1, "token": "  "})))
    assert resp.status_code == 400


def test_expired_session_is_gone() -> None:
    token = login.create_session("1001")
    login._sessions[token].created_at -= login._ttl() + 1
    assert asyncio.run(login.ow_login_page(token)).status_code == 410


def _status_body(token: str) -> dict:
    import json

    resp = asyncio.run(login.ow_login_status(auth=token))
    return json.loads(resp.body)


def test_status_reports_waiting_then_done(_reset_sessions) -> None:
    token = login.create_session("1001")
    assert _status_body(token) == {"ok": False, "message": "等待中"}

    asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    done = _status_body(token)
    assert done["ok"] is True
    assert "42" in done["message"]


def test_status_unknown_token_is_not_ok() -> None:
    assert _status_body("nope")["ok"] is False


def test_page_gives_console_script_instead_of_running_sig_inline() -> None:
    """登录页不能在本页直接调 window.sig —— 那个模块只在 ds.163.com 存在。

    正确形态：页面里给出「去大神控制台粘贴」的脚本文本（HTML 转义后放进 <pre>），
    并引导用户先打开 ds.163.com。旧版正是直接在本页调用，才报
    ``Cannot read properties of undefined (reading 'default')``。
    """
    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    assert "ds.163.com" in body
    assert "复制脚本" in body
    # 脚本文本放在 <pre> 里（不是可执行的 <script>），页面自身不会跑它
    assert '<pre id="script">' in body
    assert "window.sig" in body
    # 页面自己的 <script> 里不应出现 window.sig（那是粘贴到大神控制台才跑的内容）
    inline = body.split("<script>")[1]
    assert "window.sig" not in inline


def _console_script() -> str:
    import html
    import re

    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    return html.unescape(re.search(r'<pre id="script">(.*?)</pre>', body, re.S).group(1))


def test_console_script_does_not_post_to_relative_url() -> None:
    """脚本在大神控制台跑，相对路径会解析到 ds.163.com 上，必然 404。

    而且 https 页面 POST 到 http 插件属于混合内容，浏览器会直接拦。
    所以脚本只输出结果，回填交给插件自己的页面。
    """
    script = _console_script()
    assert "fetch(SUBMIT" not in script
    assert "/api/overwatchstats/login/submit" not in script
    # 结果要能被复制走
    assert "navigator.clipboard.writeText" in script
    assert "JSON.stringify({ role_id" in script


def test_console_script_does_not_touch_page_dom() -> None:
    """脚本跑在 ds.163.com 上，那里没有我们的元素，不能 getElementById('ow-out')。"""
    script = _console_script()
    assert "ow-out" not in script
    assert "getElementById" not in script


def test_page_has_paste_back_box() -> None:
    """页面要提供粘贴框与同源提交按钮，作为回填通道。"""
    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    assert 'id="payload"' in body
    assert 'id="submit"' in body
    # 提交走同源相对路径（页面自己就在插件域名下，不存在跨域/混合内容）
    assert "fetch('/api/overwatchstats/login/submit'" in body


def test_page_clipboard_fallback_for_insecure_origin() -> None:
    """http:// 内网地址下 navigator.clipboard 是 undefined，必须有选中兜底。"""
    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    assert "window.isSecureContext" in body
    assert "selectNode" in body
    assert "Ctrl+C" in body


def test_core_config_reads_plain_value_not_dot_data(monkeypatch) -> None:
    """Core 的 ``get_config`` 直接返回值，不是带 ``.data`` 的对象。

    旧代码写成 ``core_config.get_config("PORT").data`` 会抛 AttributeError，
    被 except 吞掉后静默退回 8080，导致登录链接永远指向错误端口。
    """
    import types

    from owstats.commands import login as cmd

    class _Core:
        def get_config(self, key):
            return {"HOST": "0.0.0.0", "PORT": "8765"}[key]

    fake = types.ModuleType("gsuid_core.config")
    fake.core_config = _Core()
    monkeypatch.setitem(__import__("sys").modules, "gsuid_core.config", fake)

    assert cmd._core_value("PORT", 8080) == "8765"
    assert cmd._core_value("HOST", "127.0.0.1") == "0.0.0.0"


def test_core_config_supports_object_with_data(monkeypatch) -> None:
    """也兼容返回带 ``.data`` 的旧形态，避免不同 GsCore 版本互相打架。"""
    import types

    from owstats.commands import login as cmd

    class _Item:
        data = "9001"

    class _Core:
        def get_config(self, key):
            return _Item()

    fake = types.ModuleType("gsuid_core.config")
    fake.core_config = _Core()
    monkeypatch.setitem(__import__("sys").modules, "gsuid_core.config", fake)

    assert cmd._core_value("PORT", 8080) == "9001"


def test_public_base_prefers_configured_login_url(monkeypatch) -> None:
    import asyncio

    from owstats.commands import login as cmd

    monkeypatch.setattr(
        "owstats.config.get_config",
        lambda key: "https://ow.example.com/" if key == "login_url" else "",
    )
    assert asyncio.run(cmd.public_base()) == "https://ow.example.com"
