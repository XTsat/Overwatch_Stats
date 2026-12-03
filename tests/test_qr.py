"""扫码登录的会话与状态机测试（不起浏览器）。"""

from __future__ import annotations

from owstats.web import qr_login


def test_session_snapshot_shape() -> None:
    s = qr_login.QrSession(user_id="1")
    snap = s.snapshot()
    assert set(snap) == {"status", "message", "role_id", "expired"}
    assert snap["status"] == "waiting"


def test_session_not_expired_initially() -> None:
    assert qr_login.QrSession(user_id="1").expired is False


def test_session_expires_after_ttl() -> None:
    s = qr_login.QrSession(user_id="1")
    s.created_at -= qr_login.QR_TTL + 1
    assert s.expired is True


def test_finished_states() -> None:
    s = qr_login.QrSession(user_id="1")
    assert s.finished is False
    for state in ("done", "failed", "expired"):
        s.status = state
        assert s.finished is True


def test_cancel_sets_event() -> None:
    s = qr_login.QrSession(user_id="1")
    assert s._cancel.is_set() is False
    s.cancel()
    assert s._cancel.is_set() is True


def test_login_unavailable_is_exception() -> None:
    assert issubclass(qr_login.LoginUnavailable, Exception)


def test_status_code_sets_are_disjoint() -> None:
    # 等待与失效的判定不能重叠，否则永远等不到或误判失效
    assert qr_login._ST_WAITING.isdisjoint(qr_login._ST_DEAD)
    assert qr_login._ST_OK not in qr_login._ST_WAITING
    assert qr_login._ST_OK not in qr_login._ST_DEAD


def test_token_script_returns_role_id_for_verification() -> None:
    """getReportToken 的响应里有 result.roleId，这是身份的权威来源。

    所以流程不必「先准确识别 ID 再换 token」，可以反过来：
    拿候选 ID 换 token，用响应里的 roleId 复核/纠正。
    """
    from owstats.web import qr_login

    js = qr_login._FETCH_TOKEN_JS
    assert "result || {}" in js
    assert "roleId" in js
    assert "token" in js


def test_resolve_returns_candidates_for_trial() -> None:
    """识别脚本要给出多个候选，供逐个尝试换 token。"""
    from owstats.web import qr_login

    js = qr_login._RESOLVE_ROLE_ID_JS
    assert "candidates" in js
    # 充值中心会把选中角色写进 URL，actRoleId 也是候选之一
    assert "actRoleId" in js


def test_poll_uses_jsonp_not_fetch() -> None:
    """扫码状态轮询必须用 JSONP。

    q.reg.163.com/qrcode/qrcodeauthstatus 只回 JSONP，且不带
    access-control-allow-origin —— 在页面里 fetch 会被 CORS 拦掉，
    表现为 TypeError: Failed to fetch，于是状态永远停在 waiting，
    用户扫码后收不到任何反馈。这是「扫完没提示」的真正根因。
    """
    from owstats.web import qr_login

    js = qr_login._POLL_JS
    assert "createElement(\"script\")" in js or "createElement('script')" in js
    assert "qrcodeauthstatus" in js
    assert "callback=" in js
    # 不能再走 fetch
    assert "fetch(" not in js


def test_poll_js_cleans_up_callback() -> None:
    """JSONP 要清理全局回调与 script 标签，否则长时间轮询会堆积。"""
    from owstats.web import qr_login

    js = qr_login._POLL_JS
    assert "delete window[cb]" in js or "window[cb] = undefined" in js
    assert "removeChild" in js
    # 超时兜底，避免 Promise 永远不 resolve
    assert "TIMEOUT" in js


def test_deep_role_ids_extracts_known_keys() -> None:
    """网络监听靠它从真实响应里取 role_id，必须认得出各种字段名。"""
    from owstats.web.qr_login import _deep_role_ids

    assert _deep_role_ids({"result": {"accounts": [{"account": "12345678"}]}}) == [12345678]
    assert _deep_role_ids({"data": [{"role_id": 87654321}]}) == [87654321]
    assert _deep_role_ids({"result": {"bind_role_id": "11112222"}}) == [11112222]
    assert _deep_role_ids({"result": [{"appRoleDto": {"roleId": "33334444"}}]}) == [33334444]


def test_deep_role_ids_ignores_short_and_non_numeric() -> None:
    """时间戳、数量、短数字都不能被当成 role_id。"""
    from owstats.web.qr_login import _deep_role_ids

    assert _deep_role_ids({"roleId": 1}) == []            # 太短
    assert _deep_role_ids({"roleId": "abc"}) == []         # 非数字
    assert _deep_role_ids({"count": 123456, "time": 1796289567}) == []  # 键名不匹配
    assert _deep_role_ids({"roleId": True}) == []          # 布尔不是 ID


def test_only_token_verified_id_is_accepted() -> None:
    """错误 ID 必须被上游拒绝，只有换出 token 的 ID 才写进配置。

    这保证「猜来的 ID」（如页面里的推广 actRoleId）不会污染用户配置。
    """
    import inspect

    from owstats.web import qr_login

    # 这段逻辑现在在 resolve_and_fetch_token 里（扫码与密码登录共用）
    src = inspect.getsource(qr_login.resolve_and_fetch_token)
    # 先换 token，拿到 token 后才认这个 role_id
    assert "got_token" in src
    assert src.index("if not got_token") < src.index("confirmed_id = int(")


def test_scan_states_are_distinct() -> None:
    """未扫码(408) 与 已扫码待确认(400) 必须分开。

    之前两者都归为「等待中」，用户永远收不到「有人扫码了」的中间态提示。
    """
    from owstats.web import qr_login

    assert "408" in qr_login._ST_NOT_SCANNED
    assert "400" in qr_login._ST_SCANNED
    assert not (qr_login._ST_NOT_SCANNED & qr_login._ST_SCANNED)
    assert qr_login._ST_OK == "200"
    assert "404" in qr_login._ST_DEAD


