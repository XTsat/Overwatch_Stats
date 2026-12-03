"""扫码登录指令：直接把大神登录二维码发到聊天里，扫完自动拿 token。"""

from __future__ import annotations

import asyncio

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import config as cfg
from ..reply import send_image, send_text
from ..web import qr_login

sv_ow_qr = SV("ow扫码", priority=5)

# 会话登记：用户键 → 会话。同一用户重复发起时先取消旧的。
_sessions: dict[str, qr_login.QrSession] = {}
# 等待中的轮询任务
_watchers: dict[str, asyncio.Task] = {}

POLL_INTERVAL = 2.0


def _key(ev: Event) -> str:
    return f"{ev.bot_id}:{ev.user_id}"


def _store_account(role_id: int, token: str) -> bool:
    """把扫码拿到的凭据写进「大神账号」配置（按 role_id 覆盖）。"""
    accounts = [dict(item) for item in (cfg.get_config("dashen_accounts") or []) if isinstance(item, dict)]
    replaced = False
    for item in accounts:
        try:
            if int(item.get("role_id") or 0) == role_id:
                item["token"] = token
                replaced = True
                break
        except (TypeError, ValueError):
            continue
    if not replaced:
        accounts.append({"role_id": role_id, "token": token, "note": "扫码登录"})
    try:
        cfg.CONFIG.set_config("dashen_accounts", accounts)
    except Exception as exc:  # noqa: BLE001 - 写配置失败要告诉用户
        logger.error(f"[OverwatchStats] 扫码结果写入配置失败: {exc}")
        return False
    return True


async def _watch(bot: Bot, ev: Event, session: qr_login.QrSession) -> None:
    """后台等扫码结果，成功后写配置并回一条消息。"""
    notified_scanned = False
    while not session.finished:
        await asyncio.sleep(POLL_INTERVAL)
        if session.status == "scanned" and not notified_scanned:
            notified_scanned = True
            await send_text(bot, ev, "✅ 已扫码，正在换取 token…")
        if session.expired and not session.finished:
            session.status = "expired"
            session.message = "二维码已过期，请重新发送 ow扫码"
    if session.status == "done":
        if _store_account(session.role_id, session.ds_token):
            await send_text(
                bot,
                ev,
                f"✅ 登录成功！role_id {session.role_id} 已写入大神账号配置。\n"
                "现在可以直接查战绩了（如果后端在运行，新的账号会在下次查询时生效）",
            )
        else:
            await send_text(bot, ev, "❌ 拿到 token 了，但写入配置失败，请查看 GsCore 日志")
    elif session.status == "expired":
        await send_text(bot, ev, f"⌛ {session.message}")
    else:
        await send_text(bot, ev, f"❌ {session.message}")


@sv_ow_qr.on_command(("扫码", "扫码登录"), block=True)
async def ow_qr_login(bot: Bot, ev: Event):
    """用法：ow扫码 [role_id]

    role_id 是大神侧账号标识，取 token 必须带它。填了最稳；
    不填时尝试从登录后的页面自动解析，解析不到会让你补一个。
    """
    from ..args import parse_int, tokenize

    role_id = next((v for v in (parse_int(t) for t in tokenize(ev.text)) if v is not None), 0)
    key = _key(ev)
    # 同一用户重复发起：取消上一次
    old = _sessions.get(key)
    if old is not None and not old.finished:
        old.cancel()
    task = _watchers.pop(key, None)
    if task is not None and not task.done():
        task.cancel()

    try:
        session = await asyncio.to_thread(qr_login.start, str(ev.user_id), role_id or 0)
    except qr_login.LoginUnavailable as exc:
        await send_text(bot, ev, f"❌ {exc}")
        return
    except Exception as exc:  # noqa: BLE001 - 浏览器异常要给出可读原因
        logger.warning(f"[OverwatchStats] 扫码启动异常: {exc}")
        await send_text(bot, ev, f"❌ 扫码登录启动失败：{exc}")
        return

    _sessions[key] = session
    await send_image(bot, ev, session.qr_image)
    hint = f"（role_id：{role_id}）" if role_id else "（未指定 role_id，登录后我会尝试自动识别）"
    await send_text(
        bot,
        ev,
        f"📱 用**大神 App** 扫码登录 {hint}\n"
        "扫完不用再发指令，我会自动把 token 写进配置。\n"
        "更稳的用法：`ow扫码 <role_id>`，role_id 可以在大神充值中心 F12 搜 role_id 拿到。",
    )
    _watchers[key] = asyncio.create_task(_watch(bot, ev, session))


@sv_ow_qr.on_command("扫码状态", block=True)
async def ow_qr_status(bot: Bot, ev: Event):
    session = _sessions.get(_key(ev))
    if session is None:
        await send_text(bot, ev, "当前没有进行中的扫码登录，发 ow扫码 开始")
        return
    state = session.snapshot()
    await send_text(
        bot,
        ev,
        f"扫码状态：{state['status']}\n{state['message']}"
        + (f"\nrole_id：{state['role_id']}" if state["role_id"] else ""),
    )
