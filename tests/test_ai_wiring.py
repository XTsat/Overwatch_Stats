"""AI 接线结构测试：哪些指令开放给 AI、说明够不够用、危险动作是否被排除。

这些断言基于 ``tests/conftest.py`` 里 ``_SV`` 桩记下的注册参数，
不需要真实 GsCore，也不会发网络请求。
"""

from __future__ import annotations

import owstats.commands  # noqa: F401 - import 即注册，供下面的断言读取
from owstats.ai import ALIAS_SCOPE, ALIASES, PLUGIN_NAME, knowledge_points

# 开放给 AI 的触发器（函数名）。新增/删除桥接时这张表必须一起改，
# 否则「悄悄开放了一条危险指令」或「改了函数名导致工具没注册」都不会被发现。
BRIDGED = {
    "ow_today",
    "ow_yesterday",
    "ow_week",
    "ow_season",
    "ow_profile",
    "ow_match",
    "ow_match_detail",
    "ow_rank",
    "ow_sameplay",
    "ow_quick_strength",
    "ow_competitive_strength",
    "ow_quick_treemap",
    "ow_competitive_treemap",
    "ow_map_treemap",
    "ow_hero_perk",
    "ow_hero_pick",
    "ow_distribution",
    "ow_hero_wiki",
    "ow_rank_leaderboard",
    "ow_hero_leaderboard",
    "ow_hero_compare",
    "ow_shop",
    "ow_esports",
    "ow_patch_notes",
    "ow_banpick",
    "ow_help",
    "ow_quick_guide",
    "ow_qr_login",
}

# 这些 SV 管着写用户数据 / 运维动作，或同一触发器里有不可逆分支，绝不整条交给 AI。
FORBIDDEN_SVS = {"ow管理", "ow登录", "ow绑定", "ow群配置", "ow账号", "ow订阅", "ow猜猜"}

# 只返回文本、没有图片产出的工具。
TEXT_ONLY = {"ow_quick_guide"}

# 不走后端出图的工具：不需要 600 秒，但也要比宿主默认 60 秒宽松（启动浏览器）。
FAST_LOCAL = {"ow_help", "ow_quick_guide", "ow_qr_login"}


def _bridged(calls: list[dict]) -> dict[str, dict]:
    return {call["func"]: call for call in calls if call["to_ai"]}


def test_only_read_only_triggers_are_bridged(sv_calls) -> None:
    assert set(_bridged(sv_calls)) == BRIDGED


def test_side_effect_triggers_never_reach_ai(sv_calls) -> None:
    leaked = [call["func"] for call in sv_calls if call["sv"] in FORBIDDEN_SVS and call["to_ai"]]
    assert not leaked, f"危险指令被开放给 AI: {leaked}"


def test_every_ai_doc_explains_trigger_and_args(sv_calls) -> None:
    """docstring 是模型能看到的唯一说明：触发语、参数格式、返回形态都要写。"""
    for name, call in _bridged(sv_calls).items():
        doc = call["to_ai"]
        assert len(doc) >= 60, f"{name} 的说明太短，模型无法判断何时调用"
        assert "Args:" in doc, f"{name} 缺 Args 段"
        assert "text:" in doc, f"{name} 没写 text 参数的格式"
        assert "用户问" in doc or "用户说" in doc, f"{name} 没写触发语"


def test_image_tools_tell_the_model_what_they_return(sv_calls) -> None:
    for name, call in _bridged(sv_calls).items():
        if name in TEXT_ONLY:
            continue
        assert "图片" in call["to_ai"], f"{name} 是出图工具，说明里要写明产出图片资源"


def test_long_backend_calls_override_the_default_timeout(sv_calls) -> None:
    """宿主默认 60 秒超时；出图任务必须显式放宽，否则必然被中途掐断。"""
    for name, call in _bridged(sv_calls).items():
        if name in FAST_LOCAL:
            continue
        assert (call["timeout"] or 0) >= 600, f"{name} 的超时不够后端出图"
    target = {call["func"]: call["timeout"] for call in sv_calls if call["func"] in FAST_LOCAL}
    assert target["ow_qr_login"] == 300, "扫码要启动浏览器，超时不能只给默认 60 秒"
    slow = {call["func"]: call["timeout"] for call in sv_calls if call["func"] in {"ow_week", "ow_season"}}
    assert slow == {"ow_week": 900, "ow_season": 900}


def test_mode_specific_triggers_are_registered_separately(sv_calls) -> None:
    """快速/竞技 拆成两条触发器：桥接只带主关键字，同一函数分不清两种模式。"""
    keywords = {(call["sv"], call["func"]): call["keyword"] for call in sv_calls}
    assert keywords[("ow进阶图表", "ow_quick_strength")] == "快速强度"
    assert keywords[("ow进阶图表", "ow_competitive_strength")] == "竞技强度"
    assert keywords[("ow进阶图表", "ow_quick_treemap")] == "快速云图"
    assert keywords[("ow进阶图表", "ow_competitive_treemap")] == "竞技云图"


def test_knowledge_points_are_plugin_scoped_and_unique() -> None:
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
