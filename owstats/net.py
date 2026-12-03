"""网络出口的统一入口：优先复用 GsCore 已配置的代理，其次环境变量。

插件自己不再声明「Git 加速地址」「补丁说明代理」「AI 接口代理」这些项：
GsCore 已经有对应配置（Git镜像源 / WebFetch 代理），同一台机器上让用户
为每个插件各配一遍代理既啰嗦又容易不一致。

取值顺序：
1. GsCore 的 ``web_fetch_config.proxy``（AI 配置页里那个「HTTP(S) 代理」）；
2. 环境变量 ``HTTPS_PROXY`` / ``HTTP_PROXY`` / ``ALL_PROXY``（大小写都认）；
3. 空串，表示直连。
"""

from __future__ import annotations

import os

from gsuid_core.logger import logger

_ENV_KEYS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def core_proxy() -> str:
    """读 GsCore 配置的 HTTP 代理；没配或读不到返回空串。"""
    try:
        from gsuid_core.ai_core.configs.ai_config import web_fetch_config
    except ImportError:
        return ""
    try:
        return str(web_fetch_config.get_config("proxy").data or "").strip()
    except Exception as exc:  # noqa: BLE001 - 老版本 GsCore 可能没有这项
        logger.debug(f"[OverwatchStats] 读取 GsCore 代理失败: {exc}")
        return ""


def env_proxy() -> str:
    """从环境变量取代理地址；没有返回空串。"""
    for key in _ENV_KEYS:
        value = str(os.environ.get(key) or "").strip()
        if value:
            return value
    return ""


def resolve_proxy(override: str = "") -> str:
    """插件内取代理的唯一入口。

    Args:
        override: 插件配置里显式填的代理（如「大神接口代理」）。填了就以它为准——
            大神接口在部分网络环境下需要与 GsCore 其它流量走不同出口。
    """
    explicit = str(override or "").strip()
    if explicit:
        return explicit
    return core_proxy() or env_proxy()
