"""战网 ID 绑定表。

用 GsCore 的 ``Bind`` 基类：一张表同时适配所有平台的用户标识，
并自带增删改查与网页控制台的数据表映射。
"""

from __future__ import annotations

from typing import Optional

from gsuid_core.utils.database.base_models import Bind
from sqlmodel import Field


class OverwatchBind(Bind, table=True):
    """用户 ↔ 战网 ID 绑定。``uid`` 列存战网 ID（形如 昵称#12345）。"""

    uid: Optional[str] = Field(default=None, title="战网ID")


async def get_bound_bnet(user_id: str, bot_id: str) -> str | None:
    """读取用户当前绑定的战网 ID。"""
    row = await OverwatchBind.select_data(user_id, bot_id)
    if row is None or not row.uid:
        return None
    return str(row.uid).strip() or None


async def save_bound_bnet(user_id: str, bot_id: str, bnet_id: str) -> str | None:
    """写入绑定并返回旧值（没有旧值则为 None）。"""
    old = await get_bound_bnet(user_id, bot_id)
    await OverwatchBind.insert_data(user_id, bot_id, uid=bnet_id)
    return old


async def clear_bound_bnet(user_id: str, bot_id: str) -> bool:
    """删除绑定，返回是否删掉了东西。"""
    if await get_bound_bnet(user_id, bot_id) is None:
        return False
    await OverwatchBind.delete_data(user_id, bot_id)
    return True
