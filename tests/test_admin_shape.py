"""管理指令形状的单元测试：``ow后端 <动作>`` 与合并后的别名。

只测纯逻辑（动作表、别名表、用法文案），不启动 GsCore——
真实派发由容器内的冒烟脚本覆盖。
"""

from __future__ import annotations

from owstats.commands.admin import _ACTION_ALIASES, BACKEND_ACTIONS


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


def test_no_space_legacy_forms_still_resolve() -> None:
    """``ow后端部署`` / ``ow后端部署日志`` 这类老写法把整段塞进 ev.text，
    必须仍能被别名表命中（这是收敛指令后不破坏用户习惯的关键）。"""
    for legacy in ("部署", "状态", "更新", "停止", "重启", "日志", "部署日志", "连通", "同步", "账号同步"):
        assert legacy in _ACTION_ALIASES, f"老写法「{legacy}」解析不了"


def test_english_aliases_resolve() -> None:
    for alias in ("deploy", "status", "update", "stop", "restart", "logs", "ping", "sync"):
        assert alias in _ACTION_ALIASES


def test_actions_cover_the_old_command_set() -> None:
    """收敛前的 9 条指令都要有对应动作，不能因为合并丢功能。"""
    old_commands = {
        "后端部署",
        "后端状态",
        "后端更新",
        "后端停止",
        "后端重启",
        "后端部署日志",
        "后端日志",
        "后端连通",
        "账号同步",
    }
    covered = set()
    for command in old_commands:
        suffix = command[len("后端") :] if command.startswith("后端") else command
        assert suffix in _ACTION_ALIASES, f"{command} 没有对应动作"
        covered.add(_ACTION_ALIASES[suffix])
    assert len(covered) == len(old_commands), "有两个旧指令映射到同一个动作，说明合并时丢了东西"
