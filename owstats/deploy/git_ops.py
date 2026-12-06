"""Git 操作封装：检测可用性、clone、pull、stash、获取 commit hash。

使用 asyncio.create_subprocess_exec 异步执行 git 命令，不阻塞事件循环。

**加速复用 GsCore**：插件不再自带一套 GitHub 代理配置。克隆/拉取失败且判定为
网络错误时，直接调 GsCore 的 ``build_mirror_url`` 按「Git镜像源」配置重写地址重试；
GsCore 没配镜像时退回内置的两个公共加速前缀。
"""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

from gsuid_core.logger import logger

# Windows 下 subprocess 需要避免控制台窗口弹出
_CREATIONFLAGS = 0x08000000 if sys.platform == "win32" else 0

# GsCore 没配镜像时的兜底加速前缀（按优先级排列）
DEFAULT_PROXY_PRIMARY = "https://gh.llkk.cc/"
DEFAULT_PROXY_FALLBACK = "https://gh-proxy.com/"

# 网络错误关键词：出现这些关键词时判定为需要使用加速重试
_NETWORK_ERROR_PATTERNS = [
    r"RPC failed",
    r"HTTP/2 stream",
    r"early EOF",
    r"fatal: the remote end hung up unexpectedly",
    r"fetch-pack: unexpected disconnect",
    r"fatal: early EOF",
    r"fatal: index-pack failed",
    r"Connection timed out",
    r"Connection reset by peer",
    r"Could not resolve host",
    r"SSL_ERROR",
    r"gnutls_handshake",
    r"Connection was reset",
    r"Protocol error",
    r"transfer closed with outstanding read data remaining",
]


def _is_network_error(stderr: str) -> bool:
    """判断 git stderr 是否包含网络相关错误。

    RPC 失败、HTTP/2 流错误、early EOF 等通常由网络不稳定或 GFW 干扰导致，
    通过加速代理重试可以解决。
    """
    if not stderr:
        return False
    stderr_lower = stderr.lower()
    for pattern in _NETWORK_ERROR_PATTERNS:
        if re.search(pattern, stderr, re.IGNORECASE):
            return True
    # 额外检查：退出码非零且 stderr 包含 "fatal" + 网络相关词
    if "fatal" in stderr_lower and any(
        kw in stderr_lower for kw in ("network", "connection", "timeout", "reset", "eof", "hung up")
    ):
        return True
    return False


def _apply_proxy(repo_url: str, proxy_base: str) -> str:
    """把 GitHub URL 转成加速前缀形式（``<前缀><原 URL>``）。"""
    proxy_base = proxy_base.rstrip("/") + "/"
    if repo_url.startswith(proxy_base):
        return repo_url
    return f"{proxy_base}{repo_url}"


def core_mirror_prefixes() -> list[str]:
    """读 GsCore「Git镜像源」配置，返回可用作反代前缀的地址列表。

    只取「反代前缀」形态（形如 ``https://ghproxy.mihomo.me/``）：镜像源
    （gitcode/cnb）是扁平镜像，只对官方插件有效，这里不适用。
    GsCore 没配或读不到时返回空列表，由调用方决定是否用兜底前缀。
    """
    try:
        from gsuid_core.utils.plugins_config.gs_config import core_plugins_config
    except ImportError:
        return []
    try:
        mirror = str(core_plugins_config.get_config("GitMirror").data or "").strip()
    except Exception as exc:  # noqa: BLE001 - 老版本 GsCore 可能没有这项
        logger.debug(f"[OverwatchStats][部署] 读取 GsCore Git镜像源失败: {exc}")
        return []
    if not mirror or not mirror.startswith(("http://", "https://")):
        return []
    # 镜像源（gitcode/cnb）是扁平镜像，不做前缀拼接
    if "gscore-mirror" in mirror:
        return []
    return [mirror]


def _proxy_candidates() -> list[str]:
    """按优先级返回加速前缀：GsCore 镜像 > 内置主/备。"""
    prefixes = core_mirror_prefixes()
    for item in (DEFAULT_PROXY_PRIMARY, DEFAULT_PROXY_FALLBACK):
        if item not in prefixes:
            prefixes.append(item)
    return prefixes


