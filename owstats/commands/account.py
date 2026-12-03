"""多账号管理：``ow账号`` 查看 / 切换当前账号 / 退出某条大神登录。

一个人可能有两个网易账号（两个战网 ID），各自在大神侧对应不同 role_id。
这里用一个序号同时切换「战网绑定」和「大神凭据」两条默认，避免出现
「赛季查 A、今日查 B」的错位；某一边没有该序号时只切存在的那一边。
"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import binding as bind_db
from .. import dashen
from ..args import tokenize
from ..reply import send_text

sv_ow_account = SV("ow账号", priority=5)

_LOGOUT_WORDS = ("退登", "退出", "删")


async def _render_list(bot: Bot, ev: Event) -> None:
    accounts = await bind_db.list_bound(ev.user_id, ev.bot_id)
    credentials = await dashen.list_credentials(ev.user_id, ev.bot_id)

    if not accounts and not credentials:
        await send_text(
            bot,
            ev,
            "你还没有绑定战网 ID，也没有登录大神账号。\n"
            "发「ow绑定 昵称#12345」绑战网；赛季总结需要再发「ow扫码」登录大神。",
        )
        return

    lines = ["🗂 我的账号"]
    if accounts:
        lines.append("战网绑定：")
        for index, account in enumerate(accounts, 1):
            mark = " ← 当前" if account.is_default else ""
            lines.append(f"  {index}. {account.bnet_id}{mark}")
    else:
        lines.append("战网绑定：（无，发「ow绑定 昵称#12345」）")

    if credentials:
        lines.append("大神凭据：")
        for index, credential in enumerate(credentials, 1):
            mark = " ← 当前" if credential.is_default else ""
            token = "token ✅" if credential.has_token else "缺 token ⚠️"
            lines.append(f"  {index}. role_id {credential.role_id}（{token}）{mark}")
    else:
        lines.append("大神凭据：（无，发「ow扫码」登录）")

    lines.append("")
    lines.append("切换：ow账号 序号　退出大神登录：ow账号 退登 序号　解绑战网：ow解绑 序号")
    lines.append("⚠️ 两个号都登录过时，序号按你绑定的顺序对；切换会把两边一起切到同一序号")
    await send_text(bot, ev, "\n".join(lines))


@sv_ow_account.on_command("账号", block=True)
async def ow_accounts(bot: Bot, ev: Event):
    """用法：``ow账号`` / ``ow账号 2`` / ``ow账号 退登 2``。"""
    tokens = tokenize(ev.text)
    if not tokens:
        await _render_list(bot, ev)
        return

    # ow账号 退登 2 —— 删掉第 2 条大神凭据
    if tokens[0] in _LOGOUT_WORDS:
        if len(tokens) < 2 or not tokens[1].isdigit():
            credentials = await dashen.list_credentials(ev.user_id, ev.bot_id)
            if not credentials:
                await send_text(bot, ev, "ℹ️ 你还没有登录过大神账号")
                return
            await send_text(
                bot,
                ev,
                f"❌ 用法：ow账号 退登 序号（你当前有 {len(credentials)} 条大神凭据）",
            )
            return
        index = int(tokens[1])
        removed = await dashen.remove_credential(ev.user_id, ev.bot_id, index)
        if removed is None:
            credentials = await dashen.list_credentials(ev.user_id, ev.bot_id)
            count = len(credentials)
            tip = f"你当前有 {count} 条大神凭据" if count else "你还没有登录过大神账号"
            await send_text(bot, ev, f"❌ 序号超出范围：{tip}")
            return
        rest = await dashen.list_credentials(ev.user_id, ev.bot_id)
        tail = f"，当前账号是 role_id {rest[0].role_id}" if rest else "，现在没有大神凭据了"
        await send_text(bot, ev, f"✅ 已退出 role_id {removed.role_id} 的大神登录{tail}")
        return

    # ow账号 2 —— 把第 2 个设为当前账号（战网 + 大神一起切）
    if not tokens[0].isdigit():
        await send_text(bot, ev, "❌ 用法：ow账号 / ow账号 2 / ow账号 退登 2")
        return
    index = int(tokens[0])

    accounts = await bind_db.list_bound(ev.user_id, ev.bot_id)
    credentials = await dashen.list_credentials(ev.user_id, ev.bot_id)
    if not accounts and not credentials:
        await send_text(bot, ev, "你还没有任何账号，先发「ow绑定 昵称#12345」")
        return
    if index < 1 or (index > len(accounts) and index > len(credentials)):
        await send_text(
            bot,
            ev,
            f"❌ 序号超出范围：战网 {len(accounts)} 个、大神凭据 {len(credentials)} 条",
        )
        return

    switched: list[str] = []
    bnet = await bind_db.set_default_bound(ev.user_id, ev.bot_id, index) if index <= len(accounts) else None
    if bnet:
        switched.append(f"战网【{bnet}】")
    credential = (
        await dashen.set_default_credential(ev.user_id, ev.bot_id, index) if index <= len(credentials) else None
    )
    if credential is not None:
        switched.append(f"大神 role_id {credential.role_id}")

    if not switched:
        await send_text(bot, ev, f"❌ 没有第 {index} 个账号可切")
        return
    lines = [f"✅ 当前账号已切到 {' / '.join(switched)}"]
    if index > len(accounts):
        lines.append("（这一号只切了大神凭据，战网绑定没有第 " + str(index) + " 个）")
    if index > len(credentials):
        lines.append("（这一号只切了战网绑定，大神凭据没有第 " + str(index) + " 个）")
    lines.append("之后「ow今日」「ow赛季」等都查这个号")
    await send_text(bot, ev, "\n".join(lines))
