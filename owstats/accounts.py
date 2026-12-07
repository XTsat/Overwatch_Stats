"""账号表：**一行 = 一个账号**（战网 ID + 挂在它上面的大神凭据）。

为什么合并成一张表：原来「绑定表」和「凭据表」分开，战网与大神之间只能靠
``bnet_id`` 字符串去"手工关联"——删绑定会留下悬空凭据、先扫码后绑定会产生
"未配对"半截状态、列表还得 join 两张表。一行里同时放战网与凭据，这些问题
从结构上就不存在。

三种形态都能用同一行表达：

- 两个战网 → 两行，各自挂自己的大神凭据，切换不会错位；
- 只绑了战网、没登录大神 → ``role_id`` / ``token`` 空着；
- 先扫码后绑定 → 先建一行（``uid`` 空），绑定时把战网补进**同一行**。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol, cast

from gsuid_core.logger import logger
from gsuid_core.utils.database.base_models import BaseModel
from sqlmodel import Field

# 一人最多几个账号：防误用，也避免指令列表刷屏
MAX_ACCOUNTS = 5


class OverwatchAccount(BaseModel, table=True):
    """用户的一个守望账号：``uid`` 是战网 ID，``role_id``/``token`` 是它的大神凭据。

    继承 ``BaseModel`` 而不是 ``Bind``：``Bind`` 多了个 ``group_id`` 列，那是给
    「按群绑定」的插件用的（同一个 QQ 在不同群绑不同号）。本插件的账号属于**人**、
    跨群通用，留这一列只会让管理页多一列空白并误导使用者。


    ``extend_existing``：GsCore 的插件重载会重新 import 本模块，
    没有它 sqlalchemy 会报 ``Table 'overwatchaccount' is already defined``，
    整个插件 import 失败（指令与路由一起消失）。
    """

    __table_args__: Dict[str, Any] = {"extend_existing": True}

    uid: Optional[str] = Field(default="", title="战网ID")
    role_id: Optional[str] = Field(default="", title="大神role_id")
    token: Optional[str] = Field(default="", title="大神token")
    note: Optional[str] = Field(default="", title="备注")
    is_default: Optional[int] = Field(default=0, title="是否当前账号")


@dataclass(frozen=True)
class Account:
    """一个账号的快照（脱离 ORM 会话后继续用）。"""

    user_id: str
    bot_id: str
    bnet_id: str = ""
    role_id: int = 0
    token: str = ""
    note: str = ""
    is_default: bool = False
    row_id: int = 0

    @property
    def has_token(self) -> bool:
        return bool(self.token.strip())

    @property
    def has_credential(self) -> bool:
        return self.role_id > 0

    @property
    def ready(self) -> bool:
        """能不能直接查赛季：战网、role_id、token 都在。"""
        return bool(self.bnet_id) and self.has_credential and self.has_token

    def season_payload(self, season: int | None = None) -> dict[str, Any]:
        """赛季总结接口的请求体：上游要的就是 token + role_id。"""
        payload: dict[str, Any] = {"token": self.token, "role_id": self.role_id}
        if season:
            payload["season"] = season
        return payload


@dataclass(frozen=True)
class LoginSave:
    """一次登录落库的结果。"""

    created: bool
    bnet_id: str = ""
    replaced_role: int = 0

    @property
    def paired(self) -> bool:
        return bool(self.bnet_id)

    @property
    def replaced(self) -> bool:
        return self.replaced_role > 0


class _AccountRow(Protocol):
    """宿主表模型一行的「我们真正会读的字段」。

    宿主的 ``select_rows`` 不标返回类型，以前这里全是 ``Any`` + ``getattr(row, "x", "")``：
    字段名写错也不会报，只能靠人肉 review。这个 Protocol 把契约写下来，
    ``_rows()`` 里 ``cast`` 一次，其余地方直接用属性访问。
    """

    id: int
    user_id: str
    bot_id: str
    uid: Optional[str]
    role_id: Optional[str]
    token: Optional[str]


def _is_default(row: _AccountRow) -> bool:
    # is_default 是后补的列：老库补列窗口内可能还没有，保留 getattr 兜底
    return bool(getattr(row, "is_default", 0) or 0)


def _sort(rows: list[_AccountRow]) -> list[_AccountRow]:
    """只按插入顺序（id）：默认标记变化不能影响列表顺序，否则序号会漂。"""
    return sorted(rows, key=lambda row: row.id or 0)


def _to_account(row: _AccountRow) -> Account:
    raw_role = str(row.role_id or "").strip()
    try:
        role_id = int(raw_role)
    except (TypeError, ValueError):
        role_id = 0
    return Account(
        user_id=str(row.user_id or ""),
        bot_id=str(row.bot_id or ""),
        bnet_id=str(row.uid or "").strip(),
        role_id=role_id,
        token=str(row.token or ""),
        # note 同样是后补的列，保留 getattr 兜底
        note=str(getattr(row, "note", "") or ""),
        is_default=_is_default(row),
        row_id=int(row.id or 0),
    )


async def _rows(user_id: str, bot_id: str) -> list[_AccountRow]:
    if not user_id or not bot_id:
        return []
    try:
        rows = await OverwatchAccount.select_rows(user_id=str(user_id), bot_id=str(bot_id))
    except Exception as exc:  # noqa: BLE001 - 读库失败退化成空，不让指令崩
        logger.error(f"[OverwatchStats] 读取账号失败: {exc}")
        return []
    # 宿主没给行类型：在这里收口一次，之后全模块都用 _AccountRow
    return _sort([cast(_AccountRow, row) for row in rows or []])


async def _update_row(row: _AccountRow, **data: Any) -> None:
    """按主键改一行：``update_data`` 会改到该用户所有行，多账号表里等于数据事故。"""
    await OverwatchAccount.update_data_by_xx(
        {"user_id": str(row.user_id), "bot_id": str(row.bot_id), "id": row.id},
        **data,
    )


async def list_accounts(user_id: str, bot_id: str) -> list[Account]:
    """该用户全部账号，按绑定顺序（与谁是当前账号无关）。"""
    return [_to_account(row) for row in await _rows(user_id, bot_id)]


async def get_current(user_id: str, bot_id: str) -> Account | None:
    """当前账号（``is_default`` 那条）；没有默认时退回第一条；一个都没有返回 None。"""
    rows = await _rows(user_id, bot_id)
    for row in rows:
        if _is_default(row):
            return _to_account(row)
    return _to_account(rows[0]) if rows else None


async def get_current_bnet(user_id: str, bot_id: str) -> str | None:
    """当前账号的战网 ID（没绑战网时返回 None）。"""
    account = await get_current(user_id, bot_id)
    if account is None:
        return None
    return account.bnet_id or None


async def add_bnet(user_id: str, bot_id: str, bnet_id: str) -> str:
    """新增一个战网账号，返回结果状态。

    - ``exists``：这个战网已经绑过；
    - ``full``：到上限；
    - ``added_default``：新增且成为当前账号（原来没有当前账号）；
    - ``added``：新增但不是当前账号；
    - 若存在「只登录了大神、还没绑战网」的空行，把战网补进那一行（省一次扫码）。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    bnet = str(bnet_id or "").strip()
    if not bnet:
        return "empty"
    rows = await _rows(user_id, bot_id)
    if any(str(row.uid or "").strip() == bnet for row in rows):
        return "exists"

    has_default = any(_is_default(row) for row in rows)
    empty = [row for row in rows if not str(row.uid or "").strip()]
    if len(empty) == 1:
        row = empty[0]
        becomes_default = (not has_default) or bool(int(getattr(row, "is_default", 0) or 0))
        await _update_row(row, uid=bnet, is_default=1 if becomes_default else 0)
        return "added_default" if becomes_default else "added"

    if len(rows) >= MAX_ACCOUNTS:
        return "full"
    # full_insert_data 直接插一行；insert_data 会先 data_exist 再「update_data(整用户)」，
    # 并发下（同一人两个窗口同时绑定）第二个请求可能把这个人所有账号一起覆写掉
    await OverwatchAccount.full_insert_data(
        user_id=user_id,
        bot_id=bot_id,
        uid=bnet,
        role_id="",
        token="",
        note="",
        is_default=1 if not has_default else 0,
    )
    return "added_default" if not has_default else "added"


