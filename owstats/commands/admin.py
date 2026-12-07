"""管理指令：后端运维、维护模式、封禁。

GsCore 的权限模型是 ``user_pm``（0 = 主人，数字越大权限越低），
这里把 SV 的 ``pm`` 设为 1：只有 pm <= 1 的管理员能用。

后端运维只有一条 ``ow后端 <动作>``：9 个子动作（部署 / 状态 / 更新 / 停止 /
重启 / 日志 / 部署日志 / 连通 / 同步）共用同一套「取管理器 → 报错 → 执行」骨架，
拆成 9 条指令时这段骨架被复制了 9 遍。``on_command`` 是 startswith，所以老写法
``ow后端部署``（不带空格）仍然命中，``ev.text`` 正好是「部署」。
"""

from __future__ import annotations

from typing import Awaitable, Callable

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import accounts as acc_db
from .. import config as cfg
from ..args import tokenize
from ..backend import resolve_backend_url
from ..reply import send_text
from ..runtime import get_manager
from ..version import OverwatchStatsVersion

sv_ow_admin = SV("ow管理", pm=1, priority=3)

_NO_MANAGER = "❌ 部署子系统未初始化，请重启 GsCore 后再试"

# 帮助里列出的动作顺序：部署排第一，其余按运维习惯
BACKEND_ACTIONS: tuple[tuple[str, str], ...] = (
    ("部署", "克隆代码、建虚拟环境、装依赖并启动（首次几分钟）"),
    ("状态", "查看后端与账号池状态"),
    ("更新", "拉取最新代码并重启"),
    ("停止", "停止后端进程"),
    ("重启", "重启后端进程"),
    ("日志", "看后端运行日志"),
    ("部署日志", "看部署过程日志"),
    ("连通", "探测后端是否可达"),
    ("同步", "把数据库里的个人账号同步进后端账号池"),
)

# 动作别名 → 规范名，容错中文说法与英文简写
_ACTION_ALIASES: dict[str, str] = {
    "部署": "部署",
    "安装": "部署",
    "install": "部署",
    "deploy": "部署",
    "状态": "状态",
    "status": "状态",
    "更新": "更新",
    "update": "更新",
    "停止": "停止",
    "stop": "停止",
    "重启": "重启",
    "restart": "重启",
    "日志": "日志",
    "logs": "日志",
    "部署日志": "部署日志",
    "连通": "连通",
    "ping": "连通",
    "检查": "连通",
    "同步": "同步",
    "sync": "同步",
    "账号同步": "同步",
}


async def _usage(bot: Bot, ev: Event) -> None:
    lines = ["🛠 后端运维：ow后端 <动作>"]
    lines += [f"  {name:<6}{desc}" for name, desc in BACKEND_ACTIONS]
    lines.append("")
    lines.append("例如：ow后端 部署 / ow后端 状态 / ow后端 日志")
    await send_text(bot, ev, "\n".join(lines))


def _dashen_line(stats: acc_db.AccountStats) -> str:
    """「大神账号」那行：**只数真正登录过大神的人**。

    只绑战网的用户不算大神账号（他们会走「战网绑定」那行），否则面板上会出现
    「已登录 N 人」，而 N 里一半人连大神都没扫过。
    """
    if not stats.dashen_logged:
        return "还没有人登录（用户发 ow扫码 即可，一人一条）"
    if stats.dashen_ready:
        return f"已登录 {stats.dashen_logged} 人，其中 {stats.dashen_ready} 个凭据可用"
    return f"已登录 {stats.dashen_logged} 人，但都缺 token（赛季总结还查不了）"


def _bnet_line(stats: acc_db.AccountStats) -> str:
    """「战网绑定」那行：绑了几个战网、其中几个已经能查赛季。

    措辞与「大神账号：已登录 N 人」对齐——上面是**已登录**，这里是**已绑定**。
    """
    if not stats.bnet_bound:
        return "还没有人绑定（用户发 ow绑定 昵称#12345）"
    return f"已绑定 {stats.bnet_bound} 个，其中 {stats.dashen_ready} 个能查赛季"


