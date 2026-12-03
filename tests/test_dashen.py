"""用户级大神凭据（数据库层）与账号池物化的纯逻辑测试。

不连数据库：``OverwatchDashen`` 的类方法在这里被替换成记录器，
只验证「一人一条」「空 token 不覆盖好凭据」「池按 role_id 去重」这些语义。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from owstats import dashen, pool


class _Row:
    """模拟 ORM 行。"""

    def __init__(self, user_id="", bot_id="", uid="", token="", note=""):
        self.user_id = user_id
        self.bot_id = bot_id
        self.uid = uid
        self.token = token
        self.note = note


def test_credential_ready_requires_both() -> None:
    assert dashen.DashenCredential("u", "b", 123, "T").ready is True
    assert dashen.DashenCredential("u", "b", 123, "").ready is False
    assert dashen.DashenCredential("u", "b", 0, "T").ready is False
    # 只有空白字符也算没有 token
    assert dashen.DashenCredential("u", "b", 123, "   ").has_token is False


def test_season_payload_shape() -> None:
    credential = dashen.DashenCredential("u", "b", 123, "T")
    assert credential.season_payload() == {"token": "T", "role_id": 123}
    assert credential.season_payload(23) == {"token": "T", "role_id": 123, "season": 23}


def test_row_conversion_ignores_bad_role_id() -> None:
    assert dashen._row_to_credential(None) is None
    assert dashen._row_to_credential(_Row(uid="not-a-number")) is None
    converted = dashen._row_to_credential(_Row("u", "b", " 456 ", "T", "备注"))
    assert converted is not None
    assert (converted.role_id, converted.token, converted.note) == (456, "T", "备注")


def test_safe_account_name_never_empty() -> None:
    assert dashen._safe_account_name("  ", 42) == "ow42"
    assert dashen._safe_account_name("扫码登录", 42) == "扫码登录"
    assert len(dashen._safe_account_name("x" * 100, 42)) == 32


@pytest.fixture()
def _fake_model(monkeypatch):
    """把表模型换成内存记录器，模拟「一人一条」的读写语义。"""
    rows: list[_Row] = []
    calls: list[tuple] = []

    def _match(row, user_id, bot_id):
        return row.user_id == user_id and row.bot_id == bot_id

    async def _select_data(user_id, bot_id):
        calls.append(("select", user_id, bot_id))
        return next((r for r in rows if _match(r, user_id, bot_id)), None)

    async def _update_data(user_id, bot_id, **data):
        calls.append(("update", user_id, bot_id, data))
        for row in rows:
            if _match(row, user_id, bot_id):
                for key, value in data.items():
                    setattr(row, key, value)
        return 0

    async def _insert_data(user_id, bot_id, **data):
        calls.append(("insert", user_id, bot_id, data))
        rows.append(_Row(user_id, bot_id, **data))
        return 0

    async def _delete_data(user_id, bot_id):
        calls.append(("delete", user_id, bot_id))
        rows[:] = [r for r in rows if not _match(r, user_id, bot_id)]
        return 0

    async def _get_all_data():
        return list(rows)

    monkeypatch.setattr(dashen.OverwatchDashen, "select_data", _select_data, raising=False)
    monkeypatch.setattr(dashen.OverwatchDashen, "update_data", _update_data, raising=False)
    monkeypatch.setattr(dashen.OverwatchDashen, "insert_data", _insert_data, raising=False)
    monkeypatch.setattr(dashen.OverwatchDashen, "delete_data", _delete_data, raising=False)
    monkeypatch.setattr(dashen.OverwatchDashen, "get_all_data", _get_all_data, raising=False)
    return rows, calls


def test_save_creates_then_updates_single_row(_fake_model) -> None:
    rows, calls = _fake_model

    assert asyncio.run(dashen.save_credential("1001", "onebot", 123, "T", "扫码登录")) is True
    assert len(rows) == 1
    assert rows[0].uid == "123" and rows[0].token == "T"

    # 同一个人再登录一次：应该覆盖，而不是多一行
    assert asyncio.run(dashen.save_credential("1001", "onebot", 456, "T2", "网页登录")) is False
    assert len(rows) == 1
    assert rows[0].uid == "456" and rows[0].token == "T2"
    assert sum(1 for call in calls if call[0] == "insert") == 1  # 只插入过一次，第二次是 update


def test_empty_token_keeps_existing(_fake_model) -> None:
    rows, _calls = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 123, "GOOD"))
    # 一次只识别到 role_id 的失败登录，不能把好 token 抹掉
    asyncio.run(dashen.save_credential("1001", "onebot", 123, ""))
    assert rows[0].token == "GOOD"


def test_isolated_per_user(_fake_model) -> None:
    rows, _calls = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1002", "onebot", 222, "B"))
    assert len(rows) == 2

    first = asyncio.run(dashen.get_credential("1001", "onebot"))
    second = asyncio.run(dashen.get_credential("1002", "onebot"))
    assert first is not None and second is not None
    assert (first.role_id, second.role_id) == (111, 222)


def test_save_rejects_bad_role_id(_fake_model) -> None:
    rows, _calls = _fake_model
    assert asyncio.run(dashen.save_credential("1001", "onebot", 0, "T")) is False
    assert rows == []


def test_pool_accounts_dedupes_and_skips_tokenless(_fake_model) -> None:
    rows, _calls = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A", "我"))
    asyncio.run(dashen.save_credential("1002", "onebot", 111, "A2", "同号"))  # 同 role_id
    asyncio.run(dashen.save_credential("1003", "onebot", 333, "", "缺token"))

    accounts = asyncio.run(dashen.pool_accounts())
    assert [a["role_id"] for a in accounts] == [111]
    assert accounts[0]["token"] == "A"
    # 后端要求 name 非空且唯一，这里必须能过校验
    assert accounts[0]["name"]


def test_stats_counts_ready(_fake_model) -> None:
    _rows, _calls = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1002", "onebot", 222, ""))
    assert asyncio.run(dashen.stats()) == (2, 1)


def test_delete_credential(_fake_model) -> None:
    rows, _calls = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    assert asyncio.run(dashen.delete_credential("1001", "onebot")) is True
    assert rows == []
    assert asyncio.run(dashen.delete_credential("1001", "onebot")) is False


# ── 账号池物化 ────────────────────────────────────────────────


def test_has_real_accounts_detects_placeholder(tmp_path: Path) -> None:
    backend_dir = tmp_path / "backend"
    config_dir = backend_dir / "config"
    config_dir.mkdir(parents=True)
    config_file = config_dir / "config.py"
    config_file.write_text("DASHEN_ACCOUNTS = []\n", encoding="utf-8")
    assert pool._has_real_accounts(backend_dir) is True  # 没有占位账号也算「有真实账号」

    config_file.write_text(
        f"DASHEN_ACCOUNTS = [{{'token': {pool.config_writer.PLACEHOLDER_ACCOUNT['token']!r}}}]\n",
        encoding="utf-8",
    )
    assert pool._has_real_accounts(backend_dir) is False

    config_file.write_text("DASHEN_ACCOUNTS = [{'role_id': 1, 'token': 'REAL'}]\n", encoding="utf-8")
    assert pool._has_real_accounts(backend_dir) is True

    # 文件不存在时不能抛
    assert pool._has_real_accounts(tmp_path / "missing") is False


def test_sync_skips_external_backend(monkeypatch) -> None:
    monkeypatch.setattr(pool.cfg, "is_self_hosted", lambda: False)
    assert "外部后端" in asyncio.run(pool.sync_backend_pool())


def test_sync_without_manager(monkeypatch) -> None:
    monkeypatch.setattr(pool.cfg, "is_self_hosted", lambda: True)
    monkeypatch.setattr(pool, "get_manager", lambda: None)
    assert "未初始化" in asyncio.run(pool.sync_backend_pool())


def test_sync_without_backend_deployed(tmp_path: Path, monkeypatch) -> None:
    class _Manager:
        backend_dir = tmp_path / "nothing"

    monkeypatch.setattr(pool.cfg, "is_self_hosted", lambda: True)
    monkeypatch.setattr(pool, "get_manager", lambda: _Manager())
    assert "尚未部署" in asyncio.run(pool.sync_backend_pool())


# ── 后端账号列表生成（账号改由数据库注入）──────────────────────


def test_collect_accounts_dedupes_injected_rows() -> None:
    from owstats.deploy import config_writer

    accounts = config_writer._collect_accounts(
        {
            "dashen_accounts": [
                {"name": "我", "role_id": 111, "token": "A"},
                {"name": "重复号", "role_id": 111, "token": "A2"},  # 同 role_id 只留第一条
                {"name": "缺token", "role_id": 222, "token": ""},
                {"name": "坏数据", "role_id": "abc", "token": "X"},
                "不是字典",
            ]
        }
    )
    assert accounts == [{"name": "我", "role_id": 111, "token": "A"}]


def test_format_accounts_writes_placeholder_when_empty() -> None:
    from owstats.deploy import config_writer

    text = config_writer._format_accounts([])
    assert config_writer.PLACEHOLDER_ACCOUNT["token"] in text
    # 有真实账号时不该再出现占位账号
    text = config_writer._format_accounts([{"name": "我", "role_id": 111, "token": "REAL"}])
    assert "REAL" in text
    assert config_writer.PLACEHOLDER_ACCOUNT["token"] not in text


def test_validate_accounts_reports_pool_state() -> None:
    from owstats.deploy import config_writer

    ok, message = config_writer.validate_accounts({"dashen_accounts": []})
    assert ok is False and "ow扫码" in message

    ok, message = config_writer.validate_accounts(
        {"dashen_accounts": [{"name": "我", "role_id": 111, "token": "A"}]}
    )
    assert ok is True and "1" in message
