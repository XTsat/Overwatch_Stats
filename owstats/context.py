"""指令共用的上下文工具：解析查询目标、维护模式、出图发送。

把「解析谁 / 能不能查 / 怎么发」收敛在这里，各命令只剩「调哪个后端接口」。
"""

from __future__ import annotations

import re

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event

from . import accounts as acc_db
from . import config as cfg
from . import violation
from .args import tokenize
from .backend import request_image
from .const import DEFAULT_TIMEOUT
from .reply import send_image, send_text

# 战网 ID：昵称#数字（兼容全角 ＃）。昵称可含中文、空格以外字符。
_BNET_RE = re.compile(r"^[^#＃\s]{1,32}[#＃]\d{3,8}$")

_PROGRESS_ICONS = {
    "emoji": "⏳",
    "text": "",
}

# 「快速/竞技」这两个关键词能真正生效的指令才有 game_mode 参数；
# 下面这些聚合类指令见到它们要明确拒绝，而不是静默丢掉参数。
_MODE_FILTER_KEYWORDS = frozenset({"快速", "竞技", "quick", "competitive"})


def is_valid_bnet_id(text: str) -> bool:
    return bool(_BNET_RE.match((text or "").strip()))


def _normalize_bnet_id(text: str) -> str:
    return (text or "").strip().replace("＃", "#")


async def resolve_target(
    ev: Event,
    arg: str,
    *,
    allow_at: bool = True,
) -> tuple[str | None, str | None]:
    """解析「这次要查谁」。

    优先级：显式参数 > @某人 > 自己的绑定。
    返回 ``(战网ID, 错误文案)``，两个不会同时有值。
    """
    text = _normalize_bnet_id(arg)
    if text and is_valid_bnet_id(text):
        return text, None
    if text and not text.isdigit():
        # 允许用户在昵称后漏写 #数字 时给出明确格式提示
        return None, "❌ 战网 ID 格式不对，应为「昵称#数字」，例如 玩家#12345（严格区分大小写）"
    if text.isdigit() and allow_at:
        # 纯数字视为「查第 N 个」这类玩法由各命令自己处理，这里不接管
        return None, None
    if allow_at and ev.at:
        target = await acc_db.get_current_bnet(str(ev.at), ev.bot_id)
        if target:
            return target, None
        return None, "❌ 你 @ 的这位还没有绑定战网 ID，让他先发送「ow 绑定 昵称#数字」"
    own = await acc_db.get_current_bnet(ev.user_id, ev.bot_id)
    if own:
        return own, None
    return None, "❌ 你还没有绑定战网 ID，请先发送「ow 绑定 昵称#12345」"


def user_is_privileged(ev: Event) -> bool:
    """维护模式豁免：管理员或显式白名单。"""
    try:
        if int(getattr(ev, "user_pm", 6)) <= 1:
            return True
    except (TypeError, ValueError):
        pass
    user_id = str(ev.user_id)
    if user_id in [str(x) for x in (cfg.get_config("whitelist_users") or [])]:
        return True
    group_id = str(ev.group_id or "")
    return bool(group_id) and group_id in [str(x) for x in (cfg.get_config("whitelist_groups") or [])]


def maintenance_message(ev: Event) -> str | None:
    """维护模式下给普通用户的拦截文案；豁免用户返回 None。"""
    if not bool(cfg.get_config("maintenance_lock")):
        return None
    if user_is_privileged(ev):
        return None
    return str(cfg.get_config("maintenance_tip") or "🛠 正在维护，稍后再试")


def mode_filter_message(ev: Event, command: str, reason: str) -> str | None:
    """这些指令没法按模式筛，参数里出现「快速/竞技」时给一句明确说明。
    今日 / 昨日 / 本周 / 赛季 / 对局 / 单局 走的是后端按时间范围聚合的图，
    那批接口没有 ``game_mode`` 参数——快速和竞技本来就混在同一段时间里。
    而「竞技」不含 ``#``，不拦的话会被 ``resolve_target`` 当非法战网 ID 丢掉，
    用户拿到一张全模式混算的图却以为是筛过的。

    能真正筛模式的指令（数据 / 分布 / banpick / 英雄 / 强度 / 云图）不要调用这里。
    """
    for token in tokenize(ev.text):
        if token.lower() in _MODE_FILTER_KEYWORDS:
            return (
                f"⚠️ {command}不支持按模式筛选：{reason}\n"
                "要只看某一模式，请用这些指令：\n"
                "• 强度：ow竞技强度 / ow快速强度\n"
                "• 云图：ow竞技云图 / ow快速云图\n"
                "• 榜单：owbanpick 竞技 / ow分布 竞技\n"
                "• 玩家卡片：ow数据 竞技"
            )
    return None


async def send_progress(bot: Bot, ev: Event, text: str) -> None:
    """处理中的进度提示；配置成 none 时不发。

    GsCore 的下行消息没有「贴表情」这种段类型（AstrBot 版走的是
    ``set_msg_emoji_like`` 协议端接口），所以这里只有文字形态，
    默认 ``none`` 不打扰群聊。
    """
    from .commands.group_config import get_group_option

    if not get_group_option(str(ev.group_id or ""), "progress"):
        return
    style = str(cfg.get_config("progress_style") or "none")
    if style == "none":
        return
    icon = _PROGRESS_ICONS.get(style, "⏳")
    await send_text(bot, ev, f"{icon} {text}" if icon else text)


async def render(
    bot: Bot,
    ev: Event,
    endpoint: str,
    payload: dict,
    *,
    progress: str = "",
    timeout: int = DEFAULT_TIMEOUT,
    command: str = "",
) -> bool:
    """请求后端出图并发送。返回是否成功发出。

    统一处理：封禁拦截、进度提示、错误码翻译、软错误（无对局）的友好文案。
    """
    banned, remain = violation.check_ban(ev, command or endpoint)
    if banned:
        await send_text(bot, ev, violation.BAN_MESSAGE.format(command=command or endpoint, remain=violation.remain_text(remain)))
        return False
    if progress:
        await send_progress(bot, ev, progress)
    image, error, code = await request_image(endpoint, payload, timeout=timeout)
    if image:
        return await send_image(bot, ev, image)
    logger.debug(f"[OverwatchStats] {endpoint} 查询失败 code={code} error={error}")
    message = ""
    if error:
        message = str(error.get("message") or "").strip()
    if not message:
        message = "❌ 查询失败，请稍后重试"
    await send_text(bot, ev, message)
    return False