async def save_credential(
    user_id: str,
    bot_id: str,
    role_id: int,
    token: str = "",
    note: str = "",
) -> LoginSave:
    """把大神凭据写进**当前账号**那一行，返回是否新增行 / 替换了哪个 role_id。

    - 挂到当前账号（``is_default``）；还没有任何账号时新建一行（战网留空，等绑定补上）；
    - 同一个 role_id 再登录：只更新 token / 备注；
    - 该账号原本挂着别的 role_id：替换，并在结果里报告被替换的是谁；
    - 同一个 role_id 若残留在别的行，把那一行的凭据清掉（一个号只挂一行）。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    if role_id <= 0 or not user_id or not bot_id:
        return LoginSave(created=False)

    token = str(token or "").strip()
    note = str(note or "").strip()
    rows = await _rows(user_id, bot_id)

    current = next((row for row in rows if _is_default(row)), rows[0] if rows else None)

    if current is None:
        if len(rows) >= MAX_ACCOUNTS:
            logger.warning(f"[OverwatchStats] 账号已达上限 {MAX_ACCOUNTS}，本次凭据未保存")
            return LoginSave(created=False)
        # 同上：必须走 full_insert_data。insert_data 命中已存在行时会调用
        # update_data(user_id, bot_id, ...)，那是「改这个用户的全部行」——并发两条
        # 登录（群里扫码 + 网页登录同时回来）就会把另一个账号的 token 一起覆盖掉
        await OverwatchAccount.full_insert_data(
            user_id=user_id,
            bot_id=bot_id,
            uid="",
            role_id=str(role_id),
            token=token,
            note=note or ("登录自动写入" if token else "只识别到 role_id，待补 token"),
            is_default=1,
        )
        return LoginSave(created=True, bnet_id="", replaced_role=0)

    old_role = str(current.role_id or "").strip()
    role_changed = old_role != str(role_id)
    replaced = int(old_role) if old_role.isdigit() and int(old_role) != role_id else 0
    old_token = str(current.token or "").strip()
    # 换了 role_id 却没拿到新 token 时必须清掉旧 token：
    # 那是**另一个角色**的凭据，留着会让新角色拿旧 token 去签名，必然 401 / 查错人。
    kept_token = token if token else ("" if role_changed else old_token)
    await _update_row(
        current,
        role_id=str(role_id),
        token=kept_token,
        note=note or str(getattr(current, "note", "") or "").strip(),
    )

    # 同一个 role_id 还挂在别的行（比如先扫码后绑定时的重复）→ 清掉那边的凭据
    for row in rows:
        if row is current:
            continue
        if str(row.role_id or "").strip() != str(role_id):
            continue
        await _update_row(row, role_id="", token="", note="")

    return LoginSave(
        created=False,
        bnet_id=str(current.uid or "").strip(),
        replaced_role=replaced,
    )


async def set_default(user_id: str, bot_id: str, index: int) -> Account | None:
    """把第 ``index`` 个（1 起，按绑定顺序）设为当前账号。"""
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not 1 <= index <= len(rows):
        return None
    target = rows[index - 1]
    for row in rows:
        want = 1 if row is target else 0
        if int(getattr(row, "is_default", 0) or 0) == want:
            continue
        await _update_row(row, is_default=want)
    return _to_account(target)


async def remove_account(user_id: str, bot_id: str, index: int | None = None) -> Account | None:
    """删掉整个账号（战网 + 凭据一起），不给序号就是当前账号。

    删掉的是当前账号时，把剩下的第一个顶上，避免出现「没有当前账号」的空档。
    """
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not rows:
        return None
    if index is None:
        target = next((row for row in rows if _is_default(row)), rows[0])
    elif 1 <= index <= len(rows):
        target = rows[index - 1]
    else:
        return None

    account = _to_account(target)
    await OverwatchAccount.delete_row(user_id=user_id, bot_id=bot_id, id=target.id)
    if _is_default(target):
        rest = await _rows(user_id, bot_id)
        if rest:
            await _update_row(rest[0], is_default=1)
    return account


async def clear_credential(user_id: str, bot_id: str, index: int | None = None) -> Account | None:
    """只清掉某账号的大神凭据，保留战网绑定；不给序号就是当前账号。"""
    user_id, bot_id = str(user_id), str(bot_id)
    rows = await _rows(user_id, bot_id)
    if not rows:
        return None
    if index is None:
        target = next((row for row in rows if _is_default(row)), rows[0])
    elif 1 <= index <= len(rows):
        target = rows[index - 1]
    else:
        return None

    account = _to_account(target)
    if not account.has_credential:
        return None
    await _update_row(target, role_id="", token="", note="")
    return account


async def all_accounts() -> list[Account]:
    """全库账号（供后端账号池汇总与后台统计用）。"""
    try:
        rows = await OverwatchAccount.get_all_data()
    except Exception as exc:  # noqa: BLE001 - 汇总失败退化成空，不影响查询主链路
        logger.error(f"[OverwatchStats] 读取全部账号失败: {exc}")
        return []
    return [_to_account(row) for row in rows or []]


async def pool_accounts() -> list[dict[str, Any]]:
    """汇总成后端 ``DASHEN_ACCOUNTS`` 的形状：``[{name, role_id, token}]``。

    只收凭据齐全的；按 role_id 去重，名字也要唯一（Overstats 遇到重名会直接
    启动失败，迁移来的旧记录备注又往往整批同名）。
    """
    seen: set[int] = set()
    used_names: set[str] = set()
    accounts: list[dict[str, Any]] = []
    for account in await all_accounts():
        if not account.has_credential or not account.has_token or account.role_id in seen:
            continue
        seen.add(account.role_id)
        name = account.note.strip() or f"ow{account.role_id}"
        safe = _safe_account_name(name, account.role_id, used_names)
        used_names.add(safe)
        accounts.append({"name": safe, "role_id": account.role_id, "token": account.token})
    return accounts


def _safe_account_name(name: str, role_id: int, used: set[str] | None = None) -> str:
    """后端只用 name 做去重与日志，但必须非空、且整份列表内唯一。

    重名会让 Overstats 启动即 ``ValueError``（所有查询落到占位账号）。
    撞名就补 ``-<role_id>``，并保证补完仍不超过 32 字符。
    """
    cleaned = "".join(ch for ch in str(name or "") if ch.isprintable()).strip() or f"ow{role_id}"
    truncated = cleaned[:32]
    if not used or truncated not in used:
        return truncated
    suffix = f"-{role_id}"
    return f"{cleaned[: max(1, 32 - len(suffix))]}{suffix}"


@dataclass(frozen=True)
class AccountStats:
    """账号池概览：**战网绑定与大神登录分开数**。

    「大神账号」只算有大神凭据（``role_id``）的行。只绑了战网、没扫码登录的
    用户不算「已登录大神」——混成一个数字会让状态面板报出「已登录 8 人」，
    而里面一半人其实只绑了个战网。
    """

    total: int = 0
    bnet_bound: int = 0
    dashen_logged: int = 0
    dashen_ready: int = 0

    @property
    def bnet_only(self) -> int:
        """只绑了战网、还没登录大神的人数。"""
        return max(0, self.bnet_bound - self.dashen_logged)


async def account_stats() -> AccountStats:
    """按上面的口径统计一次账号池（只读一次表）。"""
    accounts = await all_accounts()
    return AccountStats(
        total=len(accounts),
        bnet_bound=sum(1 for account in accounts if account.bnet_id),
        dashen_logged=sum(1 for account in accounts if account.has_credential),
        dashen_ready=sum(1 for account in accounts if account.ready),
    )


async def stats() -> tuple[int, int]:
    """``(账号数, 凭据齐全的账号数)``，给管理指令与状态页用。"""
    snap = await account_stats()
    return snap.total, snap.dashen_ready
