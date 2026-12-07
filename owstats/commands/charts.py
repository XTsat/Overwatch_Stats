"""强度 / 云图 / 威能 / 英雄 Pick / 段位分布 指令。"""

from __future__ import annotations

from typing import Any

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..args import extract_keywords, is_bnet, normalize_bnet, parse_int, tokenize
from ..context import maintenance_message, render, resolve_target
from ..reply import send_text

sv_ow_charts = SV("ow进阶图表", priority=5)


async def _strength(bot: Bot, ev: Event, *, competitive: bool) -> None:
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    bnet_arg = ""
    limit: int | None = None
    for token in positional:
        digit = parse_int(token)
        if digit is not None:
            limit = digit
        else:
            bnet_arg = normalize_bnet(token)
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    payload: dict[str, Any] = {"bnet_id": target, "include_previous_season": True}
    if limit is not None:
        payload["limit"] = max(3, min(12, limit))
    label = "竞技" if competitive else "快速"
    await render(
        bot,
        ev,
        "/dashen-competitive-strength/image" if competitive else "/dashen-quick-strength/image",
        payload,
        progress=f"正在评估 {target} 的{label}强度指数",
        command="强度",
    )


@sv_ow_charts.on_command(
    "快速强度",
    block=True,
    to_ai="""查询某玩家在快速模式下的强度指数图（按近期对局表现打分）。
用户问「我快速打得怎么样」「快速强度多少」「最近快速水平如何」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"，可再加对局数 3-12（例如 "玩家#123 10"）；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "某个玩家在守望先锋快速模式下的强度指数图（按他自己近期对局表现打分，不是英雄强度榜）",
    ],
    aliases=[
        "守望先锋·快速强度",
        "守望先锋·快速打得怎么样",
    ],
)
async def ow_quick_strength(bot: Bot, ev: Event):
    await _strength(bot, ev, competitive=False)


@sv_ow_charts.on_command(
    "竞技强度",
    block=True,
    to_ai="""查询某玩家在竞技模式下的强度指数图（按近期对局表现打分）。
用户问「我竞技什么水平」「竞技强度多少」「排位表现怎么样」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"，可再加对局数 3-12（例如 "玩家#123 10"）；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "某个玩家在守望先锋竞技模式下的强度指数图（按他自己近期对局表现打分，不是英雄强度榜）",
    ],
    aliases=[
        "守望先锋·竞技强度",
        "守望先锋·排位打得怎么样",
    ],
)
async def ow_competitive_strength(bot: Bot, ev: Event):
    await _strength(bot, ev, competitive=True)


async def _treemap(bot: Bot, ev: Event, *, competitive: bool) -> None:
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    bnet_arg = ""
    season: str | None = None
    for token in positional:
        if token.isdigit():
            season = token
        else:
            bnet_arg = normalize_bnet(token)
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    payload: dict[str, Any] = {
        "bnet_id": target,
        "mode": "competitive" if competitive else "quick",
        "include_previous_season": True,
    }
    if season:
        payload["season"] = season
    label = "竞技" if competitive else "快速"
    await render(
        bot,
        ev,
        "/dashen-hero-treemap/image",
        payload,
        progress=f"正在统计 {target} 的{label}英雄云图",
        command="云图",
    )


@sv_ow_charts.on_command(
    "快速云图",
    block=True,
    to_ai="""查询某玩家在快速模式下的英雄使用率矩形树图（按时间占比，一眼看出主玩英雄）。
用户问「我快速都玩什么英雄」「英雄云图」「哪个英雄玩得多」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的内容。

Args:
    text: 战网 ID，形如 "昵称#12345"，可再加赛季号（例如 "玩家#123 15"）；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋快速模式英雄表现云图",
    ],
    aliases=[
        "守望先锋·快速云图",
        "守望先锋·快速模式英雄分布图",
    ],
)
async def ow_quick_treemap(bot: Bot, ev: Event):
    await _treemap(bot, ev, competitive=False)


@sv_ow_charts.on_command(
    "竞技云图",
    block=True,
    to_ai="""查询某玩家在竞技模式下的英雄使用率矩形树图（按时间占比）。
用户问「我竞技玩什么英雄」「竞技英雄云图」「排位主玩谁」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的内容。

Args:
    text: 战网 ID，形如 "昵称#12345"，可再加赛季号（例如 "玩家#123 15"）；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋竞技模式英雄表现云图",
    ],
    aliases=[
        "守望先锋·竞技云图",
        "守望先锋·竞技模式英雄分布图",
    ],
)
async def ow_competitive_treemap(bot: Bot, ev: Event):
    await _treemap(bot, ev, competitive=True)


