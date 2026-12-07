"""给 AI 的账号工具：列表（只读）与切换（二次确认）。

``ow账号`` 原触发器仍不对 AI 开放——同一条指令里挂着删除账号与退出登录。
这里只把「看列表」和「切当前账号」包成工具：前者纯只读；后者只改默认标记，
第一次调用只返回确认提示，用户同意后模型带 ``confirm=true`` 再调一次才落库。
删除账号、退出大神登录、扫码、网页登录一律不暴露。
"""

from __future__ import annotations

from gsuid_core.ai_core.models import ToolContext
from gsuid_core.ai_core.register import ai_tools
from gsuid_core.models import Event
from pydantic_ai import RunContext

from . import accounts as acc_db
from .args import normalize_bnet
from .commands.account import account_state, format_accounts, switch_account
from .commands.bind import bind_account
from .context import is_valid_bnet_id

_NO_EVENT_HINT = (
    "❌ 这次调用没有关联的用户消息（定时任务 / 后台触发时 ``ctx.deps.ev`` 为空），"
    "拿不到是谁在问。请让用户在聊天里直接发「{command}」。"
)


def _event(ctx: RunContext[ToolContext]) -> Event | None:
    """取本次调用对应的用户消息；取不到返回 None（由各工具给出可读提示）。

    ``ToolContext.ev`` 是 ``Optional``：定时任务、主动消息、后台子 Agent 触发的
    工具调用都没有真实消息事件。直接 ``ctx.deps.ev.user_id`` 会抛 AttributeError，
    在 AI 侧就是「工具调用失败」，用户只看到一句莫名其妙的报错。
    """
    return ctx.deps.ev


@ai_tools(
    # default 而不是 common：common 是跨插件高频池，多游戏共存时容易互相误召回
    category="default",
    timeout=30.0,
    covers=["当前用户在本插件绑定的守望先锋战网账号与大神登录状态"],
    aliases=["守望先锋·我的账号列表", "守望先锋·我绑了哪些战网"],
)
async def ow_my_accounts(ctx: RunContext[ToolContext]) -> str:
    """查看当前用户绑定的全部战网账号、当前账号与大神登录状态（纯文本，不发图）。

    用户问「我绑了什么」「我有几个号」「当前是哪个账号」「小号是哪个」时调用。
    只读：不会切换、不会删除、不会退出登录。
    拿到某个小号的战网 ID 后，直接把 ID 传给战绩类工具即可查它的战绩；
    只有 ow赛季 需要先切换当前账号。

    Args:
        无参数。
    """
    ev = _event(ctx)
    if ev is None:
        return _NO_EVENT_HINT.format(command="ow账号")
    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    return format_accounts(items)


@ai_tools(
    category="default",
    timeout=30.0,
    covers=["切换当前使用的守望先锋战网账号（只改默认标记，可切回）"],
    aliases=["守望先锋·切换账号", "守望先锋·换个号查战绩"],
)
async def ow_switch_account(
    ctx: RunContext[ToolContext],
    index: int,
    confirm: bool = False,
) -> str:
    """把当前账号改为列表里的第 N 个（只改默认标记，可随时切回）。

    用户明确说「切到小号」「用第二个号查」「当前账号换成某某」时调用。
    第一次调用只返回确认提示，**不会**真的切换；用户明确同意后，再调用一次并传 confirm=true。
    不会删除账号、不会退出大神登录、不碰凭据。

    Args:
        index: 账号序号，从 1 开始；先调 ow_my_accounts 看列表。
        confirm: 用户已经明确同意切换时才传 true；否则保持 false。
    """
    ev = _event(ctx)
    if ev is None:
        return _NO_EVENT_HINT.format(command="ow账号 序号")
    items = await acc_db.list_accounts(ev.user_id, ev.bot_id)
    if not items:
        return "你还没有账号，请先发「ow绑定 昵称#12345」"
    if not 1 <= index <= len(items):
        return f"❌ 序号超出范围：你当前有 {len(items)} 个账号，先调 ow_my_accounts 确认序号"
    target = items[index - 1]
    name = target.bnet_id or "未绑定战网的账号"
    if not confirm:
        current = next((account for account in items if account.is_default), None)
        now = current.bnet_id if current is not None and current.bnet_id else "（未设置）"
        extra = ""
        if not target.has_credential or not target.has_token:
            extra = "这个号还没登录大神或缺 token，切过去后查赛季会先被拦下。"
        return (
            f"⚠️ 准备把当前账号从【{now}】切到【{name}】。"
            "这一步只改默认账号，不删除账号、不退出登录，随时可以切回。"
            f"切换后，不带战网 ID 的查询与 ow赛季 都会用【{name}】。{extra}"
            "请先向用户确认；用户明确同意后，再调用一次并把 confirm 设为 true。"
        )
    switched, error = await switch_account(ev, index)
    if error:
        return error
    if switched is None:
        return "❌ 切换失败，请稍后重试"
    return (
        f"✅ 当前账号已切到【{name}】。{account_state(switched)}。"
        "之后不带战网 ID 的查询与 ow赛季 都用这个账号；要切回来，再调用本工具并给对应序号。"
    )


@ai_tools(
    category="default",
    timeout=60.0,
    covers=["为当前用户新增一条守望先锋战网账号绑定"],
    aliases=["守望先锋·绑定战网账号", "守望先锋·添加要查的战网"],
)
async def ow_bind_bnet(
    ctx: RunContext[ToolContext],
    bnet_id: str,
    confirm: bool = False,
) -> str:
    """把战网 ID 写入当前用户的账号列表（一个用户可以绑多个账号）。

    用户说「绑定 昵称#12345」「帮我把这个号绑上」「我换号了」时调用。
    第一次调用只返回确认提示，**不会**写库；用户明确同意后，再调用一次并传 confirm=true。
    不会解绑、不会删号、不碰大神凭据；如果这个号之前扫码登录过大神，会自动配对。

    Args:
        bnet_id: 战网 ID，形如 "昵称#12345"，严格区分大小写（全角 ＃ 会自动转半角）。
        confirm: 用户明确同意绑定后才传 true；否则保持 false。
    """
    ev = _event(ctx)
    if ev is None:
        return _NO_EVENT_HINT.format(command="ow绑定 昵称#12345")
    target = normalize_bnet(bnet_id)
    if not is_valid_bnet_id(target):
        return "❌ 战网 ID 格式不对，应为「昵称#数字」，例如 玩家#12345（严格区分大小写）"
    if not confirm:
        count = len(await acc_db.list_accounts(ev.user_id, ev.bot_id))
        return (
            f"⚠️ 准备把【{target}】绑到你的账号（当前共 {count} 个）。"
            "绑定不会删除已有账号；如果之前扫码登录过但还没绑战网，会补到那个账号上。"
            "请先向用户确认；用户明确同意后，再调用一次并把 confirm 设为 true。"
        )
    return await bind_account(ev, target)
