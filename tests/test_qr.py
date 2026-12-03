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
