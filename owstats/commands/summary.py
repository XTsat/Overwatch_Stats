"""战绩总结类指令：今日 / 昨日 / 本周 / 赛季。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import dashen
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
    """赛季总结长图：上游要求直接传 token + role_id，用**提问者自己的**凭据。

    为什么不按战网 ID 查：赛季报告接口收的是 role_id（大神侧角色 ID），
    一个 role_id 就是一个守望账号。以前从插件配置里取 ``accounts[0]``，
    于是不管谁问都查第一个人的赛季；现在按 (user_id, bot_id) 取各自那条，
    没登录过的人直接拦下。
    """
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    credential = await dashen.get_credential(str(ev.user_id), ev.bot_id)
    if credential is None:
        await send_text(
            bot,
            ev,
            "❌ 赛季总结要用你自己的大神账号，你还没有登录过。\n"
            "发「ow扫码」用大神 App 扫一下即可（会自动识别 role_id）。",
        )
        return
    if credential.role_id <= 0:
        await send_text(bot, ev, "❌ 你的大神记录里没有可用的 role_id，请重新发「ow扫码」登录。")
        return
    if not credential.has_token:
        others = [
            (index, item)
            for index, item in enumerate(await dashen.list_credentials(str(ev.user_id), ev.bot_id), 1)
            if item.has_token
        ]
        tip = f"❌ 当前大神账号 role_id {credential.role_id} 还缺 token。\n"
        if others:
            index = others[0][0]
            tip += f"你的第 {index} 个账号（role_id {others[0][1].role_id}）token 是齐的，发「ow账号 {index}」切过去即可。"
        else:
            tip += "token 需要在「大神 App」里取一次（年度有效），然后发「ow登录」按页面提示补进来。"
        await send_text(bot, ev, tip)
        return

    season = next((parse_int(t) for t in tokenize(ev.text) if parse_int(t) is not None), None)
    label = f"S{season}" if season else "本赛季"
    await render(
        bot,
        ev,
        "/dashen-summary/season/image",
        credential.season_payload(season),
        progress=f"正在生成你的 {label} 赛季总结（role_id {credential.role_id}），约需 1-2 分钟",
        timeout=900,
        command="赛季",
    )
