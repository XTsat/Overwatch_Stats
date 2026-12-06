"""后端按需自动安装（懒部署）。

目标是「装完插件就能用」，但这台机器不一定一次装成：git 没装、pip 超时、
装到一半被重启……原先这些情况用户只会拿到一句「连不上后端」。这里补一层兜底：
**每个需要后端的指令在发请求前先探一次健康检查**，探不到就地装 / 起，
并用一句话告诉用户现在在干什么。

三条边界（改这里之前先读）：

- 只有「后端地址」留空（``auto`` 模式）才自动装。填了地址 = 用户自己维护后端，
  再装一份只会白占端口和磁盘。
- **默认不由普通用户查询触发下载安装**：安装会去第三方仓库 clone + pip install +
  起进程，等于在宿主机执行远端代码。只有管理员（或白名单）触发、且管理员在配置里
  打开了「按需自动安装」时才允许；否则只提示让他发 ``ow后端 部署``。
  代码已就位、只差进程的启动（``ACTION_START``）不下载任何东西，仍可自动完成。
- 同一时刻只跑一次部署：内存里的任务 + ``provisioning.lock`` 文件锁双保险，
  插件热重载后旧任务还没结束也不会并发 clone / pip。
- 失败后进冷却期，不因为群里每来一条指令就重跑几分钟的安装；
  冷却过了、或者用户手动 ``ow后端 部署``，才算「重来一次」。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import TYPE_CHECKING

from gsuid_core.logger import logger

from .backend import candidate_urls, health_check
from .const import (
    DATA_DIR,
    MSG_AUTO_FAILED,
    MSG_AUTO_FAILED_UNKNOWN,
    MSG_AUTO_INSTALL,
    MSG_AUTO_INSTALL_DISABLED,
    MSG_AUTO_INSTALLING,
)
from .runtime import config_snapshot, get_manager

if TYPE_CHECKING:
    from .deploy.manager import DeployManager

# 探测超时：健康检查只是「在不在」，不该让用户等出图时间
_PROBE_TIMEOUT = 4

# 安装失败后的冷却时间：这段时间内只提示、不再自动重跑安装
FAIL_COOLDOWN = 30 * 60.0
# 安装锁有效期：超过就当上次安装已经异常终止，允许重新来（防止锁文件永久卡死）
PROVISION_LOCK_TTL = 20 * 60.0

# 决策结果（``decide()`` 的返回值，见下文）
ACTION_READY = "ready"          # 后端可用，直接发请求
ACTION_SKIP = "skip"            # 用户自维护后端 / 没有部署子系统，不接管
ACTION_WAIT = "wait"            # 已经在装了，只提示
ACTION_START = "start"          # 代码就位，只差进程，就地启动并等待
ACTION_DEPLOY = "deploy"        # 什么都没有，后台完整安装
ACTION_COOLDOWN = "cooldown"    # 上次装失败且还在冷却期，只提示

# 安装锁文件放数据目录，不放插件目录（更新 / 重装会覆盖插件目录）
LOCK_PATH: Path = DATA_DIR / "provisioning.lock"

_task: asyncio.Task[None] | None = None


def decide(
    *,
    auto_mode: bool,
    healthy: bool,
    provisioning: bool,
    deployed: bool,
    failure_age: float | None,
) -> str:
    """纯决策函数：**只回答「现在该做什么」，不碰 IO**（便于离线单测）。

    Args:
        auto_mode: 后端地址是否留空（自动托管模式）。
        healthy: ``/healthz`` 是否可达。
        provisioning: 是否已有安装任务在跑（内存或锁文件）。
        deployed: 代码与虚拟环境是否已就位。
        failure_age: 上次安装失败距今秒数；没失败过或时间戳缺失为 ``None``。
    """
    if healthy:
        # 先判健康：手动模式下后端本来就可能是别处的，能连上就不该拦
        return ACTION_READY
    if not auto_mode:
        return ACTION_SKIP
    if provisioning:
        return ACTION_WAIT
    if failure_age is not None and 0 <= failure_age < FAIL_COOLDOWN:
        return ACTION_COOLDOWN
    if deployed:
        return ACTION_START
    return ACTION_DEPLOY


def _lock_age() -> float | None:
    """安装锁文件的年龄（秒）；没有锁返回 ``None``。"""
    try:
        mtime = LOCK_PATH.stat().st_mtime
    except OSError:
        return None
    return max(0.0, time.time() - mtime)


def _lock_is_fresh() -> bool:
    age = _lock_age()
    return age is not None and age < PROVISION_LOCK_TTL


def _write_lock() -> None:
    try:
        LOCK_PATH.write_text(str(time.time()), encoding="utf-8")
    except OSError as exc:
        # 写不了锁不影响装（最坏情况是热重载后可能重复触发一次）
        logger.debug(f"[OverwatchStats] 安装锁写入失败: {exc}")


def _clear_lock() -> None:
    try:
        LOCK_PATH.unlink(missing_ok=True)
    except OSError as exc:  # noqa: BLE001 - 幂等清理，失败只会让锁自然过期
        logger.debug(f"[OverwatchStats] 安装锁清理失败: {exc}")


def is_provisioning() -> bool:
    """是否已有安装任务在跑（本进程任务 或 仍有效的锁文件）。"""
    if _task is not None and not _task.done():
        return True
    return _lock_is_fresh()


async def _any_backend_healthy() -> bool:
    """按「首选 → 备用」探测：任一处可达就算后端可用（备用地址也是后端）。"""
    for base in candidate_urls():
        if await health_check(timeout=_PROBE_TIMEOUT, base_url=base):
            return True
    return False


def _failure_age(manager: "DeployManager") -> float | None:
    """上次安装失败距今秒数；没有失败记录或时间戳异常返回 ``None``。"""
    _reason, failed_at = manager.last_failure()
    if failed_at <= 0:
        return None
    return max(0.0, time.time() - failed_at)


def auto_install_allowed(ev: "object | None") -> bool:
    """这次查询能否触发「下载并安装后端」。

    安装会克隆第三方仓库、跑 pip、起进程，属于在宿主机执行远端代码，
    因此要求**两个条件同时成立**：管理员在配置里显式开启 + 触发者本身是
    管理员/白名单。普通群友发一条查询绝不会引起任何下载。
    """
    if ev is None:
        return False
    from . import config as cfg

    if not bool(cfg.get_config("auto_install_backend")):
        return False
    from .context import user_is_privileged

    return user_is_privileged(ev)  # type: ignore[arg-type] - 只读 ev 的用户/群字段


async def ensure_backend(ev: "object | None" = None) -> tuple[bool, str]:
    """发请求前的兜底：保证后端可用，或在后台把它装起来。

    Returns:
        ``(能否直接发请求, 给用户的一句话)``。第一项为 ``False`` 时调用方
        应把这句话发出去并放弃本次查询——后端还没好，等也是白等。
    """
    manager = get_manager()
    if manager is None:
        # 部署子系统没起来（导入失败等）：不接管，让请求层自己报 network_error
        return True, ""
    # 刷新配置快照：管理员可能刚改过「后端代码版本 / 是否允许自动安装」，
    # 不刷新就会一直用启动时那份（改了配置必须重启才生效，容易误判）
    try:
        manager.refresh_config(config_snapshot())
    except Exception as exc:  # noqa: BLE001 - 刷新失败不该挡住查询
        logger.debug(f"[OverwatchStats] 刷新配置快照失败: {exc}")
    if not manager.is_auto_mode:
        return True, ""

    healthy = await _any_backend_healthy()
    action = decide(
        auto_mode=True,
        healthy=healthy,
        provisioning=is_provisioning(),
        deployed=manager.is_deployed,
        failure_age=_failure_age(manager),
    )
    logger.debug(f"[OverwatchStats] 后端探活: healthy={healthy} action={action}")

    if action == ACTION_READY:
        return True, ""
    if action == ACTION_WAIT:
        return False, MSG_AUTO_INSTALLING
    if action == ACTION_COOLDOWN:
        reason, _failed_at = manager.last_failure()
        return False, (MSG_AUTO_FAILED.format(reason=reason) if reason else MSG_AUTO_FAILED_UNKNOWN)
    if action == ACTION_START:
        return await _start_existing(manager)

    # ACTION_DEPLOY
    if not auto_install_allowed(ev):
        logger.info("[OverwatchStats] 后端未就绪，普通查询不触发自动安装（请管理员执行 ow后端 部署）")
        return False, MSG_AUTO_INSTALL_DISABLED
    _launch_deploy(manager)
    return False, MSG_AUTO_INSTALL


async def _start_existing(manager: "DeployManager") -> tuple[bool, str]:
    """代码已就位只差进程：就地启动（通常几秒），成功则本次查询照常继续。"""
    logger.info("[OverwatchStats] 后端代码已就位但没在运行，正在启动...")
    try:
        result = await manager.start()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 启动失败不能把指令打崩
        logger.warning(f"[OverwatchStats] 自动启动后端异常: {exc}")
        return False, MSG_AUTO_FAILED.format(reason=str(exc))
    if result.success and await _any_backend_healthy():
        logger.info(f"[OverwatchStats] 自动启动后端成功: {result.message}")
        return True, ""
    logger.warning(f"[OverwatchStats] 自动启动后端失败: {result.message}（可执行 ow后端 部署 重试）")
    reason = str(result.message or "").strip()
    return False, (MSG_AUTO_FAILED.format(reason=reason) if reason else MSG_AUTO_FAILED_UNKNOWN)


def _launch_deploy(manager: "DeployManager") -> None:
    """后台跑一次完整安装（不阻塞本次指令，用户重发即可）。"""
    global _task
    if is_provisioning():
        return
    _write_lock()
    _task = asyncio.create_task(_run_deploy(manager))


async def _run_deploy(manager: "DeployManager") -> None:
    """后台安装任务：只记日志，成败通过 ``backend_state.json`` 与状态命令体现。"""
    try:
        logger.info("[OverwatchStats] 检测不到后端，开始按需自动安装...")
        result = await manager.deploy()
        if result.success:
            logger.info(f"[OverwatchStats] 按需自动安装成功: {result.message}")
        else:
            logger.warning(f"[OverwatchStats] 按需自动安装失败: {result.message}（可执行 ow后端 部署 重试）")
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常抛给事件循环
        logger.warning(f"[OverwatchStats] 按需自动安装异常: {exc}（可执行 ow后端 部署 重试）")
    finally:
        _clear_lock()


async def cancel_provisioning() -> None:
    """停掉后台安装任务（插件卸载 / 清理时调用）。"""
    global _task
    task, _task = _task, None
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    _clear_lock()
