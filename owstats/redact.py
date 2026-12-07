"""把明文凭据从「要发到聊天 / 写进日志」的文本里抹掉。

为什么需要：`ow后端 日志` 会把自托管后端的 stdout 原样转发到群里，而后端的
``config/config.py`` 里写着**全实例账号的明文 token**（以及赛事接口 Key）——
上游只要在启动或异常时把配置打一遍，凭据就直接进了群，谁都能往上翻。

只认「确切出现过的那几个值」，不做正则猜测：按形态猜（长串、含字母数字等）
一定会误伤排障信息。太短的值不处理——抹掉两三个字符的词会把正文一起搞乱。
"""

from __future__ import annotations

from typing import Iterable

REDACTED = "***"

# 短于此长度的值不脱敏：正常 token / Key 都远长于它，而随口一个短词被抹掉只会让日志看不懂
MIN_SECRET_LEN = 8


def redact_text(text: str, secrets: Iterable[str]) -> str:
    """把 ``text`` 里出现的每个已知凭据值替换成 ``***``。

    Args:
        text: 准备发到聊天或写进日志的文本。
        secrets: 已知的明文凭据值（大神 token、赛事接口 Key 等）。

    Returns:
        脱敏后的文本；没有命中就原样返回。

    多个凭据时按长度从长到短替换：短值可能是长值的一部分，先换长的才不会留下半截。
    """
    if not text:
        return text
    values = sorted({str(value or "").strip() for value in secrets}, key=len, reverse=True)
    for value in values:
        if len(value) < MIN_SECRET_LEN:
            continue
        if value in text:
            text = text.replace(value, REDACTED)
    return text
