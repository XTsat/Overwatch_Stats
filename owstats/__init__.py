"""GsCore 插件入口。

加载顺序（GsCore 的 ``load_dir_plugins``）：先 import 本文件，再 import 每个子包。
因此这里只做三件事：声明 ``Plugins`` 前缀、启动钩子、把子模块带进来触发注册。
"""

from __future__ import annotations

from gsuid_core.logger import logger
from gsuid_core.server import on_core_start, on_core_start_before
from gsuid_core.sv import Plugins

from .version import OverwatchStatsVersion

# 前缀 ow 与老用户习惯一致；allow_empty_prefix=False 避免和其它插件撞裸指令。
Plugins(
    name="OverwatchStats",
    force_prefix=["ow"],
    allow_empty_prefix=False,
    priority=3,
)


@on_core_start_before(priority=5)
async def _register_config_buttons() -> None:
    """挂上配置页的「一键安装 / 检查状态」按钮回调。

    必须在 WS 起来之前注册，网页打开时按钮才有对应 endpoint。
    """
    from .web.buttons import register_buttons

    register_buttons()


@on_core_start(priority=10)
async def _startup() -> None:
    """启动后：建表、初始化部署管理器、按开关自动准备后端。"""
    from .binding import OverwatchBind  # noqa: F401 - import 即把表登记进 metadata
    from .runtime import init_manager

    manager = await init_manager()
    logger.info(f"[OverwatchStats] v{OverwatchStatsVersion} 已加载")
    if manager is None:
        return
    if str(manager.mode) != "auto":
        logger.info("[OverwatchStats] 当前是「连接已有后端」模式，不自动安装")
        return
    await manager.maybe_auto_start()


@on_core_start(priority=20)
async def _register_login_routes() -> None:
    """注册网页一键登录路由（获取大神 role_id / token）与全局帮助入口。"""
    from .help import register_ow_help
    from .web.login import register_login_routes

    register_login_routes()
    register_ow_help()


def __getattr__(name: str):  # pragma: no cover - 仅用于类型/调试
    raise AttributeError(name)


# 子模块 import 放最后：它们会创建 SV 并在模块级注册触发器。
from . import commands as _commands  # noqa: E402,F401
from . import web as _web  # noqa: E402,F401

__all__ = ["OverwatchStatsVersion"]
