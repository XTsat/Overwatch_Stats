"""战网 ID 绑定表：一人可绑多个，其中一条是「当前账号」。

用 GsCore 的 ``Bind`` 基类：一张表同时适配所有平台的用户标识，
并自带增删改查与网页控制台的数据表映射。
``uid`` 列存战网 ID（形如 昵称#12345），``is_default`` 标记当前使用的那条。

为什么不再「一人一条」：一个人可能有多个网易账号（两个战网 ID）。
绝大多数指令按战网 ID 查，所以当前用哪条必须是显式且稳定的——
读取一律「默认优先，其次 id 升序」，切换走 ``set_default_bound``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from gsuid_core.logger import logger
from gsuid_core.utils.database.base_models import Bind
from sqlmodel import Field

# 一人最多绑几个：防误用，也避免列表刷屏
MAX_BOUND_ACCOUNTS = 5


class OverwatchBind(Bind, table=True):
    """用户 ↔ 战网 ID 绑定（可多条）。``uid`` 存战网 ID，``is_default`` 标当前账号。

    ``extend_existing``：GsCore 的插件重载会重新 import 本模块，
    没有它 sqlalchemy 会报 ``Table 'overwatchbind' is already defined``，
    整个插件 import 失败（指令与路由一起消失）。
    """

    __table_args__: Dict[str, Any] = {"extend_existing": True}

    uid: Optional[str] = Field(default="", title="战网ID")
    is_default: Optional[int] = Field(default=0, title="是否当前账号")


@dataclass(frozen=True)
class BindAccount:
    """一条绑定快照（脱离 ORM 会话后继续用）。"""

    bnet_id: str
    is_default: bool = False


def _is_default(row: Any) -> bool:
    return bool(getattr(row, "is_default", 0) or 0)


def _sorted(rows: list[Any]) -> list[Any]:
    """默认在前，其余按插入顺序（id 升序）——顺序必须稳定，指令里的序号才有意义。"""
    return sorted(rows, key=lambda row: (0 if _is_default(row) else 1, getattr(row, "id", 0) or 0))


async def _rows(user_id: str, bot_id: str) -> list[Any]:
    """取该用户的全部绑定行（已排好序）；读失败按「没有」处理并记日志。"""
    if not user_id or not bot_id:
        return []
    try:
        rows = await OverwatchBind.select_rows(user_id=str(user_id), bot_id=str(bot_id))
    except Exception as exc:  # noqa: BLE001 - 读库失败退化成空列表，不让指令崩
        logger.error(f"[OverwatchStats] 读取战网绑定失败: {exc}")
        return []
    return _sorted(list(rows or []))


async def list_bound(user_id: str, bot_id: str) -> list[BindAccount]:
    """该用户全部绑定，默认账号在最前。"""
    accounts: list[BindAccount] = []
    for row in await _rows(user_id, bot_id):
        bnet = str(getattr(row, "uid", "") or "").strip()
        if bnet:
            accounts.append(BindAccount(bnet, _is_default(row)))
    return accounts


async def get_bound_bnet(user_id: str, bot_id: str) -> str | None:
    """取**当前账号**（默认那条）；没有绑定返回 None。"""
    rows = await _rows(user_id, bot_id)
    for row in rows:
        bnet = str(getattr(row, "uid", "") or "").strip()
        if bnet:
            return bnet
    return None


async def add_bound_bnet(user_id: str, bot_id: str, bnet_id: str) -> str:
    """新增一条绑定，返回结果状态。

    - ``exists``：这个战网 ID 已经绑过；
    - ``full``：已经到上限；
    - ``added_default``：新增且成为当前账号（该用户原本没有默认）；
    - ``added``：新增但不是当前账号（不抢已有默认，避免悄悄换掉用户查的人）。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    bnet_id = str(bnet_id).strip()
    if not bnet_id:
        return "empty"
    rows = await _rows(user_id, bot_id)
    if any(str(getattr(row, "uid", "") or "").strip() == bnet_id for row in rows):
        return "exists"
    if len(rows) >= MAX_BOUND_ACCOUNTS:
        return "full"
    make_default = not any(_is_default(row) for row in rows)
    await OverwatchBind.insert_data(user_id, bot_id, uid=bnet_id, is_default=1 if make_default else 0)
    return "added_default" if make_default else "added"


async def set_default_bound(user_id: str, bot_id: str, index: int) -> str | None:
    """把第 ``index`` 条（1 起）设为当前账号，返回该战网 ID；序号越界返回 None。"""
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not 1 <= index <= len(rows):
        return None
    target = rows[index - 1]
    for row in rows:
        want = 1 if row is target else 0
        if int(getattr(row, "is_default", 0) or 0) == want:
            continue
        # 逐条按 (uid, bot_id) 更新：不能用 update_data，它会改到该用户所有行
        await OverwatchBind.update_data_by_uid(str(row.uid), bot_id, is_default=want)
    return str(target.uid)


async def remove_bound_bnet(user_id: str, bot_id: str, index: int | None = None) -> str | None:
    """删除一条绑定（不给序号就是当前账号），返回被删的战网 ID。

    删掉的是当前账号时，自动把剩下的第一条顶上，避免「没有默认」的空档。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not rows:
        return None
    if index is None:
        target = rows[0]
    elif 1 <= index <= len(rows):
        target = rows[index - 1]
    else:
        return None
    bnet = str(getattr(target, "uid", "") or "").strip()
    if not bnet:
        return None
    await OverwatchBind.delete_row(user_id=user_id, bot_id=bot_id, uid=bnet)
    if _is_default(target):
        rest = await _rows(user_id, bot_id)
        if rest:
            await OverwatchBind.update_data_by_uid(str(rest[0].uid), bot_id, is_default=1)
    return bnet


async def backfill_defaults() -> int:
    """老数据修复：每个用户若没有任何默认行，把 id 最小的那条置为默认。

    幂等，插件启动时调用（加列是老库升级路径，之前人人都只有一条）。
    """
    try:
        rows = await OverwatchBind.get_all_data()
    except Exception as exc:  # noqa: BLE001 - 补数据失败不该阻断插件加载
        logger.warning(f"[OverwatchStats] 战网绑定默认账号补齐失败: {exc}")
        return 0

    groups: dict[tuple[str, str], list[Any]] = {}
    for row in rows or []:
        key = (str(getattr(row, "user_id", "") or ""), str(getattr(row, "bot_id", "") or ""))
        groups.setdefault(key, []).append(row)

    fixed = 0
    for (user_id, bot_id), group in groups.items():
        if any(_is_default(row) for row in group):
            continue
        first = _sorted(group)[0]
        uid = str(getattr(first, "uid", "") or "").strip()
        if not uid:
            continue
        await OverwatchBind.update_data_by_uid(uid, bot_id, is_default=1)
        fixed += 1
    if fixed:
        logger.info(f"[OverwatchStats] 已为 {fixed} 个战网绑定补上默认账号")
    return fixed
