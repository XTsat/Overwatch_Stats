"""网页一键登录的会话与提交逻辑测试。"""

from __future__ import annotations

import asyncio

import pytest

from owstats import config as cfg
from owstats.web import login


class _Request:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_sessions(monkeypatch):
    login._sessions.clear()
    written: dict[str, object] = {}
    monkeypatch.setattr(cfg.CONFIG, "set_config", lambda key, value: written.__setitem__(key, value) or True)
    monkeypatch.setattr(cfg, "get_config", lambda key: [] if key == "dashen_accounts" else None)
    yield written
    login._sessions.clear()


def test_page_ok_for_fresh_token() -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_page(token))
    assert resp.status_code == 200
    assert token in resp.body.decode()


def test_page_gone_for_unknown_token() -> None:
    assert asyncio.run(login.ow_login_page("nope")).status_code == 410


def test_submit_writes_account(_reset_sessions) -> None:
    token = login.create_session("1001")
    resp = asyncio.run(login.ow_login_submit(_Request({"auth": token, "role_id": 42, "token": "T"})))
    assert resp.status_code == 200
    accounts = _reset_sessions["dashen_accounts"]
    assert accounts == [{"role_id": 42, "token": "T", "note": "网页登录"}]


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


def test_accounts_roundtrip_through_gsconfig_wrapper(monkeypatch) -> None:
    """可重复组读回来是 {字段名: GsConfig 对象}，读写都必须能抹平。

    否则会出现「登录成功、配置也写进去了，但查询时仍然说没配置账号」。
    """
    from owstats import config as cfg

    class _Leaf:
        def __init__(self, data):
            self.data = data

    stored = {}

    def _set(key, value):
        # 模拟 GsCore：写回时按 template 重新包成 GsConfig 对象
        if key == "dashen_accounts":
            stored[key] = [
                {"role_id": _Leaf(int(a["role_id"])), "token": _Leaf(a["token"]), "note": _Leaf(a.get("note", ""))}
                for a in value
            ]
        return True

    monkeypatch.setattr(cfg.CONFIG, "set_config", _set)
    monkeypatch.setattr(
        cfg,
        "get_config",
        lambda key: stored.get(key, "") if key == "dashen_accounts" else (stored.get(key) or ([] if key == "dashen_accounts" else "")),
    )

    assert cfg.get_dashen_accounts() == []

    cfg.save_dashen_account(123, "TOKEN", note="扫码登录")
    assert cfg.has_dashen_accounts() is True
    assert cfg.get_dashen_accounts() == [
        {"role_id": 123, "token": "TOKEN", "note": "扫码登录", "has_token": True}
    ]

    # 同 role_id 再写一次应覆盖而不是追加
    cfg.save_dashen_account(123, "TOKEN2", note="网页登录")
    accounts = cfg.get_dashen_accounts()
    assert len(accounts) == 1
    assert accounts[0]["token"] == "TOKEN2"
    assert accounts[0]["note"] == "网页登录"


def test_console_script_tries_multiple_role_endpoints() -> None:
    """role_id 识别不能只赌一个接口：不同账号/版本命中的端点不一样。

    已知至少有 3 个候选：payms 的 accounts、pay-api 的 role_list、inf 的绑定列表。
    """
    script = _console_script()
    assert "payms.ds.163.com/v1/plutusuinfo/blizzard/accounts" in script
    assert "pay-api.ds.163.com/api/self-charge/role_list" in script
    assert "getRoleBindingListByAppKey" in script
    # 失败要能说清试过什么，而不是一句「没识别到」
    assert "tried" in script


def test_console_script_uses_deep_traversal_not_single_field() -> None:
    """响应结构因账号而异，必须深度遍历找 role_id，而不是只读某个固定字段。"""
    script = _console_script()
    assert "pickId" in script
    assert "ID_KEYS" in script
    # 常见字段名都要覆盖
    for key in ("role_id", "roleId", "bind_role_id", "account"):
        assert key in script


def test_console_script_has_localstorage_and_dom_fallback() -> None:
    """接口全失败时还有两级兜底：本地缓存、页面链接。"""
    script = _console_script()
    assert "localStorage" in script
    assert "_bn_role_list" in script
    assert "location.href" in script


