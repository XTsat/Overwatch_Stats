"""插件自建表/补列的纯逻辑测试。

真正的建表要在容器里跑（测试环境把 sqlmodel/engine 都桩掉了），
这里固定住「哪些列需要补」「没有表模型时不要碰数据库」这两条。
"""

from __future__ import annotations

import asyncio

from owstats import schema


class _Column:
    def __init__(self, name: str, type_sql: str = "VARCHAR(64)") -> None:
        self.name = name
        self.type = _Type(type_sql)


class _Type:
    def __init__(self, sql: str) -> None:
        self.sql = sql

    def compile(self, dialect=None) -> str:  # noqa: ARG002 - 只在真库路径用
        return self.sql


class _Table:
    def __init__(self, name: str, columns: list[_Column]) -> None:
        self.name = name
        self.columns = columns


def test_missing_columns_returns_only_absent() -> None:
    table = _Table("overwatchdashen", [_Column("id"), _Column("user_id"), _Column("token")])
    missing = schema.missing_columns(table, ["id", "user_id"])
    assert [column.name for column in missing] == ["token"]


def test_missing_columns_empty_when_up_to_date() -> None:
    table = _Table("overwatchdashen", [_Column("id"), _Column("token")])
    assert schema.missing_columns(table, ["id", "token"]) == []


def test_model_tables_skips_models_without_table() -> None:
    # 测试环境的 sqlmodel 是桩，模型没有 __table__：不能抛异常，直接返回空
    assert isinstance(schema.model_tables(), list)


def test_ensure_schema_noop_without_tables() -> None:
    class _BoomEngine:
        def begin(self):  # pragma: no cover - 不该被调用
            raise AssertionError("没有表模型时不应碰数据库")

    assert asyncio.run(schema.ensure_schema(db_engine=_BoomEngine())) == []


def test_admin_models_registered_for_database_page() -> None:
    """两张表都要注册成 GsAdminModel，否则网页「数据库管理」里看不到本插件。"""
    from gsuid_core.webconsole.mount_app import site

    from owstats import admin_models

    labels = {admin.page_schema.label for admin in site.registered}
    assert "战网绑定" in labels
    assert "大神账号" in labels
    assert admin_models.OverwatchDashenAdmin.model is admin_models.OverwatchDashen
