"""群级配置：每个群可以单独关掉进度提示或 @，不影响别的群。

存在数据目录的 JSON 里（按群号），不落数据库——这类偏好量小、
读写频繁，JSON 足够，也便于管理员直接看。
"""

from __future__ import annotations

import json
from pathlib import Path

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..const import DATA_DIR
from ..reply import send_text

sv_ow_group = SV("ow群配置", priority=5)

GROUP_CONFIG_FILE: Path = DATA_DIR / "group_config.json"

# 可配置项：key → (中文名, 默认值)
# 进度提示是「全局风格 + 本群开关」两道闸：全局 `progress_style` 为 none 时，
# 这里开不开都不会发，所以名字里点明前提，避免管理员以为开了没生效。
FEATURES: dict[str, tuple[str, bool]] = {
    "progress": ("处理中的进度提示（全局风格为 none 时不生效）", True),
    "at_sender": ("回复时 @ 提问的人", False),
}

_cache: dict[str, dict[str, bool]] | None = None


def _load() -> dict[str, dict[str, bool]]:
    global _cache
    if _cache is not None:
        return _cache
    try:
        raw = GROUP_CONFIG_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        _cache = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _cache = {}
    return _cache


def _save(data: dict[str, dict[str, bool]]) -> None:
    global _cache
    _cache = data
    try:
        GROUP_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = GROUP_CONFIG_FILE.with_name(f"{GROUP_CONFIG_FILE.name}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(GROUP_CONFIG_FILE)
    except OSError as exc:
        logger.warning(f"[OverwatchStats] 群配置落盘失败: {exc}")


def get_group_option(group_id: str | None, key: str) -> bool:
    """读群级开关；没有配置时回落到全局默认。"""
    _name, default = FEATURES.get(key, ("", False))
    if not group_id:
        return default
    value = _load().get(str(group_id), {}).get(key)
    return default if value is None else bool(value)


def set_group_option(group_id: str, key: str, enabled: bool) -> None:
    data = _load()
    entry = data.setdefault(str(group_id), {})
    entry[key] = enabled
    _save(data)


def _is_group_admin(ev: Event) -> bool:
    """群管理员判定：GsCore 把用户权限放在 ``user_pm``，0/1 视为管理员。"""
    try:
        return int(getattr(ev, "user_pm", 6)) <= 1
    except (TypeError, ValueError):
        return False


@sv_ow_group.on_command("群配置", block=True)
async def ow_group_config(bot: Bot, ev: Event):
    group_id = str(ev.group_id or "")
    if not group_id:
        await send_text(bot, ev, "⚠️ 群配置只能在群聊里用")
        return
    from ..args import tokenize

    tokens = tokenize(ev.text)
    if not tokens:
        lines = [f"📋 本群配置（{group_id}）"]
        for key, (name, _default) in FEATURES.items():
            state = "✅ 开" if get_group_option(group_id, key) else "❌ 关"
            lines.append(f"• {name}：{state}")
        lines.append("")
        lines.append("修改：ow群配置 <项> 开|关")
        lines.append("可选项：" + " / ".join(FEATURES))
        await send_text(bot, ev, "\n".join(lines))
        return
    if not _is_group_admin(ev):
        await send_text(bot, ev, "⚠️ 只有管理员可以改群配置")
        return
    if len(tokens) < 2:
        await send_text(bot, ev, "❌ 用法：ow群配置 <项> 开|关")
        return
    key, action = tokens[0], tokens[1]
    if key not in FEATURES:
        await send_text(bot, ev, f"❌ 未知配置项：{key}\n可选项：" + " / ".join(FEATURES))
        return
    enabled = action in ("开", "开启", "on", "true", "1")
    set_group_option(group_id, key, enabled)
    name = FEATURES[key][0]
    await send_text(bot, ev, f"✅ 本群【{name}】已{'开启' if enabled else '关闭'}")
