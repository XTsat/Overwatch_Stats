"""违规封禁：图片被平台判违规后，自动禁用该用户的该指令 12 小时。

原版为 QQ 官方接口的「违规内容」回执设计：连续命中会把机器人整体封号，
所以这里做一层「先禁掉这个指令」的保险。GsCore 没有平台级封禁回执，
因此这套逻辑**只在你明确标记某条回复发送失败时**触发（见 ``note_violation``）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from gsuid_core.logger import logger
from gsuid_core.models import Event

from .const import DATA_DIR

BAN_SECONDS = 12 * 3600
BAN_FILE: Path = DATA_DIR / "violation_bans.json"

# 管理员按用户 ID 封禁时用的 Bot 占位：那条记录对**所有** Bot 生效。
# 键格式统一是 ``<bot_id>:<user_id>|<指令>``，自动封禁写真实 bot_id，管理员写 ``*``。
WILDCARD_BOT = "*"

BAN_MESSAGE = (
    "⛔ 【极少数情况】您之前【{command}】查询返回的图片包含违规内容，"
    "该指令已被自动禁用{remain}。请勿再试，如有疑问请联系管理员。"
)

_cache: dict[str, int] | None = None


def _load() -> dict[str, int]:
    global _cache
    if _cache is not None:
        return _cache
    try:
        raw = BAN_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        _cache = {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _cache = {}
    return _cache


def _save(bans: dict[str, int]) -> None:
    global _cache
    _cache = bans
    try:
        BAN_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = BAN_FILE.with_name(f"{BAN_FILE.name}.tmp")
        tmp.write_text(json.dumps(bans, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(BAN_FILE)
    except OSError as exc:
        logger.warning(f"[OverwatchStats] 封禁记录落盘失败: {exc}")


def _user_key(ev: Event) -> str:
    return f"{ev.bot_id}:{ev.user_id}"


def _ban_key(ev: Event, command: str) -> str:
    return f"{_user_key(ev)}|{command}"


def _admin_key(user_id: str, command: str) -> str:
    return f"{WILDCARD_BOT}:{user_id}|{command}"


def remain_text(seconds: int) -> str:
    if seconds <= 0:
        return ""
    hours, remainder = divmod(int(seconds), 3600)
    minutes = remainder // 60
    if hours:
        return f"（剩余 {hours} 小时 {minutes} 分钟）"
    return f"（剩余 {minutes} 分钟）"


def check_ban(ev: Event, command: str) -> tuple[bool, int]:
    """返回 ``(是否被封, 剩余秒数)``；过期的记录顺手清掉。

    先查本 Bot 的记录，再查管理员下的全局记录（``WILDCARD_BOT``）——
    否则 ``ow封禁`` 写进去的键和这里查的键永远对不上，封禁等于没做。
    """
    bans = _load()
    key = _ban_key(ev, command)
    stamp = bans.get(key) or 0
    if not stamp:
        key = _admin_key(str(ev.user_id), command)
        stamp = bans.get(key) or 0
    if not stamp:
        return False, 0
    elapsed = int(time.time()) - int(stamp)
    if elapsed >= BAN_SECONDS:
        bans.pop(key, None)
        _save(bans)
        return False, 0
    return True, BAN_SECONDS - elapsed


def ban(ev: Event, command: str) -> None:
    """封禁某用户的某条指令。"""
    bans = _load()
    bans[_ban_key(ev, command)] = int(time.time())
    _save(bans)
    logger.warning(f"[OverwatchStats] 已禁用 {_user_key(ev)} 的【{command}】（12 小时）")


def unban(ev: Event, command: str) -> bool:
    """解除封禁，返回是否确实解除了。"""
    bans = _load()
    key = _ban_key(ev, command)
    if key not in bans:
        return False
    bans.pop(key, None)
    _save(bans)
    return True


def ban_user(user_id: str, command: str) -> None:
    """按用户 ID 封禁（管理员用）：对**所有** Bot 生效，不需要知道 bot_id。"""
    bans = _load()
    bans[_admin_key(user_id, command)] = int(time.time())
    _save(bans)


def unban_user(user_id: str, command: str) -> bool:
    """按用户 ID 解封，返回是否确实解除了。"""
    bans = _load()
    key = _admin_key(user_id, command)
    if key not in bans:
        return False
    bans.pop(key, None)
    _save(bans)
    return True


def list_bans() -> list[tuple[str, str]]:
    """列出当前生效的封禁：``[(用户键, 指令名), ...]``，顺带清理过期项。"""
    bans = _load()
    now = int(time.time())
    expired = [k for k, v in bans.items() if now - int(v) >= BAN_SECONDS]
    for key in expired:
        bans.pop(key, None)
    if expired:
        _save(bans)
    result: list[tuple[str, str]] = []
    for key in bans:
        user, _, command = key.partition("|")
        # 管理员下的全局封禁键是 ``*:<user_id>``，展示时去掉占位符
        if user.startswith(f"{WILDCARD_BOT}:"):
            user = user[len(WILDCARD_BOT) + 1 :]
        result.append((user, command))
    return result
