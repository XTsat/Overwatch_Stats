"""把数据库里的个人凭据物化成后端账号池。

**为什么需要这一层**：Overstats 后端的 ``DASHEN_ACCOUNTS`` 只在进程启动时从
``config/config.py`` 读一次（见其后端 ``config/loader.py``），没有任何热更新入口。
而按战网 ID 查别人时，后端必须拿池里某个账号去把战网 ID 解析成对方的
customerToken——所以池里至少要有一个有效账号。

策略（尽量不打断服务）：

1. 登录成功后立刻把凭据写进后端 ``config.py``（纯落盘，成本为零、不影响在跑的进程）；
2. **只有当后端现在还用着占位账号**（一个真实账号都没有）时才重启一次让它立刻生效；
3. 其余情况等下一次 ``ow后端重启`` / ``ow后端更新`` 自然生效；
4. **池里少了凭据**（退登 / 删号 / 解绑，或换号登录把旧 token 顶掉）必须立刻重启：
   后端只在启动时读一次账号池，不重启那条旧 token 还会被拿去查别人。

这样既不会因为一次登录就重启后端，也能保证第一个登录的人让整条链路立刻可用。

**撤权是另一条路**：退登 / 删号 / 解绑只删数据库是不够的——后端进程启动时读一次
配置后就不再碰它，撤掉的 token 会继续留在共享池里被用来查别人。所以撤权必须
「重写 ``config.py`` + 重启进程」，见 :func:`revoke_backend_credentials`。
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

from gsuid_core.logger import logger

from . import accounts
from . import config as cfg
from .deploy import config_writer
from .runtime import get_manager

# 同一时刻只允许一次物化，避免并发登录把 config.py 写乱。
# 惰性创建：模块导入时可能还没有事件循环，且不同循环复用同一把锁会报错。
_lock: "asyncio.Lock | None" = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock
# 后台任务的强引用（否则可能被 GC 回收，重启就永远不发生）
_background: set["asyncio.Task[None]"] = set()


def _config_file(backend_dir: Path) -> Path:
    return Path(backend_dir) / "config" / "config.py"


def _has_real_accounts(backend_dir: Path) -> bool:
    """后端当前写的配置里是否有真实账号（占位账号不算）。"""
    path = _config_file(backend_dir)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return config_writer.PLACEHOLDER_ACCOUNT["token"] not in text


async def sync_backend_pool(*, restart_when_empty: bool = True, reason: str = "") -> str:
    """把数据库凭据写进后端账号池，返回一句可直接展示的摘要。

    外部后端（填了「后端地址」）不归插件管，直接跳过。
    """
    if not cfg.is_self_hosted():
        return "已配置外部后端，账号池由该后端自己维护，跳过同步"
    manager = get_manager()
    if manager is None:
        return "部署子系统未初始化，跳过同步"
    backend_dir = manager.backend_dir
    if not (backend_dir / "run.py").exists():
        return "后端尚未部署，跳过同步"

    async with _get_lock():
        was_empty = not _has_real_accounts(backend_dir)
        before_tokens = _config_tokens(backend_dir)
        pool_rows = await accounts.pool_accounts()
        ok, msg = config_writer.write_config(backend_dir, await manager.backend_config())
        if not ok:
            logger.error(f"[OverwatchStats] 账号池写入后端配置失败({reason}): {msg}")
            manager.note_warning(f"账号池写入后端配置失败：{msg}")
            return f"写入后端配置失败：{msg}"
        if not pool_rows:
            return "库里还没有可用账号，后端继续用占位账号运行"
        # 池里**少了**凭据（换号登录把旧 token 顶掉、管理员手动同步）也必须重启：
        # 后端只在启动时读一次账号池，不重启的话那条旧 token 还会被拿去查别人。
        dropped = before_tokens - {str(row.get("token") or "") for row in pool_rows}
        if (was_empty and restart_when_empty) or dropped:
            why = "此前没有真实账号" if was_empty else f"撤下了 {len(dropped)} 条凭据"
            logger.info(f"[OverwatchStats] 账号池变化需要重启({reason}/{why})")
            result = await manager.restart()
            if result.success:
                return f"账号池已写入并重启后端（{len(pool_rows)} 个账号）"
            logger.warning(f"[OverwatchStats] 账号池写入成功但重启失败: {result.message}")
            manager.note_warning(f"账号池已写入，但重启后端失败：{result.message}")
            return f"账号池已写入，但重启后端失败：{result.message}"
        logger.info(f"[OverwatchStats] 账号池已更新({reason})，{len(pool_rows)} 个账号，下次重启生效")
        return f"账号池已更新（{len(pool_rows)} 个账号），下次重启后端生效"


# 退登 / 删号 / 解绑成功后附在回复末尾的那句（指令层与文案共用一份）
REVOKE_TAIL = "（已从共享账号池撤下，正在重启后端使其失效）"


def _config_text(backend_dir: Path) -> str:
    """读后端当前生效的那份 ``config.py``；读不到当成空串（等同「池里没有」）。"""
    try:
        return _config_file(backend_dir).read_text(encoding="utf-8")
    except OSError:
        return ""


def _config_tokens(backend_dir: Path) -> set[str]:
    """取出后端 ``config.py`` 里 ``DASHEN_ACCOUNTS`` 的 token 集合；取不到返回空集。

    用 ``ast`` 而不是正则：这份文件是生成的 Python，含中文注释与其它表达式，
    正则会把注释里的示例 token 也算进来。
    """
    text = _config_text(backend_dir)
    if not text:
        return set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(getattr(target, "id", "") == "DASHEN_ACCOUNTS" for target in node.targets):
            continue
        try:
            parsed = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            return set()
        if not isinstance(parsed, list):
            return set()
        return {str(item.get("token") or "").strip() for item in parsed if isinstance(item, dict)} - {""}
    return set()


async def revoke_backend_credentials(tokens: list[str], *, reason: str = "") -> str:
    """把已撤权的凭据从后端账号池剔除，并重启让在跑的进程放手。

    后端只在进程启动时读一次 ``config/config.py``，所以「只删数据库」等于没撤权：
    已退登的明文 token 仍留在共享池里被继续用来查别人。这里先落盘（成本为零），
    确认配置里确实还写着这些 token 时才重启一次——没写过的就不用白重启。

    Returns:
        一句可直接展示的摘要；外部后端 / 未部署 / 没给 token 时返回空串（无需处理）。
    """
    if not cfg.is_self_hosted():
        return ""
    manager = get_manager()
    if manager is None:
        return ""
    backend_dir = Path(manager.backend_dir)
    if not (backend_dir / "run.py").exists():
        return ""
    wanted = [token for token in (str(item or "").strip() for item in tokens) if token]
    if not wanted:
        return ""

    async with _get_lock():
        in_use = [token for token in wanted if token in _config_tokens(backend_dir)]
        ok, msg = config_writer.write_config(backend_dir, await manager.backend_config())
        if not ok:
            logger.error(f"[OverwatchStats] 撤权写后端配置失败({reason}): {msg}")
            manager.note_warning(f"撤权写后端配置失败：{msg}")
            return f"写入后端配置失败：{msg}"
        if not in_use:
            logger.info(f"[OverwatchStats] 账号池里本来就没有这些凭据({reason})，不重启后端")
            return "共享账号池里已经没有该凭据，无需重启后端"
        logger.info(f"[OverwatchStats] 已撤权的凭据仍在账号池里({reason})，重启后端使其失效")
        result = await manager.restart()
        if result.success:
            return "已从共享账号池剔除该凭据并重启后端"
        logger.warning(f"[OverwatchStats] 撤权已写盘但重启失败: {result.message}")
        # 用户已经收到「正在重启使其失效」，这里必须留下可查的记录，否则只躺在日志里
        manager.note_warning(f"撤权后重启后端失败：{result.message}")
        return f"已从共享账号池剔除该凭据，但重启后端失败：{result.message}"


async def _guarded_revoke(tokens: list[str], *, reason: str = "") -> None:
    try:
        summary = await revoke_backend_credentials(tokens, reason=reason)
        if summary:
            logger.info(f"[OverwatchStats] 账号池撤权: {summary}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常抛到没人接的地方
        logger.warning(f"[OverwatchStats] 账号池撤权异常: {exc}")


def schedule_pool_revoke(tokens: list[str], *, reason: str = "") -> bool:
    """后台撤权（重启要几秒到几十秒，不能卡着退登的回复）。

    先确认这几条 token 确实还写在后端配置里，否则不排任务、调用方也不用给用户
    「正在重启」的提示（本来就没这东西在用）。

    Returns:
        是否真的排了一个撤权任务。
    """
    if not cfg.is_self_hosted():
        return False
    manager = get_manager()
    if manager is None:
        return False
    backend_dir = Path(manager.backend_dir)
    if not (backend_dir / "run.py").exists():
        return False
    wanted = [str(token).strip() for token in tokens if str(token or "").strip()]
    if not wanted:
        return False
    text = _config_text(backend_dir)
    if not any(token in text for token in wanted):
        logger.info(f"[OverwatchStats] 账号池里本来就没有这些凭据({reason})，不上报撤权")
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # 没有事件循环（理论上不会发生）就直接跳过
        return False
    task = loop.create_task(_guarded_revoke(wanted, reason=reason))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return True


async def cancel_background_tasks() -> int:
    """取消进行中的账号池后台任务（同步 / 撤权），返回取消数量。

    热重载与停机时必须先收：这些任务手里攥着**旧的** DeployManager，
    在新实例起来之后再写一次 ``config.py``、再重启一次进程，
    就会变成「两次重启 + 状态互相覆盖」。由 ``runtime.cleanup_manager()`` 调用。
    """
    tasks = [task for task in _background if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info(f"[OverwatchStats] 已取消 {len(tasks)} 个账号池后台任务")
    return len(tasks)


def _repo_url_secrets() -> list[str]:
    """仓库地址里若内嵌了 ``user:token@``，把整条 URL 与 userinfo 段都算凭据。

    git 报错常把整条 URL 打出来（``fatal: unable to access 'https://user:xxx@host/repo'``），
    值替换只认「我们知道的字符串」，所以这里把两种形态都收进来。
    """
    raw = str(cfg.get_config("backend_repo_url") or "").strip()
    if "://" not in raw or "@" not in raw.split("://", 1)[1].split("/", 1)[0]:
        return []
    userinfo = raw.split("://", 1)[1].split("@", 1)[0]
    return [raw, userinfo] if userinfo else [raw]


async def known_secrets() -> list[str]:
    """当前实例里不该外发的明文值，供转发日志前脱敏用。

    收三类：

    1. **池里现有**的大神 token（现取现用，不读部署管理器的配置快照，
       否则刚登录写入的会漏）；
    2. **后端 ``config.py`` 里此刻还写着**的 token——撤权刚写完盘、进程还没重启的那个窗口里，
       这些值已经不在库里了，但仍在文件里、也可能仍印在旧日志里；
    3. 赛事接口 Key，以及仓库地址里内嵌的 ``user:token@``。

    仍覆盖不到的：**已撤权且已从 config.py 移除**的历史 token——日志里若还留着它，
    值是认不出来的（见 agent-docs/backend.md 的已知残留说明）。
    """
    values = [str(row.get("token") or "").strip() for row in await accounts.pool_accounts()]
    manager = get_manager()
    if manager is not None:
        try:
            values.extend(_config_tokens(Path(manager.backend_dir)))
        except Exception as exc:  # noqa: BLE001 - 脱敏拿不到额外值也不该打断转发
            logger.debug(f"[OverwatchStats] 读取后端配置里的 token 失败: {exc}")
    values.append(str(cfg.get_config("ow_esports_api_key") or "").strip())
    values.extend(_repo_url_secrets())
    return [value for value in values if value]


def schedule_pool_sync(*, reason: str = "") -> None:
    """后台物化账号池：登录链路里调用，不阻塞用户。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # 没有事件循环（理论上不会发生）就直接跳过
        return
    task = loop.create_task(_guarded_sync(reason=reason))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _guarded_sync(*, reason: str = "") -> None:
    try:
        summary = await sync_backend_pool(reason=reason)
        logger.info(f"[OverwatchStats] 账号池同步: {summary}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常抛到没人接的地方
        logger.warning(f"[OverwatchStats] 账号池同步异常: {exc}")


async def persist_login(
    user_id: str,
    bot_id: str,
    role_id: int,
    token: str = "",
    note: str = "",
) -> accounts.LoginSave:
    """登录成功的统一落库入口：写个人凭据（自动挂到当前战网）+ 后台物化账号池。

    四条登录链路（群里扫码 / 网页扫码 / 手机号密码 / 控制台粘贴）都走这里，
    避免每处各写一遍「存库 + 同步池」。
    """
    try:
        saved = await accounts.save_credential(user_id, bot_id, role_id, token, note)
    except Exception as exc:  # noqa: BLE001 - 写库失败要让调用方知道
        logger.error(f"[OverwatchStats] 写入大神凭据失败: {exc}")
        raise
    logger.info(
        f"[OverwatchStats] 大神凭据已{'新增' if saved.created else '更新'}: "
        f"role_id={role_id} 有token={bool(token)} 挂到={'有' if saved.paired else '未绑战的账号'}"
    )
    schedule_pool_sync(reason="登录成功")
    return saved
