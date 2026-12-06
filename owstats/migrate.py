"""把旧的两张表合并进 ``overwatchaccount``（一次性数据迁移）。

旧结构：``overwatchbind``（战网）+ ``overwatchdashen``（大神凭据），两者只能靠
``bnet_id`` 字符串"手工关联"。新结构一行一个账号，所以要把旧数据拼起来：

1. 每条战网绑定 → 一行；
2. 能对上的大神凭据（先按 ``bnet_id``，再按「该用户只有一条战网 + 一条凭据」）
   填进对应行；
3. 对不上的凭据 → 单独一行（战网留空，等用户绑定后补上）。

幂等：新表已经有数据就整体跳过。旧表不动（保留可回溯，只是代码不再读它）。
"""

from __future__ import annotations

from typing import Any

from gsuid_core.logger import logger
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text

# 旧表列在历史版本里可能缺这几列，读的时候允许失败
_LEGACY_BIND_SQL = "SELECT id, user_id, bot_id, uid, is_default FROM overwatchbind"
_LEGACY_DASHEN_SQL = "SELECT id, user_id, bot_id, uid, token, note FROM overwatchdashen"


async def prune_unused_columns(db_engine: Any = None) -> bool:
    """删掉账号表里已经不再使用的 ``group_id`` 列（幂等）。

    历史原因：账号表一开始继承 ``Bind``，带了 ``group_id``；现在改成 ``BaseModel``，
    代码不再映射这一列。物理列留着也无害，但会让「数据库管理」页/手工查库的人
    误以为这个插件按群隔离，所以顺手清掉。SQLite < 3.35 不支持 DROP COLUMN，
    失败就跳过（不影响功能）。
    """
    if db_engine is None:
        from gsuid_core.utils.database.base_models import engine as core_engine

        db_engine = core_engine
        if not hasattr(db_engine, "begin"):
            return False
    try:
        async with db_engine.begin() as conn:
            # 用 SQLAlchemy 的 inspector 而不是 PRAGMA：PRAGMA 只有 SQLite 认，
            # 换 PG / MySQL 时会直接报语法错（这里被兜住，但迁移就静默失效了）。
            columns = await conn.run_sync(
                lambda c: [column["name"] for column in sa_inspect(c).get_columns("overwatchaccount")]
            )
            if "group_id" not in columns:
                return False
            preparer = conn.dialect.identifier_preparer
            await conn.exec_driver_sql(
                f"ALTER TABLE {preparer.quote('overwatchaccount')} DROP COLUMN {preparer.quote('group_id')}"
            )
        logger.info("[OverwatchStats] 账号表已移除不再使用的 group_id 列")
        return True
    except Exception as exc:  # noqa: BLE001 - 老 SQLite 不支持就跳过，不影响功能
        logger.debug(f"[OverwatchStats] 移除 group_id 列跳过: {exc}")
        return False


async def merge_legacy_accounts(db_engine: Any = None) -> int:
    """执行合并，返回写入的新行数；不需要迁移时返回 0。"""
    if db_engine is None:
        from gsuid_core.utils.database.base_models import engine as core_engine

        db_engine = core_engine
        if not hasattr(db_engine, "begin"):
            return 0

    binds = await _read_rows(db_engine, _LEGACY_BIND_SQL)
    dashens = await _read_rows(db_engine, _LEGACY_DASHEN_SQL)
    if not binds and not dashens:
        return 0

    existing = await _count_new_rows(db_engine)
    if existing:
        return 0

    from . import accounts

    rows = _merge(binds, dashens)
    written = 0
    for row in rows:
        # 必须用 full_insert_data：insert_data 会先查 (user_id, bot_id, uid) 是否已存在，
        # 多条「只有大神凭据、还没绑战网」的旧行 uid 都是 ""，第二条起就会命中
        # data_exist 走 update_data，把该用户已插入的行全部覆写掉。
        await accounts.OverwatchAccount.full_insert_data(
            user_id=row["user_id"],
            bot_id=row["bot_id"],
            uid=row["bnet_id"],
            role_id=row["role_id"],
            token=row["token"],
            note=row["note"],
            is_default=row["is_default"],
        )
        written += 1
    if written:
        logger.info(f"[OverwatchStats] 旧数据已合并进账号表：{written} 行（战网 {len(binds)} / 凭据 {len(dashens)}）")
    return written


