"""资讯 / 榜单 / 百科类指令：百科、省榜、绝活榜、对比、商店、赛事、活动、更新。"""

from __future__ import annotations

from typing import Any

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..args import extract_keywords, is_bnet, normalize_bnet, parse_int, parse_role, tokenize
from ..context import maintenance_message, render, resolve_pair_targets
from ..reply import send_text

sv_ow_info = SV("ow资讯榜单", priority=5)

_PATCH_KINDS = ("latest", "small", "big")


@sv_ow_info.on_command(
    "百科",
    block=True,
    to_ai="""查询某个英雄的资料卡（机制、技能、玩法要点），可附带一个具体问题。
用户问「猎空怎么玩」「这个英雄的技能是什么」「某英雄对线思路」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的内容。

Args:
    text: 英雄名，可在后面追一个具体问题，例如 "猎空" 或 "安娜 怎么奶量更高"。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋英雄资料：技能、定位、克制关系",
    ],
    aliases=[
        "守望先锋·百科",
        "守望先锋·英雄资料",
    ],
)
async def ow_hero_wiki(bot: Bot, ev: Event):
    positional, _fields = extract_keywords(tokenize(ev.text))
    if not positional:
        await send_text(bot, ev, "❌ 请给出英雄名，例如：ow百科 猎空")
        return
    hero = positional[0]
    payload: dict[str, Any] = {"hero": hero}
    if len(positional) > 1:
        payload["question"] = " ".join(positional[1:])
    await render(
        bot,
        ev,
        "/ow-hero-wiki/image",
        payload,
        progress=f"正在查询 {hero} 的英雄资料",
        command="百科",
    )


@sv_ow_info.on_command(
    "省榜",
    block=True,
    to_ai="""查询某个省份的守望先锋天梯省榜（按职责）。
用户问「北京坦克省榜」「广东输出排行」「省榜第几」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 省份 + 职责，职责只认 tank / dps / healer / open（也认 坦克/输出/治疗/开放），
          例如 "北京 tank"、"广东 输出"。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋省级排行榜（按省份的战力排名）",
    ],
    aliases=[
        "守望先锋·省榜",
        "守望先锋·省份排行榜",
    ],
)
async def ow_rank_leaderboard(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    province = positional[0] if positional else ""
    role = parse_role(positional[1]) if len(positional) > 1 else None
    if not province or not role:
        await send_text(
            bot, ev, "❌ 请输入省份与职责，例如：ow省榜 北京 tank\n支持的位置：tank / dps / healer / open"
        )
        return
    await render(
        bot,
        ev,
        "/dashen-rank-leaderboard/image",
        {"province": province, "role": role},
        progress=f"正在获取 {province} 的 {role} 省榜",
        command="省榜",
    )


@sv_ow_info.on_command(
    "绝活榜",
    block=True,
    to_ai="""查询某个省份某个英雄的绝活榜（专精玩家排名）。
用户问「北京猎空绝活榜」「某省某英雄排行」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 省份 + 英雄名，可按需加 "开放"（开放队列；默认预设队列），
          例如 "北京 猎空"、"广东 安娜 开放"。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋绝活（单项英雄专精）榜单",
    ],
    aliases=[
        "守望先锋·绝活榜",
        "守望先锋·英雄专精榜",
    ],
)
async def ow_hero_leaderboard(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, fields = extract_keywords(tokenize(ev.text))
    province = positional[0] if positional else ""
    hero = positional[1] if len(positional) > 1 else ""
    if not province or not hero:
        await send_text(bot, ev, "❌ 请输入省份与英雄名，例如：ow绝活榜 北京 猎空 [开放]")
        return
    mode = str(fields.get("lb_mode") or "preset")
    label = "开放队列" if mode == "open" else "预设"
    await render(
        bot,
        ev,
        "/dashen-hero-leaderboard/image",
        {"province": province, "hero": hero, "mode": mode},
        progress=f"正在获取 {province} 的 {hero}（{label}）绝活榜",
        command="绝活榜",
    )


@sv_ow_info.on_command(
    "对比",
    block=True,
    to_ai="""对比两个玩家的核心指标（数据、英雄、胜负），可限定英雄或赛季。
用户问「我和他谁强」「对比一下这两个人」「A 和 B 谁的猎空更好」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 两个战网 ID（空格分隔）+ 可选英雄 + 可选赛季号，
          例如 "甲#1234 乙#5678 猎空 15"；只给一个 ID 时和说话人自己比。
          也可用 at_user_id 指定其中一个人，另一个照样写在 text 里。
""",
    timeout=900,
    background=True,
    covers=[
        "两名守望先锋玩家的数据对比图（可指定英雄与赛季）",
    ],
    aliases=[
        "守望先锋·对比",
        "守望先锋·两个人谁更强",
    ],
)
async def ow_hero_compare(bot: Bot, ev: Event):
    positional, fields = extract_keywords(tokenize(ev.text))
    explicit = [normalize_bnet(t) for t in positional if is_bnet(t)]
    players, error = await resolve_pair_targets(
        ev,
        explicit,
        usage="ow对比 玩家A#1234 玩家B#5678 [英雄]，或 ow对比 @甲 @乙 [英雄]",
    )
    if error:
        await send_text(bot, ev, error)
        return
    payload: dict[str, Any] = {
        "player1": players[0],
        "player2": players[1],
        "mode": fields.get("game_mode") or "competitive",
    }
    # 参数里可能混着英雄名和赛季号：纯数字当赛季，其余当英雄，
    # 否则「ow对比 甲#1 乙#2 15」会把 15 当英雄名发出去。
    heroes = [t for t in positional if not is_bnet(t) and parse_int(t) is None]
    if heroes:
        payload["hero"] = heroes[0]
    seasons = [parse_int(t) for t in positional if not is_bnet(t) and parse_int(t) is not None]
    if seasons:
        payload["season"] = seasons[0]
    await render(
        bot,
        ev,
        "/dashen-hero-compare/image",
        payload,
        progress=f"正在对比 {players[0]} 与 {players[1]}",
        command="对比",
    )


@sv_ow_info.on_command(
    "商店",
    block=True,
    to_ai="""查询今日精选商店（在售皮肤与价格）。
用户问「今天商店有什么」「今日精选」「商店刷新了什么」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的商品列表。

Args:
    text: 无需参数，留空即可。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋今日精选商店内容",
    ],
    aliases=[
        "守望先锋·商店",
        "守望先锋·今天商店有什么",
    ],
)
async def ow_shop(bot: Bot, ev: Event):
    await render(bot, ev, "/ow-shop/image", {}, progress="正在获取今日精选商店")