async def _run_git(args: list[str], cwd: str | Path | None = None, timeout: float = 120.0) -> tuple[int, str, str]:
    """执行 git 命令并返回 (returncode, stdout, stderr)。

    Args:
        args: git 子命令参数列表，如 ["--version"] 或 ["clone", url, target]
        cwd: 工作目录
        timeout: 超时秒数
    """
    cmd = ["git", *args]
    logger.debug(f"[OverwatchStats][部署] git: {' '.join(cmd)} (cwd={cwd})")
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_CREATIONFLAGS,
        )
    except FileNotFoundError:
        return 127, "", "git not found"

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", "git command timed out"

    stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
    return proc.returncode if proc.returncode is not None else 1, stdout, stderr


async def check_git_available() -> bool:
    """检测系统是否安装了 git。"""
    rc, _, _ = await _run_git(["--version"], timeout=10.0)
    return rc == 0


# 仓库地址白名单：只允许 https://。scp 形式（git@host:repo）、file://、ext::
# 以及任何以 "-" 开头的字符串都可能变成 git 的选项注入或本地路径读取。
_REPO_URL_RE = re.compile(r"^https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+$")
# tag / branch / commit：只允许安全字符，且不能以 "-" 开头（防选项注入）
_REF_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,99}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")


def sanitize_repo_url(repo_url: str) -> str | None:
    """校验仓库地址；不合法返回 ``None``。

    只接受 https://：http 明文、ssh、本地路径都会被当成潜在注入入口。
    """
    url = (repo_url or "").strip()
    if not url or url.startswith("-") or not _REPO_URL_RE.match(url):
        return None
    return url


def sanitize_ref(ref: str) -> str | None:
    """校验 tag / 分支 / 提交号；不合法返回 ``None``，空串表示「跟随默认分支」。"""
    value = (ref or "").strip()
    if not value:
        return ""
    if value.startswith("-") or not _REF_RE.match(value):
        return None
    return value


def _clone_args(url: str, target: Path, ref: str) -> list[str]:
    """构造 clone 参数：``--`` 之后的都当位置参数，杜绝 URL/路径被当成选项。"""
    args = ["clone", "--depth", "1"]
    if ref and not _COMMIT_RE.match(ref):
        # 分支 / tag 可以直接 --branch；提交号走 clone 后再 fetch
        args += ["--branch", ref]
    args += ["--", url, str(target)]
    return args


async def _checkout_commit(target: Path, ref: str) -> tuple[bool, str]:
    """把工作区切到指定提交。

    浅克隆拿不到历史，需要按 hash 补取。不同服务端对「浅取任意 commit」的放行
    不一样，所以分三级降级：浅取 → 完整取 → 补全浅克隆后再取。
    任何一级成功即可，全部失败才报错。
    """
    rc, _, stderr = await _run_git(["fetch", "--depth", "1", "origin", ref], cwd=target, timeout=300.0)
    if rc != 0:
        logger.debug(f"[OverwatchStats][部署] 浅取提交 {ref} 失败，改为完整取: {stderr[:120]}")
        rc, _, stderr = await _run_git(["fetch", "origin", ref], cwd=target, timeout=600.0)
    if rc != 0:
        logger.debug(f"[OverwatchStats][部署] 完整取提交 {ref} 失败，尝试补全浅克隆: {stderr[:120]}")
        await _run_git(["fetch", "--unshallow", "origin"], cwd=target, timeout=900.0)
        rc, _, stderr = await _run_git(["fetch", "origin", ref], cwd=target, timeout=600.0)
    if rc != 0:
        return False, f"拉取指定提交 {ref} 失败: {stderr[:200]}"
    rc, _, stderr = await _run_git(["checkout", "--detach", "FETCH_HEAD"], cwd=target, timeout=120.0)
    if rc != 0:
        return False, f"切换到提交 {ref} 失败: {stderr[:200]}"
    return True, ""


