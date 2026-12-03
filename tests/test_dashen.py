"""用户级大神凭据（数据库层）与账号池物化的纯逻辑测试。

不连数据库：``OverwatchDashen`` 的类方法在这里被替换成记录器，
只验证「一人一条」「空 token 不覆盖好凭据」「池按 role_id 去重」这些语义。
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from owstats import dashen, pool


class _Row:
    """模拟 ORM 行。"""

    def __init__(self, user_id="", bot_id="", uid="", token="", note="", is_default=0, id=0):
        self.user_id = user_id
        self.bot_id = bot_id
        self.uid = uid
        self.token = token
        self.note = note
        self.is_default = is_default
        self.id = id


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


def test_safe_account_name_appends_role_id_when_taken() -> None:
    used = {"迁移自旧配置"}
    name = dashen._safe_account_name("迁移自旧配置", 42, used)
    assert name == "迁移自旧配置-42"
    # 仍要守住后端的 32 字符上限
    long_name = dashen._safe_account_name("x" * 40, 42, {"x" * 32})
    assert long_name.endswith("-42") and len(long_name) <= 32
    # 同一个名字可以重复查询，但不会自己和自己撞车
    assert dashen._safe_account_name("迁移自旧配置", 42) == "迁移自旧配置"


@pytest.fixture()
def _fake_model(monkeypatch):
    """把表模型换成内存记录器，模拟「一人可多条 + 当前账号」的读写语义。"""
    rows: list[_Row] = []

    def _row_match(row, data):
        return all(getattr(row, key, None) == value for key, value in data.items())

    async def _select_rows(**data):
        return [r for r in rows if _row_match(r, data)]

    async def _update_data_by_uid(uid, bot_id=None, **data):
        for row in rows:
            if str(row.uid) != str(uid):
                continue
            if bot_id is not None and row.bot_id != bot_id:
                continue
            for key, value in data.items():
                setattr(row, key, value)
        return 0

    async def _insert_data(user_id, bot_id, **data):
        rows.append(_Row(user_id=user_id, bot_id=bot_id, id=len(rows) + 1, **data))
        return 0

    async def _delete_row(**data):
        before = len(rows)
        rows[:] = [r for r in rows if not _row_match(r, data)]
        return 1 if len(rows) != before else 0

    async def _get_all_data():
        return list(rows)

    for name, fn in (
        ("select_rows", _select_rows),
        ("update_data_by_uid", _update_data_by_uid),
        ("insert_data", _insert_data),
        ("delete_row", _delete_row),
        ("get_all_data", _get_all_data),
    ):
        monkeypatch.setattr(dashen.OverwatchDashen, name, fn, raising=False)
    return rows


def test_save_updates_same_role_and_appends_new_one(_fake_model) -> None:
    """同一个 role_id 再登录只更新；换了个 role_id 是**新增一条**（一人可多条）。"""
    rows = _fake_model

    assert asyncio.run(dashen.save_credential("1001", "onebot", 123, "T", "扫码登录")) is True
    assert len(rows) == 1
    assert rows[0].uid == "123" and rows[0].token == "T"
    # 第一条自动成为当前账号
    assert rows[0].is_default == 1

    # 同一个 role_id 补 token：更新，不新增
    assert asyncio.run(dashen.save_credential("1001", "onebot", 123, "T2", "网页登录")) is False
    assert len(rows) == 1
    assert rows[0].token == "T2" and rows[0].note == "网页登录"

    # 不同的 role_id：新增一条，且**不抢**当前账号
    assert asyncio.run(dashen.save_credential("1001", "onebot", 456, "T3", "第二个号")) is True
    assert len(rows) == 2
    assert rows[1].uid == "456" and rows[1].is_default == 0
    assert rows[0].is_default == 1


def test_empty_token_keeps_existing(_fake_model) -> None:
    rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 123, "GOOD"))
    # 一次只识别到 role_id 的失败登录，不能把好 token 抹掉
    asyncio.run(dashen.save_credential("1001", "onebot", 123, ""))
    assert rows[0].token == "GOOD"


def test_isolated_per_user(_fake_model) -> None:
    rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1002", "onebot", 222, "B"))
    assert len(rows) == 2

    first = asyncio.run(dashen.get_credential("1001", "onebot"))
    second = asyncio.run(dashen.get_credential("1002", "onebot"))
    assert first is not None and second is not None
    assert (first.role_id, second.role_id) == (111, 222)


def test_set_default_switches_only_target_row(_fake_model) -> None:
    """切默认必须只改一行——update_data 会改到该用户所有行，那样两条都会变默认。"""
    rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1001", "onebot", 222, "B"))
    switched = asyncio.run(dashen.set_default_credential("1001", "onebot", 2))

    assert switched is not None and switched.role_id == 222
    assert [(r.uid, r.is_default) for r in rows] == [("111", 0), ("222", 1)]
    current = asyncio.run(dashen.get_credential("1001", "onebot"))
    assert current is not None and current.role_id == 222


def test_remove_default_promotes_next(_fake_model) -> None:
    rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1001", "onebot", 222, "B"))
    removed = asyncio.run(dashen.remove_credential("1001", "onebot"))

    assert removed is not None and removed.role_id == 111
    assert [r.uid for r in rows] == ["222"]
    assert rows[0].is_default == 1


def test_backfill_defaults_for_legacy_rows(_fake_model) -> None:
    """老库升级：所有行 is_default 都是 0 时，给每个用户补一个当前账号。"""
    rows = _fake_model
    rows.append(_Row(user_id="1001", bot_id="onebot", id=1, uid="111", token="A", is_default=0))
    rows.append(_Row(user_id="1002", bot_id="onebot", id=2, uid="222", token="B", is_default=0))

    assert asyncio.run(dashen.backfill_defaults()) == 2
    assert all(r.is_default == 1 for r in rows)
    # 幂等：再跑一次不应改动
    assert asyncio.run(dashen.backfill_defaults()) == 0


def test_save_rejects_bad_role_id(_fake_model) -> None:
    rows = _fake_model
    assert asyncio.run(dashen.save_credential("1001", "onebot", 0, "T")) is False
    assert rows == []


def test_pool_accounts_dedupes_and_skips_tokenless(_fake_model) -> None:
    _fake_model  # 安装内存表

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A", "我"))
    asyncio.run(dashen.save_credential("1002", "onebot", 111, "A2", "同号"))  # 同 role_id
    asyncio.run(dashen.save_credential("1003", "onebot", 333, "", "缺token"))

    accounts = asyncio.run(dashen.pool_accounts())
    assert [a["role_id"] for a in accounts] == [111]
    assert accounts[0]["token"] == "A"
    # 后端要求 name 非空且唯一，这里必须能过校验
    assert accounts[0]["name"]


def test_pool_accounts_makes_duplicate_notes_unique(_fake_model) -> None:
    """备注整批同名（迁移来的旧记录就是这样）时，名字必须各自唯一。

    重名会让 Overstats 启动即 ValueError，后端一次都起不来，
    所有查询只能落到占位账号 → 401 → 用户看到「这段时间没有对局记录」。
    """
    _rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A", "迁移自旧配置"))
    asyncio.run(dashen.save_credential("1002", "onebot", 222, "B", "迁移自旧配置"))

    accounts = asyncio.run(dashen.pool_accounts())
    names = [a["name"] for a in accounts]
    assert names == ["迁移自旧配置", "迁移自旧配置-222"]
    assert len(set(names)) == len(names)


def test_stats_counts_ready(_fake_model) -> None:
    _rows = _fake_model

    asyncio.run(dashen.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(dashen.save_credential("1002", "onebot", 222, ""))
    assert asyncio.run(dashen.stats()) == (2, 1)


def test_delete_credential(_fake_model) -> None:
    rows = _fake_model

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


def test_format_accounts_dedupes_duplicate_names() -> None:
    """生成的 config.py 里不能出现重名账号（后端启动时会直接退出）。"""
    from owstats.deploy import config_writer

    text = config_writer._format_accounts(
        [
            {"name": "迁移自旧配置", "role_id": 111, "token": "A"},
            {"name": "迁移自旧配置", "role_id": 222, "token": "B"},
        ]
    )
    names = [acc["name"] for acc in ast.literal_eval(text)]
    assert names == ["迁移自旧配置", "迁移自旧配置-222"]
    assert len(set(names)) == len(names)


def test_validate_accounts_reports_pool_state() -> None:
    from owstats.deploy import config_writer

    ok, message = config_writer.validate_accounts({"dashen_accounts": []})
    assert ok is False and "ow扫码" in message

    ok, message = config_writer.validate_accounts(
        {"dashen_accounts": [{"name": "我", "role_id": 111, "token": "A"}]}
    )
    assert ok is True and "1" in message
