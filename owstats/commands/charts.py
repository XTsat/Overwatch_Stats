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


@sv_ow_charts.on_command(("快速强度", "竞技强度"), block=True)
async def ow_strength(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    competitive = ev.command == "竞技强度"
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


@sv_ow_charts.on_command(("快速云图", "竞技云图"), block=True)
async def ow_hero_treemap(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    competitive = ev.command == "竞技云图"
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


@sv_ow_charts.on_command("地图云图", block=True)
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


@sv_ow_charts.on_command("威能", block=True)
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


@sv_ow_charts.on_command("英雄", block=True)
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


@sv_ow_charts.on_command("分布", block=True)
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
