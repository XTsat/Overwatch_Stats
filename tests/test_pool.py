"""账号池物化：``sync_backend_pool`` 的返回值与重启策略。

回归点：摘要里数的是**本次写入的池行数**，不是 ``accounts`` 模块本身——
早先写成 ``len(accounts)``，``ow账号同步`` 每次都 ``TypeError``。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from owstats import accounts, pool
from owstats.deploy import config_writer


class _FakeManager:
    """最小部署管理器：只提供 sync_backend_pool 用到的成员。"""

    def __init__(self, backend_dir: Path, restart_ok: bool = True) -> None:
        self.backend_dir = backend_dir
        self.restart_calls = 0
        self._restart_ok = restart_ok
        # 失败时 pool 会调 note_warning（写进「最近错误」），这里只记录
        self.warnings: list[str] = []

    def note_warning(self, message: str) -> None:
        self.warnings.append(message)

    async def backend_config(self) -> dict[str, object]:
        return {}

    async def restart(self):
        self.restart_calls += 1

        class _Result:
            success = self._restart_ok
            message = "" if self._restart_ok else "重启失败"

        return _Result()


@pytest.fixture()
def backend_dir(tmp_path, monkeypatch):
    """一个「已部署」的后端目录，且当前配置里只有占位账号。"""
    root = tmp_path / "backend"
    (root / "config").mkdir(parents=True)
    (root / "run.py").write_text("# stub\n", encoding="utf-8")
    (root / "config" / "config.py").write_text(
        f"DASHEN_ACCOUNTS = [{config_writer.PLACEHOLDER_ACCOUNT!r}]\n", encoding="utf-8"
    )
    monkeypatch.setattr(pool.cfg, "is_self_hosted", lambda: True)
    return root


@pytest.fixture()
def written(monkeypatch, backend_dir):
    """拦截真正的落盘，只记录调用。"""
    calls: list[Path] = []

    def _write_config(path, cfg):
        calls.append(Path(path))
        return True, "ok"

    monkeypatch.setattr(config_writer, "write_config", _write_config)
    return calls


def _install_manager(monkeypatch, manager):
    monkeypatch.setattr(pool, "get_manager", lambda: manager)


def test_summary_counts_written_rows(monkeypatch, backend_dir, written) -> None:
    """有真实账号、且后端原本没有真实账号：写池并重启，摘要里是**行数**。"""
    manager = _FakeManager(backend_dir)
    _install_manager(monkeypatch, manager)

    async def _pool_accounts():
        return [{"name": "a", "role_id": 1, "token": "t"}, {"name": "b", "role_id": 2, "token": "t"}]

    monkeypatch.setattr(accounts, "pool_accounts", _pool_accounts)

    summary = asyncio.run(pool.sync_backend_pool(restart_when_empty=True, reason="测试"))

    assert "2 个账号" in summary
    assert "重启" in summary
    assert manager.restart_calls == 1
    assert written == [backend_dir]


def test_summary_without_restart_does_not_raise(monkeypatch, backend_dir, written) -> None:
    """后端已有真实账号、本次也没撤下凭据：不重启，摘要仍要正确数出行数。

    （摘要数错行数那次 TypeError 就发生在这条路径上。``token`` 与配置里现有的一致，
    否则「池里少了凭据」会按撤权处理并重启——那是另一条分支。）
    """
    manager = _FakeManager(backend_dir)
    _install_manager(monkeypatch, manager)
    # 配置里已有真实账号 → _has_real_accounts 为真 → 走「下次重启生效」分支
    (backend_dir / "config" / "config.py").write_text("DASHEN_ACCOUNTS = [{'token': 'real'}]\n", encoding="utf-8")

    async def _pool_accounts():
        return [{"name": "a", "role_id": 1, "token": "real"}]

    monkeypatch.setattr(accounts, "pool_accounts", _pool_accounts)

    summary = asyncio.run(pool.sync_backend_pool(restart_when_empty=True, reason="测试"))

    assert "1 个账号" in summary
    assert "下次重启" in summary
    assert manager.restart_calls == 0


def test_empty_pool_keeps_placeholder(monkeypatch, backend_dir, written) -> None:
    """库里没有可用凭据：不写空池、不重启，后端继续用占位账号。"""
    manager = _FakeManager(backend_dir)
    _install_manager(monkeypatch, manager)

    async def _pool_accounts():
        return []

    monkeypatch.setattr(accounts, "pool_accounts", _pool_accounts)

    summary = asyncio.run(pool.sync_backend_pool(reason="测试"))

    assert "占位账号" in summary
    assert manager.restart_calls == 0


def test_external_backend_is_skipped(monkeypatch) -> None:
    """填了「后端地址」时账号池不归插件管。"""
    monkeypatch.setattr(pool.cfg, "is_self_hosted", lambda: False)
    summary = asyncio.run(pool.sync_backend_pool(reason="测试"))
    assert "外部后端" in summary


def test_missing_manager_is_skipped(monkeypatch, backend_dir) -> None:
    """部署子系统没初始化时给一句可读的跳过说明，不抛异常。"""
    monkeypatch.setattr(pool, "get_manager", lambda: None)
    summary = asyncio.run(pool.sync_backend_pool(reason="测试"))
    assert "未初始化" in summary


def test_write_failure_is_reported(monkeypatch, backend_dir) -> None:
    """落盘失败要明确回给管理员，而不是假装成功。"""
    manager = _FakeManager(backend_dir)
    _install_manager(monkeypatch, manager)
    monkeypatch.setattr(config_writer, "write_config", lambda path, cfg: (False, "权限不足"))

    async def _pool_accounts():
        return [{"name": "a", "role_id": 1, "token": "t"}]

    monkeypatch.setattr(accounts, "pool_accounts", _pool_accounts)

    summary = asyncio.run(pool.sync_backend_pool(reason="测试"))

    assert "权限不足" in summary
    assert manager.restart_calls == 0
    # 失败也要留下可查记录（`ow后端 状态` 的「最近错误」），不能只躺在日志里
    assert manager.warnings and "权限不足" in manager.warnings[0]
