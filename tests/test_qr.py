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
