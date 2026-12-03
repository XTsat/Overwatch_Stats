"""绑定相关指令。"""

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
    old = await bind_db.save_bound_bnet(ev.user_id, ev.bot_id, bnet_id)
    if old:
        await send_text(bot, ev, f"✅ 更新绑定成功！已将你的战网账号从【{old}】更新为【{bnet_id}】")
    else:
        await send_text(bot, ev, f"✅ 绑定成功！关联战网账号【{bnet_id}】")


@sv_ow_bind.on_command(("解绑", "unbind"), block=True)
async def ow_unbind(bot: Bot, ev: Event):
    if await bind_db.clear_bound_bnet(ev.user_id, ev.bot_id):
        await send_text(bot, ev, "✅ 已解除绑定")
    else:
        await send_text(bot, ev, "你当前没有绑定记录")


@sv_ow_bind.on_command(("我的", "mybind"), block=True)
async def ow_my_bind(bot: Bot, ev: Event):
    bound = await bind_db.get_bound_bnet(ev.user_id, ev.bot_id)
    credential = await dashen.get_credential(str(ev.user_id), ev.bot_id)
    if credential is None:
        dashen_line = "大神账号：未登录（发「ow扫码」登录，赛季总结需要它）"
    elif credential.ready:
        dashen_line = f"大神账号：role_id {credential.role_id}，token 齐全 ✅"
    else:
        dashen_line = f"大神账号：role_id {credential.role_id}，但缺 token ⚠️（发「ow登录」补上）"

    if bound:
        await send_text(bot, ev, f"你的战网 ID：{bound}\n{dashen_line}\n发送「ow解绑」可解除战网绑定")
    else:
        await send_text(bot, ev, f"你还没有绑定战网 ID，发送「ow绑定 昵称#12345」即可绑定\n{dashen_line}")
