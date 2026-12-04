"""扫码登录指令：直接把大神登录二维码发到聊天里，扫完自动识别 role_id 并取 token。

凭据按发起人自己存进数据库（一人一条），不再写全局插件配置。
"""

from __future__ import annotations

import asyncio

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import pool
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


def _hold_task(bot: Bot, task: "asyncio.Task[None]") -> None:
    """让框架持有后台任务的强引用，避免被 GC 回收后静默消失。

    ``_add_bg_task`` 挂在底层连接 ``bot.bot``（_Bot）上，不在命令包装器 ``Bot`` 上，
    所以要两级都找一遍；都没有就自己挂一个集合兜底。
    """
    for holder in (getattr(bot, "bot", None), bot):
        add_bg = getattr(holder, "_add_bg_task", None)
        if callable(add_bg):
            add_bg(task)
            return
    _FALLBACK_TASKS.add(task)
    task.add_done_callback(_FALLBACK_TASKS.discard)


_FALLBACK_TASKS: set["asyncio.Task[None]"] = set()


async def _push(text: str, *, ev: Event, ws_bot_id: str = "") -> bool:
    """后台推送：重新拿一次活动连接再发，不依赖命令执行期间的 bot 对象。

    命令结束后 ``bot`` 可能已经失效（连接换了/被回收），直接用它 send 会静默失败——
    表现就是「扫完没有任何提示」。GsCore 自己的后台推送（订阅、审批）都是这么做的：
    从 ``gss.active_bot`` 按 ws_bot_id / bot_id 取当前连接。
    """
    from gsuid_core.gss import gss
    from gsuid_core.segment import MessageSegment

    candidates: list[object] = []
    if ws_bot_id and ws_bot_id in gss.active_bot:
        candidates.append(gss.active_bot[ws_bot_id])
    if ev.bot_id and ev.bot_id in gss.active_bot:
        candidates.append(gss.active_bot[ev.bot_id])
    candidates.extend(gss.active_bot.values())

    user_type = "group" if ev.group_id else "direct"
    target_id = str(ev.group_id or ev.user_id or "")
    for active in candidates:
        try:
            await active.target_send(  # type: ignore[attr-defined] - gss.active_bot 的值未标注类型
                MessageSegment.text(text),
                user_type,
                target_id,
                ev.bot_id,
                str(getattr(ev, "bot_self_id", "") or ""),
                "",
            )
            return True
        except Exception as exc:  # noqa: BLE001 - 换下一个连接试
            logger.debug(f"[OverwatchStats] 扫码提示发送失败，尝试下一个连接: {exc}")
    return False


