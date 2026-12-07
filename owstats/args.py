"""参数解析：把 ``ev.text`` 拆成位置参数与关键词。

与原 AstrBot 插件保持同一套关键词（快速 / 竞技 / 段位 / 锐评 …），
保证老用户的输入习惯不变。
"""

from __future__ import annotations

import re

# 关键词 → 字段。关键词可无序、可省略、可混用。
KEYWORD_MAP: dict[str, dict[str, object]] = {
    "快速": {"game_mode": "quick"},
    "竞技": {"game_mode": "competitive"},
    "青铜": {"mmr": "Bronze"},
    "白银": {"mmr": "Silver"},
    "黄金": {"mmr": "Gold"},
    "白金": {"mmr": "Platinum"},
    "钻石": {"mmr": "Diamond"},
    "大师": {"mmr": "Master"},
    "宗师": {"mmr": "Grandmaster"},
    "英杰": {"mmr": "Champion"},
    "开放": {"lb_mode": "open"},
    "预设": {"lb_mode": "preset"},
    # AI 锐评暂不支持（见 commands/players.py 的 REVIEW_UNSUPPORTED_NOTICE）。
    # 关键词**必须留着**：不认得的话「锐评开」会被当成英雄名 / 战网 ID 被静默丢弃，
    # 用户只会觉得指令失灵；认出来才能回一句「暂不支持」。
    "锐评": {"analyze": True},
    "锐评开": {"analyze": True},
    "锐评关": {"analyze": False},
    "全员关": {"show_all_heroes": False},
}

_ROLES = {"tank": "tank", "dps": "dps", "healer": "healer", "open": "open",
          "坦克": "tank", "输出": "dps", "治疗": "healer", "开放": "open"}


def tokenize(text: str) -> list[str]:
    """按空白切分（兼容全角空格与 @ 前缀残留）。"""
    return [t.lstrip("@") for t in re.split(r"[\s\u3000\u00a0]+", (text or "").strip()) if t]


def extract_keywords(tokens: list[str]) -> tuple[list[str], dict[str, object]]:
    """返回 (剩下的位置参数, 命中字段)。"""
    positional: list[str] = []
    fields: dict[str, object] = {}
    for token in tokens:
        hit = KEYWORD_MAP.get(token)
        if hit:
            fields.update(hit)
        else:
            positional.append(token)
    return positional, fields


def is_bnet(token: str) -> bool:
    return "#" in token or "＃" in token


def normalize_bnet(token: str) -> str:
    return token.strip().replace("＃", "#")


def parse_role(token: str) -> str | None:
    return _ROLES.get(token.strip().lower()) or _ROLES.get(token.strip())


def parse_int(token: str) -> int | None:
    try:
        return int(token)
    except (TypeError, ValueError):
        return None
