"""绑定相关指令：绑战网、解绑（删账号）、查看；多账号用「ow账号」管理。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import accounts as acc_db
from ..args import normalize_bnet, tokenize
from ..context import is_valid_bnet_id
from ..reply import send_text

sv_ow_bind = SV("ow绑定", priority=5)


def _parse_index(text: str) -> int | None:
    raw = (text or "").strip()
    return int(raw) if raw.isdigit() else None


@sv_ow_bind.on_command(("绑定", "bind"), block=True)
async def ow_bind(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    bnet_id = ""
    if tokens:
        bnet_id = next((normalize_bnet(t) for t in tokens if "#" in t or "＃" in t), "") or normalize_bnet(tokens[0])
    if not bnet_id:
        await send_text(bot, ev, "❌ 绑定失败！请给出规范战网 ID（严格区分大小写）\n格式：ow绑定 昵称#12345")
        return
    if not is_valid_bnet_id(bnet_id):
        await send_text(bot, ev, "❌ 战网 ID 格式不对，应为「昵称#数字」，例如 玩家#12345（严格区分大小写）")
        return

    before = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    pending = [account for account in before if not account.bnet_id]
    result = await acc_db.add_bnet(ev.user_id, ev.bot_id, bnet_id)

    if result == "exists":
        await send_text(bot, ev, f"ℹ️ 你已经绑过【{bnet_id}】了，发「ow账号」可切换当前账号")
        return
    if result == "full":
        await send_text(
            bot,
            ev,
            f"❌ 一个最多 {acc_db.MAX_ACCOUNTS} 个账号，先发「ow账号 删 序号」删掉不用的",
        )
        return

    after = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    index = next((i for i, account in enumerate(after, 1) if account.bnet_id == bnet_id), 0)
    paired = pending[0] if pending and len(pending) == 1 else None
    if paired is not None and paired.has_credential:
        await send_text(
            bot,
            ev,
            f"✅ 绑定成功！【{bnet_id}】已补到你之前登录的大神账号上"
            f"（role_id {paired.role_id}），现在可以直接查赛季了",
        )
        return

    current = next((account for account in after if account.is_default), None)
    if result == "added_default" or current is None:
        await send_text(bot, ev, f"✅ 绑定成功！关联战网账号【{bnet_id}】（当前账号）")
        return
    await send_text(
        bot,
        ev,
        f"✅ 已新增第 {index} 个账号：【{bnet_id}】\n"
        f"当前账号仍是【{current.bnet_id}】，切过去发「ow账号 {index}」",
    )


@sv_ow_bind.on_command(("解绑", "unbind"), block=True)
async def ow_unbind(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    index = _parse_index(tokens[0]) if tokens else None
    if tokens and index is None:
        await send_text(bot, ev, "❌ 用法：ow解绑 或 ow解绑 2（删掉第 2 个账号）")
        return

    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    if not items:
        await send_text(bot, ev, "你当前没有账号")
        return
    if index is not None and not 1 <= index <= len(items):
        await send_text(bot, ev, f"❌ 序号超出范围，你当前有 {len(items)} 个账号")
        return

    removed = await acc_db.remove_account(ev.user_id, ev.bot_id, index)
    if removed is None:
        await send_text(bot, ev, "❌ 解绑失败，请稍后重试")
        return
    name = removed.bnet_id or "未绑定战网的账号"
    rest = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    if rest:
        current = next((account for account in rest if account.is_default), rest[0])
        tail = f"，当前账号：【{current.bnet_id or '未绑定战网'}】"
    else:
        tail = "，你现在没有账号了"
    await send_text(bot, ev, f"✅ 已删除账号【{name}】（含大神登录）{tail}")


@sv_ow_bind.on_command(("我的", "mybind"), block=True)
async def ow_my_bind(bot: Bot, ev: Event):
    """和「ow账号」同一份视图：一行一个账号，战网 + 大神一起看。"""
    from .account import render_accounts  # 函数内 import：避免指令模块之间互相依赖

    await render_accounts(bot, ev)
