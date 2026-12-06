"""插件自建表与补列：让插件**安装 / 热重载**后立刻可用，不需要重启容器。

为什么需要这一层：GsCore 只在 Core 启动时跑一次
``SQLModel.metadata.create_all``（``utils/database/startup.ensure_core_database_tables``），
而插件安装与更新走的是 ``reload_plugin_async``——它只重新 import 模块、并重跑本插件的
``@on_core_start`` 钩子（见 ``utils/plugins_update/reload_plugin.py``），**不会**再建表。

所以带新表的插件只靠 Core 的话，新表要等容器重启才出现。兄弟插件
（XutheringWavesUID / RoverReminder）的做法是在 ``@on_core_start`` 里自己
``create_all(tables=[...])`` 并顺手补列，这里照同一个约定来。

新增表只需往 ``MODELS`` 里加，新增列由 ``ensure_schema()`` 自动 ALTER 补上。
"""

from __future__ import annotations

from typing import Any, Sequence

from gsuid_core.logger import logger
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text
from sqlmodel import SQLModel

from .accounts import OverwatchAccount

# 本插件全部表模型。新表加到这里即可被自动创建与补列覆盖。
MODELS: tuple[Any, ...] = (OverwatchAccount,)


def model_tables() -> list[Any]:
    """当前已注册的表对象（没有 ``__table__`` 的模型自动跳过）。"""
    tables: list[Any] = []
    for model in MODELS:
        table = getattr(model, "__table__", None)
        if table is not None:
            tables.append(table)
    return tables


def missing_columns(table: Any, existing: Sequence[str]) -> list[Any]:
    """纯逻辑：算出「模型里有、实表里没有」的列。

    ``create_all`` 只建缺失的表，不会给已存在的表加列，所以升级时要单独补。
    """
    present = {str(name) for name in existing}
    return [column for column in table.columns if column.name not in present]


def _add_missing_columns(conn: Any, tables: Sequence[Any]) -> list[str]:
    """同步函数（交给 ``run_sync`` 执行）：逐表补列，返回执行过的 SQL。

    一律按**可空**列添加：老表可能已有数据，带 NOT NULL 直接失败。
    """
    inspector = sa_inspect(conn)
    executed: list[str] = []
    for table in tables:
        if not inspector.has_table(table.name):
            continue
        existing = [column["name"] for column in inspector.get_columns(table.name)]
        for column in missing_columns(table, existing):
            ddl_type = column.type.compile(dialect=conn.dialect)
            # 标识符转义交给方言：SQLite/PG 用双引号，MySQL 用反引号，
            # 写死双引号在 MySQL 上（没开 ANSI_QUOTES）会直接语法错误。
            preparer = conn.dialect.identifier_preparer
            statement = (
                f"ALTER TABLE {preparer.quote(table.name)} "
                f"ADD COLUMN {preparer.quote(column.name)} {ddl_type}"
            )
            conn.execute(text(statement))
            executed.append(statement)
    return executed


async def ensure_schema(db_engine: Any = None) -> list[str]:
    """建缺失的表 + 补缺失的列，返回本次执行过的 ALTER 语句（幂等）。

    ``db_engine`` 仅在测试里显式传入；正常运行用 GsCore 的全局 engine。
    """
    if db_engine is None:
        from gsuid_core.utils.database.base_models import engine as core_engine

        db_engine = core_engine
        # GsCore 的 engine 是模块级全局，DB 初始化前是空字符串；这里给一句能看懂的报错
        if not hasattr(db_engine, "begin"):
            raise RuntimeError("GsCore 数据库引擎尚未初始化，无法建表")

    tables = model_tables()
    if not tables:
        return []

    executed: list[str] = []
    async with db_engine.begin() as conn:
        await conn.run_sync(lambda c: SQLModel.metadata.create_all(c, tables=tables))
        executed = await conn.run_sync(lambda c: _add_missing_columns(c, tables))

    names = ", ".join(table.name for table in tables)
    if executed:
        logger.info(f"[OverwatchStats] 数据表已就绪: {names}；本次补列: {executed}")
    else:
        logger.info(f"[OverwatchStats] 数据表已就绪: {names}")
    return executed
