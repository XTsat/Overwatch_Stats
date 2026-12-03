"""战网绑定的多账号语义：一人可绑多个，其中一个是当前账号。

锁住两件事：换绑不再产生「随机命中旧行」，以及删掉当前账号后默认不会悬空。
"""

from __future__ import annotations

import asyncio

from owstats import binding


class _Row:
    def __init__(self, **fields):
        self.__dict__.update(fields)


def _rows_of(rows):
    return [(row.uid, row.is_default) for row in rows]


def test_first_bind_becomes_default(fake_table) -> None:
    rows = fake_table(binding.OverwatchBind)

    assert asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234")) == "added_default"
    assert _rows_of(rows) == [("甲#1234", 1)]
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "甲#1234"


def test_second_bind_does_not_steal_default(fake_table) -> None:
    rows = fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    assert asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678")) == "added"

    assert _rows_of(rows) == [("甲#1234", 1), ("乙#5678", 0)]
    # 当前账号仍是第一个，用户不被悄悄换号
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "甲#1234"


def test_duplicate_bind_is_noop(fake_table) -> None:
    rows = fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    assert asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234")) == "exists"
    assert len(rows) == 1


def test_set_default_only_touches_target(fake_table) -> None:
    rows = fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678"))
    assert asyncio.run(binding.set_default_bound("1001", "onebot", 2)) == "乙#5678"

    assert _rows_of(rows) == [("甲#1234", 0), ("乙#5678", 1)]
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "乙#5678"


def test_remove_default_promotes_remaining(fake_table) -> None:
    rows = fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678"))
    assert asyncio.run(binding.remove_bound_bnet("1001", "onebot")) == "甲#1234"

    assert _rows_of(rows) == [("乙#5678", 1)]
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "乙#5678"


def test_remove_by_index_and_rollback_default(fake_table) -> None:
    fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1001", "onebot", "乙#5678"))

    # 删掉非默认的那条，默认不受影响
    assert asyncio.run(binding.remove_bound_bnet("1001", "onebot", 2)) == "乙#5678"
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "甲#1234"


def test_remove_last_binding_returns_none_then_empty(fake_table) -> None:
    fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    assert asyncio.run(binding.remove_bound_bnet("1001", "onebot")) == "甲#1234"
    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) is None
    assert asyncio.run(binding.remove_bound_bnet("1001", "onebot")) is None


def test_index_out_of_range(fake_table) -> None:
    fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    assert asyncio.run(binding.set_default_bound("1001", "onebot", 5)) is None
    assert asyncio.run(binding.remove_bound_bnet("1001", "onebot", 5)) is None


def test_limit_is_enforced(fake_table) -> None:
    fake_table(binding.OverwatchBind)

    for index in range(binding.MAX_BOUND_ACCOUNTS):
        assert asyncio.run(binding.add_bound_bnet("1001", "onebot", f"号{index}#1234")) == (
            "added_default" if index == 0 else "added"
        )
    assert asyncio.run(binding.add_bound_bnet("1001", "onebot", "溢出#1234")) == "full"


def test_users_and_bots_are_isolated(fake_table) -> None:
    fake_table(binding.OverwatchBind)

    asyncio.run(binding.add_bound_bnet("1001", "onebot", "甲#1234"))
    asyncio.run(binding.add_bound_bnet("1002", "onebot", "乙#5678"))
    asyncio.run(binding.add_bound_bnet("1001", "otherbot", "丙#9012"))

    assert asyncio.run(binding.get_bound_bnet("1001", "onebot")) == "甲#1234"
    assert asyncio.run(binding.get_bound_bnet("1002", "onebot")) == "乙#5678"
    assert asyncio.run(binding.get_bound_bnet("1001", "otherbot")) == "丙#9012"


def test_backfill_defaults_for_legacy_rows(fake_table) -> None:
    """多账号改造前的老数据没有 is_default，启动补一次（幂等）。"""
    rows = fake_table(binding.OverwatchBind)
    rows.append(_Row(user_id="1001", bot_id="onebot", id=1, uid="甲#1234", is_default=0))
    rows.append(_Row(user_id="1001", bot_id="onebot", id=2, uid="乙#5678", is_default=0))
    rows.append(_Row(user_id="1002", bot_id="onebot", id=3, uid="丙#9012", is_default=0))

    assert asyncio.run(binding.backfill_defaults()) == 2
    assert rows[0].is_default == 1  # 同用户里 id 最小的那条
    assert rows[1].is_default == 0
    assert rows[2].is_default == 1
    assert asyncio.run(binding.backfill_defaults()) == 0
