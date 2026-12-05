"""``ow后端 <动作>`` 的两类不变式：动作表自洽、状态面板分得清两类人数。

不抄别名清单——那是把实现复制进测试，加个别名就得改测试。
"""

from __future__ import annotations

from owstats.accounts import AccountStats
from owstats.commands.admin import _ACTION_ALIASES, BACKEND_ACTIONS, _bnet_line, _dashen_line


def test_every_listed_action_has_handler_name() -> None:
    """帮助里列的动作必须都能被别名表解析出来，否则图上写了却发不动。"""
    for name, _desc in BACKEND_ACTIONS:
        assert name in _ACTION_ALIASES, f"动作「{name}」没有别名表条目"


def test_action_names_are_unique() -> None:
    names = [name for name, _desc in BACKEND_ACTIONS]
    assert len(names) == len(set(names))


def test_alias_targets_are_all_listed() -> None:
    """别名只能指向帮助里出现过的动作，避免「能发但图上没有」。"""
    listed = {name for name, _desc in BACKEND_ACTIONS}
    unknown = {target for target in _ACTION_ALIASES.values() if target not in listed}
    assert not unknown, f"别名指向了未列出的动作: {unknown}"


# ── 状态面板的两行统计 ────────────────────────────────────────


def test_dashen_line_ignores_bnet_only_accounts() -> None:
    """只绑战网、没扫码的用户不算「已登录大神」。"""
    stats = AccountStats(total=8, bnet_bound=3, dashen_logged=2, dashen_ready=2)
    line = _dashen_line(stats)
    # 数的是 dashen_logged（2），不是 total（8）：只绑战网的人不算「已登录大神」
    assert "2" in line and "8" not in line


def test_dashen_line_without_token() -> None:
    stats = AccountStats(total=2, bnet_bound=2, dashen_logged=1, dashen_ready=0)
    assert "都缺 token" in _dashen_line(stats)


def test_dashen_line_empty() -> None:
    assert "还没有人登录" in _dashen_line(AccountStats())


def test_bnet_line_counts_and_ready_split() -> None:
    assert _bnet_line(AccountStats()).startswith("还没有人绑定")
    stats = AccountStats(total=5, bnet_bound=4, dashen_logged=2, dashen_ready=2)
    line = _bnet_line(stats)
    # 数的是 bnet_bound（4）与 dashen_ready（2），不是 total（5）
    assert "4" in line and "2" in line and "5" not in line
