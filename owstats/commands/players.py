"""玩家数据类指令：数据 / 对局 / 单局 / 段位 / 同玩。"""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Any

import httpx
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import violation
from ..args import extract_keywords, is_bnet, normalize_bnet, parse_int, tokenize
from ..backend import resolve_backend_url, validate_image_bytes
from ..context import (
    maintenance_message,
    mode_filter_message,
    render,
    resolve_pair_targets,
    resolve_target,
    send_progress,
)
from ..reply import send_image, send_text

sv_ow_player = SV("ow玩家数据", priority=5)
sv_ow_match = SV("ow对局", priority=5)

# AI 锐评**暂不支持**：插件不再把 GsCore 的模型凭据交给后端（见 config_writer 的
# ANALYSIS_* 注释）。锐评关键词照旧解析——否则「锐评开」会被当成英雄名或战网 ID——
# 但只回一句说明，照样出图。
REVIEW_UNSUPPORTED_NOTICE = (
    "ℹ️ AI 锐评暂不支持：插件不再把模型凭据交给后端，本次只出战绩图。"
    "点评会随后端重构另外接入。"
)

# 「对局 <英雄> <序号>」的英雄上下文，5 分钟内有效，纯内存
_hero_context: dict[str, tuple[str, float]] = {}
_HERO_CONTEXT_TTL = 300.0
# 上限：不设的话长期运行会随「看过的人数」无限增长（每个群每人一个键）
_HERO_CONTEXT_MAX = 2000


def _hero_key(ev: Event) -> str:
    return f"{ev.bot_id}:{ev.group_id or ''}:{ev.user_id}"


def _remember_hero(ev: Event, hero: str) -> None:
    now = time.time()
    if len(_hero_context) >= _HERO_CONTEXT_MAX:
        # 先清过期项；仍然超量就整表清空（这份缓存只图省一次参数，丢了没影响）
        expired = [k for k, (_, until) in _hero_context.items() if until <= now]
        for k in expired:
            _hero_context.pop(k, None)
        if len(_hero_context) >= _HERO_CONTEXT_MAX:
            _hero_context.clear()
    _hero_context[_hero_key(ev)] = (hero, now + _HERO_CONTEXT_TTL)


def _get_hero(ev: Event) -> str:
    item = _hero_context.get(_hero_key(ev))
    if item and item[1] > time.time():
        return item[0]
    _hero_context.pop(_hero_key(ev), None)
    return ""


@sv_ow_player.on_command(
    "数据",
    block=True,
    to_ai="""查询某玩家的详情卡片（段位、核心数据、常玩英雄）。
用户问「查一下某人数据」「这人什么水平」「我的面板」「看看我的数据」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 战网 ID，形如 "昵称#12345"，可再带 快速/竞技 选模式；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "某玩家的守望先锋详情卡片：段位、核心指标、常玩英雄",
    ],
    aliases=[
        "守望先锋·玩家数据",
        "守望先锋·查一下某人的数据",
    ],
)
async def ow_profile(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, fields = extract_keywords(tokenize(ev.text))
    mode = str(fields.get("game_mode") or "quick")
    bnet_arg = next((t for t in positional if is_bnet(t)), "")
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    await render(
        bot,
        ev,
        "/dashen-profile/image",
        {"bnet_id": target, "mode": mode},
        progress=f"正在生成 {target} 的玩家详情",
        command="数据",
    )


@sv_ow_match.on_command(
    "对局",
    block=True,
    to_ai="""查询某玩家最近 20 局对局列表；带序号时直接看那一局的详细战绩。
用户问「最近打了什么」「最近 20 局」「查一下第 3 局」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 可组合的空白分隔参数，顺序不限：[战网 ID] [英雄名] [序号 1-20]；
          例如 "玩家#123 猎空" 或 "玩家#123 3"；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋单局列表与逐局战绩",
    ],
    aliases=[
        "守望先锋·对局列表",
        "守望先锋·最近的对局",
    ],
)
async def ow_match(bot: Bot, ev: Event):
    """最近对局列表；带序号时直接走单局详情。"""
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    blocked_mode = mode_filter_message(ev, "对局", "最近 20 局按时间倒序排，快速和竞技混在一起。")
    if blocked_mode:
        await send_text(bot, ev, blocked_mode)
        return
    positional, fields = extract_keywords(tokenize(ev.text))
    bnet_arg = ""
    hero = ""
    index: int | None = None
    for token in positional:
        if is_bnet(token):
            bnet_arg = token
        elif parse_int(token) is not None and index is None:
            index = parse_int(token)
        elif not hero:
            hero = token
    if index is not None:
        await _match_detail(
            bot,
            ev,
            index,
            hero,
            bnet_arg,
            command="对局",
            wants_analyze=bool(fields.get("analyze")),
        )
        return
    key = _hero_key(ev)
    if not hero:
        _hero_context.pop(key, None)
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    payload: dict[str, Any] = {"bnet_id": target}
    if hero:
        payload["hero"] = hero
    ok = await render(
        bot,
        ev,
        "/dashen-match/image",
        payload,
        progress=f"正在拉取 {target} 的最近对局" + (f"（英雄：{hero}）" if hero else ""),
        command="对局",
    )
    if ok and hero:
        _remember_hero(ev, hero)


