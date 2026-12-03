"""资讯 / 榜单 / 百科类指令：百科、省榜、绝活榜、对比、商店、赛事、活动、更新。"""

from __future__ import annotations

from typing import Any

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..args import extract_keywords, is_bnet, normalize_bnet, parse_int, parse_role, tokenize
from ..context import maintenance_message, render
from ..reply import send_text

sv_ow_info = SV("ow资讯榜单", priority=5)

_PATCH_KINDS = ("latest", "small", "big")


@sv_ow_info.on_command("百科", block=True)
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


@sv_ow_info.on_command("省榜", block=True)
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


@sv_ow_info.on_command("绝活榜", block=True)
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


@sv_ow_info.on_command("对比", block=True)
async def ow_hero_compare(bot: Bot, ev: Event):
    positional, fields = extract_keywords(tokenize(ev.text))
    players = [normalize_bnet(t) for t in positional if is_bnet(t)]
    if len(players) < 2:
        await send_text(bot, ev, "❌ 需要两个战网 ID，例如：ow对比 玩家A#1234 玩家B#5678 [英雄]")
        return
    payload: dict[str, Any] = {
        "player1": players[0],
        "player2": players[1],
        "mode": fields.get("game_mode") or "competitive",
    }
    heroes = [t for t in positional if not is_bnet(t)]
    if heroes:
        payload["hero"] = heroes[0]
    seasons = [parse_int(t) for t in heroes if parse_int(t) is not None]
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


@sv_ow_info.on_command("商店", block=True)
async def ow_shop(bot: Bot, ev: Event):
    await render(bot, ev, "/ow-shop/image", {}, progress="正在获取今日精选商店")


@sv_ow_info.on_command("赛事", block=True)
async def ow_esports(bot: Bot, ev: Event):
    await render(bot, ev, "/ow-esports/image", {}, progress="正在获取实时赛事对阵")


@sv_ow_info.on_command("活动", block=True)
async def ow_activities(bot: Bot, ev: Event):
    await render(bot, ev, "/patch-notes/image", {"patch_kind": "big"}, progress="正在拉取当前版本活动公告")


@sv_ow_info.on_command("更新", block=True)
async def ow_patch_notes(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    kind = tokens[0] if tokens else "latest"
    if kind not in _PATCH_KINDS:
        await send_text(bot, ev, "❌ 参数错误，支持：latest / small / big\n例如：ow更新 small")
        return
    await render(bot, ev, "/patch-notes/image", {"patch_kind": kind}, progress=f"正在拉取 {kind} 更新日志")


@sv_ow_info.on_command("banpick", block=True)
async def ow_banpick(bot: Bot, ev: Event):
    _positional, fields = extract_keywords(tokenize(ev.text))
    payload: dict[str, Any] = {
        "view": "ranking",
        "game_mode": fields.get("game_mode") or "competitive",
        "mmr": fields.get("mmr") or "all",
    }
    await render(bot, ev, "/ow-hero-pick-rate/image", payload, progress="正在获取天梯选禁用排行")


@sv_ow_info.on_command("mappick", block=True)
async def ow_mappick(bot: Bot, ev: Event):
    await render(bot, ev, "/patch-notes/image", {"patch_kind": "latest"}, progress="正在检索当前赛季地图池")


@sv_ow_info.on_command("皮肤", block=True)
async def ow_skin(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    keyword = tokens[0] if tokens else ""
    label = keyword or "最新"
    await render(
        bot, ev, "/ow-shop/image", {}, progress=f"正在检索包含【{label}】的精选皮肤", command="皮肤"
    )
