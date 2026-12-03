"""后端客户端的纯逻辑测试（不发真实请求）。"""

from __future__ import annotations

from owstats.backend import _friendly, _is_retryable, normalize_base_url, validate_image_bytes

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8


def test_normalize_adds_api_v2_when_path_missing() -> None:
    assert normalize_base_url("127.0.0.1:18081") == "http://127.0.0.1:18081/api/v2"
    assert normalize_base_url("http://host:18081/") == "http://host:18081/api/v2"


def test_normalize_keeps_existing_path() -> None:
    assert normalize_base_url("http://host:18081/api/v2") == "http://host:18081/api/v2"
    assert normalize_base_url("https://x.tld/ow/api") == "https://x.tld/ow/api"


def test_normalize_empty() -> None:
    assert normalize_base_url("   ") == ""


def test_validate_image_bytes_accepts_known_formats() -> None:
    assert validate_image_bytes(PNG) == ""
    assert validate_image_bytes(JPEG) == ""
    assert validate_image_bytes(WEBP) == ""


def test_validate_image_bytes_rejects_json_and_empty() -> None:
    assert validate_image_bytes(b"") == "空响应"
    assert validate_image_bytes(b'{"error":"x"}') == "不是有效的图片数据"


def test_is_retryable() -> None:
    assert _is_retryable(503, {})
    assert _is_retryable(429, {})
    assert _is_retryable(200, {"error": "internal_error"})
    assert not _is_retryable(200, {"error": "bnet_not_found"})


def test_friendly_rewrites_known_codes() -> None:
    payload = _friendly({"error": "bnet_not_found", "message": "raw"})
    assert payload["message"].startswith("❌")
    assert payload["error"] == "bnet_not_found"


def test_friendly_fills_mode_placeholder() -> None:
    payload = _friendly({"error": "x", "message": "{mode}数据不足", "details": {"mode": "quick"}})
    assert payload["message"] == "快速数据不足"
