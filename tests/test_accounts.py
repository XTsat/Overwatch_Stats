"""账号表语义：一行 = 战网 + 挂在它上面的 大神凭据。

锁住几件容易回归的事：换绑不会随机命中旧行、切账号不重排列表、
一个战网只挂一条凭据、账号池名字不重复。
"""

from __future__ import annotations

import asyncio

from owstats import accounts, migrate


def _bind(user_id: str, bnet: str) -> None:
    asyncio.run(accounts.add_bnet(user_id, "onebot", bnet))


def _rows_of(rows):
    return [(row.uid, row.role_id, row.is_default) for row in rows]


# ── 战网绑定 ──────────────────────────────────────────────────


def test_first_bind_becomes_current(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    assert asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234")) == "added_default"
    assert _rows_of(rows) == [("甲#1234", "", 1)]
    assert asyncio.run(accounts.get_current_bnet("1001", "onebot")) == "甲#1234"


def test_second_bind_does_not_steal_current(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    assert asyncio.run(accounts.add_bnet("1001", "onebot", "乙#5678")) == "added"
    assert _rows_of(rows) == [("甲#1234", "", 1), ("乙#5678", "", 0)]
    assert asyncio.run(accounts.get_current_bnet("1001", "onebot")) == "甲#1234"


def test_duplicate_bind_is_noop(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    assert asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234")) == "exists"
    assert len(rows) == 1


def test_bind_fills_row_created_by_credential(fake_table) -> None:
    """先扫码后绑定：战网补进同一行，而不是新增一行。"""
    rows = fake_table(accounts.OverwatchAccount)

    asyncio.run(accounts.save_credential("1001", "onebot", 111, "T"))
    assert _rows_of(rows) == [("", "111", 1)]

    assert asyncio.run(accounts.add_bnet("1001", "onebot", "甲#1234")) == "added_default"
    assert _rows_of(rows) == [("甲#1234", "111", 1)]


def test_limit_is_enforced(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)

    for index in range(accounts.MAX_ACCOUNTS):
        assert asyncio.run(accounts.add_bnet("1001", "onebot", f"号{index}#1234")) in (
            "added_default",
            "added",
        )
    assert asyncio.run(accounts.add_bnet("1001", "onebot", "溢出#1234")) == "full"


# ── 大神凭据 ──────────────────────────────────────────────────


def test_credential_attaches_to_current_account(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    saved = asyncio.run(accounts.save_credential("1001", "onebot", 111, "T"))
    # 行是绑定战网时建的，凭据只是填进同一行 → created=False
    assert saved.created is False and saved.bnet_id == "甲#1234"
    assert _rows_of(rows) == [("甲#1234", "111", 1)]


def test_second_account_pairs_separately(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))
    _bind("1001", "乙#5678")
    asyncio.run(accounts.set_default("1001", "onebot", 2))
    asyncio.run(accounts.save_credential("1001", "onebot", 222, "B"))

    assert _rows_of(rows) == [("甲#1234", "111", 0), ("乙#5678", "222", 1)]

    # 切回甲，赛季跟着用它挂的 111
    asyncio.run(accounts.set_default("1001", "onebot", 1))
    current = asyncio.run(accounts.get_current("1001", "onebot"))
    assert current is not None and current.role_id == 111


def test_replace_role_on_same_account(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))
    saved = asyncio.run(accounts.save_credential("1001", "onebot", 222, "B"))

    assert saved.created is False and saved.replaced_role == 111
    assert _rows_of(rows) == [("甲#1234", "222", 1)]


def test_empty_token_keeps_existing(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "GOOD"))
    # 一次只识别到 role_id 的失败登录，不能把好 token 抹掉
    asyncio.run(accounts.save_credential("1001", "onebot", 111, ""))
    assert rows[0].token == "GOOD"


def test_duplicate_role_in_other_row_is_cleared(fake_table) -> None:
    """同一个 role_id 只该挂一行：别处残留的凭据要清掉。"""
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1001", "乙#5678")
    asyncio.run(accounts.set_default("1001", "onebot", 1))
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))  # 挂到甲
    asyncio.run(accounts.set_default("1001", "onebot", 2))
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))  # 乙也挂同一个 role

    assert [row.role_id for row in rows] == ["", "111"]