async def _match_detail(
    bot: Bot,
    ev: Event,
    index: int,
    hero: str,
    bnet_arg: str,
    show_all_heroes: bool = True,
    command: str = "对局",
    wants_analyze: bool = False,
) -> None:
    """单局详细：后端返回多张图片（JSON replies），逐张下载后发送。

    ``command`` 只用于封禁判定：这条路径不走 ``render()``，维护模式与
    ``ow封禁`` 都得自己拦（以前只拦了维护，管理员封了「单局」照样能查）。
    ``wants_analyze`` 只用来回一句「AI 锐评暂不支持」：请求里恒发 ``analyze=False``。
    """
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    banned, remain = violation.check_ban(ev, command)
    if banned:
        await send_text(
            bot,
            ev,
            violation.BAN_MESSAGE.format(command=command, remain=violation.remain_text(remain)),
        )
        return
    if index > 20:
        await send_text(bot, ev, "❌ 单局序号不能大于 20")
        return
    index = max(0, index - 1)
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    if not hero:
        hero = _get_hero(ev)
    if wants_analyze:
        await send_text(bot, ev, REVIEW_UNSUPPORTED_NOTICE)
    payload: dict[str, Any] = {
        "bnet_id": target,
        "index": str(index),
        "limit": "20",
        "include_fight": True,
        "include_previous_season": True,
        "show_all_heroes": show_all_heroes,
        # 恒为 False：后端拿到 False 就不会调模型，也就不需要任何模型凭据
        "analyze": False,
    }
    if hero:
        payload["hero"] = hero
    await send_progress(bot, ev, f"正在拉取 {target} 第 {index + 1} 局详细战绩")
    url = f"{resolve_backend_url()}/dashen-match/detail/replies"
    data = await _post_json(url, payload)
    if data is None:
        await send_text(bot, ev, "❌ 获取单局详细失败，请稍后重试")
        return
    replies = data.get("replies") or []
    if not replies:
        await send_text(bot, ev, "❌ 未能生成该单局的详细图片")
        return
    sent = 0
    for item in replies:
        image = await _load_reply_image(item)
        if image and await send_image(bot, ev, image):
            sent += 1
    if not sent:
        await send_text(bot, ev, "❌ 单局图片下载失败，请稍后重试")


async def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any] | None:

    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
                resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else None
            if attempt == 1 and resp.status_code in (429, 500, 502, 503, 504):
                logger.warning(f"[OverwatchStats] 单局详细瞬时错误 {resp.status_code}，10 秒后重试")
                await asyncio.sleep(10)
                continue
            return None
        except Exception as exc:  # noqa: BLE001
            if attempt == 1:
                logger.warning(f"[OverwatchStats] 单局详细请求异常，10 秒后重试: {exc}")
                await asyncio.sleep(10)
                continue
            logger.error(f"[OverwatchStats] 单局详细请求失败: {exc}")
            return None
    return None