def _merge(binds: list[dict[str, Any]], dashens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """纯逻辑：旧两表 → 合并后的行（便于单测，不碰数据库）。"""
    def key(item: dict[str, Any]) -> tuple[str, str]:
        return str(item.get("user_id") or ""), str(item.get("bot_id") or "")

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for bind in binds:
        group = groups.setdefault(key(bind), {"binds": [], "dashens": []})
        group["binds"].append(bind)
    for dashen in dashens:
        group = groups.setdefault(key(dashen), {"binds": [], "dashens": []})
        group["dashens"].append(dashen)

    rows: list[dict[str, Any]] = []
    for (_user, _bot), group in groups.items():
        group_binds = group["binds"]
        group_dashens = list(group["dashens"])

        def take_credential(row: dict[str, Any]) -> dict[str, Any]:
            return {
                "role_id": str(row.get("uid") or "").strip(),
                "token": str(row.get("token") or "").strip(),
                "note": str(row.get("note") or "").strip(),
            }

        for bind in group_binds:
            bnet = str(bind.get("uid") or "").strip()
            credential = None
            # 先按 bnet_id 精确配对（上一版配对模型留下的线索）
            matched = [d for d in group_dashens if str(d.get("bnet_id") or "").strip() == bnet and bnet]
            if matched:
                credential = matched[0]
                group_dashens.remove(credential)
            elif len(group_binds) == 1 and len(group_dashens) == 1:
                credential = group_dashens.pop(0)
            rows.append(
                {
                    "user_id": key(bind)[0],
                    "bot_id": key(bind)[1],
                    "bnet_id": bnet,
                    "is_default": 1 if int(bind.get("is_default") or 0) else 0,
                    **(take_credential(credential) if credential else {"role_id": "", "token": "", "note": ""}),
                }
            )

        # 剩下的凭据没有战网可挂 → 单独一行，等用户绑定后补上
        for leftover in group_dashens:
            rows.append(
                {
                    "user_id": key(leftover)[0],
                    "bot_id": key(leftover)[1],
                    "bnet_id": "",
                    "is_default": 0,
                    **take_credential(leftover),
                }
            )

    # 每组至少留一个当前账号，避免「没有当前账号」的空档
    seen_default: set[tuple[str, str]] = set()
    for row in rows:
        group = (row["user_id"], row["bot_id"])
        if row["is_default"]:
            if group in seen_default:
                row["is_default"] = 0
            else:
                seen_default.add(group)
    for row in rows:
        group = (row["user_id"], row["bot_id"])
        if group not in seen_default:
            seen_default.add(group)
            row["is_default"] = 1

    return rows


async def _read_rows(db_engine: Any, sql: str) -> list[dict[str, Any]]:
    """读旧表；表不存在（全新安装）时返回空。"""
    try:
        async with db_engine.connect() as conn:
            result = await conn.execute(text(sql))
            columns = list(result.keys())
            return [dict(zip(columns, values)) for values in result.fetchall()]
    except Exception as exc:  # noqa: BLE001 - 旧表不存在/结构不同都算"没有旧数据"
        logger.debug(f"[OverwatchStats] 旧表读取跳过: {exc}")
        return []


async def _count_new_rows(db_engine: Any) -> int:
    try:
        async with db_engine.connect() as conn:
            result = await conn.execute(text("SELECT COUNT(*) FROM overwatchaccount"))
            return int(result.scalar_one() or 0)
    except Exception:  # noqa: BLE001 - 新表还没建时视为空（ensure_schema 之后才会跑这里）
        return 0
