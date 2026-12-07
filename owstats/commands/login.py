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

# area="DIRECT"：登录链接里带着一次性 auth_token，发到群里等于把它广播出去——
# 同群任何人都能点开并把**自己的**角色绑到发起人名下（或反过来）。
# 只在私聊可用，群里发会被框架拦掉。
sv_ow_login = SV("ow登录", priority=5, area="DIRECT")


def local_ip(fallback: str = "127.0.0.1") -> str:
    """本机会走外网的那张网卡的地址（只查路由，不真的发包）。

    「登录页地址」没配时才用得到它：容器里往往拿到容器网段（如 172.20.0.2），
    机器外的用户打不开，所以提示里要写清楚「只有机器人所在机器/内网能开」。
    """
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # UDP connect 只做路由选择，不发包；地址随便给一个公网 IP 即可
            sock.connect(("223.5.5.5", 53))
            value = str(sock.getsockname()[0])
        if value and not value.startswith("127."):
            return value
    except OSError as exc:  # 没有默认路由等
        logger.debug(f"[OverwatchStats] 探测本机地址失败: {exc}")
    try:
        value = socket.gethostbyname(socket.gethostname())
        if value and not value.startswith("127."):
            return value
    except OSError as exc:
        logger.debug(f"[OverwatchStats] 解析主机名失败: {exc}")
    return fallback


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


def _is_public_host(host: str) -> bool:
    """这个地址是不是「公网可直连」的 IP。

    只认 IP 字面量：域名不解析（命令里发 DNS 查询既慢又不可靠），
    域名场景本来就该直接在配置里填「登录页地址」。
    """
    import ipaddress

    try:
        addr = ipaddress.ip_address(str(host or "").strip().strip("[]"))
    except ValueError:
        return False
    return bool(getattr(addr, "is_global", False))


def resolve_login_base() -> tuple[str, bool]:
    """算登录页根地址，并说明地址是不是配置里指定的。

    取值顺序（依次降级）：

    1. **配置**：配置页填了「登录页地址」就用它，最可靠；
    2. **真实**：没填就用 Core 的 HOST；HOST 是 0.0.0.0 / 127.0.0.1 / localhost
       这类「本机」值时，换成本机网卡的真实地址；
    3. **127**：连本机地址都探测不到，才退回 127.0.0.1。

    **公网地址一律拒绝回落**（返回空串）：单网卡的公网机器上，探测到的就是
    公网 IP，拼出来的却只是 ``http://`` 明文链接——链接里带着一次性 token，
    提交页还要回传 role_id / token，全程可被链路上任何人看到。这种机器必须
    显式配一个 https 域名，宁可让用户看到「请先配登录页地址」也不要下发明文链接。

    Returns:
        ``(base, configured)``；``base`` 为空表示拒绝下发（调用方提示去配 HTTPS），
        ``configured`` 为假时链接只有本机 / 内网能开，提示里要说明。
    """
    from .. import config as cfg

    configured = str(cfg.get_config("login_url") or "").strip()
    if configured:
        if not configured.startswith("http"):
            configured = f"https://{configured}"
        return configured.rstrip("/"), True

    host = str(_core_value("HOST", "127.0.0.1"))
    try:
        port = int(_core_value("PORT", 8080))  # type: ignore[arg-type] - core_config 取值是 Any
    except (TypeError, ValueError):
        port = 8080

    if host and host not in ("0.0.0.0", "::", "localhost", "127.0.0.1"):
        if _is_public_host(host):
            return "", False
        return f"http://{host}:{port}", False

    address = local_ip()
    if _is_public_host(address):
        return "", False
    return f"http://{address}:{port}", False


def build_login_hint(url: str, ttl_min: int, qr_sent: bool = False, configured: bool = True) -> str:
    """拼登录提示：只给「发什么、点哪里」。

    登录页里已经写清了脚本怎么跑、凭据怎么补，聊天里再复述一遍只是噪音，
    所以这里不解释机制、不列步骤，只保留两条入口和链接。

    Args:
        url: 登录页地址（``qr_sent`` 为真时不输出，避免和二维码重复）。
        ttl_min: 链接有效期（分钟）。
        qr_sent: 链接是否已转成二维码图片发出去。
        configured: 链接是不是配置里指定的；不是就要说明别人可能打不开。

    Returns:
        可直接发送的纯文本。
    """
    link_line = "   （已转成上面的二维码）" if qr_sent else f"   {url}"
    warn = "" if configured else "   ⚠️ 没填「登录页地址」，链接只有同一台机器 / 内网能打开"

    lines = [
        "🔑 大神账号登录",
        "",
        "⚠️ 登录成功后，这个网易大神账号的凭据会存进本实例的**共享账号池**，"
        "用于本群/本实例的赛季与战绩查询（其他人查询时可能轮换使用同一批账号）。"
        "不愿意共享请不要登录。",
        "",
        "① 推荐：发「ow扫码」（仅私聊），用大神 App 扫码确认",
        "",
        f"② 扫码走不通时，打开登录页（{ttl_min} 分钟内有效）：",
        link_line,
    ]
    if warn:
        lines.append(warn)
    lines += [
        "",
        "③ 登录页也打不开：发「ow登录 脚本」拿脚本",
        "   在 ds.163.com 登录后 F12 运行，结果发「ow登录 <role_id> <token>」",
    ]
    return "\n".join(lines)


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

    from ..web.login import start_allowed

    # SV 的 area="DIRECT" 已经拦了群聊，这里再兜一层（AI 桥接直接调函数，不过 area）
    if ev.group_id:
        await send_text(bot, ev, "❌ 登录链接等同于登录凭据，请私聊发「ow登录」")
        return
    allowed, why = start_allowed(f"cmd:{ev.user_id}")
    if not allowed:
        await send_text(bot, ev, f"⚠️ {why}")
        return

    base, configured = resolve_login_base()
    if not base:
        # 公网机器 + 没配 https 域名：宁可不发链接，也不把带凭据的明文 http 链接发出去
        await send_text(
            bot,
            ev,
            "❌ 本机只有公网地址，登录链接会以明文 http 发到公网（凭据可被链路上任何人看到），"
            "已拒绝下发。\n请先把配置项「登录页地址」填成你的 https 域名（形如 https://ow.example.com），"
            "再发一次「ow登录」；也可以直接发「ow扫码」。",
        )
        return
    token = create_session(str(ev.user_id), str(ev.bot_id))
    url = build_login_url(base, token)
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

    await send_text(bot, ev, build_login_hint(url, ttl_min, qr_sent, configured))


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
    logger.info(f"[OverwatchStats] 聊天补凭据成功，新增={outcome.created}")
    await send_text(bot, ev, f"✅ 已记下 role_id {role_id}，{where}")
