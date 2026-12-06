"""Overstats 后端 HTTP 客户端。

插件本身不渲染图片：所有战绩图都由 Overstats 后端生成，插件只负责
「解析命令 → 请求后端 → 把图片发出去」。这里封装地址解析、容错与错误文案。
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlparse

import httpx
from gsuid_core.logger import logger

from . import config as cfg
from .const import (
    DEFAULT_TIMEOUT,
    FRIENDLY_UPSTREAM_ERRORS,
    MODE_LABELS,
)

# 图片魔数 → 允许发送的格式。后端偶尔返回 JSON/HTML 错误体，必须先校验再发，
# 否则会把一段文本当成 .png 发出去。
_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"RIFF", "webp"),
)

_SOFT_ERRORS = frozenset({"bnet_not_found", "summary_empty"})


class BackendError(Exception):
    """后端返回的业务错误（已经在 ``payload`` 里带了结构化信息）。"""

    def __init__(self, payload: dict[str, Any], code: str) -> None:
        self.payload = payload
        self.code = code
        super().__init__(str(payload.get("message") or code))


def normalize_base_url(text: str) -> str:
    """把后端地址归一化成「含 /api/v2 的 base」。

    面板里最常见的填错是只填 ``http://host:port``（漏了路径），
    这类地址上所有请求都会 404，因此无路径时自动补 ``/api/v2``。
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"http://{raw}"
    parsed = urlparse(raw)
    path = (parsed.path or "").rstrip("/")
    if path in ("", "/"):
        return f"{parsed.scheme}://{parsed.netloc}/api/v2"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def resolve_backend_url(privileged: bool = False) -> str:
    """当前应使用的后端 base 地址。

    规则只有一条：**填了「后端地址」就用它，没填就用插件自托管的那一份**。
    不再有「模式」开关，也就不会出现模式与地址打架的情况。
    """
    if privileged and bool(cfg.get_config("privileged_backend_enabled")):
        dedicated = normalize_base_url(str(cfg.get_config("privileged_backend_url") or ""))
        if dedicated:
            return dedicated
    configured = normalize_base_url(str(cfg.get_config("overstats_api_url") or ""))
    if configured:
        return configured
    host = str(cfg.get_config("backend_host") or "127.0.0.1")
    port = int(cfg.get_config("backend_port") or 18081)
    # 容器内监听 0.0.0.0 时，本机访问仍然走 127.0.0.1
    access_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    return f"http://{access_host}:{port}/api/v2"


def candidate_urls(privileged: bool = False) -> list[str]:
    """按「首选 → 备用」顺序返回候选地址（去重、保序）。"""
    urls = [resolve_backend_url(privileged)]
    for line in str(cfg.get_config("overstats_api_extra_urls") or "").splitlines():
        item = normalize_base_url(line.strip())
        if item and item not in urls:
            urls.append(item)
    return urls


def validate_image_bytes(body: bytes) -> str:
    """校验响应体是不是可发送的图片；返回空串表示有效，否则返回原因。"""
    if not body:
        return "空响应"
    head = body[:12]
    for magic, name in _IMAGE_MAGIC:
        if head.startswith(magic):
            if name == "webp" and body[8:12] != b"WEBP":
                continue
            return ""
    return "不是有效的图片数据"


def _is_retryable(status: int, payload: dict[str, Any]) -> bool:
    if status in (502, 503, 504, 408, 429):
        return True
    return str(payload.get("error") or "") in ("internal_error", "timeout")


def _friendly(payload: dict[str, Any]) -> dict[str, Any]:
    """把上游错误码翻译成用户能看懂的文案（保留原始结构方便排查）。"""
    code = str(payload.get("error") or "")
    friendly = FRIENDLY_UPSTREAM_ERRORS.get(code)
    if friendly:
        payload = {**payload, "message": friendly}
    elif code == "internal_error":
        payload = {
            **payload,
            "message": f'{payload.get("message") or "后端内部错误"}，网络波动，请重试',
        }
    details = payload.get("details")
    mode = str(details.get("mode") or "") if isinstance(details, dict) else ""
    if mode and MODE_LABELS.get(mode):
        message = str(payload.get("message") or "")
        payload = {**payload, "message": message.replace("{mode}", MODE_LABELS[mode])}
    return payload


def _timeout(read_seconds: int) -> httpx.Timeout:
    # 出图接口可能跑几分钟：连接/写入超时收紧，读超时放开。
    return httpx.Timeout(connect=10.0, read=float(read_seconds), write=30.0, pool=10.0)


