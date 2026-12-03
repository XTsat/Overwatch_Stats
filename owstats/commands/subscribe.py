"""订阅推送：把「今日战绩」按天推到群里。

GsCore 的订阅是持久化的（数据库里一行），重启不丢；调度用 ``gsuid_core.aps``。
AstrBot 版没有这个能力，属于移植到 GsCore 后新增的功能。
"""

from __future__ import annotations

import asyncio

from gsuid_core.aps import scheduler
from gsuid_core.bot import Bot
from gsuid_core.gss import gss
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.segment import MessageSegment
from gsuid_core.subscribe import gs_subscribe
from gsuid_core.sv import SV

from .. import accounts as acc_db
from .. import config as cfg
from ..backend import request_image
from ..reply import send_text

sv_ow_sub = SV("ow订阅", priority=5)

TASK_NAME = "ow今日战绩"


@sv_ow_sub.on_command("订阅", block=True)
async def ow_subscribe(bot: Bot, ev: Event):
    """订阅每天推送自己的今日战绩。"""
    bnet = await acc_db.get_current_bnet(ev.user_id, ev.bot_id)
    if not bnet:
        await send_text(bot, ev, "❌ 先绑定战网 ID 再订阅：ow绑定 昵称#12345")
        return
    await gs_subscribe.add_subscribe("single", TASK_NAME, ev, extra_message=bnet)
    await send_text(bot, ev, f"✅ 已订阅「{TASK_NAME}」，每天会把这个账号的今日战绩推到这里\n发「ow退订」可取消")


@sv_ow_sub.on_command("退订", block=True)
async def ow_unsubscribe(bot: Bot, ev: Event):
    await gs_subscribe.delete_subscribe("single", TASK_NAME, ev)
    await send_text(bot, ev, f"✅ 已取消「{TASK_NAME}」订阅")


def _push_hour() -> int:
    """推送小时数：配置值非法时回退 21，避免加载期抛异常。"""
    try:
        hour = int(cfg.get_config("subscribe_hour") or 21)
    except (TypeError, ValueError):
        return 21
    return hour if 0 <= hour <= 23 else 21


@scheduler.scheduled_job(
    "cron",
    hour=_push_hour(),
    minute=0,
    id="overwatchstats_daily_push",
    name="OverwatchStats 今日战绩推送",
    max_instances=1,
    coalesce=True,
)
async def push_daily() -> None:
    """按订阅表逐个推送；单条失败不影响其它目标。"""
    if not bool(cfg.get_config("subscribe_enabled")):
        return
    try:
        subs = await gs_subscribe.get_subscribe(TASK_NAME)
    except Exception as exc:  # noqa: BLE001 - 订阅表读失败不该拖垮调度
        logger.warning(f"[OverwatchStats] 读取订阅失败: {exc}")
        return
    if not subs:
        return
    logger.info(f"[OverwatchStats] 今日战绩推送启动，共 {len(subs)} 个目标")
    for sub in subs:
        bnet = str(getattr(sub, "extra_message", "") or "").strip()
        if not bnet:
            continue
        image, error, _code = await request_image("/dashen-summary/today/image", {"bnet_id": bnet})
        if not image:
            # 没有对局属于正常情况，不刷 warning
            logger.debug(f"[OverwatchStats] 定时推送跳过 {bnet}: {error}")
            continue
        target_id = str(getattr(sub, "group_id", "") or getattr(sub, "user_id", "") or "")
        user_type = "group" if getattr(sub, "group_id", None) else "direct"
        bot_id = str(getattr(sub, "bot_id", "") or "")
        try:
            for active_bot in gss.active_bot.values():
                await active_bot.target_send(
                    MessageSegment.image(image),
                    user_type,
                    target_id,
                    bot_id,
                    str(getattr(sub, "bot_self_id", "") or ""),
                    "",
                )
        except Exception as exc:  # noqa: BLE001 - 单个目标失败继续下一个
            logger.warning(f"[OverwatchStats] 推送发送失败 {target_id}: {exc}")
            continue
        await asyncio.sleep(1)
    logger.info("[OverwatchStats] 今日战绩推送完成")
