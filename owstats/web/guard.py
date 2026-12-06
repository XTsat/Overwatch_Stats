"""登录接口的频控与会话表清理。

登录链路是唯一会「起浏览器 + 收凭据」的入口，也是最容易被滥用的一段：

- 反复点「扫码 / 密码登录」能无限拉起 Chromium，把宿主内存打爆；
- 反复猜密码（或反复用同一个一次性链接）没有次数限制；
- 会话字典只增不减，ds_token 与二维码图片字节永远留在内存里。

这里提供两块与业务无关的通用能力，三个登录模块（``login`` / ``pwd_login`` /
``qr_login``）共用：

- :class:`RateLimiter`：单键冷却 + 连续失败锁定；
- :func:`prune_sessions`：按 TTL 与容量清理会话表。

只用内存实现（进程重启即清空），这是登录会话本身的语义：链接、验证码、
浏览器进程都不该跨重启存活。
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any


class RateLimiter:
    """滑动窗口频控 + 连续失败锁定。

    Args:
        limit: 窗口内允许的动作次数。
        window: 窗口长度（秒）。
        max_failures: 连续失败多少次后锁定；<= 0 表示不按失败锁定。
        block: 锁定多久（秒）。
    """

    def __init__(self, limit: int = 3, window: float = 60.0, max_failures: int = 5, block: float = 300.0) -> None:
        self._limit = max(1, int(limit))
        self._window = max(1.0, float(window))
        self._max_failures = max(0, int(max_failures))
        self._block = max(1.0, float(block))
        self._hits: dict[str, deque[float]] = {}
        self._failures: dict[str, int] = {}
        self._blocked: dict[str, float] = {}

    def _sweep(self) -> None:
        """顺手丢掉过期的键，避免字典随用户数无限增长。"""
        now = time.time()
        for key in [k for k, until in self._blocked.items() if until <= now]:
            self._blocked.pop(key, None)
            self._failures.pop(key, None)
        for key in [k for k, hits in self._hits.items() if not hits or now - hits[-1] > self._window]:
            self._hits.pop(key, None)

    def allow(self, key: str) -> tuple[bool, str]:
        """是否放行本次请求；不放行时给出可直接展示的中文原因。"""
        self._sweep()
        now = time.time()
        until = self._blocked.get(key, 0.0)
        if until > now:
            return False, f"尝试过于频繁，请 {int(until - now) + 1} 秒后再试"
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False, "尝试过于频繁，请稍后再试"
        hits.append(now)
        return True, ""

    def fail(self, key: str) -> None:
        """记一次失败；达到上限就锁定一段时间。"""
        if self._max_failures <= 0:
            return
        count = self._failures.get(key, 0) + 1
        self._failures[key] = count
        if count >= self._max_failures:
            self._blocked[key] = time.time() + self._block
            self._failures[key] = 0

    def reset(self, key: str) -> None:
        """成功后清空该键的计数。"""
        self._failures.pop(key, None)
        self._hits.pop(key, None)
        self._blocked.pop(key, None)


def prune_sessions(
    sessions: dict[str, Any],
    *,
    ttl: float,
    maxsize: int = 128,
    keep_finished: bool = False,
) -> None:
    """清理会话表：先按 TTL 丢，再按容量丢最老的。

    Args:
        sessions: ``{token: session}``。
        ttl: 会话最长存活秒数。
        maxsize: 最多保留多少条。
        keep_finished: 已完成/失败的会话是否保留（页面最后一次轮询要读状态，
            因此短时间保留有意义，但同样受容量与 TTL 约束）。
    """
    now = time.time()
    for key in [k for k, v in sessions.items() if now - float(getattr(v, "created_at", now)) > ttl]:
        sessions.pop(key, None)
    if not keep_finished:
        for key in [k for k, v in sessions.items() if bool(getattr(v, "finished", False))]:
            sessions.pop(key, None)
    if len(sessions) > maxsize:
        ordered = sorted(sessions.items(), key=lambda item: float(getattr(item[1], "created_at", 0.0)))
        for key, _ in ordered[: len(sessions) - maxsize]:
            sessions.pop(key, None)


def drop_user_sessions(sessions: dict[str, Any], user_id: str) -> None:
    """同一用户重发登录指令时作废旧会话（旧链接/旧浏览器进程）并取消其后台线程。"""
    for key in [k for k, v in sessions.items() if str(getattr(v, "user_id", "")) == user_id]:
        session = sessions.pop(key)
        cancel = getattr(session, "cancel", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:  # noqa: BLE001 - 取消失败不影响新会话
                pass
