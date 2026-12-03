"""用户级大神凭据：存在 GsCore 数据库里，一人一条。

**为什么不在插件配置里**：插件配置全局只有一份，谁登录都往同一条记录上写，
于是「谁先登录谁占位」——``ow赛季`` 只能查到第一个人的账号，后面登录的人
要么覆盖别人、要么永远查不到自己。搬进数据库后按 ``(user_id, bot_id)`` 一对一存，
每个人查自己的。

存储约定：``Bind`` 基类的 ``uid`` 列在这里存大神 ``role_id``（与「游戏内标识」
的语义一致，也复用基类的 select/insert/update），``token`` 与 ``note`` 是额外列。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from gsuid_core.logger import logger
from gsuid_core.utils.database.base_models import Bind
from sqlmodel import Field


class OverwatchDashen(Bind, table=True):
    """用户 ↔ 大神凭据。``uid`` 存 role_id，一张表一人一条。"""

    uid: Optional[str] = Field(default="", title="大神role_id")
    token: Optional[str] = Field(default="", title="大神token")
    note: Optional[str] = Field(default="", title="备注")


@dataclass(frozen=True)
class DashenCredential:
    """一条凭据的快照（脱离 ORM 会话后继续用，避免到处捕获 row 对象）。"""

    user_id: str
    bot_id: str
    role_id: int
    token: str = ""
    note: str = ""

    @property
    def has_token(self) -> bool:
        return bool(self.token.strip())

    @property
    def ready(self) -> bool:
        """能不能直接拿去查数据：role_id 与 token 都在。"""
        return self.role_id > 0 and self.has_token

    def season_payload(self, season: int | None = None) -> dict[str, Any]:
        """赛季总结接口的请求体：上游要的就是 token + role_id。"""
        payload: dict[str, Any] = {"token": self.token, "role_id": self.role_id}
        if season:
            payload["season"] = season
        return payload


def _row_to_credential(row: Any) -> DashenCredential | None:
    """把 ORM 行转成快照；role_id 解析不出来就整条丢弃（脏数据不该让指令崩）。"""
    if row is None:
        return None
    raw_role = str(getattr(row, "uid", "") or "").strip()
    try:
        role_id = int(raw_role)
    except (TypeError, ValueError):
        logger.warning(f"[OverwatchStats] 大神记录 role_id 非法，已忽略: {raw_role!r}")
        return None
    return DashenCredential(
        user_id=str(getattr(row, "user_id", "") or ""),
        bot_id=str(getattr(row, "bot_id", "") or ""),
        role_id=role_id,
        token=str(getattr(row, "token", "") or ""),
        note=str(getattr(row, "note", "") or ""),
    )


async def get_credential(user_id: str, bot_id: str) -> DashenCredential | None:
    """取某个用户自己的凭据；没登录过返回 None。"""
    if not user_id or not bot_id:
        return None
    try:
        row = await OverwatchDashen.select_data(str(user_id), str(bot_id))
    except Exception as exc:  # noqa: BLE001 - 读库失败要退化成「没登录」，不能冒到指令层
        logger.error(f"[OverwatchStats] 读取大神凭据失败: {exc}")
        return None
    return _row_to_credential(row)


async def save_credential(
    user_id: str,
    bot_id: str,
    role_id: int,
    token: str = "",
    note: str = "",
) -> bool:
    """写入/覆盖该用户的凭据，返回是否**新建**。

    - 一人一条：已存在就更新，不会因为换了 role_id 而多出一行；
    - ``token`` 允许为空：扫码能拿到 role_id 但拿不到 token 是已知限制，
      先把 role_id 存下来，等用户补 token 时再更新，免得每次都要重新识别；
    - 传空 token 时保留库里原有的 token（避免一次失败的登录把好凭据抹掉）。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    if role_id <= 0 or not user_id or not bot_id:
        return False

    token = str(token or "").strip()
    note = str(note or "").strip()
    existing = await get_credential(user_id, bot_id)
    if existing is not None:
        await OverwatchDashen.update_data(
            user_id,
            bot_id,
            uid=str(role_id),
            token=token or existing.token,
            note=note or existing.note,
        )
        return False

    await OverwatchDashen.insert_data(
        user_id,
        bot_id,
        uid=str(role_id),
        token=token,
        note=note or ("登录自动写入" if token else "只识别到 role_id，待补 token"),
    )
    return True


async def delete_credential(user_id: str, bot_id: str) -> bool:
    """删除该用户的凭据，返回是否真的删掉了东西。"""
    if await get_credential(user_id, bot_id) is None:
        return False
    await OverwatchDashen.delete_data(str(user_id), str(bot_id))
    return True


async def all_credentials() -> list[DashenCredential]:
    """全库凭据（供账号池汇总与后台统计用）。"""
    try:
        rows = await OverwatchDashen.get_all_data()
    except Exception as exc:  # noqa: BLE001 - 汇总失败退化成空，不影响查询主链路
        logger.error(f"[OverwatchStats] 读取全部大神凭据失败: {exc}")
        return []
    out: list[DashenCredential] = []
    for row in rows or []:
        credential = _row_to_credential(row)
        if credential is not None:
            out.append(credential)
    return out


async def pool_accounts() -> list[dict[str, Any]]:
    """汇总成后端 ``DASHEN_ACCOUNTS`` 的形状：``[{name, role_id, token}]``。

    只收 role_id + token 都齐的；按 role_id 去重（同一个人可能在多个 bot 下登录过，
    后端对重复 role_id / 重复 name 会直接启动失败）。
    """
    seen: set[int] = set()
    accounts: list[dict[str, Any]] = []
    for credential in await all_credentials():
        if not credential.ready or credential.role_id in seen:
            continue
        seen.add(credential.role_id)
        name = credential.note.strip() or f"ow{credential.role_id}"
        accounts.append(
            {
                "name": _safe_account_name(name, credential.role_id),
                "role_id": credential.role_id,
                "token": credential.token,
            }
        )
    return accounts


def _safe_account_name(name: str, role_id: int) -> str:
    """后端只用 name 做去重与日志，但必须非空且同 role_id 下唯一。"""
    cleaned = "".join(ch for ch in str(name or "") if ch.isprintable()).strip()
    if not cleaned:
        return f"ow{role_id}"
    return cleaned[:32]


async def stats() -> tuple[int, int]:
    """``(已登录人数, 其中 token 齐全的人数)``，给管理指令与状态页用。"""
    credentials = await all_credentials()
    return len(credentials), sum(1 for c in credentials if c.ready)
