"""后端 ``config.py`` 生成器：账号名必须唯一。

Overstats 启动时用 ``config/loader.py::_normalize_accounts`` 校验账号池，
遇到重复 name 直接 ``ValueError`` 退出——进程起不来，插件只能继续用占位账号服务，
用户侧所有查询都会返回「没有对局」。这里守住生成侧的这条不变式。
"""

from __future__ import annotations

import ast

import pytest

from owstats.deploy import config_writer


def _names(literal: str) -> list[str]:
    return [account["name"] for account in ast.literal_eval(literal)]


def test_duplicate_names_get_role_id_suffix() -> None:
    text = config_writer._format_accounts(
        [
            {"name": "迁移自旧配置", "role_id": 111, "token": "A"},
            {"name": "迁移自旧配置", "role_id": 222, "token": "B"},
        ]
    )
    assert _names(text) == ["迁移自旧配置", "迁移自旧配置-222"]


@pytest.mark.parametrize("count", [2, 3, 5])
def test_names_stay_unique_for_many_same_notes(count: int) -> None:
    """多人同备注（迁移来的旧记录就是这样）也不能生成重名账号。"""
    accounts = [{"name": "迁移自旧配置", "role_id": 100 + i, "token": "T"} for i in range(count)]
    names = _names(config_writer._format_accounts(accounts))
    assert len(set(names)) == len(names) == count


def test_unique_names_are_left_alone() -> None:
    text = config_writer._format_accounts(
        [
            {"name": "我", "role_id": 111, "token": "A"},
            {"name": "室友", "role_id": 222, "token": "B"},
        ]
    )
    assert _names(text) == ["我", "室友"]
