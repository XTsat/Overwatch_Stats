"""登录指令：给出多种登录方式，链接地址可自定义（仿 XutheringWavesUID 的 WavesLoginUrl）。

登录方式有三种，这里按「省事程度」排序提示，用户挑一种即可：

1. ``ow扫码``：无头浏览器里扫二维码，自动识别 role_id 并取 token（最省事）；
2. ``ow登录``：给一个网页链接，页面内提供扫码、手机号密码、控制台脚本三种方式；
3. 登录页里手动粘贴 role_id + token。
"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..reply import send_image, send_text
from ..web.login import build_login_url, create_session

sv_ow_login = SV("ow登录", priority=5)


async def get_public_ip(host: str = "127.0.0.1") -> str:
    """探测公网 IP；全部失败时退回传入的 host。

    与 XutheringWavesUID / NTEUID 同样的思路：反代或容器部署时
    Core 的 HOST 常常是 127.0.0.1/0.0.0.0，用户打不开，只能猜一个公网地址。
    """
    import httpx

    for url, pick in (
        ("https://api.ipify.org/?format=json", lambda r: r.json()["ip"]),
        ("https://httpbin.org/ip", lambda r: r.json()["origin"]),
        ("https://event.kurobbs.com/event/ip", lambda r: r.text.strip()),
    ):
        try:
            async with httpx.AsyncClient(timeout=4) as client:
                value = pick(await client.get(url))
            if value:
                return str(value)
        except Exception:  # noqa: BLE001 - 探测失败就换下一个源
            continue
    return host


def _core_value(key: str, default: object) -> object:
    """读 Core 配置值。

    注意 ``core_config.get_config()`` 直接返回值本身（str/bool），
    不是带 ``.data`` 的配置对象——写成 ``.data`` 会抛 AttributeError 并静默退回默认值，
    这正是登录链接一直退化成 ``127.0.0.1:8080`` 的原因。两种形态都兼容。
    """
    try:
        from gsuid_core.config import core_config

        value = core_config.get_config(key)
    except Exception as exc:  # noqa: BLE001 - 读不到就用默认，不阻塞登录
        logger.debug(f"[OverwatchStats] 读取 Core 配置 {key} 失败: {exc}")
        return default
    value = getattr(value, "data", value)
    return default if value in (None, "") else value


async def public_base() -> str:
    """算一个用户能打开的登录页地址。

    优先级：配置「登录页地址」> Core 的 HOST/PORT（本机地址时探测公网 IP）。
    """
    from .. import config as cfg

    configured = str(cfg.get_config("login_url") or "").strip()
    if configured:
        if not configured.startswith("http"):
            configured = f"https://{configured}"
        return configured.rstrip("/")

    host = str(_core_value("HOST", "127.0.0.1"))
    try:
        port = int(_core_value("PORT", 8080))  # type: ignore[arg-type] - core_config 取值是 Any
    except (TypeError, ValueError):
        port = 8080

    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    if host in ("localhost", "127.0.0.1"):
        host = await get_public_ip(host)
    return f"http://{host}:{port}"


@sv_ow_login.on_command(("登录", "一键登录"), block=True)
async def ow_login(bot: Bot, ev: Event):
    """发一条包含多种登录方式的提示，并把网页链接（或二维码）发出去。"""
    from .. import config as cfg

    token = create_session(str(ev.user_id), str(ev.bot_id))
    url = build_login_url(await public_base(), token)
    ttl_min = max(1, int(int(cfg.get_config("login_ttl_seconds") or 600) // 60))

    lines = [
        "🔑 大神账号登录 · 任选一种",
        "",
        "① 群里扫码：发 ow扫码，用大神 App 扫一下，"
        "插件会自动识别 role_id 并记到你自己名下。",
        "",
        f"② 打开登录页（{ttl_min} 分钟内有效、只能用一次），里面三种方式任选：",
        "   · 页面内扫码：点「获取二维码」，扫完自动记到你的账号",
        "   · 手机号 + 密码：插件代你登录，成功后自动写入",
        "   · 自己登录后跑脚本：你在浏览器登录，用控制台脚本把凭据带回",
        url,
        "",
        "③ 手动填：打开上面的登录页，把 role_id 与 token 粘贴进去。",
    ]

    if bool(cfg.get_config("login_send_qr")):
        try:
            from gsuid_core.utils.cookie_manager.qrlogin import get_qrcode_base64

            from ..const import TEMP_DIR

            png = await get_qrcode_base64(url, TEMP_DIR / f"{ev.user_id}_login.png", ev.bot_id)
            await send_image(bot, ev, png)
            lines = [line for line in lines if line != url]
            lines.insert(6, "（登录链接已转成上面的二维码，用浏览器扫码打开）")
        except Exception as exc:  # noqa: BLE001 - 转码失败就退回发链接
            logger.warning(f"[OverwatchStats] 登录链接转二维码失败，改发链接: {exc}")

    await send_text(bot, ev, "\n".join(lines))