async def checkout_ref(repo_dir: str | Path, ref: str) -> tuple[bool, str]:
    """把已克隆的仓库切到指定 tag / 分支 / 提交（用于锁定已审计版本）。"""
    pinned = sanitize_ref(ref)
    if pinned is None:
        return False, "后端代码版本不合法：只允许字母、数字与 . _ / -"
    if not pinned:
        return False, "没有配置要切换的版本"
    target = Path(repo_dir)
    if _COMMIT_RE.match(pinned):
        ok, message = await _checkout_commit(target, pinned)
        return (True, f"已切换到提交 {pinned}") if ok else (False, message)
    rc, _, stderr = await _run_git(["fetch", "--depth", "1", "origin", pinned], cwd=target, timeout=300.0)
    if rc != 0:
        return False, f"拉取版本 {pinned} 失败: {stderr[:200]}"
    rc, _, stderr = await _run_git(["checkout", "--force", "FETCH_HEAD"], cwd=target, timeout=120.0)
    if rc != 0:
        return False, f"切换到版本 {pinned} 失败: {stderr[:200]}"
    return True, f"已切换到版本 {pinned}"


async def clone(repo_url: str, target_dir: str | Path, ref: str = "") -> tuple[bool, str]:
    """克隆仓库到目标目录；网络错误时按 GsCore 镜像 / 内置加速重试。

    Args:
        repo_url: 仓库地址，**必须是 https://**（其余形式一律拒绝）。
        target_dir: 目标目录。
        ref: 要锁定的 tag / 分支 / 提交号；空串表示跟随默认分支。
            ``ow后端 部署`` 默认使用配置里的「后端代码版本」，用于锁定已审计版本，
            避免上游被篡改后装进宿主机。

    Returns:
        (success, message) — message 中包含加速启用信息（若使用了加速）
    """
    url = sanitize_repo_url(repo_url)
    if url is None:
        return False, "仓库地址不合法：只允许 https:// 开头的地址（不接受 ssh / 本地路径 / 以 - 开头的字符串）"
    pinned = sanitize_ref(ref)
    if pinned is None:
        return False, "后端代码版本不合法：只允许字母、数字与 . _ / -"

    target = Path(target_dir)
    if target.exists() and any(target.iterdir()):
        return False, f"目标目录已存在且非空: {target}"

    target.parent.mkdir(parents=True, exist_ok=True)
    args = _clone_args(url, target, pinned)

    rc, stdout, stderr = await _run_git(args, timeout=600.0)
    if rc == 0:
        if pinned and _COMMIT_RE.match(pinned):
            ok, message = await _checkout_commit(target, pinned)
            if not ok:
                return False, message
        suffix = f" @ {pinned}" if pinned else "（未锁定版本，跟随默认分支）"
        return True, f"克隆成功: {url}{suffix}"

    if rc == 127:
        return False, "未检测到 git 命令，请先安装 git 并确保在 PATH 中可用。"

    if not _is_network_error(stderr or stdout):
        return False, stderr or stdout or f"git clone 失败，退出码 {rc}"

    # 网络错误：按 GsCore 镜像 → 内置主/备 依次重试
    import shutil

    logger.info("[OverwatchStats][部署] 检测到网络错误，改用加速前缀重试")
    messages = ["⚠️ 直接克隆失败（网络错误），已启用加速重试。", f"   原始错误: {(stderr or stdout)[:200]}"]
    for i, prefix in enumerate(_proxy_candidates(), start=1):
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        proxy_url = _apply_proxy(url, prefix)
        label = prefix.rstrip("/")
        messages.append(f"   [{i}] 尝试加速: {label}")
        rc, stdout, stderr = await _run_git(_clone_args(proxy_url, target, pinned), timeout=600.0)
        if rc == 0:
            if pinned and _COMMIT_RE.match(pinned):
                ok, message = await _checkout_commit(target, pinned)
                if not ok:
                    messages.append(f"   ❌ {message}")
                    continue
            messages.append(f"   ✅ 加速克隆成功: {label}")
            return True, "\n".join(messages)
        messages.append(f"   ❌ 加速 {label} 失败: {(stderr or stdout)[:150]}")

    messages.append("   所有加速均失败，请检查网络。")
    return False, "\n".join(messages)


