"""账号管理：``ow账号`` 列表 / 切换当前账号 / 退出大神登录 / 删除账号。

一个账号 = 一行：战网 ID + 挂在它上面的大神 ``role_id`` / ``token``。
所以切换只按账号走，赛季自然跟着切，不会出现「战网切了、大神没切」。
"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import accounts as acc_db
from ..args import tokenize
from ..reply import send_text

sv_ow_account = SV("ow账号", priority=5)

_LOGOUT_WORDS = ("退登", "退出")
_DELETE_WORDS = ("删", "删除")


def account_state(account: acc_db.Account) -> str:
    """一个账号的登录状态（``ow账号`` 列表与 AI 工具共用）。"""
    if not account.has_credential:
        return "还没登录大神（发 ow扫码，会挂到这个账号）"
    token = "token ✅" if account.has_token else "缺 token ⚠️（发 ow登录 补上）"
    return f"大神 role_id {account.role_id}，{token}"


def format_accounts(items: list[acc_db.Account]) -> str:
    """账号列表文本；列表为空时给绑定/扫码两步引导。"""
    if not items:
        return "你还没有账号。\n1. ow绑定 昵称#12345（必做）\n2. ow扫码 登录大神（赛季总结需要）"

    lines = ["🗂 我的账号"]
    for index, account in enumerate(items, 1):
        mark = " ← 当前" if account.is_default else ""
        name = account.bnet_id or "（未绑定战网）"
        lines.append(f"  {index}. {name}{mark}")
        lines.append(f"       └ {account_state(account)}")

    lines.append("")
    lines.append("切换：ow账号 序号　退出大神登录：ow账号 退登 序号　删除账号：ow账号 删 序号")
    if any(not account.bnet_id for account in items):
        lines.append("💡 带「未绑定战网」的账号只能查赛季，发「ow绑定 昵称#12345」会补到它上面")
    return "\n".join(lines)


async def switch_account(ev: Event, index: int) -> tuple[acc_db.Account | None, str]:
    """切换当前账号（``ow账号 序号`` 与 AI 的切换工具共用）。

    返回 ``(切换后的账号, 错误文案)``，两者不会同时有值。
    """
    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    if not items:
        return None, "你还没有账号，先发「ow绑定 昵称#12345」"
    if not 1 <= index <= len(items):
        return None, f"❌ 序号超出范围：你当前有 {len(items)} 个账号"
    switched = await acc_db.set_default(ev.user_id, ev.bot_id, index)
    if switched is None:
        return None, "❌ 切换失败，请稍后重试"
    return switched, ""


async def render_accounts(bot: Bot, ev: Event) -> None:
    """渲染「我的账号」列表（``ow账号`` 与 ``ow我的`` 共用）。"""
    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    await send_text(bot, ev, format_accounts(items))


def _parse_index(tokens: list[str], offset: int = 0) -> int | None:
    if len(tokens) <= offset:
        return None
    raw = tokens[offset]
    return int(raw) if raw.isdigit() else None


async def _usage(bot: Bot, ev: Event) -> None:
    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    tip = f"你当前有 {len(items)} 个账号" if items else "你还没有账号"
    await send_text(bot, ev, f"❌ 用法：ow账号 / ow账号 序号 / ow账号 退登 序号 / ow账号 删 序号（{tip}）")


def _revoke_tail(token: str, *, reason: str) -> str:
    """撤权提示：退登 / 删号后把这条凭据从共享账号池里撤掉。

    只删数据库是不够的：后端进程只在启动时读一次账号池，撤掉的 token 会继续
    留在池里被用来查别人。这里排一个后台任务（重写配置 + 必要时重启后端），
    重启要几秒到几十秒，不能卡着这条回复。
    """
    from ..pool import schedule_pool_revoke

    if not schedule_pool_revoke([token], reason=reason):
        return ""
    return "（已从共享账号池撤下该凭据，后端重启后彻底失效）"


async def _logout(bot: Bot, ev: Event, tokens: list[str]) -> None:
    index = _parse_index(tokens, 1)
    if tokens[1:] and index is None:
        await _usage(bot, ev)
        return
    removed = await acc_db.clear_credential(ev.user_id, ev.bot_id, index)
    if removed is None:
        items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
        if index is not None and not 1 <= index <= len(items):
            await send_text(bot, ev, f"❌ 序号超出范围：你当前有 {len(items)} 个账号")
        else:
            await send_text(bot, ev, "ℹ️ 这个账号没有登录过大神")
        return
    name = removed.bnet_id or "未绑定战网的那个账号"
    tail = _revoke_tail(removed.token, reason="退登")
    await send_text(bot, ev, f"✅ 已退出【{name}】的大神登录（role_id {removed.role_id}）{tail}")


async def _delete(bot: Bot, ev: Event, tokens: list[str]) -> None:
    index = _parse_index(tokens, 1)
    if tokens[1:] and index is None:
        await _usage(bot, ev)
        return
    removed = await acc_db.remove_account(ev.user_id, ev.bot_id, index)
    if removed is None:
        items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
        if index is not None and not 1 <= index <= len(items):
            await send_text(bot, ev, f"❌ 序号超出范围：你当前有 {len(items)} 个账号")
        else:
            await send_text(bot, ev, "ℹ️ 你还没有账号可以删除")
        return
    rest = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    name = removed.bnet_id or "未绑定战网的账号"
    tail = f"，当前账号是【{rest[0].bnet_id}】" if rest and rest[0].bnet_id else ""
    await send_text(bot, ev, f"✅ 已删除账号【{name}】（含大神登录）{tail}{_revoke_tail(removed.token, reason='删号')}")


@sv_ow_account.on_command(("账号", "我的"), block=True)
async def ow_accounts(bot: Bot, ev: Event):
    """用法：``ow账号`` / ``ow我的`` / ``ow账号 2`` / ``ow账号 退登 2`` / ``ow账号 删 2``。

    ``ow我的`` 是历史别名，两者发的本来就是同一份账号列表。
    """
    tokens = tokenize(ev.text)
    if not tokens:
        await render_accounts(bot, ev)
        return
    if tokens[0] in _LOGOUT_WORDS:
        await _logout(bot, ev, tokens)
        return
    if tokens[0] in _DELETE_WORDS:
        await _delete(bot, ev, tokens)
        return

    index = _parse_index(tokens)
    if index is None:
        await _usage(bot, ev)
        return

    switched, error = await switch_account(ev, index)
    if error:
        await send_text(bot, ev, error)
        return
    assert switched is not None
    name = switched.bnet_id or "未绑定战网的账号"
    await send_text(
        bot,
        ev,
        f"✅ 当前账号已切到【{name}】\n   {account_state(switched)}\n之后「ow今日」「ow赛季」都查这个账号",
    )