def test_token_script_fails_fast_without_login_cookie() -> None:
    """没登录时 GL-Uid 为空，上游只会回「签名无效」，容易把人误导到签名上。

    脚本应先自查 GOD_UUID，给出 NOT_LOGGED_IN 这种可读原因。
    """
    from owstats.web import qr_login

    js = qr_login._FETCH_TOKEN_JS
    assert "NOT_LOGGED_IN" in js
    assert "GOD_UUID" in js
    # 自查必须在调用 sig 之前
    assert js.index("GOD_UUID") < js.index("window.sig")


def test_wait_login_script_polls_cookie() -> None:
    """扫码确认后 cookie 不是立刻写入，要主动等而不是固定 sleep。"""
    from owstats.web import qr_login

    js = qr_login._WAIT_LOGIN_JS
    assert "GOD_UUID" in js
    assert "setTimeout" in js or "await" in js


def test_resolve_uses_role_binding_endpoint() -> None:
    """充值中心「福利金关联角色」页（channel-role-binding/bn）登录后会自己
    请求 channel-role-binding/query，这是守望先锋真实角色最可靠的来源。"""
    from owstats.web import qr_login

    js = qr_login._RESOLVE_ROLE_ID_JS
    assert "channel-role-binding/query" in js
    # 守望先锋在充值中心是 ld5（bn 只是战报接口的 appKey，不能混用）
    assert qr_login._PAY_BIND_PAGE.endswith("/channel-role-binding/ld5")


def test_recharge_center_uses_ld5_not_bn() -> None:
    """查角色列表必须用 ld5；拿 token 才用 bn。

    这两个编号是两个体系：充值中心按游戏编号（守望先锋=ld5），
    战报按 appKey（=bn）。之前全用 bn 查角色，所以一直拿不到真实角色。
    """
    from owstats.web import qr_login

    js = qr_login._RESOLVE_ROLE_ID_JS
    assert "ld5" in js
    # token 脚本里 appKey 仍是 bn
    assert "appKey: 'bn'" in qr_login._FETCH_TOKEN_JS


def test_token_fetch_runs_on_ds_origin() -> None:
    """window.sig 只存在于 ds.163.com；在 pay 页面调用会 ReferenceError。

    之前识别角色跳到了 pay.ds.163.com，换 token 仍在那个页面跑，
    结果 evaluate 全部抛异常 → 上游「无响应」。必须回到 DS_HOME 再换 token。
    """
    import inspect

    from owstats.web import qr_login

    body = inspect.getsource(qr_login.resolve_and_fetch_token)
    # 换 token 循环之前必须回到 DS_HOME 并确认 sig 可用
    assert "page.goto(DS_HOME" in body
    assert "typeof window.sig" in body
    # DS_HOME 就是 ds.163.com 根路径
    assert qr_login.DS_HOME == "https://ds.163.com/"


def test_browser_uses_stealth_against_headless_detection() -> None:
    """大神接口对无头浏览器的签名返回 825「签名无效」。

    已实测：同样的代码，有头浏览器能拿到 token，无头恒失败。
    所以必须给浏览器打反检测补丁，否则 token 永远换不到。
    """
    from owstats.web import qr_login

    assert "webdriver" in qr_login._STEALTH_JS
    src = open(qr_login.__file__, encoding="utf-8").read()
    assert "add_init_script(_STEALTH_JS)" in src
    assert "AutomationControlled" in src


def test_pwd_login_reveals_hidden_tab() -> None:
    """网易把密码登录 tab（a.tab0）默认设成隐藏 0×0，直接点会一直超时。

    必须先用 JS 把它显示出来再 force 点击，否则永远拿不到密码表单。
    """
    from owstats.web import pwd_login

    src = open(pwd_login.__file__, encoding="utf-8").read()
    assert "a.tab0" in src
    assert "force=True" in src
    assert "visibility = 'visible'" in src


def test_pwd_login_fills_only_visible_inputs() -> None:
    """页面上同时存在短信/邮箱/密码三套表单，只能填可见的那套。"""
    from owstats.web import pwd_login

    src = open(pwd_login.__file__, encoding="utf-8").read()
    assert "offsetParent !== null" in src
    # 凭据不落盘、不写日志
    assert "不落盘" in src or "不写日志" in src


def test_login_browser_uses_persistent_profile() -> None:
    """登录浏览器要用持久化配置，而不是每次全新临时实例。

    每次全新实例的指纹和 cookie 都变，风控会当成陌生设备，更容易弹验证码。
    复用同一 user-data-dir 让浏览器看起来是「同一台设备」——这是降低
    验证码出现概率的合规做法（真弹出来仍然需要人工过）。
    """
    from owstats.web import pwd_login, qr_login

    for mod in (qr_login, pwd_login):
        src = open(mod.__file__, encoding="utf-8").read()
        assert "launch_persistent_context" in src
        assert "profile_dir()" in src
        assert "browser.close()" not in src

    path = qr_login.profile_dir()
    assert path.exists()
    assert path.name == "browser_profile"


def test_qr_command_takes_no_role_id_argument() -> None:
    """扫码已能自动识别 role_id，手动指定参数没有存在意义，已移除。

    保留它反而让人以为「必须知道 role_id 才能扫码」。
    """
    from owstats.commands import qr

    src = open(qr.__file__, encoding="utf-8").read()
    assert "[role_id]" not in src
    assert "ow扫码 <role_id>" not in src
    # 调用 start() 时不再传 role_id
    assert "qr_login.start, str(ev.user_id))" in src
