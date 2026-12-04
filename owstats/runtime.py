"""运行期单例：部署管理器 + 启动钩子。

GsCore 的插件是 import 即注册，没有「插件实例」；需要跨命令共享的对象
（部署管理器、HTTP 客户端）放在这里，由启动钩子初始化。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from gsuid_core.logger import logger

from .const import DATA_DIR

if TYPE_CHECKING:
    from .deploy.manager import DeployManager

_manager: "DeployManager | None" = None


def get_manager() -> "DeployManager | None":
    return _manager


def config_snapshot() -> dict[str, object]:
    """把配置拍平成 ``{叶子 key: 值}``，供部署子系统读取。"""
    from .config import CONFIG

    return {key: item.data for key, item in CONFIG.config.items()}


async def init_manager() -> "DeployManager | None":
    """创建部署管理器（幂等）。"""
    global _manager
    if _manager is not None:
        return _manager
    try:
        from .deploy.manager import DeployManager
    except ImportError as exc:
        logger.error(f"[OverwatchStats] 部署子系统导入失败: {exc}")
        return None
    _manager = DeployManager(DATA_DIR, config_snapshot())
    return _manager


async def cleanup_manager() -> None:
    """插件卸载时停掉后端进程与后台安装任务。"""
    global _manager
    # 按需自动安装（autodeploy）的后台任务也归这里收，先取消再停进程
    from .autodeploy import cancel_provisioning

    try:
        await cancel_provisioning()
    except Exception as exc:  # noqa: BLE001 - 卸载路径不能抛
        logger.warning(f"[OverwatchStats] 取消后台安装任务失败: {exc}")
    if _manager is None:
        return
    try:
        await _manager.cleanup()
    except Exception as exc:  # noqa: BLE001 - 卸载路径不能抛
        logger.warning(f"[OverwatchStats] 清理部署管理器失败: {exc}")
    _manager = None