def _to_backend_url(raw: str, base: str) -> str | None:
    """把 replies 里的地址归一成「后端自己的地址」；解析不出来返回 ``None``。

    相对路径直接拼 ``base``；**绝对 URL 只取 path + query 重拼到 base 上**：

    - 关掉 SSRF：host 永远是我们在配置里填的那个，后端数据指哪儿都跳不出去
      （否则就是一个可被后端驱动的 GET：内网管理页、云元数据都能被当图拉回来）；
    - 同时解决兼容性：后端的自报地址未必可达（反代后面它可能报容器 IP，
      或用户填的是备用地址），照原样 GET 会超时/404，把图整张丢掉。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith(("http://", "https://")):
        try:
            parsed = httpx.URL(text)
        except (TypeError, ValueError, httpx.InvalidURL):
            return None
        if not parsed.host:
            return None
        # URL.query 是 bytes，直接 str() 会得到 "b'...'"，必须 decode
        query = parsed.query.decode("utf-8", "replace")
        return f"{base}{parsed.path or '/'}" + (f"?{query}" if query else "")
    return f"{base}{text if text.startswith('/') else '/' + text}"


async def _load_reply_image(item: Any) -> bytes | None:
    """把后端 replies 里的一项解析成图片字节（base64 / 相对路径 / 同源 http）。

    三种来源都要过两关：

    - **同源**：绝对 URL 只允许后端自己的地址（见 :func:`_same_origin`）；
    - **魔数**：必须是真图片（见 :func:`backend.validate_image_bytes`），
      否则会把 JSON / HTML 错误体当 ``.png`` 发给用户。
    """
    raw = ""
    if isinstance(item, dict):
        if item.get("type") == "image":
            raw = str(item.get("base64") or "").strip()
        if not raw:
            for key in ("url", "image", "src", "path", "file"):
                if item.get(key):
                    raw = str(item[key]).strip()
                    break
    else:
        raw = str(item).strip()
    if not raw:
        return None

    body: bytes | None = None
    try:
        if raw.startswith("base64://"):
            body = base64.b64decode(raw.replace("base64://", ""))
        elif raw.startswith("data:image") and "base64," in raw:
            body = base64.b64decode(raw.split("base64,", 1)[1])
        elif len(raw) > 100 and not raw.startswith(("http", "/")):
            padded = raw + "=" * (-len(raw) % 4)
            try:
                body = base64.b64decode(padded)
            except Exception:  # noqa: BLE001 - 不是 base64 就按 URL 处理
                body = None
        if body is None:
            base = resolve_backend_url().rstrip("/").removesuffix("/api/v2")
            url = _to_backend_url(raw, base)
            if url is None:
                logger.warning("[OverwatchStats] 单局图片地址无法解析，已跳过")
                return None
            # 不跟随重定向：跳一次就能绕过 host 归一
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
                resp = await client.get(url)
            if resp.status_code != 200:
                return None
            body = resp.content
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[OverwatchStats] 单局图片解析失败: {exc}")
        return None

    invalid = validate_image_bytes(body)
    if invalid:
        logger.error(f"[OverwatchStats] 单局图片校验失败（{invalid}），已丢弃")
        return None
    return body


@sv_ow_match.on_command(
    "单局",
    block=True,
    to_ai="""查询最近对局里第 N 局的详细战绩（多张图：数据、英雄、团战）。
用户问「第 3 局详细数据」「把刚才那局展开看看」时调用。
会生成多张图片资源，需要你立刻发给用户。

Args:
    text: 可组合的空白分隔参数：[序号 1-20] [英雄名] [全员关]；
          例如 "3"、"2 猎空"；序号默认 1。

