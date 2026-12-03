"""一键登录指令：发一个网页链接，浏览器里跑完就自动写回 role_id / token。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..reply import send_text
from ..web.login import create_session

sv_ow_login = SV("ow登录", priority=5)


def _public_base() -> str:
    """猜一个用户能打开的网页控制台地址。

    容器部署时 127.0.0.1 用户打不开，所以优先用配置里显式填的地址；
    没填就退回「GsCore 配置里的 host:port」，最后才用 127.0.0.1。
    """
    from .. import config as cfg

    configured = str(cfg.get_config("web_base_url") or "").strip()
    if configured:
        return configured.rstrip("/")
    try:
        from gsuid_core.config import core_config

        host = str(core_config.get_config("HOST").data or "127.0.0.1")
        port = int(core_config.get_config("PORT").data or 8080)
    except Exception as exc:  # noqa: BLE001 - 读不到就用默认，不阻塞登录
        logger.debug(f"[OverwatchStats] 读取网页端口失败: {exc}")
        host, port = "127.0.0.1", 8080
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"http://{host}:{port}"


@sv_ow_login.on_command(("登录", "一键登录"), block=True)
async def ow_login(bot: Bot, ev: Event):
    token = create_session(str(ev.user_id))
    url = f"{_public_base()}/overwatchstats/login/{token}"
    await send_text(
        bot,
        ev,
        "🔑 一键获取大神凭据\n"
        f"在**已登录大神**的浏览器里打开这个链接（10 分钟内有效，只能用一次）：\n{url}\n"
        "页面里填 role_id，点一下就会自动把 token 写回机器人配置。\n"
        "如果这个地址打不开（比如机器人跑在容器里），把网页控制台地址填到插件配置的「网页地址」后重试。",
    )