async def _do_deploy(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    await send_text(bot, ev, "⏳ 开始安装后端：克隆代码 → 建虚拟环境 → 装依赖 → 启动，需要几分钟，完成后会再回复你")
    result = await manager.deploy()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


async def _do_status(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    status = await manager.get_status()
    stats = await acc_db.account_stats()
    lines = [
        "🛠 后端状态",
        f"• 模式：{'一键托管' if status.mode == 'auto' else '连接已有后端'}",
        f"• 状态：{manager._ui_state_for_runtime(keep_failure=True)}",
        # 显示**可访问**地址：backend_host 可能是 0.0.0.0（监听用），浏览器打不开
        f"• 地址：{resolve_backend_url()}",
        f"• 进程：{'运行中' if status.process_alive else '未运行'}"
        + (f"（pid {status.process_pid}）" if status.process_pid else ""),
        f"• 后端版本：{status.git_commit}（插件 v{OverwatchStatsVersion}）",
        f"• 固定版本：{manager.repo_ref or '未固定（跟随上游默认分支，不推荐）'}",
        f"• 大神账号：{_dashen_line(stats)}",
        f"• 战网绑定：{_bnet_line(stats)}",
    ]
    if status.last_error:
        lines.append(f"• 最近错误：{status.last_error}")
    await send_text(bot, ev, "\n".join(lines))


async def _do_update(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    await send_text(bot, ev, "⏳ 正在拉取后端更新并重启…")
    result = await manager.update()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


async def _do_stop(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    result = await manager.stop()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


async def _do_restart(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    await send_text(bot, ev, "⏳ 正在重启后端…")
    result = await manager.restart()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


async def _redacted_log_text(lines: list[str], empty: str) -> str:
    """把日志行拼成一段可直接发到群里的文本，并抹掉已知凭据。

    后端 stdout 原样转发是实打实的外泄面：自托管后端的 config.py 里写着全实例
    明文 token，上游打印一次配置，凭据就进了群。脱敏放在这里（唯一的转发出口），
    而不是让每个读日志的地方各记一遍。
    """
    from ..pool import known_secrets
    from ..redact import redact_text

    if not lines:
        return empty
    return redact_text("\n".join(lines), await known_secrets())


async def _do_log(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    text = await _redacted_log_text(manager.get_backend_logs(30), "（还没有后端日志）")
    await send_text(bot, ev, f"📄 最近后端日志\n{text}")


async def _do_deploy_log(bot: Bot, ev: Event) -> None:
    manager = get_manager()
    if manager is None:
        await send_text(bot, ev, _NO_MANAGER)
        return
    text = await _redacted_log_text(manager.get_logs(30), "（还没有部署日志）")
    await send_text(bot, ev, f"📄 最近部署日志\n{text}")


async def _do_ping(bot: Bot, ev: Event) -> None:
    from ..backend import health_check, resolve_backend_url

    base = resolve_backend_url()
    ok = await health_check()
    await send_text(bot, ev, f"{'✅ 后端可达' if ok else '❌ 后端不可达'}：{base}")


async def _do_sync(bot: Bot, ev: Event) -> None:
    """把数据库里的个人凭据重新物化进后端账号池（查别人时用得上）。"""
    from ..pool import sync_backend_pool

    await send_text(bot, ev, "⏳ 正在把数据库里的账号同步到后端账号池…")
    summary = await sync_backend_pool(restart_when_empty=True, reason="手动同步")
    await send_text(bot, ev, f"✅ {summary}")


_BACKEND_HANDLERS: dict[str, Callable[[Bot, Event], Awaitable[None]]] = {
    "部署": _do_deploy,
    "状态": _do_status,
    "更新": _do_update,
    "停止": _do_stop,
    "重启": _do_restart,
    "日志": _do_log,
    "部署日志": _do_deploy_log,
    "连通": _do_ping,
    "同步": _do_sync,
}


@sv_ow_admin.on_command("后端", block=True)
async def ow_backend(bot: Bot, ev: Event):
    """``ow后端 <动作>``：一条指令覆盖全部后端运维动作。"""
    tokens = tokenize(ev.text)
    if not tokens:
        await _usage(bot, ev)
        return
    # 老写法 ow后端部署日志 会把「部署日志」整段塞进 ev.text，正好是一个动作名
    action = _ACTION_ALIASES.get(tokens[0])
    if action is None:
        await send_text(bot, ev, f"❌ 不认识的动作「{tokens[0]}」\n发「ow后端」看全部动作")
        return
    await _BACKEND_HANDLERS[action](bot, ev)


@sv_ow_admin.on_command("维护", block=True)
async def ow_maintenance(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    if not tokens:
        state = "开启" if bool(cfg.get_config("maintenance_lock")) else "关闭"
        await send_text(bot, ev, f"当前维护模式：{state}\n用法：ow维护 开 / 关")
        return
    want = tokens[0] in ("开", "开启", "on", "true", "1")
    cfg.CONFIG.set_config("maintenance_lock", want)
    await send_text(bot, ev, f"✅ 维护模式已{'开启' if want else '关闭'}")


@sv_ow_admin.on_command("封禁", block=True)
async def ow_ban(bot: Bot, ev: Event):
    """不带参数 = 看黑名单（省掉一条独立指令），带参数 = 封禁。"""
    from .. import violation

    tokens = tokenize(ev.text)
    if not tokens:
        items = violation.list_bans()
        if not items:
            await send_text(bot, ev, "当前没有生效中的封禁")
            return
        lines = ["⛔ 生效中的封禁"] + [f"• {user} → {cmd}" for user, cmd in items[:30]]
        await send_text(bot, ev, "\n".join(lines))
        return
    if len(tokens) < 2:
        await send_text(bot, ev, "❌ 用法：ow封禁 <用户ID> <指令名>\n如：ow封禁 10086 单局")
        return
    user_id, command = tokens[0], tokens[1]
    violation.ban_user(user_id, command)
    await send_text(bot, ev, f"⛔ 已禁用用户 {user_id} 的【{command}】（12 小时）")


@sv_ow_admin.on_command("解封", block=True)
async def ow_unban(bot: Bot, ev: Event):
    from .. import violation

    tokens = tokenize(ev.text)
    if len(tokens) < 2:
        await send_text(bot, ev, "❌ 用法：ow解封 <用户ID> <指令名>")
        return
    user_id, command = tokens[0], tokens[1]
    if violation.unban_user(user_id, command):
        await send_text(bot, ev, f"✅ 已解封用户 {user_id} 的【{command}】")
    else:
        await send_text(bot, ev, f"ℹ️ 用户 {user_id} 的【{command}】当前未被封禁")
