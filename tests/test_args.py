"""参数解析的单元测试。"""

from __future__ import annotations

from owstats.args import (
    extract_keywords,
    is_bnet,
    normalize_bnet,
    parse_int,
    parse_role,
    tokenize,
)


def test_tokenize_splits_fullwidth_space_and_at() -> None:
    assert tokenize("  @玩家A#1234\u3000竞技  ") == ["玩家A#1234", "竞技"]


def test_extract_keywords_keeps_order_and_collects_fields() -> None:
    positional, fields = extract_keywords(["玩家A#1", "竞技", "钻石", "源氏"])
    assert positional == ["玩家A#1", "源氏"]
    assert fields == {"game_mode": "competitive", "mmr": "Diamond"}


def test_extract_keywords_analyze_toggle_last_wins() -> None:
    _positional, fields = extract_keywords(["锐评开", "锐评关"])
    assert fields["analyze"] is False


def test_is_bnet_accepts_fullwidth_hash() -> None:
    assert is_bnet("玩家＃1234")
    assert normalize_bnet("玩家＃1234") == "玩家#1234"
    assert not is_bnet("玩家")


def test_parse_role_aliases() -> None:
    assert parse_role("坦克") == "tank"
    assert parse_role("DPS") == "dps"
    assert parse_role("unknown") is None


def test_parse_int() -> None:
    assert parse_int("15") == 15
    assert parse_int("源氏") is None
