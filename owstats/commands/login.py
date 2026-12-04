"""登录指令：扫码为主，网页 / 聊天补凭据为兜底。

1. ``ow扫码``：浏览器里扫二维码，自动识别 role_id 并取 token（推荐）；
2. ``ow登录``：一次性链接，页面给控制台脚本；
3. 登录页打不开时：``ow登录 脚本`` 拿脚本，跑完把结果发回来
   （``ow登录 <role_id> <token>``，也接受脚本输出的整段 JSON）。
"""

from __future__ import annotations

import json

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..args import tokenize
from ..reply import send_file, send_image, send_text
from ..web.login import CONSOLE_SCRIPT, build_login_url, create_session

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


def build_login_hint(url: str, ttl_min: int, qr_sent: bool = False) -> str:
    """拼登录提示：只给「发什么、点哪里」。

    登录页里已经写清了脚本怎么跑、凭据怎么补，聊天里再复述一遍只是噪音，
    所以这里不解释机制、不列步骤，只保留两条入口和链接。

    Args:
        url: 登录页地址（``qr_sent`` 为真时不输出，避免和二维码重复）。
        ttl_min: 链接有效期（分钟）。
        qr_sent: 链接是否已转成二维码图片发出去。

    Returns:
        可直接发送的纯文本。
    """
    link_line = "   （已转成上面的二维码）" if qr_sent else f"   {url}"
    return "\n".join(
        [
            "🔑 大神账号登录",
            "",
            "① 推荐：群里发「ow扫码」，用大神 App 扫码确认",
            "",
            f"② 扫码走不通时，打开登录页（{ttl_min} 分钟内有效）：",
            link_line,
            "",
            "③ 登录页也打不开：发「ow登录 脚本」拿脚本",
            "   在 ds.163.com 登录后 F12 运行，结果发「ow登录 <role_id> <token>」",
        ]
    )


@sv_ow_login.on_command("登录", block=True)
async def ow_login(bot: Bot, ev: Event):
    """``ow登录`` 发登录页；``ow登录 脚本`` 发脚本；带参数按凭据处理。"""
    from .. import config as cfg

    tokens = tokenize(ev.text)
    if tokens:
        if tokens[0] in _SCRIPT_WORDS:
            await _send_script(bot, ev)
            return
        await _submit_credential(bot, ev, ev.text)
        return

    token = create_session(str(ev.user_id), str(ev.bot_id))
    url = build_login_url(await public_base(), token)
    ttl_min = max(1, int(int(cfg.get_config("login_ttl_seconds") or 600) // 60))

    qr_sent = False
    if bool(cfg.get_config("login_send_qr")):
        try:
            from gsuid_core.utils.cookie_manager.qrlogin import get_qrcode_base64

            from ..const import TEMP_DIR

            png = await get_qrcode_base64(url, TEMP_DIR / f"{ev.user_id}_login.png", ev.bot_id)
            qr_sent = await send_image(bot, ev, png)
        except Exception as exc:  # noqa: BLE001 - 转码失败就退回发链接
            logger.warning(f"[OverwatchStats] 登录链接转二维码失败，改发链接: {exc}")

    await send_text(bot, ev, build_login_hint(url, ttl_min, qr_sent))


_SCRIPT_WORDS = ("脚本", "script")


def parse_credential(text: str) -> tuple[int, str] | None:
    """从聊天文本里取 role_id + token，取不到返回 ``None``。

    两种来源都要认：脚本输出的是整段 JSON（``{"role_id":1,"token":"..."}``），
    也可以直接手打「role_id token」两段。
    """
    raw = (text or "").strip()
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        try:
            role_id = int(data.get("role_id") or 0)
        except (TypeError, ValueError):
            return None
        return role_id, str(data.get("token") or "").strip()

    tokens = tokenize(raw)
    if len(tokens) < 2:
        return None
    try:
        role_id = int(tokens[0])
    except (TypeError, ValueError):
        return None
    return role_id, tokens[1].strip()


async def _send_script(bot: Bot, ev: Event) -> None:
    """把控制台脚本发到聊天：登录页打不开时也能拿到。

    脚本里没有任何凭据（cookie 名不算值），可以安全外发；优先发文件，
    适配器不支持文件消息时退回文本。
    """
    if await send_file(bot, ev, CONSOLE_SCRIPT.encode("utf-8"), "ow登录脚本.js"):
        return
    await send_text(bot, ev, "文件发不出去，下面是脚本内容，整段复制到 ds.163.com 的控制台：\n\n" + CONSOLE_SCRIPT)


async def _submit_credential(bot: Bot, ev: Event, text: str) -> None:
    """聊天里直接补 role_id + token（网页打不开时的兜底）。

    token 由用户自己贴进来，发在群还是私聊由用户决定；插件的义务只有一条：
    **不主动把 token 发出去**——回执只报 role_id，日志也不打 token。
    """
    parsed = parse_credential(text)
    if parsed is None:
        await send_text(bot, ev, "❌ 没认出凭据。发「ow登录 脚本」拿脚本，跑完把结果整段发我")
        return

    role_id, token = parsed
    if role_id <= 0:
        await send_text(bot, ev, "❌ role_id 必须是正整数")
        return
    if not token:
        await send_text(bot, ev, "❌ token 不能为空")
        return

    from .. import pool

    try:
        outcome = await pool.persist_login(str(ev.user_id), str(ev.bot_id), role_id, token, note="聊天补凭据")
    except Exception as exc:  # noqa: BLE001 - 写库失败要告诉用户
        logger.error(f"[OverwatchStats] 聊天补凭据写库失败: {exc}")
        await send_text(bot, ev, "❌ 写入失败，请查看 GsCore 日志")
        return

    where = f"已挂到账号【{outcome.bnet_id}】" if outcome.paired else "还没绑战网，发「ow绑定 昵称#12345」补上"
    logger.info(f"[OverwatchStats] 聊天补凭据成功: role_id={role_id} 新增={outcome.created}")
    await send_text(bot, ev, f"✅ 已记下 role_id {role_id}，{where}")