@sv_ow_charts.on_command(
    "地图云图",
    block=True,
    to_ai="""查询某玩家本赛季的地图分布云图（常打哪些地图、各占多少）。
用户问「我常打哪些地图」「地图云图」「地图占比」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的内容。

Args:
    text: 战网 ID，形如 "昵称#12345"；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋地图维度的英雄表现云图",
    ],
    aliases=[
        "守望先锋·地图云图",
        "守望先锋·各地图英雄表现",
    ],
)
async def ow_map_treemap(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    bnet_arg = next((normalize_bnet(t) for t in positional if is_bnet(t)), "")
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    await render(
        bot,
        ev,
        "/dashen-map-treemap/image",
        {"bnet_id": target},
        progress=f"正在统计 {target} 本赛季的地图分布",
        command="云图",
    )


@sv_ow_charts.on_command(
    "威能",
    block=True,
    to_ai="""查询某个英雄的威能（Perk）与机制数据图。
用户问「猎空的威能是什么」「这个英雄的威能怎么点」「威能介绍」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的内容。

Args:
    text: 英雄名，例如 "猎空"、"安娜"、"毛加"。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋威能（天赋）选择率与胜率榜",
    ],
    aliases=[
        "守望先锋·威能",
        "守望先锋·天赋选择率",
    ],
)
async def ow_hero_perk(bot: Bot, ev: Event):
    positional, _fields = extract_keywords(tokenize(ev.text))
    hero = next((t for t in positional if not is_bnet(t)), "")
    if not hero:
        await send_text(bot, ev, "❌ 请给出英雄名，例如：ow威能 猎空")
        return
    await render(
        bot,
        ev,
        "/ow-hero-perk/image",
        {"hero": hero},
        progress=f"正在提取 {hero} 的威能数据",
        command="威能",
    )


@sv_ow_charts.on_command(
    "英雄",
    block=True,
    to_ai="""查询某个英雄的天梯 Pick 率历史走势图。
用户问「猎空现在 pick 率多少」「某个英雄在钻石段位的出场率」「英雄热度走势」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 英雄名，可再带 快速/竞技 与段位（青铜/白银/黄金/白金/钻石/大师/宗师/英杰），
          例如 "猎空 竞技 钻石"；只给英雄名时默认竞技、全段位。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋单个英雄的详细数据与榜单",
    ],
    aliases=[
        "守望先锋·英雄数据",
        "守望先锋·某个英雄怎么样",
    ],
)
async def ow_hero_pick(bot: Bot, ev: Event):
    positional, fields = extract_keywords(tokenize(ev.text))
    hero = next((t for t in positional if not is_bnet(t)), "")
    if not hero:
        await send_text(bot, ev, "❌ 请给出英雄名，例如：ow英雄 猎空 竞技 钻石")
        return
    payload: dict[str, Any] = {
        "view": "history",
        "game_mode": fields.get("game_mode") or "competitive",
        "mmr": fields.get("mmr") or "all",
        "hero": hero,
    }
    await render(
        bot,
        ev,
        "/ow-hero-pick-rate/image",
        payload,
        progress=f"正在读取 {hero} 的天梯 Pick 率走势",
        command="英雄",
    )


@sv_ow_charts.on_command(
    "分布",
    block=True,
    to_ai="""查询全服天梯环境分布图（英雄与职责占比）。
用户问「现在天梯什么环境」「各段位都在玩什么」「英雄分布」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 可选 快速/竞技 与段位（青铜…英杰），例如 "竞技 钻石"；留空 = 竞技全段位。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋英雄/段位的分布统计图",
    ],
    aliases=[
        "守望先锋·分布",
        "守望先锋·英雄登场分布",
    ],
)
async def ow_distribution(bot: Bot, ev: Event):
    _positional, fields = extract_keywords(tokenize(ev.text))
    payload: dict[str, Any] = {
        "view": "overview",
        "game_mode": fields.get("game_mode") or "competitive",
        "mmr": fields.get("mmr") or "all",
    }
    await render(
        bot,
        ev,
        "/ow-hero-pick-rate/image",
        payload,
        progress="正在统计全服天梯环境分布",
        command="英雄",
    )
