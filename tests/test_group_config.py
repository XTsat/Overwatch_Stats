"""群级配置的单元测试。"""

from __future__ import annotations

import pytest

from owstats.commands import group_config


class _Ev:
    def __init__(self, group_id="2002", user_pm=6):
        self.group_id = group_id
        self.user_pm = user_pm


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(group_config, "GROUP_CONFIG_FILE", tmp_path / "group.json")
    monkeypatch.setattr(group_config, "_cache", None)
    yield
    monkeypatch.setattr(group_config, "_cache", None)


def test_defaults_without_config() -> None:
    assert group_config.get_group_option("2002", "progress") is True
    assert group_config.get_group_option("2002", "at_sender") is False


def test_set_and_read_per_group() -> None:
    group_config.set_group_option("2002", "progress", False)
    assert group_config.get_group_option("2002", "progress") is False
    # 别的群不受影响
    assert group_config.get_group_option("3003", "progress") is True


def test_no_group_id_falls_back_to_default() -> None:
    group_config.set_group_option("2002", "progress", False)
    assert group_config.get_group_option(None, "progress") is True


def test_admin_detection() -> None:
    assert group_config._is_group_admin(_Ev(user_pm=0))
    assert group_config._is_group_admin(_Ev(user_pm=1))
    assert not group_config._is_group_admin(_Ev(user_pm=6))


def test_config_file_is_valid_json() -> None:
    import json

    group_config.set_group_option("2002", "at_sender", True)
    data = json.loads(group_config.GROUP_CONFIG_FILE.read_text(encoding="utf-8"))
    assert data["2002"]["at_sender"] is True