def test_credential_isolated_per_user(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1002", "乙#5678")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))
    asyncio.run(accounts.save_credential("1002", "onebot", 222, "B"))

    assert len(rows) == 2
    first = asyncio.run(accounts.get_current("1001", "onebot"))
    second = asyncio.run(accounts.get_current("1002", "onebot"))
    assert first is not None and second is not None
    assert (first.role_id, second.role_id) == (111, 222)


def test_save_rejects_bad_role_id(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)
    assert asyncio.run(accounts.save_credential("1001", "onebot", 0, "T")).created is False
    assert rows == []


# ── 切换 / 删除 ────────────────────────────────────────────────


def test_set_default_keeps_order_stable(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1001", "乙#5678")

    asyncio.run(accounts.set_default("1001", "onebot", 2))
    assert [row.uid for row in rows] == ["甲#1234", "乙#5678"]  # 顺序不变
    assert [row.is_default for row in rows] == [0, 1]

    # 再按序号 1 切，仍然指向甲（不会因为默认在前而漂移）
    switched = asyncio.run(accounts.set_default("1001", "onebot", 1))
    assert switched is not None and switched.bnet_id == "甲#1234"


def test_set_default_out_of_range(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)
    _bind("1001", "甲#1234")
    assert asyncio.run(accounts.set_default("1001", "onebot", 3)) is None


def test_remove_account_promotes_next(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1001", "乙#5678")

    removed = asyncio.run(accounts.remove_account("1001", "onebot"))
    assert removed is not None and removed.bnet_id == "甲#1234"
    assert _rows_of(rows) == [("乙#5678", "", 1)]


def test_clear_credential_keeps_account(fake_table) -> None:
    rows = fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "T"))

    cleared = asyncio.run(accounts.clear_credential("1001", "onebot"))
    assert cleared is not None and cleared.role_id == 111
    assert _rows_of(rows) == [("甲#1234", "", 1)]
    # 没有凭据时再清一次返回 None
    assert asyncio.run(accounts.clear_credential("1001", "onebot")) is None


# ── 账号池 ────────────────────────────────────────────────────


def test_pool_accounts_dedupes_and_skips_tokenless(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1002", "乙#5678")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A", "我"))
    asyncio.run(accounts.save_credential("1002", "onebot", 222, "", "缺token"))

    pool = asyncio.run(accounts.pool_accounts())
    assert [item["role_id"] for item in pool] == [111]
    assert pool[0]["name"]


def test_pool_names_are_unique(fake_table) -> None:
    """备注整批同名（迁移来的旧记录就是这样）会让 Overstats 启动即 ValueError。"""
    fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1002", "乙#5678")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A", "迁移自旧配置"))
    asyncio.run(accounts.save_credential("1002", "onebot", 222, "B", "迁移自旧配置"))

    names = [item["name"] for item in asyncio.run(accounts.pool_accounts())]
    assert names == ["迁移自旧配置", "迁移自旧配置-222"]
    assert len(set(names)) == len(names)


def test_safe_account_name_rules() -> None:
    assert accounts._safe_account_name("  ", 42) == "ow42"
    assert accounts._safe_account_name("扫码登录", 42) == "扫码登录"
    assert len(accounts._safe_account_name("x" * 100, 42)) == 32
    # 撞名补 role_id，且不超长
    assert accounts._safe_account_name("迁移自旧配置", 42, {"迁移自旧配置"}) == "迁移自旧配置-42"
    long_name = accounts._safe_account_name("x" * 40, 42, {"x" * 32})
    assert long_name.endswith("-42") and len(long_name) <= 32


def test_account_stats_splits_bnet_and_dashen(fake_table) -> None:
    """只绑战网的人不该被算成「已登录大神」——状态面板曾经把两者混成一个数字。"""
    fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")  # 只绑战网，没扫码
    _bind("1002", "乙#5678")
    asyncio.run(accounts.save_credential("1002", "onebot", 222, "T"))  # 这位登录过大神

    snap = asyncio.run(accounts.account_stats())
    assert snap.total == 2
    assert snap.bnet_bound == 2
    assert snap.dashen_logged == 1
    assert snap.dashen_ready == 1
    assert snap.bnet_only == 1


def test_stats(fake_table) -> None:
    fake_table(accounts.OverwatchAccount)

    _bind("1001", "甲#1234")
    _bind("1001", "乙#5678")
    asyncio.run(accounts.save_credential("1001", "onebot", 111, "A"))

    assert asyncio.run(accounts.stats()) == (2, 1)


# ── 旧表合并（纯逻辑）────────────────────────────────────────


def test_merge_legacy_pairs_one_to_one() -> None:
    binds = [{"user_id": "1001", "bot_id": "onebot", "uid": "甲#1234", "is_default": 1}]
    dashens = [{"user_id": "1001", "bot_id": "onebot", "uid": "111", "token": "A", "note": "扫码"}]

    rows = migrate._merge(binds, dashens)
    assert rows == [
        {
            "user_id": "1001",
            "bot_id": "onebot",
            "bnet_id": "甲#1234",
            "is_default": 1,
            "role_id": "111",
            "token": "A",
            "note": "扫码",
        }
    ]


def test_merge_legacy_keeps_unmatched_credential_as_own_row() -> None:
    binds = [
        {"user_id": "1002", "bot_id": "onebot", "uid": "乙#5678", "is_default": 1},
        {"user_id": "1002", "bot_id": "onebot", "uid": "丙#9012", "is_default": 0},
    ]
    dashens = [{"user_id": "1002", "bot_id": "onebot", "uid": "222", "token": "B", "note": ""}]

    rows = migrate._merge(binds, dashens)
    # 两条战网 + 一条凭据：不猜，凭据单独一行
    assert [row["bnet_id"] for row in rows] == ["乙#5678", "丙#9012", ""]
    assert [row["role_id"] for row in rows] == ["", "", "222"]
    # 每组恰好一个当前账号
    assert sum(row["is_default"] for row in rows) == 1


def test_merge_legacy_prefers_bnet_id_hint() -> None:
    binds = [
        {"user_id": "1003", "bot_id": "onebot", "uid": "丁#1111", "is_default": 1},
        {"user_id": "1003", "bot_id": "onebot", "uid": "戊#2222", "is_default": 0},
    ]
    dashens = [
        {"user_id": "1003", "bot_id": "onebot", "uid": "333", "token": "C", "note": "", "bnet_id": "戊#2222"},
    ]

    rows = migrate._merge(binds, dashens)
    paired = {row["bnet_id"]: row["role_id"] for row in rows}
    assert paired == {"丁#1111": "", "戊#2222": "333"}