@sv_ow_info.on_command(
    "赛事",
    block=True,
    to_ai="""查询当前守望先锋赛事的对阵与赛程。
用户问「今天有什么比赛」「赛事对阵」「赛程」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的对阵。

Args:
    text: 无需参数，留空即可。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋当前赛事对阵与赛程",
    ],
    aliases=[
        "守望先锋·赛事",
        "守望先锋·比赛赛程",
    ],
)
async def ow_esports(bot: Bot, ev: Event):
    await render(bot, ev, "/ow-esports/image", {}, progress="正在获取实时赛事对阵")


@sv_ow_info.on_command(
    # 「活动」是「ow更新 big」的别名（README 与 ow帮助 都写了 ow活动），
    # 只注册 "更新" 会让它永远不触发。
    ("更新", "活动"),
    block=True,
    to_ai="""查询守望先锋补丁说明（更新日志）。
用户问「这次更新了什么」「新补丁改动」「大版本更新」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的条目。

Args:
    text: 补丁类型，只能是 latest（最新，默认）/ small（小型补丁）/ big（大版本）；
          留空 = latest。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋补丁说明（更新日志，含活动详情）",
    ],
    aliases=[
        "守望先锋·更新日志",
        "守望先锋·版本更新内容",
        "守望先锋·活动",
    ],
)
async def ow_patch_notes(bot: Bot, ev: Event):
    """``ow更新 [latest|small|big]``；``ow活动`` 是 ``ow更新 big`` 的别名。"""
    if ev.command == "活动":
        kind = "big"
    else:
        tokens = tokenize(ev.text)
        kind = tokens[0] if tokens else "latest"
    if kind not in _PATCH_KINDS:
        await send_text(bot, ev, "❌ 参数错误，支持：latest / small / big\n例如：ow更新 small")
        return
    await render(bot, ev, "/patch-notes/image", {"patch_kind": kind}, progress=f"正在拉取 {kind} 更新日志")


@sv_ow_info.on_command(
    "banpick",
    block=True,
    to_ai="""查询天梯选禁用（Ban/Pick）排行。
用户问「现在 ban 谁」「选禁用排行」「天梯禁用率」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 可选 快速/竞技 与段位（青铜…英杰），例如 "竞技 大师"；留空 = 竞技全段位。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋天梯选禁用（Ban/Pick）排行",
    ],
    aliases=[
        "守望先锋·banpick",
        "守望先锋·选禁排行",
    ],
)
async def ow_banpick(bot: Bot, ev: Event):
    _positional, fields = extract_keywords(tokenize(ev.text))
    payload: dict[str, Any] = {
        "view": "ranking",
        "game_mode": fields.get("game_mode") or "competitive",
        "mmr": fields.get("mmr") or "all",
    }
    await render(bot, ev, "/ow-hero-pick-rate/image", payload, progress="正在获取天梯选禁用排行")

