"""按需自动安装（autodeploy）的纯逻辑测试：不联网、不装真后端。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from owstats import autodeploy
from owstats.autodeploy import (
    ACTION_COOLDOWN,
    ACTION_DEPLOY,
    ACTION_READY,
    ACTION_SKIP,
    ACTION_START,
    ACTION_WAIT,
    decide,
)
from owstats.const import MSG_AUTO_FAILED, MSG_AUTO_INSTALL, MSG_AUTO_INSTALL_DISABLED, MSG_AUTO_INSTALLING


class _Result:
    def __init__(self, success: bool, message: str) -> None:
        self.success = success
        self.message = message


class _Manager:
    """部署管理器的最小替身：只提供 autodeploy 会用到的那几个接口。"""

    def __init__(
        self,
        *,
        auto_mode: bool = True,
        deployed: bool = False,
        failure: tuple[str, float] = ("", 0.0),
        start_ok: bool = True,
    ) -> None:
        self.is_auto_mode = auto_mode
        self.is_deployed = deployed
        self.start_ok = start_ok
        self._failure = failure
        self.deploy_calls = 0
        self.start_calls = 0

    def last_failure(self) -> tuple[str, float]:
        return self._failure

    def refresh_config(self, config: dict) -> None:
        self.refreshed = dict(config)

    async def deploy(self) -> _Result:
        self.deploy_calls += 1
        return _Result(True, "部署完成")

    async def start(self) -> _Result:
        self.start_calls += 1
        return _Result(self.start_ok, "已启动" if self.start_ok else "启动失败")


@pytest.fixture(autouse=True)
def _reset_task() -> Any:
    """每个用例前后都清掉后台任务与锁文件状态，避免互相污染。"""
    autodeploy._task = None
    yield
    autodeploy._task = None


# ── decide() 决策矩阵 ──────────────────────────────────────────


def test_decide_healthy_is_always_ready() -> None:
    # 手动模式也可能是「别处已经跑着一个后端」，能连上就不该拦
    assert decide(auto_mode=False, healthy=True, provisioning=False, deployed=False, failure_age=None) == ACTION_READY


def test_decide_manual_mode_skips() -> None:
    assert decide(auto_mode=False, healthy=False, provisioning=False, deployed=False, failure_age=None) == ACTION_SKIP


def test_decide_waits_while_provisioning() -> None:
    assert decide(auto_mode=True, healthy=False, provisioning=True, deployed=False, failure_age=None) == ACTION_WAIT


def test_decide_cools_down_after_failure() -> None:
    action = decide(auto_mode=True, healthy=False, provisioning=False, deployed=False, failure_age=60.0)
    assert action == ACTION_COOLDOWN


def test_decide_retries_after_cooldown_expires() -> None:
    action = decide(
        auto_mode=True,
        healthy=False,
        provisioning=False,
        deployed=False,
        failure_age=autodeploy.FAIL_COOLDOWN + 1,
    )
    assert action == ACTION_DEPLOY


def test_decide_starts_when_only_process_missing() -> None:
    assert decide(auto_mode=True, healthy=False, provisioning=False, deployed=True, failure_age=None) == ACTION_START


def test_decide_deploys_from_scratch() -> None:
    assert decide(auto_mode=True, healthy=False, provisioning=False, deployed=False, failure_age=None) == ACTION_DEPLOY


# ── 锁文件新旧判断 ───────────────────────────────────────────


def test_lock_fresh_and_stale(tmp_path, monkeypatch) -> None:
    lock = tmp_path / "provisioning.lock"
    monkeypatch.setattr(autodeploy, "LOCK_PATH", lock)
    assert not autodeploy.is_provisioning()  # 没有锁
    lock.write_text(str(time.time()), encoding="utf-8")
    assert autodeploy.is_provisioning()  # 新锁 = 有任务在跑
    stale = time.time() - autodeploy.PROVISION_LOCK_TTL - 5
    lock.write_text(str(stale), encoding="utf-8")
    import os

    os.utime(lock, (stale, stale))
    assert not autodeploy.is_provisioning()  # 过期锁当没有，避免永久卡死


# ── ensure_backend() 行为 ────────────────────────────────────


def _patch(monkeypatch, tmp_path, manager: _Manager, health: list[bool]) -> None:
    """把探活结果按顺序喂进去，并隔离锁文件路径。"""
    queue = list(health)

    async def _health(timeout: int = 4, base_url: str = "") -> bool:
        return queue.pop(0) if queue else False

    monkeypatch.setattr(autodeploy, "get_manager", lambda: manager)
    monkeypatch.setattr(autodeploy, "health_check", _health)
    monkeypatch.setattr(autodeploy, "LOCK_PATH", tmp_path / "provisioning.lock")


def test_ensure_manual_mode_never_probes(tmp_path, monkeypatch) -> None:
    manager = _Manager(auto_mode=False)

    async def _boom(timeout: int = 4, base_url: str = "") -> bool:
        raise AssertionError("填了后端地址就不该探活/安装")

    monkeypatch.setattr(autodeploy, "get_manager", lambda: manager)
    monkeypatch.setattr(autodeploy, "health_check", _boom)
    assert asyncio.run(autodeploy.ensure_backend()) == (True, "")


def test_ensure_ready_when_healthy(tmp_path, monkeypatch) -> None:
    manager = _Manager()
    _patch(monkeypatch, tmp_path, manager, [True])
    assert asyncio.run(autodeploy.ensure_backend()) == (True, "")
    assert manager.deploy_calls == 0


def test_ensure_starts_existing_backend_and_continues(tmp_path, monkeypatch) -> None:
    manager = _Manager(deployed=True)
    _patch(monkeypatch, tmp_path, manager, [False, True])
    assert asyncio.run(autodeploy.ensure_backend()) == (True, "")
    assert manager.start_calls == 1
    assert manager.deploy_calls == 0


def test_ensure_reports_failed_start(tmp_path, monkeypatch) -> None:
    manager = _Manager(deployed=True, start_ok=False)
    _patch(monkeypatch, tmp_path, manager, [False, False])
    ready, hint = asyncio.run(autodeploy.ensure_backend())
    assert ready is False
    assert hint.startswith("❌") and "启动失败" in hint


def test_ensure_reports_cooldown_reason(tmp_path, monkeypatch) -> None:
    manager = _Manager(failure=("依赖安装失败: 超时", time.time() - 30))
    _patch(monkeypatch, tmp_path, manager, [False])
    ready, hint = asyncio.run(autodeploy.ensure_backend())
    assert ready is False
    assert hint == MSG_AUTO_FAILED.format(reason="依赖安装失败: 超时")
    assert manager.deploy_calls == 0


class _Ev:
    """事件的最小替身：只带权限判定要用到的字段。"""

    def __init__(self, pm: int) -> None:
        self.user_id = "10001"
        self.group_id = ""
        self.user_pm = pm


def test_ensure_does_not_download_for_普通用户(tmp_path, monkeypatch) -> None:
    """普通群友的查询绝不能触发 clone + pip（等于在宿主机跑第三方代码）。"""
    from owstats import config as cfg

    manager = _Manager()
    _patch(monkeypatch, tmp_path, manager, [False])
    monkeypatch.setattr(cfg, "get_config", lambda key, default=None: True if key == "auto_install_backend" else default)
    ready, hint = asyncio.run(autodeploy.ensure_backend(_Ev(pm=6)))
    assert ready is False
    assert hint == MSG_AUTO_INSTALL_DISABLED
    assert manager.deploy_calls == 0


def test_ensure_launches_background_deploy_once(tmp_path, monkeypatch) -> None:
    from owstats import config as cfg

    manager = _Manager()
    _patch(monkeypatch, tmp_path, manager, [False, False])
    # 只有管理员显式开了开关，才允许查询触发安装
    monkeypatch.setattr(cfg, "get_config", lambda key, default=None: True if key == "auto_install_backend" else default)
    ev = _Ev(pm=0)

    async def _main() -> tuple[bool, str]:
        result = await autodeploy.ensure_backend(ev)
        # 并发进来的第二条指令不该再排一次安装
        second = await autodeploy.ensure_backend(ev)
        assert second == (False, MSG_AUTO_INSTALLING)
        for _ in range(10):
            await asyncio.sleep(0)
        return result

    assert asyncio.run(_main()) == (False, MSG_AUTO_INSTALL)
    assert manager.deploy_calls == 1
    assert not (tmp_path / "provisioning.lock").exists()  # 装完（或失败）都清锁
