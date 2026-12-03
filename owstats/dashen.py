"""用户级大神凭据：存在 GsCore 数据库里，一人可有多条、其中一条是当前账号。

**为什么不在插件配置里**：插件配置全局只有一份，谁登录都往同一条记录上写，
于是「谁先登录谁占位」——``ow赛季`` 只能查到第一个人的账号，后面登录的人
要么覆盖别人、要么永远查不到自己。搬进数据库后按 ``(user_id, bot_id)`` 隔离，
每个人查自己的。

**为什么一人多条**：一个人可能有两个网易账号（两个战网 ID），各自在大神侧
对应不同 ``role_id``。赛季总结要按 ``role_id`` 出图，所以每条的凭据都要留着，
``is_default`` 标记当前使用的那条（与战网绑定表同名同语义）。

存储约定：``Bind`` 基类的 ``uid`` 列在这里存大神 ``role_id``（与「游戏内标识」
的语义一致，也复用基类的 select/insert/update），``token`` 与 ``note`` 是额外列。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from gsuid_core.logger import logger
from gsuid_core.utils.database.base_models import Bind
from sqlmodel import Field

# 一人最多存几条凭据：与战网绑定的上限保持一致，避免两边序号错位太离谱
MAX_CREDENTIALS = 5


class OverwatchDashen(Bind, table=True):
    """用户 ↔ 大神凭据（可多条）。``uid`` 存 role_id，``is_default`` 标当前账号。

    ``extend_existing`` 同 binding.py：插件热重载会重复定义表，
    不加这一行重载必炸（``Table ... is already defined``）。
    """

    __table_args__: Dict[str, Any] = {"extend_existing": True}

    uid: Optional[str] = Field(default="", title="大神role_id")
    token: Optional[str] = Field(default="", title="大神token")
    note: Optional[str] = Field(default="", title="备注")
    is_default: Optional[int] = Field(default=0, title="是否当前账号")


@dataclass(frozen=True)
class DashenCredential:
    """一条凭据的快照（脱离 ORM 会话后继续用，避免到处捕获 row 对象）。"""

    user_id: str
    bot_id: str
    role_id: int
    token: str = ""
    note: str = ""
    is_default: bool = False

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


def _is_default(row: Any) -> bool:
    return bool(getattr(row, "is_default", 0) or 0)


def _sorted(rows: list[Any]) -> list[Any]:
    """默认在前，其余按插入顺序——指令里的序号必须稳定。"""
    return sorted(rows, key=lambda row: (0 if _is_default(row) else 1, getattr(row, "id", 0) or 0))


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
        is_default=_is_default(row),
    )


async def _rows(user_id: str, bot_id: str) -> list[Any]:
    if not user_id or not bot_id:
        return []
    try:
        rows = await OverwatchDashen.select_rows(user_id=str(user_id), bot_id=str(bot_id))
    except Exception as exc:  # noqa: BLE001 - 读库失败退化成「没登录」，不能冒到指令层
        logger.error(f"[OverwatchStats] 读取大神凭据失败: {exc}")
        return []
    return _sorted(list(rows or []))


async def list_credentials(user_id: str, bot_id: str) -> list[DashenCredential]:
    """该用户全部凭据，当前账号在最前。"""
    out: list[DashenCredential] = []
    for row in await _rows(user_id, bot_id):
        credential = _row_to_credential(row)
        if credential is not None:
            out.append(credential)
    return out


async def get_credential(user_id: str, bot_id: str) -> DashenCredential | None:
    """取**当前账号**的凭据；没登录过返回 None。"""
    for credential in await list_credentials(user_id, bot_id):
        return credential
    return None


async def save_credential(
    user_id: str,
    bot_id: str,
    role_id: int,
    token: str = "",
    note: str = "",
) -> bool:
    """写入/更新该用户的凭据，返回是否**新增**。

    - 同一个 role_id 再登录：只更新 token / 备注，不新增行；
    - 新的 role_id：新增一行；若该用户还没有当前账号，自动设为当前账号
      （已有默认时**不抢**，避免悄悄改变用户查的是谁）；
    - ``token`` 允许为空：扫码能拿到 role_id 但拿不到 token 是已知限制，
      先把 role_id 存下来，等用户补 token 时再更新；
    - 传空 token 时保留库里原有的 token（避免一次失败的登录把好凭据抹掉）。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    if role_id <= 0 or not user_id or not bot_id:
        return False

    token = str(token or "").strip()
    note = str(note or "").strip()
    rows = await _rows(user_id, bot_id)

    for row in rows:
        if str(getattr(row, "uid", "") or "").strip() != str(role_id):
            continue
        current_token = str(getattr(row, "token", "") or "").strip()
        current_note = str(getattr(row, "note", "") or "").strip()
        await OverwatchDashen.update_data_by_uid(
            str(role_id),
            bot_id,
            token=token or current_token,
            note=note or current_note,
        )
        return False

    if len(rows) >= MAX_CREDENTIALS:
        logger.warning(f"[OverwatchStats] 大神凭据已达上限 {MAX_CREDENTIALS}，未保存 role_id={role_id}")
        return False

    make_default = not any(_is_default(row) for row in rows)
    await OverwatchDashen.insert_data(
        user_id,
        bot_id,
        uid=str(role_id),
        token=token,
        note=note or ("登录自动写入" if token else "只识别到 role_id，待补 token"),
        is_default=1 if make_default else 0,
    )
    return True


