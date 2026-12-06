"""运行期单例：部署管理器 + 启动钩子。

GsCore 的插件是 import 即注册，没有「插件实例」；需要跨命令共享的对象
（部署管理器、HTTP 客户端）放在这里，由启动钩子初始化。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from gsuid_core.logger import logger
from gsuid_core.server import on_core_shutdown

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


# 注册关停钩子：Core 停机 / 插件热重载时必须停掉自托管后端子进程，
# 否则它会继续占着 18081 端口一直跑（孤儿进程），下次启动反而绑定失败。
@on_core_shutdown(priority=10)
async def _shutdown_cleanup() -> None:
    await cleanup_manager()


def prune_temp_dir(max_age_seconds: float = 24 * 3600.0) -> int:
    """清理临时图片目录里过期文件，返回删除数量。

    ``DATA_DIR/temp`` 是登录链接二维码与本地保存图片的落盘位置，
    以前没有任何清理，长期运行会越积越多（磁盘被图片慢慢吃满）。
    """
    import time

    from .const import TEMP_DIR

    now = time.time()
    removed = 0
    try:
        for item in TEMP_DIR.iterdir():
            if not item.is_file():
                continue
            try:
                if now - item.stat().st_mtime < max_age_seconds:
                    continue
                item.unlink()
                removed += 1
            except OSError:
                continue  # 清理路径：单个文件删不掉不该中断整体清理
    except OSError as exc:
        logger.debug(f"[OverwatchStats] 清理临时目录失败: {exc}")
        return removed
    if removed:
        logger.info(f"[OverwatchStats] 已清理临时文件 {removed} 个")
    return removed
