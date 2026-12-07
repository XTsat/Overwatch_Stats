"""小 JSON 存储：按路径加锁 + 原子替换。

数据目录里「量小但会并发读写」的 JSON 都走这里：违规封禁（`violation`）、
群配置（`group_config`）。它们原来是两份复制粘贴的 `_load` / `_save`，都写同一个
固定的 ``.tmp`` 文件名——谁先把其中一处挪进 ``asyncio.to_thread``，谁就先踩
「两个线程写同一个临时文件」的竞态。这里统一成一个入口：

- **按路径一把 `threading.Lock`**：跨线程安全（``to_thread``、登录后台线程都走它）；
- **tmp 名带 pid + 线程 id**：两个线程同时写不会互相截断；
- **`os.replace` 原子替换**：半截 JSON 不会被读成空表（那会让当日限流或群配置静默失效）。

**跨进程不保证**：同一个数据目录被两个 Core 实例同时挂载的极端场景不处理。

**读不需要锁**：``os.replace`` 是原子的，读到的要么是旧整份、要么是新整份。
真正的「读-改-写」串行化仍由调用方负责，本模块只保证「落盘这一下」不互相破坏。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from gsuid_core.logger import logger

# 每个文件一把锁：不同文件互不等待，同一个文件串行
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def load(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    """读一个 JSON 对象；文件不存在 / 坏的 / 顶层不是对象都退回默认值。"""
    fallback: dict[str, Any] = {} if default is None else default
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return fallback
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning(f"[OverwatchStats] {path.name} 不是合法 JSON，按空表处理")
        return fallback
    return data if isinstance(data, dict) else fallback


def save(path: Path, data: dict[str, Any]) -> bool:
    """原子写回；失败只记日志并返回 False（调用方也没有更好的退路）。"""
    with _lock_for(path):
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
            return True
        except OSError as exc:
            logger.warning(f"[OverwatchStats] {path.name} 落盘失败: {exc}")
            try:
                tmp.unlink(missing_ok=True)
            except OSError:  # 清理自己的临时文件，删不掉不影响结果
                pass
            return False
