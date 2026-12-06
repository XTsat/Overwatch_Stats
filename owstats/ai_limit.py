"""AI 锐评的每日次数限制。

锐评由后端生成并画进图里，调用一次就消耗一次模型额度，
所以插件侧按用户限次，避免被刷。计数落在数据目录的 JSON 里，
按配置的「几点重置」滚动。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta

from gsuid_core.logger import logger
from gsuid_core.models import Event

from . import config as cfg
from .const import DATA_DIR

LIMIT_FILE = DATA_DIR / "ai_review_usage.json"

# 读-改-写必须串行：多个群同时查会同时 _load → 各自 +1 → 后写的覆盖先写的，
# 直接击穿「每人每天 N 次」的限制。这里只用进程内锁，跨进程的极端场景不处理。
_LOCK = threading.Lock()

# 超过这么多条就得清理：只保留「本次周期」与「上一个周期」的键
MAX_ENTRIES = 2000


def _today_key() -> str:
    """按「几点重置」算出当前计数周期对应的日期标签。"""
    try:
        reset_hour = int(cfg.get_config("ai_review_reset_hour") or 4)
    except (TypeError, ValueError):
        reset_hour = 4
    reset_hour = min(max(reset_hour, 0), 23)
    now = datetime.now()
    if now.hour < reset_hour:
        now -= timedelta(days=1)
    return now.strftime("%Y-%m-%d")


def _load() -> dict[str, dict[str, int]]:
    try:
        raw = LIMIT_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _trim(data: dict[str, dict[str, int]], today: str) -> dict[str, dict[str, int]]:
    """丢掉上一周期及更早的键，避免文件行数随用户数无限增长。"""
    kept = {k: v for k, v in data.items() if isinstance(v, dict) and v.get("date") == today}
    if len(kept) > MAX_ENTRIES:
        # 极端情况下仍超量：随便保留前 MAX_ENTRIES 条（计数宁可少算，也不能撑爆内存）
        kept = dict(list(kept.items())[:MAX_ENTRIES])
    return kept


def _save(data: dict[str, dict[str, int]]) -> None:
    """先写临时文件再替换：半截 JSON 会被 _load 当成空表，当日限流直接失效。"""
    try:
        LIMIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = LIMIT_FILE.with_name(f"{LIMIT_FILE.name}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(LIMIT_FILE)
    except OSError as exc:
        logger.warning(f"[OverwatchStats] 锐评计数落盘失败: {exc}")


def _key(ev: Event) -> str:
    return f"{ev.bot_id}:{ev.user_id}"


def check_and_consume(ev: Event) -> tuple[bool, int, int]:
    """判断本次能否用锐评；能用则计数 +1。

    返回 ``(是否允许, 已用次数, 上限)``。关闭限次时恒为允许。
    """
    if not bool(cfg.get_config("ai_review_limit_enabled")):
        return True, 0, 0
    try:
        limit = int(cfg.get_config("ai_review_daily_limit") or 3)
    except (TypeError, ValueError):
        limit = 3
    if limit <= 0:
        return True, 0, 0
    today = _today_key()
    key = _key(ev)
    with _LOCK:
        data = _trim(_load(), today)
        entry = data.get(key)
        if not isinstance(entry, dict) or entry.get("date") != today:
            entry = {"date": today, "count": 0}
        used = int(entry.get("count") or 0)
        if used >= limit:
            return False, used, limit
        entry["count"] = used + 1
        data[key] = entry
        _save(data)
        return True, used + 1, limit


def peek(ev: Event) -> tuple[int, int]:
    """查看当前用量，不消耗次数。"""
    try:
        limit = int(cfg.get_config("ai_review_daily_limit") or 3)
    except (TypeError, ValueError):
        limit = 3
    entry = _load().get(_key(ev))
    today = _today_key()
    if not isinstance(entry, dict) or entry.get("date") != today:
        return 0, limit
    return int(entry.get("count") or 0), limit


def reset_at() -> float:
    """下一次重置的时间戳（用于提示文案）。"""
    try:
        reset_hour = int(cfg.get_config("ai_review_reset_hour") or 4)
    except (TypeError, ValueError):
        reset_hour = 4
    now = datetime.now()
    nxt = now.replace(hour=min(max(reset_hour, 0), 23), minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return time.mktime(nxt.timetuple())
