"""帮助子系统：内容数据（`data`）、图片渲染（`render`）、全局帮助注册。

对外只有三个入口：

- ``help_text()`` / ``QUICK_GUIDE``：文本版帮助（图片渲染不可用时的兜底，
  内容与图一致，含管理分组）；
- ``render_help()``：渲染帮助图，失败返回 ``None``；
- ``register_ow_help()``：把插件挂进 GsCore 的 ``core帮助`` 一览。
"""

from __future__ import annotations

from pathlib import Path

from gsuid_core.help.utils import register_help
from gsuid_core.logger import logger

from ..const import PLUGIN_NAME
from .data import (
    HELP_TEXT,
    QUICK_GUIDE,
    help_text,
    render_text,
)
from .render import render_help

__all__ = [
    "HELP_TEXT",
    "QUICK_GUIDE",
    "help_text",
    "register_ow_help",
    "render_help",
    "render_text",
]

_ICON_PATH = Path(__file__).resolve().parent.parent.parent / "ICON.png"


def register_ow_help() -> None:
    """把本插件挂进「插件帮助一览」。图标缺失时退回 GsCore 默认图。

    ``core帮助`` 会列出所有通过 ``register_help`` 注册的插件，这是 AstrBot 版
    没有的能力（那边只有插件自己的指令）。
    """
    icon = None
    try:
        from PIL import Image

        if _ICON_PATH.is_file():
            icon = Image.open(_ICON_PATH).convert("RGBA")
    except (OSError, ValueError, ImportError) as exc:
        logger.warning(f"[OverwatchStats] 读取帮助图标失败，使用默认图标: {exc}")
    try:
        register_help(PLUGIN_NAME, "ow帮助", icon)
    except Exception as exc:  # noqa: BLE001 - 帮助注册失败不该影响插件加载
        logger.warning(f"[OverwatchStats] 注册全局帮助失败: {exc}")
