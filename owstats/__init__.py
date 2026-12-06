"""GsCore 插件入口。

加载顺序（GsCore 的 ``load_dir_plugins``）：先 import 本文件，再 import 每个子包。
因此这里只做三件事：声明 ``Plugins`` 前缀、启动钩子、把子模块带进来触发注册。
"""

from __future__ import annotations

import asyncio

from gsuid_core.logger import logger
from gsuid_core.server import on_core_start
from gsuid_core.sv import Plugins

from .const import PLUGIN_NAME
from .version import OverwatchStatsVersion

# 前缀 ow 与老用户习惯一致；allow_empty_prefix=False 避免和其它插件撞裸指令。
# name 必须与磁盘目录名一致（GsCore 按 plugins/<目录名> 反查 SV.plugins），
# 写死常量会在仓库改名后失配：匹配失败时框架用 plugins_sample 重建 Plugins，
# force_prefix 就丢了，30+ 条指令退化成裸指令污染全群。
Plugins(
    name=PLUGIN_NAME,
    force_prefix=["ow"],
    allow_empty_prefix=False,
    priority=3,
)


@on_core_start(priority=10)
async def _startup() -> None:
    """启动后：建表/补列、初始化部署管理器、按配置准备后端。

    钩子选 ``on_core_start`` 而不是 ``on_core_start_before``：插件安装与热重载会
    重跑本插件的 ``on_core_start``，这样新表/新列在「装完插件」「点重载」时就生效，
    不用重启容器（见 owstats/schema.py 的说明）。
    """
    from .migrate import merge_legacy_accounts, prune_unused_columns
    from .runtime import init_manager
    from .schema import ensure_schema

    try:
        await ensure_schema()
        # 老库升级：把旧的 overwatchbind + overwatchdashen 合并进账号表（幂等）
        await merge_legacy_accounts()
        await prune_unused_columns()
    except Exception as exc:  # noqa: BLE001 - 建表/迁移失败也要让其余功能先起来
        logger.error(f"[OverwatchStats] 数据表准备失败: {exc}")

    try:
        from .runtime import prune_temp_dir

        await asyncio.to_thread(prune_temp_dir)
    except Exception as exc:  # noqa: BLE001 - 清理失败不该影响插件加载
        logger.debug(f"[OverwatchStats] 临时目录清理失败: {exc}")

    manager = await init_manager()
    logger.info(f"[OverwatchStats] v{OverwatchStatsVersion} 已加载")
    if manager is None:
        return
    if not manager.is_auto_mode:
        logger.info("[OverwatchStats] 已填写「后端地址」，使用外部后端，不自动安装")
        return
    await manager.maybe_auto_start()


@on_core_start(priority=20)
async def _register_login_routes() -> None:
    """注册网页登录路由（获取大神 role_id / token）与全局帮助入口。"""
    from .help import register_ow_help, register_ow_meta
    from .web.login import register_login_routes

    register_login_routes()
    register_ow_help()
    register_ow_meta()


def __getattr__(name: str):  # pragma: no cover - 仅用于类型/调试
    raise AttributeError(name)


# 子模块 import 放最后：它们会创建 SV 并在模块级注册触发器。
from . import admin_models as _admin_models  # noqa: E402,F401 - 注册「数据库管理」页
from . import commands as _commands  # noqa: E402,F401
from . import web as _web  # noqa: E402,F401

# AI 知识 / 别名：import 即注册，热重载按 id 覆盖，幂等。
from .ai import register_ai_meta  # noqa: E402

register_ai_meta()

__all__ = ["OverwatchStatsVersion"]
