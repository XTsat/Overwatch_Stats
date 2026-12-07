"""OW 猜猜：分阶段放题面，15 秒一档，最后揭晓答案。

后端只有 ``/ow-guess/replies``（JSON），题目图片以 base64 放在
``replies`` / ``stages`` 里，答案在 ``reveal_replies`` 里；
插件负责按节奏把每一档发出去，最后补一条答案。
"""

from __future__ import annotations

import asyncio
import base64
import random
from typing import Any

import httpx
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..backend import resolve_backend_url, validate_image_bytes
from ..context import maintenance_message, send_progress
from ..reply import send_image, send_text

sv_ow_guess = SV("ow猜猜", priority=5)

# 阶段间隔（秒）：后端 stages 的 at_seconds 也是 15 的整数倍
STAGE_INTERVAL = 15

# 随机出题池：排除需要音频扩展包的两类（题面与答案都是音频，发不出来）
RANDOM_POOL = ("地图局部", "地图模糊", "威能", "头像", "英雄描述", "技能描述", "技能名", "颜色")

# 需要音频扩展包的题型别名：显式指定时直接给明确提示
AUDIO_TYPE_ALIASES = {
    "音乐",
    "地图音乐",
    "听歌猜地图",
    "map_music",
    "对话",
    "英雄对话",
    "接话",
    "猜接话英雄",
    "hero_conversation",
}

# 答题窗口：用户键 → 截止时间（monotonic）。窗口内的普通发言视为答案，不报「未匹配指令」。
_active_answers: dict[str, float] = {}


def _answer_key(ev: Event) -> str:
    return f"{ev.bot_id}:{ev.user_id}"


def _mark_answering(ev: Event, seconds: float) -> float:
    import time

    deadline = time.monotonic() + float(seconds)
    _active_answers[_answer_key(ev)] = deadline
    return deadline


def _clear_answering(ev: Event, deadline: float | None = None) -> None:
    key = _answer_key(ev)
    if deadline is None:
        _active_answers.pop(key, None)
    elif _active_answers.get(key) == deadline:
        _active_answers.pop(key, None)


def is_answering(ev: Event) -> bool:
    """该用户是否在答题窗口内（过期条目顺手清掉）。"""
    import time

    key = _answer_key(ev)
    deadline = _active_answers.get(key)
    if deadline is None:
        return False
    if time.monotonic() >= deadline:
        _active_answers.pop(key, None)
        return False
    return True


def _split_replies(replies: Any) -> tuple[list[str], list[bytes]]:
    """把后端 replies 拆成（文本, 图片字节），忽略音频等发不出的类型。"""
    texts: list[str] = []
    images: list[bytes] = []
    for item in replies or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            text = str(item.get("data") or "").strip()
            if text:
                texts.append(text)
        elif kind == "image":
            raw = str(item.get("base64") or "").strip()
            if not raw:
                continue
            try:
                body = base64.b64decode(raw)
            except (ValueError, TypeError):
                logger.warning("[OverwatchStats] 猜猜题面图片 base64 解码失败")
                continue
            # 与后端信封、单局取图同一条规则：必须是真图片，否则会把错误体当图发出去
            invalid = validate_image_bytes(body)
            if invalid:
                logger.error(f"[OverwatchStats] 猜猜题面图片校验失败（{invalid}），已丢弃")
                continue
            images.append(body)
    return texts, images


async def _fetch_question(question_type: str) -> dict[str, Any] | None:
    url = f"{resolve_backend_url()}/ow-guess/replies"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            resp = await client.post(url, json={"question_type": question_type})
        if resp.status_code != 200:
            logger.error(f"[OverwatchStats] 猜猜出题失败 HTTP {resp.status_code} | type={question_type}")
            return None
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001 - 出题失败给用户一句话即可
        logger.error(f"[OverwatchStats] 猜猜请求异常: {exc} | type={question_type}")
        return None


@sv_ow_guess.on_command("猜猜", block=True)
async def ow_guess(bot: Bot, ev: Event):
    blocked = maintenance_message(ev)
    if blocked:
        await send_text(bot, ev, blocked)
        return

    qtype = (ev.text or "").strip()
    if qtype in AUDIO_TYPE_ALIASES:
        await send_text(
            bot,
            ev,
            "❌ 音乐 / 对话类题目依赖语音下发，本插件暂不支持。\n"
            "可用题型：地图局部、地图模糊、威能、头像、英雄描述、技能描述、技能名、颜色（不带参数则随机）",
        )
        return

    await send_progress(bot, ev, "正在出题…")
    data = await _fetch_question(qtype or random.choice(RANDOM_POOL))
    if not data or not data.get("ok"):
        message = str((data or {}).get("message") or "猜猜题目生成失败，请稍后重试")
        await send_text(bot, ev, f"❌ {message}")
        return

    stages = data.get("stages") if isinstance(data.get("stages"), list) else []
    if not stages:
        stages = [{"replies": data.get("replies") or []}]

    # 答题窗口 = 出题到揭晓的时长
    deadline = _mark_answering(ev, STAGE_INTERVAL * len(stages) + STAGE_INTERVAL)
    sent_any = False
    try:
        for index, stage in enumerate(stages):
            if index > 0:
                await asyncio.sleep(STAGE_INTERVAL)
            stage_replies = stage.get("replies") if isinstance(stage, dict) else []
            texts, images = _split_replies(stage_replies)
            # 第一档发完整文字；后续档只在有图时补图（纯文字题每档都发新提示）
            if index == 0 or not images:
                if texts:
                    await send_text(bot, ev, texts[0])
                    sent_any = True
            for image in images:
                if await send_image(bot, ev, image):
                    sent_any = True

        await asyncio.sleep(STAGE_INTERVAL)
        reveal_texts, _ = _split_replies(data.get("reveal_replies"))
        if reveal_texts:
            await send_text(bot, ev, reveal_texts[0])
            sent_any = True
    finally:
        _clear_answering(ev, deadline)

    if not sent_any:
        await send_text(bot, ev, "❌ 未能生成猜猜题目，请换一个题型重试")
