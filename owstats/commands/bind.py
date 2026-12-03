"""绑定相关指令：绑战网、解绑、查看；多账号时用「ow账号」管理当前账号。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import binding as bind_db
from .. import dashen
from ..args import normalize_bnet, tokenize
from ..context import is_valid_bnet_id
from ..reply import send_text

sv_ow_bind = SV("ow绑定", priority=5)


def _parse_index(text: str) -> int | None:
    """把「2」这类参数解析成序号；不是纯数字返回 None。"""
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

    result = await bind_db.add_bound_bnet(ev.user_id, ev.bot_id, bnet_id)
    if result == "exists":
        await send_text(bot, ev, f"ℹ️ 你已经绑过【{bnet_id}】了，发「ow账号」可切换当前账号")
        return
    if result == "full":
        await send_text(
            bot,
            ev,
            f"❌ 一个最多绑 {bind_db.MAX_BOUND_ACCOUNTS} 个战网 ID，"
            "先发「ow账号 解绑 序号」删掉不用的",
        )
        return

    accounts = await bind_db.list_bound(ev.user_id, ev.bot_id)
    if result == "added_default":
        await send_text(bot, ev, f"✅ 绑定成功！关联战网账号【{bnet_id}】（当前账号）")
        return
    index = next((i for i, item in enumerate(accounts, 1) if item.bnet_id == bnet_id), 0)
    await send_text(
        bot,
        ev,
        f"✅ 已新增第 {index} 个绑定：【{bnet_id}】\n"
        f"当前账号仍是【{accounts[0].bnet_id}】，切过去发「ow账号 {index}」",
    )


@sv_ow_bind.on_command(("解绑", "unbind"), block=True)
async def ow_unbind(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    index = _parse_index(tokens[0]) if tokens else None
    if tokens and index is None:
        await send_text(bot, ev, "❌ 用法：ow解绑 或 ow解绑 2（解绑第 2 个）")
        return

    accounts = await bind_db.list_bound(ev.user_id, ev.bot_id)
    if not accounts:
        await send_text(bot, ev, "你当前没有绑定记录")
        return
    if index is not None and not 1 <= index <= len(accounts):
        await send_text(bot, ev, f"❌ 序号超出范围，你当前有 {len(accounts)} 个绑定")
        return

    removed = await bind_db.remove_bound_bnet(ev.user_id, ev.bot_id, index)
    if not removed:
        await send_text(bot, ev, "❌ 解绑失败，请稍后重试")
        return
    rest = await bind_db.list_bound(ev.user_id, ev.bot_id)
    if rest:
        await send_text(bot, ev, f"✅ 已解绑【{removed}】，当前账号：【{rest[0].bnet_id}】")
    else:
        await send_text(bot, ev, f"✅ 已解绑【{removed}】，你现在没有绑定的战网 ID 了")


def _credential_line(index: int, credential: dashen.DashenCredential) -> str:
    flag = "当前" if credential.is_default else "备用"
    token = "token ✅" if credential.has_token else "缺 token ⚠️"
    return f"  {index}. role_id {credential.role_id}（{token}，{flag}）"


@sv_ow_bind.on_command(("我的", "mybind"), block=True)
async def ow_my_bind(bot: Bot, ev: Event):
    accounts = await bind_db.list_bound(ev.user_id, ev.bot_id)
    credentials = await dashen.list_credentials(ev.user_id, ev.bot_id)

    lines: list[str] = []
    if accounts:
        lines.append("🎮 战网绑定")
        for index, account in enumerate(accounts, 1):
            mark = "（当前）" if account.is_default else ""
            lines.append(f"  {index}. {account.bnet_id}{mark}")
    else:
        lines.append("🎮 战网绑定：还没有，发「ow绑定 昵称#12345」")

    if credentials:
        lines.append("🔑 大神账号")
        lines.extend(_credential_line(index, item) for index, item in enumerate(credentials, 1))
    else:
        lines.append("🔑 大神账号：未登录（发「ow扫码」登录，赛季总结需要它）")

    if accounts or credentials:
        lines.append("💡 切换当前账号发「ow账号 序号」；管理用「ow账号」")
    await send_text(bot, ev, "\n".join(lines))