async def _watch(bot: Bot, ev: Event, session: qr_login.QrSession) -> None:
    """后台等扫码结果，成功后写进用户自己的凭据并回一条消息。

    这个协程跑在独立 Task 里，**任何异常都必须在这里兜住并告知用户**：
    否则任务会静默死掉，用户看到的就是「扫完没有任何提示」。
    """
    key = _key(ev)
    last_rank = -1
    try:
        while not session.finished:
            await asyncio.sleep(POLL_INTERVAL)
            status = getattr(session, "status", "")
            # 每个中间态变化都推送一次，让用户知道流程走到哪了。
            # 用「阶段推进」而不是「状态相等」判断：扫码与确认若发生在同一个
            # 轮询窗口内，status 会直接从 waiting 跳到 processing，
            # 单纯比对相等就会漏掉「已扫码」这条提示。
            rank = {"waiting": 0, "scanned": 1, "processing": 2}.get(status, -1)
            if rank > last_rank:
                if rank >= 1 and last_rank < 1:
                    await _push(
                        "📱 已扫码，请在手机上点「确认登录」\n确认后我会自动换 token 并记到你的账号下。",
                        ev=ev,
                    )
                if rank >= 2 and last_rank < 2:
                    await _push("🔄 已确认，正在识别账号并换取 token…", ev=ev)
                last_rank = rank
            if session.expired and not session.finished:
                session.status = "expired"
                session.message = "二维码已过期，请重新发送 ow扫码"

        # 只要识别到 role_id 就落库：token 可能这次拿不到（网页端签名的已知限制），
        # 先把 role_id 存下来，用户补 token 时不用再扫一次。
        if session.role_id > 0:
            note = "扫码登录" if session.ds_token else "扫码识别 role_id，待补 token"
            try:
                outcome = await pool.persist_login(
                    str(ev.user_id), ev.bot_id, session.role_id, session.ds_token, note=note
                )
            except Exception as exc:  # noqa: BLE001 - 写库失败要告诉用户
                logger.error(f"[OverwatchStats] 扫码结果写入数据库失败: {exc}")
                await _push("❌ 拿到 role_id 了，但写入数据库失败，请查看 GsCore 日志", ev=ev)
                return
            if session.status == "done":
                source = session.role_id_source or "token"
                if outcome.paired and outcome.replaced:
                    where = (
                        f"已挂到账号【{outcome.bnet_id}】，替换了原来的 role_id {outcome.replaced_role}\n"
                        "如果不是这个账号，先发「ow账号 序号」切号再扫一次"
                    )
                elif outcome.paired:
                    where = f"已挂到你的账号【{outcome.bnet_id}】"
                else:
                    where = (
                        "但你还**没绑战网 ID**：发「ow绑定 昵称#12345」，"
                        "战网会补到这条账号上，不用重扫"
                    )
                await _push(
                    f"✅ 登录成功！role_id {session.role_id}（识别来源：{source}）{where}。\n"
                    "之后「ow赛季」查的就是这个账号。",
                    ev=ev,
                )
            else:
                await _push(
                    f"⚠️ 已识别到你的 role_id {session.role_id} 并存下来了，但没拿到 token：{session.message}\n"
                    "赛季总结还需要 token，发「ow登录」按页面提示补上即可。",
                    ev=ev,
                )
        elif session.status == "expired":
            await _push(f"⌛ {session.message}", ev=ev)
        else:
            await _push(f"❌ {session.message}", ev=ev)
    except asyncio.CancelledError:
        # 用户重新发起扫码时旧任务会被取消，属于预期
        logger.debug("[OverwatchStats] 扫码监听任务被取消")
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务不能静默死掉
        logger.exception(f"[OverwatchStats] 扫码监听异常: {exc}")
        try:
            await _push(f"❌ 扫码流程出错：{exc}\n可重发 ow扫码 再试一次", ev=ev)
        except Exception:  # noqa: BLE001 - 连报错都发不出去就只能记日志
            logger.error("[OverwatchStats] 扫码失败提示发送失败")
    finally:
        # 会话已终结：从登记表摘掉，避免 _sessions/_watchers 越积越多
        if _sessions.get(key) is session:
            _sessions.pop(key, None)
        _watchers.pop(key, None)


@sv_ow_qr.on_command(
    "扫码",
    block=True,
    to_ai="""发起大神账号扫码登录：生成登录二维码发给用户，扫完自动识别 role_id 并换 token。
用户说「我要登录大神」「赛季查不了，要扫码」「token 过期了」「扫码登录」时调用。
二维码必须由用户本人用大神 App 扫并在手机上点确认；token 不经过聊天，AI 也不能代填。
会生成二维码图片资源，需要你立刻发给用户；扫码进度与结果由插件在后台直接发到本会话。

Args:
    text: 无需参数，留空即可。
""",
    timeout=300,
)
async def ow_qr_login(bot: Bot, ev: Event):
    """用法：ow扫码

    role_id 完全不用填：扫码登录后浏览器已处于登录态，插件会在大神页面
    上下文里自动识别（充值中心接口 → 本地缓存兜底）。
    """
    key = _key(ev)
    # 同一用户重复发起：取消上一次
    old = _sessions.get(key)
    if old is not None and not old.finished:
        old.cancel()
    task = _watchers.pop(key, None)
    if task is not None and not task.done():
        task.cancel()

    try:
        session = await asyncio.to_thread(
            lambda: qr_login.start(str(ev.user_id), bot_id=str(ev.bot_id))
        )
    except qr_login.LoginUnavailable as exc:
        await send_text(bot, ev, f"❌ {exc}")
        return
    except Exception as exc:  # noqa: BLE001 - 浏览器异常要给出可读原因
        logger.warning(f"[OverwatchStats] 扫码启动异常: {exc}")
        await send_text(bot, ev, f"❌ 扫码登录启动失败：{exc}")
        return

    _sessions[key] = session
    await send_image(bot, ev, session.qr_image)
    await send_text(
        bot,
        ev,
        "📱 用**大神 App** 扫码登录\n"
        "扫完不用再发指令：插件会自动识别 role_id、换 token 并记到**你自己的**账号下。",
    )
    task = asyncio.create_task(_watch(bot, ev, session))
    _watchers[key] = task
    _hold_task(bot, task)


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
