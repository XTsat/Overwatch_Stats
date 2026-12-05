"""帮助数据结构测试：数据本身合法、宿主结构正确、文本兜底与图同源。

不锁排版几何（卡片坐标、列宽对齐）——那些调一次间距就会红，而坏了用户一眼能看见。
"""

from __future__ import annotations

from owstats.help.data import (
    ADMIN_SECTIONS,
    HELP_SECTIONS,
    ICON_DIR,
    QUICK_GUIDE,
    HelpItem,
    HelpSection,
    build_plugin_help,
    help_text,
)


def _all_sections() -> tuple[HelpSection, ...]:
    return HELP_SECTIONS


def _all_items() -> list[HelpItem]:
    return [item for section in _all_sections() for item in section.items]


def test_sections_have_unique_titles() -> None:
    titles = [section.title for section in _all_sections()]
    assert len(titles) == len(set(titles))


def test_admin_sections_are_part_of_the_same_help() -> None:
    """管理指令不单独维护，也不单独出图：它就是 HELP_SECTIONS 里的两个分组。"""
    assert ADMIN_SECTIONS, "至少要有一组管理指令"
    for section in ADMIN_SECTIONS:
        assert section in HELP_SECTIONS


def test_every_icon_exists() -> None:
    missing = sorted({item.icon for item in _all_items() if not (ICON_DIR / f"{item.icon}.png").is_file()})
    assert not missing, f"缺图标: {missing}"


def test_egs_are_unique() -> None:
    """同一张图里重复的 eg 是凑网格的痕迹，不要。"""
    egs = [item.eg for item in _all_items()]
    assert len(egs) == len(set(egs)), "有重复的示例"


def test_eg_has_no_prefix() -> None:
    """eg 不写 ow 前缀：前缀由宿主按 Plugins(force_prefix=...) 拼，写死会变成 owow。"""
    prefixed = [item.eg for item in _all_items() if item.eg.startswith("ow")]
    assert not prefixed, f"eg 里不该带前缀: {prefixed}"


def test_build_plugin_help_shape() -> None:
    plugin_help = build_plugin_help(HELP_SECTIONS)
    assert list(plugin_help) == [section.title for section in HELP_SECTIONS]
    for section in HELP_SECTIONS:
        entry = plugin_help[section.title]
        assert entry["desc"] == section.desc
        rows = entry["data"]
        assert len(rows) == len(section.items)
        first = rows[0]
        assert {"name", "desc", "eg", "need_ck", "need_sk", "need_admin"} <= set(first)
        assert first["need_sk"] is False
        # 图标传绝对路径字符串，宿主会自己 Image.open
        assert str(first["icon"]).endswith(".png")


def test_no_section_carries_pm() -> None:
    """帮助图只有一张：分组不带 pm，宿主就不会按权限跳过任何一组。"""
    plugin_help = build_plugin_help(HELP_SECTIONS)
    for section in HELP_SECTIONS:
        assert "pm" not in plugin_help[section.title]


def test_help_text_contains_admin_groups() -> None:
    """文本兜底不按权限分版本，管理分组也在里面。"""
    text = help_text()
    assert "后端运维" in text
    assert "维护与风控" in text


def test_text_matches_data() -> None:
    """文本兜底必须和图同源：每个条目的 eg 都要出现在文本里。"""
    text = help_text()
    for section in HELP_SECTIONS:
        assert f"【{section.title}】" in text
        for item in section.items:
            assert f"ow{item.eg}" in text


def test_quick_guide_lists_core_commands() -> None:
    for command in ("ow绑定", "ow扫码", "ow今日", "ow帮助"):
        assert command in QUICK_GUIDE


def test_sections_are_frozen() -> None:
    section = HelpSection("t", "d", (HelpItem("n", "d", "e"),))
    try:
        section.title = "x"  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("HelpSection 应该是 frozen dataclass")
