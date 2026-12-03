"""配置页按钮回调：一键安装后端 / 检查状态。

GsCore 的配置页支持 ``GsButtonConfig``：声明一个 ``/api/...`` 端点，
框架自动挂 POST（开始）与 GET（读进度），且只允许管理员调用。
"""

from __future__ import annotations

from gsuid_core.logger import logger
from gsuid_core.utils.plugins_config.button_action import ButtonReport, register_config_button

from .. import config as cfg
from ..runtime import get_manager, init_manager

DEPLOY_ENDPOINT = "/api/overwatchstats/deploy"
CHECK_ENDPOINT = "/api/overwatchstats/check"


async def _deploy(report: ButtonReport) -> None:
    """一键安装：克隆 → venv → 依赖 → 写配置 → 启动。"""
    report.update(phase="running", progress=5, message="正在准备部署管理器…")
    manager = get_manager() or await init_manager()
    if manager is None:
        report.update(phase="error", progress=0, message="部署子系统初始化失败，请查看 GsCore 日志")
        return
    manager.refresh_config({key: item.data for key, item in cfg.CONFIG.config.items()})
    report.update(phase="running", progress=15, message="开始安装后端（可能需要几分钟）…")
    result = await manager.deploy()
    if result.success:
        report.update(
            phase="success",
            progress=100,
            message=result.message,
            fields={"后端状态": manager._ui_state_for_runtime(keep_failure=False)},
        )
    else:
        logger.warning(f"[OverwatchStats] 网页一键安装失败: {result.message}")
        report.update(phase="error", progress=100, message=result.message)


async def _check(report: ButtonReport) -> None:
    """检查后端健康状态与账号配置。"""
    report.update(phase="running", progress=20, message="正在探测后端…")
    manager = get_manager() or await init_manager()
    if manager is None:
        report.update(phase="error", progress=0, message="部署子系统初始化失败")
        return
    from ..backend import health_check, resolve_backend_url

    alive = await health_check()
    accounts = len(cfg.get_dashen_accounts())
    report.update(
        phase="success" if alive else "error",
        progress=100,
        message="后端可达" if alive else "后端不可达",
        fields={
            "后端地址": resolve_backend_url(),
            "后端状态": manager._ui_state_for_runtime(keep_failure=True),
            "大神账号": f"{accounts} 个" if accounts else "未配置",
        },
    )


def register_buttons() -> None:
    """把两个按钮挂到框架（重复调用会被框架拒绝，捕获后忽略）。"""
    for endpoint, handler in ((DEPLOY_ENDPOINT, _deploy), (CHECK_ENDPOINT, _check)):
        try:
            register_config_button(endpoint, handler)
        except ValueError as exc:
            logger.debug(f"[OverwatchStats] 按钮 {endpoint} 已注册: {exc}")

    logger.info("[OverwatchStats] 配置页按钮已注册：一键安装 / 检查状态")