async def request_image(
    endpoint: str,
    payload: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    retry: bool = True,
    privileged: bool = False,
) -> tuple[bytes | None, dict[str, Any] | None, str]:
    """请求后端出图接口，返回 ``(图片字节, 错误结构, 错误码)``。

    多地址时按顺序切换；业务错误不切换，网络错误才切换。

    ``privileged`` 为真时优先用「白名单走单独后端」配置里的地址（管理员/白名单
    的查询走独立后端，和普通用户抢不同的限流额度）。
    """
    urls = candidate_urls(privileged)
    last: tuple[bytes | None, dict[str, Any] | None, str] = (
        None,
        {"error": "network_error", "message": FRIENDLY_UPSTREAM_ERRORS["network_error"]},
        "network_error",
    )
    for index, base in enumerate(urls):
        result = await _request_image_once(endpoint, payload, timeout, retry and index == 0, base)
        if result[2] != "network_error":
            return result
        last = result
        if index + 1 < len(urls):
            logger.warning(f"[OverwatchStats] 后端不可达，切换备用地址：{base} → {urls[index + 1]}")
    return last


async def _request_image_once(
    endpoint: str,
    payload: dict[str, Any] | None,
    timeout: int,
    retry: bool,
    base_url: str,
) -> tuple[bytes | None, dict[str, Any] | None, str]:
    url = f"{base_url}{endpoint}"
    body_payload = payload or {}
    attempts = 2 if retry else 1
    for attempt in range(1, attempts + 1):
        try:
            async with httpx.AsyncClient(timeout=_timeout(timeout)) as client:
                resp = await client.post(url, json=body_payload)
            if resp.status_code == 200:
                body = resp.content
                invalid = validate_image_bytes(body)
                if invalid:
                    logger.error(
                        f"[OverwatchStats] 后端返回无效图片(content_type={resp.headers.get('content-type')}, "
                        f"{invalid}): {endpoint}"
                    )
                    return (
                        None,
                        {"error": "invalid_image", "message": FRIENDLY_UPSTREAM_ERRORS["invalid_image"]},
                        "invalid_image",
                    )
                return body, None, ""
            try:
                data = resp.json()
            except ValueError:
                data = {"error": "non_json_error", "message": f"后端返回非 JSON（HTTP {resp.status_code}）"}
            if not isinstance(data, dict):
                data = {"error": "non_json_error", "message": "后端返回格式异常"}
            error_code = str(data.get("error") or "")
            if retry and attempt < attempts and _is_retryable(resp.status_code, data):
                logger.warning(f"[OverwatchStats] 后端瞬时错误({resp.status_code})，10 秒后重试: {endpoint}")
                await asyncio.sleep(10)
                continue
            if resp.status_code == 429 or "too many requests" in str(data.get("message") or "").lower():
                data = {
                    **data,
                    "message": f'{data.get("message") or "请求过多"}。使用人数过多，请稍后再试，或自建后端',
                }
            logger.error(f"[OverwatchStats] 后端错误: {resp.status_code} - {data} : {endpoint}")
            friendly = _friendly(data)
            return None, friendly, error_code or f"http_{resp.status_code}"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络层异常种类多，统一转成可展示错误
            if retry and attempt < attempts:
                logger.warning(f"[OverwatchStats] 网络异常，10 秒后重试: {exc}")
                await asyncio.sleep(10)
                continue
            logger.error(f"[OverwatchStats] 网络请求异常: {exc} : {endpoint}")
            return None, {"error": "network_error", "message": str(exc)}, "network_error"
    return None, {"error": "retry_exhausted", "message": "重试次数用尽"}, "retry_exhausted"


async def request_json(
    endpoint: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """请求返回 JSON 的后端接口（健康检查、统计等）。"""
    last: tuple[dict[str, Any] | None, dict[str, Any] | None, str] = (
        None,
        {"error": "network_error", "message": FRIENDLY_UPSTREAM_ERRORS["network_error"]},
        "network_error",
    )
    for index, base in enumerate(candidate_urls()):
        url = f"{base}{endpoint}"
        try:
            async with httpx.AsyncClient(timeout=_timeout(timeout)) as client:
                resp = await client.post(url, json=payload or {})
            try:
                data = resp.json()
            except ValueError:
                data = None
            if resp.status_code == 200 and isinstance(data, dict):
                return data, None, ""
            error = data if isinstance(data, dict) else {"message": f"HTTP {resp.status_code}"}
            last = (None, _friendly(error), str(error.get("error") or ""))
        except Exception as exc:  # noqa: BLE001
            last = (None, {"error": "network_error", "message": str(exc)}, "network_error")
        if index + 1 < len(candidate_urls()):
            logger.warning(f"[OverwatchStats] JSON 接口不可达，切换备用地址：{base}")
    return last


async def health_check(timeout: int = 5, base_url: str = "") -> bool:
    """探测后端是否活着（不抛异常，失败即 False）。

    ``base_url`` 留空时探当前首选地址；按需自动安装会逐个探候选地址，
    免得分明有备用后端可达、却因为主地址不在而去装一份本地后端。
    """
    base = base_url or resolve_backend_url()
    try:
        async with httpx.AsyncClient(timeout=_timeout(timeout)) as client:
            resp = await client.get(f"{base}/healthz")
        return resp.status_code < 500
    except Exception:  # noqa: BLE001 - 健康检查失败即视为不可用
        return False
