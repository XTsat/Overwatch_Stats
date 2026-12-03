"""猜猜玩法的纯逻辑测试（不发请求、不等待真实 15 秒）。"""

from __future__ import annotations

import base64

from owstats.commands.guess import _split_replies, is_answering, _mark_answering, _clear_answering


class _Ev:
    def __init__(self, user_id="1", bot_id="onebot"):
        self.user_id = user_id
        self.bot_id = bot_id


def test_split_replies_separates_text_and_image() -> None:
    payload = base64.b64encode(b"PNGDATA").decode()
    texts, images = _split_replies(
        [
            {"type": "text", "data": "提示一"},
            {"type": "image", "base64": payload},
            {"type": "audio", "data": "ignored"},
            {"type": "text", "data": "   "},
        ]
    )
    assert texts == ["提示一"]
    assert images == [b"PNGDATA"]


def test_split_replies_tolerates_bad_base64() -> None:
    texts, images = _split_replies([{"type": "image", "base64": "!!!notbase64"}])
    assert texts == []
    assert images == []


def test_answer_window_lifecycle() -> None:
    ev = _Ev()
    assert not is_answering(ev)
    deadline = _mark_answering(ev, 5)
    assert is_answering(ev)
    _clear_answering(ev, deadline)
    assert not is_answering(ev)


def test_answer_window_not_cleared_by_other_round() -> None:
    ev = _Ev()
    _mark_answering(ev, 5)
    # 用不匹配的 deadline 清理不应生效（用户又开了新的一局）
    _clear_answering(ev, deadline=123.0)
    assert is_answering(ev)
    _clear_answering(ev)
    assert not is_answering(ev)
