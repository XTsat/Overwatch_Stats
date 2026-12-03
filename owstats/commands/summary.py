"""战绩总结类指令：今日 / 昨日 / 本周 / 赛季。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import config as cfg
from ..args import parse_int, tokenize
from ..context import maintenance_message, render, resolve_target
from ..reply import send_text

sv_ow_summary = SV("ow战绩总结", priority=5)


async def _summary(
    bot: Bot, ev: Event, endpoint: str, label: str, command: str, timeout: int = 600
) -> bool:
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return False
    tokens = tokenize(ev.text)
    bnet_arg = next((t for t in tokens if "#" in t or "＃" in t), "")
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return False
    return await render(
        bot,
        ev,
        endpoint,
        {"bnet_id": target},
        progress=f"正在生成 {target} 的{label}，出图需要一点时间",
        timeout=timeout,
        command=command,
    )


@sv_ow_summary.on_command("今日", block=True)
async def ow_today(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/today/image", "今日总结", "今日")


@sv_ow_summary.on_command("昨日", block=True)
async def ow_yesterday(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/yesterday/image", "昨日总结", "昨日")


@sv_ow_summary.on_command("本周", block=True)
async def ow_week(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/week/image", "周度总结", "本周", timeout=900)


@sv_ow_summary.on_command("赛季", block=True)
async def ow_season(bot: Bot, ev: Event):
    """赛季总结长图：上游要求直接传 token + role_id，不做战网 ID 解析。"""
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    accounts = cfg.get_dashen_accounts()
    if not accounts:
        # 区分「完全没配置」和「只差 token」：扫码已经能自动识别 role_id，
        # 用户很可能只缺 App 侧的年度 token，不该让他以为整条都没配。
        if cfg.has_dashen_role_id():
            only = cfg.get_dashen_accounts(require_token=False)
            rid = only[0]["role_id"] if only else "?"
            await send_text(
                bot,
                ev,
                f"❌ 已经识别到 role_id {rid}，但还缺 token。\n"
                "token 需要在「大神 App」里取一次（年度有效），"
                "然后填到 基础 → 大神账号。",
            )
        else:
            await send_text(
                bot,
                ev,
                "❌ 赛季总结需要配置「基础 → 大神账号」里的 role_id 与 token，当前还没填。",
            )
        return
    account = accounts[0]
    season = next((parse_int(t) for t in tokenize(ev.text) if parse_int(t) is not None), None)
    payload: dict = {"token": account["token"], "role_id": account["role_id"]}
    if season:
        payload["season"] = season
    label = f"S{season}" if season else "本赛季"
    await render(
        bot,
        ev,
        "/dashen-summary/season/image",
        payload,
        progress=f"正在生成 {label} 赛季总结，约需 1-2 分钟",
        timeout=900,
        command="赛季",
    )