def test_qr_resolve_script_uses_recharge_center_apis() -> None:
    """扫码流程登录后跳到充值中心，用它的接口识别 role_id。

    cookie 的 domain 是 ``.ds.163.com``，覆盖 pay / pay-api 子域，所以登录态可用。
    """
    from owstats.web import qr_login

    js = qr_login._RESOLVE_ROLE_ID_JS
    assert "pay-api.ds.163.com/api/self-charge/role_list" in js
    assert "payms.ds.163.com" in js
    assert "pickAll" in js
    assert qr_login._PAY_HOME.startswith("https://pay.ds.163.com")


def test_qr_resolve_ignores_act_role_id() -> None:
    """不能匹配 actRoleId —— 那是充值中心的推广链接参数，未登录也有。

    真实踩过：未登录时从页面里读到 actRoleId=30701125，会被误当成用户 role_id。
    """
    from owstats.web import qr_login

    js = qr_login._RESOLVE_ROLE_ID_JS
    # 正则里不能出现 actRoleId 这个捕获分支（注释里提到可以）
    code = "\n".join(line for line in js.splitlines() if not line.strip().startswith("//"))
    assert "actRoleId=" not in code


def test_role_id_saved_without_token(monkeypatch) -> None:
    """网页端拿不到 token 是已知限制，但 role_id 识别到了就该留下来。

    否则每次扫码都要重新识别一遍，用户还得再扫一次才能补 token。
    """
    from owstats import config as cfg

    stored: dict = {}

    class _Leaf:
        def __init__(self, data):
            self.data = data

    def _set(key, value):
        if key == "dashen_accounts":
            stored[key] = [
                {"role_id": _Leaf(int(a["role_id"])), "token": _Leaf(a.get("token", "")), "note": _Leaf(a.get("note", ""))}
                for a in value
            ]
        return True

    monkeypatch.setattr(cfg.CONFIG, "set_config", _set)
    monkeypatch.setattr(
        cfg,
        "get_config",
        lambda key: stored.get(key, []) if key == "dashen_accounts" else "",
    )

    assert cfg.save_dashen_account(539396540, "") is True

    # 默认只返回「能查数据」的账号（要求 token）
    assert cfg.get_dashen_accounts() == []
    assert cfg.has_dashen_accounts() is False
    # 但会记住已经识别到 role_id
    assert cfg.has_dashen_role_id() is True
    only_id = cfg.get_dashen_accounts(require_token=False)
    assert only_id == [
        {"role_id": 539396540, "token": "", "note": "扫码识别，待补 token", "has_token": False}
    ]

    # 后来补上 token，不应丢 role_id
    cfg.save_dashen_account(539396540, "REAL_TOKEN", note="App 取的")
    accounts = cfg.get_dashen_accounts()
    assert len(accounts) == 1
    assert accounts[0]["token"] == "REAL_TOKEN"
    assert accounts[0]["has_token"] is True


def test_page_documents_console_script_method() -> None:
    """方式二是「你自己登录 + 控制台脚本带回凭据」，不是插件替你登录。

    名称必须如实：之前叫「手机号登录」会让人误以为插件代填，
    实际是用户在自己浏览器登录后跑脚本。
    """
    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    assert "自己登录后，用控制台脚本带回凭据" in body
    assert "不是插件替你登录" in body
    assert "F12" in body
    # 旧的不准确名称不该再出现
    assert "方式二 · 手机号登录" not in body


def test_console_script_checks_login_before_anything() -> None:
    """未登录时脚本应先给出可读提示，而不是让接口返回 410/825 让人困惑。"""
    script = _console_script()
    assert "GOD_UUID" in script
    assert "还没登录" in script
    # 登录检查必须在签名之前
    assert script.index("还没登录") < script.index("window.sig")


def test_page_has_inline_qr_login() -> None:
    """扫码也要能直接在网页里完成，不用回群里发指令。"""
    token = login.create_session("1001")
    body = asyncio.run(login.ow_login_page(token)).body.decode()
    assert 'id="qr-go"' in body
    assert 'id="qr-img"' in body
    assert "/api/overwatchstats/qr/start" in body
    assert "/api/overwatchstats/qr/status" in body


def test_qr_web_routes_defined() -> None:
    """路由要在模块里有定义（实际注册由 GsCore 加载时完成）。"""
    from owstats.web import qr_login

    src = open(qr_login.__file__, encoding="utf-8").read()
    assert "/api/overwatchstats/qr/start" in src
    assert "/api/overwatchstats/qr/status" in src
    assert "@app.post" in src and "@app.get" in src
