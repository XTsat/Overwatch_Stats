"""回复工具：把纯文本 / 图片统一发出去。

GsCore 的 ``Bot.send`` 支持 str / bytes / ``MessageSegment`` / Path，
这里只做三件事：@ 人的开关、图片体积保护、异常兜底日志。
"""

from __future__ import annotations

import asyncio
import base64
import io

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.segment import MessageSegment

from . import config as cfg

# 后端出图偶尔会超过适配器允许的消息体积，超过阈值先尝试压成 JPEG，再不行才拒绝。
_COMPRESS_MAX_SIDE = 1600


def _should_at(ev: Event) -> bool:
    """@ 人的最终判定：群级开关优先，其次全局默认。"""
    from .commands.group_config import get_group_option

    group_id = str(ev.group_id or "")
    if group_id:
        return get_group_option(group_id, "at_sender")
    return bool(cfg.get_config("reply_at_sender"))


async def send_text(bot: Bot, ev: Event, text: str) -> None:
    """发送一条文本。"""
    if not text:
        return
    try:
        await bot.send(text, at_sender=_should_at(ev))
    except Exception as exc:  # noqa: BLE001 - 发送失败不能影响后续指令
        logger.error(f"[OverwatchStats] 文本发送失败: {exc}")


async def send_image(bot: Bot, ev: Event, data: bytes, at_sender: bool = False) -> bool:
    """发送一张图片，返回是否成功。"""
    if not data:
        return False
    limit_kb = int(cfg.get_config("max_image_bytes") or 0)
    if limit_kb and len(data) > limit_kb * 1024:
        # PIL 压缩是 CPU 密集的同步调用，直接在协程里跑会卡住整个事件循环
        # （一张大图能占几百毫秒，期间所有群的消息都处理不了）
        compressed = await asyncio.to_thread(_compress, data)
        if compressed is None:
            await send_text(bot, ev, f"❌ 图片体积过大（{len(data) // 1024} KB），已超过当前上限 {limit_kb} KB")
            return False
        data = compressed
    # 部分适配器只认 base64:// 形式，配置成那样时按需转换
    payload: object = f"base64://{base64.b64encode(data).decode()}" if bool(
        cfg.get_config("send_as_base64")
    ) else data
    try:
        await bot.send(
            MessageSegment.image(payload),
            at_sender=at_sender or _should_at(ev),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[OverwatchStats] 图片发送失败({len(data)} bytes): {exc}")
        return False
    if bool(cfg.get_config("save_image_locally")):
        # 写的是整张图（默认上限 8 MB），同步写在协程里会卡住整个事件循环
        await asyncio.to_thread(_save_local, data)
    return True


async def send_file(bot: Bot, ev: Event, data: bytes, name: str) -> bool:
    """发送一个文件，返回是否成功（部分适配器不支持文件消息）。"""
    try:
        await bot.send(MessageSegment.file(data, name))
    except Exception as exc:  # noqa: BLE001 - 文件能力因适配器而异
        logger.error(f"[OverwatchStats] 文件发送失败({name}): {exc}")
        return False
    return True


def _compress(data: bytes) -> bytes | None:
    """把超大图片压成 JPEG；Pillow 不可用时返回 None（由调用方提示）。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        image = Image.open(io.BytesIO(data))
        image = image.convert("RGB")
        image.thumbnail((_COMPRESS_MAX_SIDE, _COMPRESS_MAX_SIDE))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=82, optimize=True)
        return buffer.getvalue()
    except Exception as exc:  # noqa: BLE001 - 压缩失败按不可压缩处理
        logger.warning(f"[OverwatchStats] 图片压缩失败: {exc}")
        return None


def _save_local(data: bytes) -> None:
    """排查问题时把出图落一份到数据目录的 temp/。"""
    from datetime import datetime

    from .const import TEMP_DIR

    try:
        # 带上微秒：同一秒连出两张图时不会互相覆盖（排查时少一张就白存了）
        name = f"ow_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
        (TEMP_DIR / name).write_bytes(data)
        logger.debug(f"[OverwatchStats] 图片已存本地: {TEMP_DIR / name}")
    except OSError as exc:
        logger.warning(f"[OverwatchStats] 本地保存图片失败: {exc}")