async def pull(repo_dir: str | Path) -> tuple[bool, str]:
    """拉取远程仓库最新更新；网络错误时按 GsCore 镜像 / 内置加速重试。"""
    rc, stdout, stderr = await _run_git(["pull", "--ff-only"], cwd=repo_dir, timeout=300.0)
    if rc == 0:
        return True, stdout or "已是最新"

    if rc == 127:
        return False, "未检测到 git 命令。"
    if not _is_network_error(stderr or stdout):
        return False, stderr or stdout or f"git pull 失败，退出码 {rc}"

    remote_url = await get_remote_url(repo_dir)
    if not remote_url or "github.com" not in remote_url:
        return False, stderr or stdout or f"git pull 失败，退出码 {rc}"

    messages = ["⚠️ 直接拉取失败（网络错误），已启用加速重试。"]
    for prefix in _proxy_candidates():
        proxy_url = _apply_proxy(remote_url, prefix)
        label = prefix.rstrip("/")
        await _run_git(["remote", "set-url", "origin", proxy_url], cwd=repo_dir, timeout=15.0)
        rc, stdout, stderr = await _run_git(["pull", "--ff-only"], cwd=repo_dir, timeout=300.0)
        await _run_git(["remote", "set-url", "origin", remote_url], cwd=repo_dir, timeout=15.0)
        if rc == 0:
            messages.append(f"   ✅ 加速拉取成功: {label}")
            return True, "\n".join(messages) + f"\n{stdout or '已是最新'}"
        messages.append(f"   ❌ 加速 {label} 失败: {(stderr or stdout)[:150]}")

    return False, "\n".join(messages)


async def fetch_and_reset(
    repo_dir: str | Path,
    remote: str = "origin",
    branch: str = "main",
) -> tuple[bool, str]:
    """强制拉取并重置到远程分支（用于更新流程，丢弃本地提交但保留未跟踪文件）。"""
    rc, _, stderr = await _run_git(["fetch", remote, branch], cwd=repo_dir, timeout=300.0)
    if rc != 0 and _is_network_error(stderr):
        remote_url = await get_remote_url(repo_dir)
        if remote_url and "github.com" in remote_url:
            for prefix in _proxy_candidates():
                proxy_url = _apply_proxy(remote_url, prefix)
                await _run_git(["remote", "set-url", "origin", proxy_url], cwd=repo_dir, timeout=15.0)
                rc, _, stderr = await _run_git(["fetch", remote, branch], cwd=repo_dir, timeout=300.0)
                await _run_git(["remote", "set-url", "origin", remote_url], cwd=repo_dir, timeout=15.0)
                if rc == 0:
                    break

    if rc != 0:
        return False, stderr or "git fetch 失败"

    rc, stdout, stderr = await _run_git(["reset", "--hard", f"{remote}/{branch}"], cwd=repo_dir, timeout=60.0)
    if rc != 0:
        return False, stderr or "git reset 失败"
    return True, stdout or "已重置到远程最新"


async def get_commit_hash(repo_dir: str | Path) -> str:
    """获取当前 HEAD 的 commit hash（短）。失败返回 "unknown"。"""
    rc, stdout, _ = await _run_git(["rev-parse", "--short", "HEAD"], cwd=repo_dir, timeout=15.0)
    if rc == 0 and stdout:
        return stdout
    return "unknown"


async def is_inside_repo(repo_dir: str | Path) -> bool:
    """判断目录是否是一个 git 仓库。"""
    rc, _, _ = await _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_dir, timeout=10.0)
    return rc == 0


async def remote_head(repo_url: str, ref: str = "main") -> str:
    """读取上游某个 ref 当前指向的 commit（完整 hash）；查不到返回空串。

    只用来「提示有没有新版本」，不参与安装决策，所以失败一律当「不知道」处理。
    """
    url = sanitize_repo_url(repo_url)
    if url is None:
        return ""
    rc, stdout, _ = await _run_git(["ls-remote", url, ref], timeout=30.0)
    if rc != 0 or not stdout.strip():
        return ""
    head = stdout.split()[0].strip()
    return head if _COMMIT_RE.match(head) else ""


async def get_remote_url(repo_dir: str | Path) -> str:
    """获取 origin 远程地址。失败返回空字符串。"""
    rc, stdout, _ = await _run_git(["config", "--get", "remote.origin.url"], cwd=repo_dir, timeout=10.0)
    if rc == 0:
        return stdout.strip()
    return ""
