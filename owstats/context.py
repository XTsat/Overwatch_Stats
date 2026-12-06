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
from .autodeploy import ensure_backend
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


def _at_uids(ev: Event) -> list[str]:
    """消息里被 @ 的人：按出现顺序去重。

    ``ev.at`` 只是**最后一个**被 @ 的人（宿主逐个覆盖），一次 @ 多人时必须读
    ``ev.at_list``；适配器只给 ``ev.at`` 时退回单值。
    """
    raw = [str(item) for item in (getattr(ev, "at_list", None) or []) if str(item)]
    if not raw and getattr(ev, "at", None):
        raw = [str(ev.at)]
    unique: list[str] = []
    for uid in raw:
        if uid not in unique:
            unique.append(uid)
    return unique


async def resolve_target(
    ev: Event,
    arg: str,
    *,
    allow_at: bool = True,
) -> tuple[str | None, str | None]:
    """解析「这次要查谁」。

    优先级：显式参数 > @某人（只认一个） > 自己的绑定。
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
    at_uids = _at_uids(ev)
    if allow_at and len(at_uids) > 1:
        # 单目标指令一次 @ 多人时，取谁都是猜；明确让用户换「同玩 / 对比」或只 @ 一个
        return None, "❌ 一次只能 @ 一个人；要对比两个人请用「ow同玩」或「ow对比」"
    if allow_at and at_uids:
        target = await acc_db.get_current_bnet(at_uids[0], ev.bot_id)
        if target:
            return target, None
        return None, "❌ 你 @ 的这位还没有绑定战网 ID，让他先发送「ow 绑定 昵称#数字」"
    own = await acc_db.get_current_bnet(ev.user_id, ev.bot_id)
    if own:
        return own, None
    return None, "❌ 你还没有绑定战网 ID，请先发送「ow 绑定 昵称#12345」"


async def resolve_at_targets(ev: Event) -> tuple[list[str], str | None]:
    """把消息里 @ 的人按顺序解析成他们**当前账号**的战网 ID。

    只用于需要两个人的指令；单目标查询仍走 :func:`resolve_target`。
    返回 ``(战网ID列表, 错误文案)``，同一人重复 @ 只算一次。
    """
    uids = _at_uids(ev)
    targets: list[str] = []
    for index, uid in enumerate(uids, 1):
        bnet = await acc_db.get_current_bnet(uid, ev.bot_id)
        if not bnet:
            who = "你 @ 的人" if len(uids) == 1 else f"你 @ 的第 {index} 个人"
            return [], f"❌ {who}还没有绑定战网 ID，让他先发「ow绑定 昵称#12345」"
        if bnet not in targets:
            targets.append(bnet)
    return targets, None


async def resolve_pair_targets(
    ev: Event,
    explicit: list[str],
    *,
    usage: str,
) -> tuple[list[str], str | None]:
    """解析需要**两个**人的指令（``ow同玩`` / ``ow对比``）。

    目标按顺序拼接：显式战网 ID → 被 @ 的人；只有一个人时补上自己的当前账号
    （与 ``ow同玩 玩家#1234`` 的老行为一致）。返回 ``(两个战网ID, 错误文案)``。
    """
    explicit = [bnet for bnet in explicit if bnet]
    unique: list[str] = []
    for bnet in explicit:
        if bnet not in unique:
            unique.append(bnet)

    at_uids = _at_uids(ev)
    if len(unique) >= 2:
        if at_uids:
            return [], "❌ 已经写了两个战网 ID，就不要再 @ 人了，二选一"
        if len(unique) > 2:
            return [], "❌ 最多只能比两个人：发两个战网 ID，或 @ 两个人"
        return unique, None

    at_targets, error = await resolve_at_targets(ev)
    if error:
        return [], error
    merged: list[str] = list(unique)
    for bnet in at_targets:
        if bnet not in merged:
            merged.append(bnet)

    if len(merged) > 2:
        return [], "❌ 最多只能比两个人：发两个战网 ID，或 @ 两个人"
    if len(merged) == 2:
        return merged, None
    if len(merged) == 1:
        if len(unique) + len(at_uids) >= 2:
            # 给了两个来源却只解析出一个账号（典型：两个 @ 挂的是同一个战网）
            return [], "❌ 给的两个目标其实是同一个战网账号，换一个人再比"
        own = await acc_db.get_current_bnet(ev.user_id, ev.bot_id)
        if not own:
            return [], f"❌ 还需要另一个人的战网 ID（{usage}），或者先绑定你自己的战网 ID"
        if own == merged[0]:
            return [], "❌ 两个目标不能是同一个人"
        return [own, merged[0]], None
    return [], f"❌ 需要两个人的战网 ID，例如：{usage}"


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

    统一处理：封禁拦截、按需自动安装后端、进度提示、错误码翻译、
    软错误（无对局）的友好文案。
    """
    # 维护模式在这里统一拦：所有出图指令都必须走 render，
    # 逐条命令各写一份必然漏（历史上就漏了 9 条，导致 ow封禁 期间照样能查）。
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return False
    banned, remain = violation.check_ban(ev, command or endpoint)
    if banned:
        message = violation.BAN_MESSAGE.format(
            command=command or endpoint,
            remain=violation.remain_text(remain),
        )
        await send_text(bot, ev, message)
        return False
    if progress:
        await send_progress(bot, ev, progress)
    # 后端没起来就地起（填了「后端地址」的用户不受影响，见 autodeploy.py）。
    # 传 ev 是为了让「是否允许下载安装」按触发者身份判断：普通群友不会引起下载。
    ready, hint = await ensure_backend(ev)
    if not ready:
        await send_text(bot, ev, hint)
        return False
    image, error, code = await request_image(
        endpoint,
        payload,
        timeout=timeout,
        # 管理员/白名单走「单独后端」时才传 True（配置没开时 backend 层自己忽略）
        privileged=user_is_privileged(ev),
    )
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
