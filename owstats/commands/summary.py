"""战绩总结类指令：今日 / 昨日 / 本周 / 赛季。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import accounts as acc_db
from ..args import parse_int, tokenize
from ..context import maintenance_message, mode_filter_message, render, resolve_target
from ..reply import send_text

sv_ow_summary = SV("ow战绩总结", priority=5)


async def _summary(
    bot: Bot, ev: Event, endpoint: str, label: str, command: str, timeout: int = 600
) -> bool:
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return False
    blocked_mode = mode_filter_message(ev, command, "统计范围里快速和竞技混在一起，接口没有模式参数。")
    if blocked_mode:
        await send_text(bot, ev, blocked_mode)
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


@sv_ow_summary.on_command(
    "今日",
    block=True,
    to_ai="""查询某玩家过去 24 小时的守望先锋战绩总结图（对局数、胜率、英雄、数据亮点）。
用户问「今天打得怎么样」「今日战绩」「今天赢了几把」「今天上分了吗」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"；留空 = 查说话人自己绑定的账号。
          也可以用 at_user_id 指定被 @ 的人。
          不要带「快速」「竞技」：这个接口没有模式参数，带了会被拒绝。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋今日战绩图（当天全部对局聚合）",
    ],
    aliases=[
        "守望先锋·今日战绩",
        "守望先锋·今天打得怎么样",
    ],
)
async def ow_today(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/today/image", "今日总结", "今日")


@sv_ow_summary.on_command(
    "昨日",
    block=True,
    to_ai="""查询某玩家昨天的守望先锋战绩总结图。
用户问「昨天打得怎么样」「昨日战绩」「昨晚赢了几把」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人；不要带「快速」「竞技」。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋昨日战绩图",
    ],
    aliases=[
        "守望先锋·昨日战绩",
        "守望先锋·昨天打得怎么样",
    ],
)
async def ow_yesterday(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/yesterday/image", "昨日总结", "昨日")


@sv_ow_summary.on_command(
    "本周",
    block=True,
    to_ai="""查询某玩家本周（周一到今天）的守望先锋战绩总结图。
用户问「这周打得怎么样」「本周战绩」「一周数据」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人；不要带「快速」「竞技」。
""",
    timeout=900,
    background=True,
    covers=[
        "守望先锋本周战绩图（近七天聚合）",
    ],
    aliases=[
        "守望先锋·本周战绩",
        "守望先锋·这周战绩",
    ],
)
async def ow_week(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/week/image", "周度总结", "本周", timeout=900)


@sv_ow_summary.on_command(
    "赛季",
    block=True,
    to_ai="""查询某玩家整赛季的长图总结（战绩、英雄、段位变化）。
用户问「这赛季怎么样」「赛季总结」「整个赛季的战绩」时调用。
需要该用户已经发过 ow扫码 登录大神账号，否则会被拦下并提示先登录——遇到这个提示就转告用户，不要自己补参数。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 赛季号（纯数字，如 "15"）；留空 = 本赛季。
          这条固定用说话人的「当前账号」及其大神凭据；要查另一个号，
          先调 ow_switch_account 切过去再调用本工具。
""",
    timeout=900,
    background=True,
    covers=[
        "守望先锋赛季战绩总览（需要大神凭据）",
    ],
    aliases=[
        "守望先锋·赛季战绩",
        "守望先锋·赛季数据",
    ],
)
async def ow_season(bot: Bot, ev: Event):
    """赛季总结长图：上游要求直接传 token + role_id，用**当前账号**的凭据。

    账号 = 战网 + 挂在它上面的大神凭据（`overwatchdashen` 已并入账号表），
    所以切账号就等于切赛季，不会出现「战网是 A、赛季查 B」的错位。
    """
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    blocked_mode = mode_filter_message(ev, "赛季", "整赛季汇总里快速和竞技也是混算的。")
    if blocked_mode:
        await send_text(bot, ev, blocked_mode)
        return

    account = await acc_db.get_current(str(ev.user_id), ev.bot_id)
    if account is None:
        await send_text(
            bot,
            ev,
            "❌ 你还没有账号：\n1. 发「ow绑定 昵称#12345」\n2. 发「ow扫码」登录大神（会挂到这个账号上）",
        )
        return
    if not account.bnet_id:
        await send_text(
            bot,
            ev,
            "❌ 这个账号还没绑定战网 ID。\n发「ow绑定 昵称#12345」，会补到这条账号上。",
        )
        return
    if not account.has_credential:
        tip = (
            f"❌ 当前账号【{account.bnet_id}】还没登录大神账号。\n"
            "发「ow扫码」，登录成功后会自动挂到这个账号上。"
        )
        items = await acc_db.list_accounts(str(ev.user_id), ev.bot_id)
        for index, item in enumerate(items, 1):
            if item.bnet_id != account.bnet_id and item.ready:
                tip += f"\n或者发「ow账号 {index}」切到已登录的【{item.bnet_id}】。"
                break
        await send_text(bot, ev, tip)
        return
    if not account.has_token:
        await send_text(
            bot,
            ev,
            f"❌ 当前账号【{account.bnet_id}】的 role_id {account.role_id} 还缺 token。\n"
            "token 需要在「大神 App」里取一次（年度有效），然后发「ow登录」按页面提示补进来。",
        )
        return

    season = next((parse_int(t) for t in tokenize(ev.text) if parse_int(t) is not None), None)
    label = f"S{season}" if season else "本赛季"
    await render(
        bot,
        ev,
        "/dashen-summary/season/image",
        account.season_payload(season),
        progress=f"正在生成 {account.bnet_id} 的 {label} 赛季总结，约需 1-2 分钟",
        timeout=900,
        command="赛季",
    )
