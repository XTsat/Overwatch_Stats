"""注册到 GsCore 的全局帮助图。

GsCore 的 ``core帮助`` 会列出所有通过 ``register_help`` 注册的插件，
这是 AstrBot 版没有的能力（那边只有插件自己的指令）。
"""

from __future__ import annotations

from pathlib import Path

from gsuid_core.help.utils import register_help
from gsuid_core.logger import logger
from PIL import Image

_ICON_PATH = Path(__file__).resolve().parent.parent.parent / "ICON.png"


def register_ow_help() -> None:
    """把本插件挂进「插件帮助一览」。图标缺失时退回 GsCore 默认图。"""
    icon = None
    try:
        if _ICON_PATH.is_file():
            icon = Image.open(_ICON_PATH).convert("RGBA")
    except (OSError, ValueError) as exc:
        logger.warning(f"[OverwatchStats] 读取帮助图标失败，使用默认图标: {exc}")
    try:
        register_help("OverwatchStats", "ow帮助", icon)
    except Exception as exc:  # noqa: BLE001 - 帮助注册失败不该影响插件加载
        logger.warning(f"[OverwatchStats] 注册全局帮助失败: {exc}")
