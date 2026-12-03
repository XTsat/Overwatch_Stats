"""AI 锐评限次的单元测试。"""

from __future__ import annotations

from datetime import datetime

import pytest

from owstats import ai_limit
from owstats import config as cfg


class _Ev:
    def __init__(self, user_id="1001", bot_id="onebot"):
        self.user_id = user_id
        self.bot_id = bot_id


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_limit, "LIMIT_FILE", tmp_path / "usage.json")
    settings = {
        "ai_review_limit_enabled": True,
        "ai_review_daily_limit": 2,
        "ai_review_reset_hour": 4,
    }
    monkeypatch.setattr(cfg, "get_config", lambda key: settings.get(key))
    yield


def test_allows_up_to_limit_then_blocks() -> None:
    ev = _Ev()
    assert ai_limit.check_and_consume(ev)[0] is True
    assert ai_limit.check_and_consume(ev)[0] is True
    allowed, used, limit = ai_limit.check_and_consume(ev)
    assert allowed is False
    assert (used, limit) == (2, 2)


def test_usage_is_per_user() -> None:
    ev = _Ev()
    ai_limit.check_and_consume(ev)
    ai_limit.check_and_consume(ev)
    assert ai_limit.check_and_consume(ev)[0] is False
    assert ai_limit.check_and_consume(_Ev(user_id="other"))[0] is True


def test_disabled_limit_always_allows(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "get_config", lambda key: False if key == "ai_review_limit_enabled" else 2)
    ev = _Ev()
    for _ in range(5):
        assert ai_limit.check_and_consume(ev)[0] is True


def test_peek_does_not_consume() -> None:
    ev = _Ev()
    assert ai_limit.peek(ev) == (0, 2)
    ai_limit.check_and_consume(ev)
    assert ai_limit.peek(ev) == (1, 2)


def test_zero_limit_means_unlimited(monkeypatch) -> None:
    monkeypatch.setattr(
        cfg,
        "get_config",
        lambda key: True if key == "ai_review_limit_enabled" else (0 if key == "ai_review_daily_limit" else 4),
    )
    assert ai_limit.check_and_consume(_Ev())[0] is True


def test_day_key_rolls_before_reset_hour(monkeypatch) -> None:
    monkeypatch.setattr(
        cfg,
        "get_config",
        lambda key: 4 if key == "ai_review_reset_hour" else True,
    )

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, 2, 0, 0)

    monkeypatch.setattr(ai_limit, "datetime", _FakeDatetime)
    # 凌晨 2 点还没到 4 点重置，算作前一天
    assert ai_limit._today_key() == "2026-12-02"


def test_reset_at_is_in_future() -> None:
    assert ai_limit.reset_at() > datetime.now().timestamp() - 60