注意：AI 锐评**暂不支持**。用户提到「锐评」就说明这一点，不要承诺会有点评。
""",
    timeout=900,
    background=True,
    covers=[
        "守望先锋某一局的详细战绩图",
    ],
    aliases=[
        "守望先锋·单局详情",
        "守望先锋·第几局详细战绩",
    ],
)
async def ow_match_detail(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    blocked_mode = mode_filter_message(ev, "单局", "它取的是「最近对局」里的第 N 局，模式以那一局本身为准。")
    if blocked_mode:
        await send_text(bot, ev, blocked_mode)
        return
    positional, fields = extract_keywords(tokenize(ev.text))
    index = 0
    bnet_arg = ""
    hero = ""
    for token in positional:
        digit = parse_int(token)
        if digit is not None:
            index = digit
        elif is_bnet(token):
            bnet_arg = normalize_bnet(token)
        elif not hero:
            hero = token
    if index <= 0:
        index = 1
    show_all = fields.get("show_all_heroes")
    await _match_detail(
        bot,
        ev,
        index,
        hero,
        bnet_arg,
        show_all if isinstance(show_all, bool) else True,
        command="单局",
        wants_analyze=bool(fields.get("analyze")),
    )


@sv_ow_player.on_command(
    "段位",
    block=True,
    to_ai="""查询某玩家的历史天梯段位记录（各赛季段位变化曲线）。
用户问「我什么段位」「段位变化」「上个赛季什么分段」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 可组合的空白分隔参数：[战网 ID] [起始赛季] [结束赛季]；
          例如 "玩家#123 12 15"；留空 = 查说话人自己。
          也可以用 at_user_id 指定被 @ 的人。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋段位分布与当前段位",
    ],
    aliases=[
        "守望先锋·段位",
        "守望先锋·我现在什么段位",
    ],
)
async def ow_rank(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    bnet_arg = ""
    seasons: list[int] = []
    for token in positional:
        digit = parse_int(token)
        if digit is not None:
            seasons.append(digit)
        else:
            bnet_arg = normalize_bnet(token)
    target, error = await resolve_target(ev, bnet_arg)
    if error:
        await send_text(bot, ev, error)
        return
    payload: dict[str, Any] = {"bnet_id": target}
    if len(seasons) >= 1:
        payload["start_season"] = seasons[0]
    if len(seasons) >= 2:
        payload["end_season"] = seasons[1]
    hint = ""
    if len(seasons) == 1:
        hint = f"（从 S{seasons[0]} 起）"
    elif len(seasons) >= 2:
        hint = f"（S{seasons[0]} ~ S{seasons[1]}）"
    await render(
        bot,
        ev,
        "/dashen-rank-history/image",
        payload,
        progress=f"正在追溯 {target} 的天梯段位记录{hint}",
        command="段位",
    )


@sv_ow_player.on_command(
    "同玩",
    block=True,
    to_ai="""查询两个人的开黑战绩（同队场次、胜率与配合数据）。
用户问「我和他一起打得怎么样」「开黑胜率」「我们两个同玩数据」时调用。
会生成图片资源，需要你立刻发给用户，不要复述图里的数字。

Args:
    text: 两个战网 ID，空格分隔，例如 "甲#1234 乙#5678"；
          只给一个时自动和你自己（说话人当前账号）比。
          也可以只给 at_user_id 一个人，另一个用说话人自己补上。
""",
    timeout=600,
    background=True,
    covers=[
        "守望先锋同玩玩家与合玩对局",
    ],
    aliases=[
        "守望先锋·同玩",
        "守望先锋·跟谁一起玩过",
    ],
)
async def ow_sameplay(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return
    positional, _fields = extract_keywords(tokenize(ev.text))
    explicit = [normalize_bnet(t) for t in positional if is_bnet(t)]
    players, error = await resolve_pair_targets(
        ev,
        explicit,
        usage="ow同玩 玩家A#1234 玩家B#5678，或 ow同玩 @甲 @乙",
    )
    if error:
        await send_text(bot, ev, error)
        return
    await render(
        bot,
        ev,
        "/dashen-sameplay/image",
        {"player1_bnet_id": players[0], "player2_bnet_id": players[1]},
        progress=f"正在分析 {players[0]} 与 {players[1]} 的开黑战绩",
        command="同玩",
    )