async def set_default_credential(user_id: str, bot_id: str, index: int) -> DashenCredential | None:
    """把第 ``index`` 条（1 起）设为当前账号，返回它；序号越界返回 None。"""
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not 1 <= index <= len(rows):
        return None
    target = rows[index - 1]
    for row in rows:
        want = 1 if row is target else 0
        if int(getattr(row, "is_default", 0) or 0) == want:
            continue
        # 逐条按 (role_id, bot_id) 更新：update_data 会改到该用户所有行
        await OverwatchDashen.update_data_by_uid(str(row.uid), bot_id, is_default=want)
    return _row_to_credential(target)


async def remove_credential(user_id: str, bot_id: str, index: int | None = None) -> DashenCredential | None:
    """删除一条凭据（不给序号就是当前账号），返回被删的那条。

    删掉的是当前账号时，自动把剩下的第一条顶上。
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
    role_id = str(getattr(target, "uid", "") or "").strip()
    if not role_id:
        return None
    credential = _row_to_credential(target)
    await OverwatchDashen.delete_row(user_id=user_id, bot_id=bot_id, uid=role_id)
    if _is_default(target):
        rest = await _rows(user_id, bot_id)
        if rest:
            await OverwatchDashen.update_data_by_uid(str(rest[0].uid), bot_id, is_default=1)
    return credential


async def delete_credential(user_id: str, bot_id: str) -> bool:
    """删除当前账号的凭据，返回是否真的删掉了东西（``remove_credential`` 的布尔包装）。"""
    return await remove_credential(user_id, bot_id) is not None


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
    used_names: set[str] = set()
    accounts: list[dict[str, Any]] = []
    for credential in await all_credentials():
        if not credential.ready or credential.role_id in seen:
            continue
        seen.add(credential.role_id)
        name = credential.note.strip() or f"ow{credential.role_id}"
        safe = _safe_account_name(name, credential.role_id, used_names)
        used_names.add(safe)
        accounts.append({"name": safe, "role_id": credential.role_id, "token": credential.token})
    return accounts


def _safe_account_name(name: str, role_id: int, used: set[str] | None = None) -> str:
    """后端只用 name 做去重与日志，但必须非空、且整份列表内唯一。

    Overstats 启动时遇到重名会直接 ``ValueError``、进程起不来（所有查询落到占位账号）。
    迁移来的旧记录备注往往整批同名，所以这里发现撞名就补 ``-<role_id>``，
    并保证补完仍不超过后端习惯的 32 字符。
    """
    cleaned = "".join(ch for ch in str(name or "") if ch.isprintable()).strip() or f"ow{role_id}"
    truncated = cleaned[:32]
    if not used or truncated not in used:
        return truncated
    suffix = f"-{role_id}"
    return f"{cleaned[: max(1, 32 - len(suffix))]}{suffix}"


async def stats() -> tuple[int, int]:
    """``(已登录人数, token 齐全的凭据数)``，给管理指令与状态页用。"""
    credentials = await all_credentials()
    users = {(credential.user_id, credential.bot_id) for credential in credentials}
    return len(users), sum(1 for credential in credentials if credential.ready)


async def backfill_defaults() -> int:
    """老数据修复：每个用户若没有任何默认行，把 id 最小的那条置为默认（幂等）。"""
    try:
        rows = await OverwatchDashen.get_all_data()
    except Exception as exc:  # noqa: BLE001 - 补数据失败不该阻断插件加载
        logger.warning(f"[OverwatchStats] 大神凭据默认账号补齐失败: {exc}")
        return 0

    groups: dict[tuple[str, str], list[Any]] = {}
    for row in rows or []:
        key = (str(getattr(row, "user_id", "") or ""), str(getattr(row, "bot_id", "") or ""))
        groups.setdefault(key, []).append(row)

    fixed = 0
    for (_user_id, bot_id), group in groups.items():
        if any(_is_default(row) for row in group):
            continue
        first = _sorted(group)[0]
        role_id = str(getattr(first, "uid", "") or "").strip()
        if not role_id:
            continue
        await OverwatchDashen.update_data_by_uid(role_id, bot_id, is_default=1)
        fixed += 1
    if fixed:
        logger.info(f"[OverwatchStats] 已为 {fixed} 个大神账号补上默认标记")
    return fixed
