"""管理指令：部署、状态、日志、维护模式、后端运维。

GsCore 的权限模型是 ``user_pm``（0 = 主人，数字越大权限越低），
这里把 SV 的 ``pm`` 设为 1：只有 pm <= 1 的管理员能用。
"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .. import accounts as acc_db
from .. import config as cfg
from ..args import tokenize
from ..reply import send_text
from ..runtime import get_manager

sv_ow_admin = SV("ow管理", pm=1, priority=3)


def _manager_or_error():
    manager = get_manager()
    if manager is None:
        return None
    return manager


@sv_ow_admin.on_fullmatch("后端部署", block=True)
async def ow_deploy(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化，请重启 GsCore 后再试")
        return
    await send_text(bot, ev, "⏳ 开始安装后端：克隆代码 → 建虚拟环境 → 装依赖 → 启动，需要几分钟，完成后会再回复你")
    result = await manager.deploy()
    icon = "✅" if result.success else "❌"
    await send_text(bot, ev, f"{icon} {result.message}")


async def _dashen_state() -> str:
    """按数据库里的个人凭据汇总，避免用户看到「已配置」却查不出数据。"""
    total, ready = await acc_db.stats()
    if ready:
        return f"已登录 {total} 人，其中 {ready} 个凭据可用"
    if total:
        return f"已登录 {total} 人，但都缺 token（赛季总结还查不了）"
    return "还没有人登录（用户发 ow扫码 即可，一人一条）"


@sv_ow_admin.on_fullmatch("后端状态", block=True)
async def ow_status(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    status = await manager.get_status()
    lines = [
        "🛠 后端状态",
        f"• 模式：{'一键托管' if status.mode == 'auto' else '连接已有后端'}",
        f"• 状态：{manager._ui_state_for_runtime(keep_failure=True)}",
        f"• 地址：http://{status.backend_host}:{status.backend_port}/api/v2",
        f"• 进程：{'运行中' if status.process_alive else '未运行'}"
        + (f"（pid {status.process_pid}）" if status.process_pid else ""),
        f"• 版本：{status.git_commit}",
        "• 大神账号：" + await _dashen_state(),
    ]
    if status.last_error:
        lines.append(f"• 最近错误：{status.last_error}")
    await send_text(bot, ev, "\n".join(lines))


@sv_ow_admin.on_fullmatch("后端更新", block=True)
async def ow_update(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    await send_text(bot, ev, "⏳ 正在拉取后端更新并重启…")
    result = await manager.update()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


@sv_ow_admin.on_fullmatch("后端停止", block=True)
async def ow_stop(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    result = await manager.stop()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


@sv_ow_admin.on_fullmatch("后端重启", block=True)
async def ow_restart(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    await send_text(bot, ev, "⏳ 正在重启后端…")
    result = await manager.restart()
    await send_text(bot, ev, ("✅ " if result.success else "❌ ") + result.message)


@sv_ow_admin.on_fullmatch("后端部署日志", block=True)
async def ow_deploy_log(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    lines = manager.get_logs(30)
    text = "\n".join(lines) if lines else "（还没有部署日志）"
    await send_text(bot, ev, f"📄 最近部署日志\n{text}")


@sv_ow_admin.on_fullmatch("后端日志", block=True)
async def ow_backend_log(bot: Bot, ev: Event):
    manager = _manager_or_error()
    if manager is None:
        await send_text(bot, ev, "❌ 部署子系统未初始化")
        return
    lines = manager.get_backend_logs(30)
    text = "\n".join(lines) if lines else "（还没有后端日志）"
    await send_text(bot, ev, f"📄 最近后端日志\n{text}")


@sv_ow_admin.on_command("维护", block=True)
async def ow_maintenance(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    if not tokens:
        state = "开启" if bool(cfg.get_config("maintenance_lock")) else "关闭"
        await send_text(bot, ev, f"当前维护模式：{state}\n用法：ow管理 维护 开 / 关")
        return
    want = tokens[0] in ("开", "开启", "on", "true", "1")
    cfg.CONFIG.set_config("maintenance_lock", want)
    await send_text(bot, ev, f"✅ 维护模式已{'开启' if want else '关闭'}")


@sv_ow_admin.on_command("封禁", block=True)
async def ow_ban(bot: Bot, ev: Event):
    from .. import violation

    tokens = tokenize(ev.text)
    if len(tokens) < 2:
        await send_text(bot, ev, "❌ 用法：ow封禁 <用户ID> <指令名>\n如：ow封禁 123456789 单局")
        return
    user_id, command = tokens[0], tokens[1]
    bans = violation._load()
    bans[f"{user_id}|{command}"] = int(__import__("time").time())
    violation._save(bans)
    await send_text(bot, ev, f"⛔ 已禁用用户 {user_id} 的【{command}】（12 小时）")


@sv_ow_admin.on_command("解封", block=True)
async def ow_unban(bot: Bot, ev: Event):
    from .. import violation

    tokens = tokenize(ev.text)
    if len(tokens) < 2:
        await send_text(bot, ev, "❌ 用法：ow解封 <用户ID> <指令名>")
        return
    key = f"{tokens[0]}|{tokens[1]}"
    bans = violation._load()
    if key in bans:
        bans.pop(key)
        violation._save(bans)
        await send_text(bot, ev, f"✅ 已解封用户 {tokens[0]} 的【{tokens[1]}】")
    else:
        await send_text(bot, ev, f"ℹ️ 用户 {tokens[0]} 的【{tokens[1]}】当前未被封禁")


@sv_ow_admin.on_fullmatch("黑名单", block=True)
async def ow_ban_list(bot: Bot, ev: Event):
    from .. import violation

    items = violation.list_bans()
    if not items:
        await send_text(bot, ev, "当前没有生效中的封禁")
        return
    lines = ["⛔ 生效中的封禁"] + [f"• {user} → {cmd}" for user, cmd in items[:30]]
    await send_text(bot, ev, "\n".join(lines))


@sv_ow_admin.on_fullmatch("后端连通", block=True)
async def ow_ping(bot: Bot, ev: Event):
    from ..backend import health_check, resolve_backend_url

    base = resolve_backend_url()
    ok = await health_check()
    await send_text(bot, ev, f"{'✅ 后端可达' if ok else '❌ 后端不可达'}：{base}")


@sv_ow_admin.on_fullmatch("账号同步", block=True)
async def ow_sync_accounts(bot: Bot, ev: Event):
    """把数据库里的个人凭据重新物化进后端账号池（查别人时用得上）。"""
    from ..pool import sync_backend_pool

    await send_text(bot, ev, "⏳ 正在把数据库里的账号同步到后端账号池…")
    summary = await sync_backend_pool(restart_when_empty=True, reason="手动同步")
    await send_text(bot, ev, f"✅ {summary}")


@sv_ow_admin.on_fullmatch("管理帮助", block=True)
async def ow_admin_help(bot: Bot, ev: Event):
    await send_text(
        bot,
        ev,
        """🛠 管理指令
ow后端部署      安装并启动后端（首次会跑几分钟）
ow后端状态      查看后端与账号状态
ow后端更新      拉取最新代码并重启
ow后端停止 / ow后端重启
ow后端部署日志 / ow后端日志
ow后端连通      探测后端是否可达
ow账号同步      把数据库里的个人账号同步进后端账号池
ow维护 开|关    临时关闭普通用户查询
ow封禁 / ow解封 <用户ID> <指令名>
ow黑名单        查看生效中的封禁
""",
    )
