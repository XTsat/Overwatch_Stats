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
    "register_ow_meta",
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
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        # AttributeError：宿主桩 / 精简版 Pillow 里 Image 没有 open 时也要退回默认图
        logger.warning(f"[OverwatchStats] 读取帮助图标失败，使用默认图标: {exc}")
    try:
        register_help(PLUGIN_NAME, "ow帮助", icon)
    except Exception as exc:  # noqa: BLE001 - 帮助注册失败不该影响插件加载
        logger.warning(f"[OverwatchStats] 注册全局帮助失败: {exc}")


async def _status_backend() -> str:
    """「插件状态」页：自托管后端是否在跑。"""
    from ..runtime import get_manager

    manager = get_manager()
    if manager is None:
        return "未初始化"
    if not manager.is_backend_ready:
        return "未运行"
    return "运行中"


async def _status_accounts() -> str:
    """「插件状态」页：账号池里有没有人登录过。"""
    from ..runtime import get_manager

    manager = get_manager()
    if manager is None:
        return "未知"
    return "已有人登录" if manager.has_dashen_accounts else "还没有人登录"


def register_ow_meta() -> None:
    """注册插件状态卡片与备份建议。

    网页控制台的「插件状态」与「数据备份」两页只认这两个注册入口，
    不注册就看不到本插件的运行状态、备份时也不会带上本插件的数据目录。

    整个函数不抛异常：它在启动钩子里调用，抛出去会让同一钩子后面的注册也一起失败。
    """
    try:
        _register_meta()
    except Exception as exc:  # noqa: BLE001 - 状态卡片属于锦上添花，失败不能影响加载
        logger.warning(f"[OverwatchStats] 注册插件状态/备份建议失败: {exc}")


def _register_meta() -> None:
    from ..const import DATA_DIR

    icon = None
    try:
        from PIL import Image

        if _ICON_PATH.is_file():
            icon = Image.open(_ICON_PATH).convert("RGBA")
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        logger.warning(f"[OverwatchStats] 读取状态卡片图标失败，跳过状态注册: {exc}")
        return
    if icon is None:
        return
    try:
        from gsuid_core.status.plugin_status import register_status

        register_status(icon, PLUGIN_NAME, {"后端": _status_backend, "大神账号": _status_accounts})
    except Exception as exc:  # noqa: BLE001 - 宿主没有这个能力时不该影响加载
        logger.warning(f"[OverwatchStats] 注册插件状态失败: {exc}")
    try:
        from gsuid_core.utils.backup.hints import register_backup_path

        register_backup_path(
            PLUGIN_NAME,
            DATA_DIR,
            "user_data",
            "大神账号凭据、群配置、部署状态与发布清单（丢了要重新登录）",
            True,
        )
    except Exception as exc:  # noqa: BLE001 - 同上
        logger.warning(f"[OverwatchStats] 注册备份建议失败: {exc}")
