"""AI 接线安全测试：危险指令绝不能进 AI。

这里只守一条不能商量的红线——管着写用户数据 / 运维动作的 SV 不整条桥接给 AI。
「哪些指令桥接了」这类清单不再逐条与代码比对：加一条桥接就改一次测试，
等于把实现抄进测试里，正常重构也会变红（见 ``agent-docs/code.md`` §9）。
"""

from __future__ import annotations

import owstats.commands  # noqa: F401 - import 即注册，供下面的断言读取
from owstats.ai import ALIAS_SCOPE, ALIASES, PLUGIN_NAME, knowledge_points

# 这些 SV 管着写用户数据 / 运维动作，或同一触发器里有不可逆分支，绝不整条交给 AI。
FORBIDDEN_SVS = {"ow管理", "ow登录", "ow绑定", "ow群配置", "ow账号", "ow订阅", "ow猜猜"}


def test_side_effect_triggers_never_reach_ai(sv_calls) -> None:
    leaked = [call["func"] for call in sv_calls if call["sv"] in FORBIDDEN_SVS and call["to_ai"]]
    assert not leaked, f"危险指令被开放给 AI: {leaked}"


def test_knowledge_points_are_plugin_scoped_and_unique() -> None:
    """id 重复会让重载互相覆盖，plugin 写错则知识挂到别的插件下。"""
    points = knowledge_points()
    assert len(points) >= 3
    ids = [point["id"] for point in points]
    assert len(ids) == len(set(ids)), "知识点 id 必须唯一，否则重载会互相覆盖"
    for point in points:
        assert point["id"].startswith("overwatchstats-")
        assert point["plugin"] == PLUGIN_NAME
        assert point["title"] and point["content"] and point["tags"]


def test_aliases_stay_in_plugin_scope() -> None:
    assert ALIAS_SCOPE == PLUGIN_NAME
    assert ALIASES, "至少要注册「守望先锋」的别名"
    for name, aliases in ALIASES:
        assert name and aliases
