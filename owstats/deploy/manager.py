"""部署管理器：编排 Overstats 后端一键部署全流程。

整合 git_ops / venv_ops / config_writer / process_runner，提供
deploy / start / stop / restart / update / status 等高层接口，
供 main.py 调用。所有逻辑独立于 main.py。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from gsuid_core.logger import logger

from ..const import DEFAULT_BACKEND_REPO
from . import config_writer, git_ops, process_runner, uninstaller, venv_ops

# 长得像 commit 的值（7~40 位十六进制）：用来决定要不要先解析成 commit 再比版本
_COMMIT_LIKE = re.compile(r"^[0-9a-f]{7,40}$")

# 部署状态常量
STATE_IDLE = "idle"                # 未部署
STATE_DEPLOYING = "deploying"      # 部署中
STATE_RUNNING = "running"          # 后端运行中
STATE_STOPPED = "stopped"          # 已手动停止
STATE_FAILED = "failed"            # 部署或运行失败

# 配置页「后端状态」字段的展示文案：AstrBot 配置页没有按钮与只读文本控件，
# 「立即下载」只能做成一次性 bool 开关、结果只能写进插件自己维护的字符串字段。
UI_STATE_UNDEPLOYED = "未部署"
UI_STATE_STOPPED = "已停止"
UI_STATE_DEPLOYING = "部署中…"
UI_STATE_READY = "已就绪"
UI_STATE_READY_NO_ACCOUNT = "已就绪（还没有人登录大神账号）"
UI_STATE_FAILED_PREFIX = "部署失败："
_UI_STATE_REASON_MAX = 120

# AstrBot 默认 PyPI 镜像源
_DEFAULT_PYPI_INDEX = "https://mirrors.aliyun.com/pypi/simple/"

def _load_state_payload(data_dir: Path) -> dict:
    """读取上次部署结果文件（``backend_state.json``），读不到返回空字典。"""
    try:
        raw = (data_dir / "backend_state.json").read_text(encoding="utf-8")
        payload = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _load_state_hint(data_dir: Path) -> str:
    """读取上次部署结果（后端状态文案），读不到返回空串。"""
    return str(_load_state_payload(data_dir).get("ui_state") or "")


def _config_value(config: Any, key: str, default: Any) -> Any:
    """读一项 GsCore 模型配置的实际值。

    命中的键返回 ``GsConfig``（值在 ``.data`` 里），缺键会按默认值造一个同类对象；
    两种形态都要能取值，这里统一用 ``getattr(..., "data", default)``。
    """
    return getattr(config.get_config(key, default), "data", default)


def read_core_ai_credentials() -> dict[str, str]:
    """从 GsCore 的 AI 配置里取一套 OpenAI 兼容凭据。

    GsCore 把模型凭据放在 ``data/ai_core/<provider>/<name>.json``，
    这里只认 openai 那一套（后端 Overstats 走 OpenAI 兼容协议）。
    取不到就返回空字典，由调用方决定是否保留用户手填的自定义接口。

    **键名照 GsCore 的模型配置模板写**（``base_url`` / ``api_key`` / ``model_name``）：
    写成 OpenAI SDK 那套 ``openai_api_base`` 会永远读不到值（``get_config`` 直接按
    缺键返回默认值），表现为「开了共享凭据也没有锐评」而且日志里只有一句 debug。
    """
    try:
        from gsuid_core.ai_core.configs.provider_config_manager import (
            get_provider_config,
            list_available_provider_configs,
        )
    except ImportError:
        logger.debug("[OverwatchStats] 当前 GsCore 没有 AI 模块，跳过模型凭据解析")
        return {}
    try:
        names = list_available_provider_configs("openai")
    except Exception as e:  # noqa: BLE001 - AI 模块可选，失败即降级
        logger.debug(f"[OverwatchStats] 读取 GsCore 模型列表失败: {e}")
        return {}
    for name in names:
        try:
            conf = get_provider_config("openai", name)
            api_base = str(_config_value(conf, "base_url", "") or "").strip()
            keys = _config_value(conf, "api_key", []) or []
            model = str(_config_value(conf, "model_name", "") or "").strip()
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[OverwatchStats] 读取模型 {name} 配置失败: {e}")
            continue
        api_key = str(keys[0]).strip() if keys else ""
        if api_base and api_key and model:
            return {
                "analysis_base_url": api_base,
                "analysis_api_key": api_key,
                "analysis_model": model,
            }
    return {}


# 读取文件尾部时单次最多读取的字节数（避免大日志文件整体载入内存）
_TAIL_READ_BYTES = 256 * 1024


def _clip_reason(text: str, limit: int = _UI_STATE_REASON_MAX) -> str:
    """把失败原因压成一行短文案，塞进配置页的「后端状态」字段。

    完整原因仍在日志里；配置页一行字段只放得下这么多，换行会把输入框撑开。
    """
    compact = " ".join(str(text).split())
    return compact if len(compact) <= limit else compact[:limit] + "…"


def _read_tail_lines(path: Path, lines: int) -> list[str]:
    """从文件末尾读取最后 N 行。

    Args:
        path: 文件路径
        lines: 行数，<=0 表示返回可见范围内的全部行

    Returns:
        行列表（最旧在前），文件不存在或读取失败时返回空列表。
    """
    try:
        if not path.is_file():
            return []
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            read_size = min(size, _TAIL_READ_BYTES)
            f.seek(size - read_size)
            data = f.read(read_size)
    except OSError as e:
        logger.debug(f"[OverwatchStats] 读取日志文件失败 {path}: {e}")
        return []

    text = data.decode("utf-8", errors="replace")
    result = text.splitlines()
    if read_size < size and result:
        # 从字节中间截断，首行可能不完整，丢弃
        result = result[1:]
    if lines <= 0:
        return result
    return result[-lines:]


@dataclass
class DeployResult:
    """部署/更新操作的结果。"""
    success: bool
    message: str
    logs: list[str] = field(default_factory=list)
    elapsed: float = 0.0


@dataclass
class DeployStatus:
    """当前部署状态快照。"""
    state: str = STATE_IDLE
    mode: str = "manual"
    backend_dir: str = ""
    venv_dir: str = ""
    backend_port: int = 18081
    backend_host: str = "127.0.0.1"
    git_commit: str = "unknown"
    process_alive: bool = False
    process_pid: Optional[int] = None
    last_deploy_time: float = 0.0
    last_error: str = ""


class DeployManager:
    """Overstats 后端部署管理器。

    负责编排 git clone / venv 创建 / 依赖安装 / 配置生成 / 子进程启动 全流程，
    并提供生命周期管理与状态查询接口。
    """

    # KV 存储 key：持久化部署状态
    _KV_STATE_KEY = "overstats_deploy_state"

    def __init__(
        self,
        data_dir: str | Path,
        config: Mapping[str, object],
    ):
        """
        Args:
            data_dir: 插件数据目录（data/OverwatchStats/）
            config: 插件配置快照（叶子 key → 值）。运行中需要最新值时
                调用 ``refresh_config()`` 重新取一次。
        """
        self._data_dir = Path(data_dir)
        self._config: dict = dict(config)
        # 回写配置与部署共用事件循环，单独一把锁避免两次回写互相覆盖
        self._config_write_lock = asyncio.Lock()
        # 上次部署结果（跨进程保留，供状态命令与网页读取）
        self._ui_state = _load_state_hint(self._data_dir)
        # 是否收到过显式「一键安装」请求（由命令 / 网页按钮设置）
        self._install_requested = False

        # 部署目录：data/plugin_data/<插件标识>/overstats_backend/
        self._backend_dir = self._data_dir / "overstats_backend"
        self._venv_dir = self._data_dir / "overstats_backend_venv"
        self._requirements_file = self._backend_dir / "requirements.txt"

        # 持久化日志文件路径：data/plugin_data/<插件标识>/overstats_backend.log
        self._log_file = self._data_dir / "overstats_backend.log"

        # 子进程运行器（内存缓冲 300 行 + 持久化文件 300 行）
        self._runner = process_runner.ProcessRunner(
            max_log_lines=300,
            log_file_path=self._log_file,
            max_file_log_lines=300,
        )

        # 运行时状态（内存）
        self._state: str = STATE_IDLE
        self._last_deploy_time: float = 0.0
        self._last_error: str = ""
        self._git_commit: str = "unknown"
        self._deploy_lock = asyncio.Lock()
        self._auto_started = False

    # ------------------------------------------------------------------ #
    # 配置访问
    # ------------------------------------------------------------------ #

    @property
    def mode(self) -> str:
        """当前部署模式，由「后端地址」是否留空推导，不再单独设开关。

        - 留空 → ``auto``：插件自己装、自己跑、自己重启；
        - 填了 → ``manual``：只按那个地址发请求，后端由用户自己维护。

        这样配置页少一个「模式」下拉框：想自托管就别填，想连现成的就填，
        不会出现「模式选 auto 但又填了地址」这种自相矛盾的组合。
        """
        return "manual" if str(self._config.get("overstats_api_url", "") or "").strip() else "auto"

    @property
    def is_auto_mode(self) -> bool:
        return self.mode == "auto"

    @property
    def backend_host(self) -> str:
        return str(self._config.get("backend_host", "127.0.0.1") or "127.0.0.1")

    @property
    def backend_port(self) -> int:
        try:
            return int(self._config.get("backend_port", 18081) or 18081)
        except (TypeError, ValueError):
            return 18081

    @property
    def backend_dir(self) -> Path:
        return self._backend_dir

    @property
    def repo_url(self) -> str:
        return str(self._config.get("backend_repo_url", DEFAULT_BACKEND_REPO) or DEFAULT_BACKEND_REPO)

    @property
    def repo_ref(self) -> str:
        """要锁定的后端版本（tag / 分支 / commit）。空串表示跟随默认分支。"""
        return str(self._config.get("backend_repo_ref", "") or "").strip()

    @property
    def has_dashen_accounts(self) -> bool:
        """账号池里是否有真实可用的凭据（占位账号不算）。

        注意：读的是最近一次 ``refresh_accounts()`` 的快照。
        """
        return config_writer.has_valid_accounts(self._config)

    @property
    def is_backend_ready(self) -> bool:
        """auto 模式下后端是否已安装并正在运行（轻量检查，不发起 git/HTTP）。"""
        return (
            (self._backend_dir / "run.py").exists()
            and venv_ops.exists(self._venv_dir)
            and self._runner.is_alive
        )

    # ------------------------------------------------------------------ #
    # 配置页回写（一次性开关 + 状态字段）
    # ------------------------------------------------------------------ #

    def _is_deployed(self) -> bool:
        """后端代码与虚拟环境是否都已就位（不检查进程）。"""
        return (self._backend_dir / "run.py").exists() and venv_ops.exists(self._venv_dir)

    @property
    def is_deployed(self) -> bool:
        """代码与虚拟环境是否就位（不看进程）：只差启动时用它决定「起」还是「装」。"""
        return self._is_deployed()

    @property
    def ui_state(self) -> str:
        """给用户看的状态文案（含上次失败原因），``owstats/autodeploy.py`` 也读它。"""
        return self._ui_state_for_runtime(keep_failure=True)

    def last_failure(self) -> tuple[str, float]:
        """上次安装失败的原因与落盘时间；没失败过返回 ``("", 0.0)``。

        读的是 ``backend_state.json``：进程重启 / 插件热重载后仍然有效，
        按需自动安装据此判断「刚失败过，先别急着再跑一遍几分钟的安装」。
        """
        payload = _load_state_payload(self._data_dir)
        ui_state = str(payload.get("ui_state") or "")
        if not ui_state.startswith(UI_STATE_FAILED_PREFIX):
            return "", 0.0
        try:
            failed_at = float(payload.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            failed_at = 0.0
        return ui_state[len(UI_STATE_FAILED_PREFIX):], failed_at

    def _auto_follow_values(self) -> dict[str, object]:
        """按「自动跟随」开关算出当前生效的赛季与赛事年份。

        开关关闭时返回配置里现有的值；资源还没下载好时同样原样返回。
        """
        return {
            "dashen_current_season": config_writer.resolve_effective_season(self._backend_dir, self._config),
            "dashen_dts": config_writer.resolve_effective_dts(self._backend_dir, self._config),
        }

    def refresh_config(self, config: Mapping[str, object]) -> None:
        """用最新的插件配置刷新内部快照（配置改了但进程没重启时用）。"""
        self._config = dict(config)

    def _ui_state_for_runtime(self, *, keep_failure: bool) -> str:
        """按运行状态推出给用户看的后端状态文案。"""
        if self._state == STATE_FAILED and self._last_error:
            return UI_STATE_FAILED_PREFIX + _clip_reason(self._last_error)
        if self._state == STATE_DEPLOYING:
            return UI_STATE_DEPLOYING
        if self.is_backend_ready:
            if not config_writer.has_valid_accounts(self._config):
                return UI_STATE_READY_NO_ACCOUNT
            return UI_STATE_READY
        if self._is_deployed():
            return UI_STATE_STOPPED
        if keep_failure and self._ui_state.startswith(UI_STATE_FAILED_PREFIX):
            return self._ui_state
        return UI_STATE_UNDEPLOYED

    def _persist_state(self) -> None:
        """把状态与最后错误写进数据目录，重启后还能看到上一次的结果。"""
        try:
            path = self._data_dir / "backend_state.json"
            payload = {
                "state": self._state,
                "ui_state": self._ui_state_for_runtime(keep_failure=True),
                "last_error": self._last_error,
                "updated_at": time.time(),
            }
            tmp = path.with_name(f"{path.name}.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError as e:
            logger.debug(f"[OverwatchStats] 状态落盘失败: {e}")

    def resolve_base_url(self) -> str:
        """根据部署模式返回插件应使用的 base_url。

        - auto 模式：指向本地托管的后端
        - manual 模式：使用用户配置的 overstats_api_url
        """
        if self.is_auto_mode:
            return f"http://{self.backend_host}:{self.backend_port}/api/v2"
        return str(self._config.get("overstats_api_url", "http://127.0.0.1:18080/api/v2"))

    def _get_pypi_index(self) -> str:
        """获取 PyPI 镜像源地址（插件配置项，留空用内置默认）。"""
        return str(self._config.get("pip_index_url", "") or "").strip() or _DEFAULT_PYPI_INDEX

    def _get_pip_extra_args(self) -> str:
        """获取额外的 pip 参数（插件配置项，可留空）。"""
        return str(self._config.get("pip_extra_args", "") or "").strip()

    def _resolve_analysis_credentials(self) -> dict:
        """把 GsCore 已配置的模型解析成后端需要的接口地址 / Key / 模型名。

        AI 锐评**只**用 GsCore 的模型配置，插件不再提供自定义接口三元组：
        同一份凭据让用户抄两遍没有意义，而且插件侧留一套就等于多一份泄漏面。
        GsCore 没配模型时返回空字典，后端会退化成不带锐评出图。

        **默认不共享**：读取 GsCore 的 api_key 并明文写进另一个子项目的
        config.py 属于跨项目凭据外泄，必须由管理员显式打开
        「共享 GsCore 模型凭据」才会生效。
        """
        if not bool(self._config.get("share_core_ai_credentials")):
            logger.info("[OverwatchStats] 未开启「共享 GsCore 模型凭据」，AI 锐评不启用")
            return {}
        credentials = read_core_ai_credentials()
        if not credentials:
            logger.info("[OverwatchStats] 没有可用的 GsCore 模型配置，AI 锐评不启用")
            return {}
        logger.info(
            f"[OverwatchStats] AI 锐评使用 GsCore 模型 {credentials.get('analysis_model')}"
        )
        return credentials

    async def refresh_accounts(self) -> list[dict]:
        """从数据库物化一份账号池快照，塞进内部 config 的 ``dashen_accounts``。

        账号已从配置页搬进数据库（一人一条），所以凡是「有没有可用账号」的判断
        都必须先刷新一次，否则会一直拿着启动时的空列表。
        """
        from .. import accounts

        try:
            pool = await accounts.pool_accounts()
        except Exception as exc:  # noqa: BLE001 - 汇总失败不该让部署流程崩
            logger.warning(f"[OverwatchStats] 汇总大神账号失败: {exc}")
            # 只能是 pool：写 accounts 会在下一行抛 UnboundLocalError（局部变量未赋值）
            pool = []
        self._config["dashen_accounts"] = pool
        return pool

    async def backend_config(self) -> dict:
        """生成写入后端用的配置：账号池来自数据库，AI 锐评三元组来自 GsCore。"""
        config = dict(self._config)
        config["dashen_accounts"] = await self.refresh_accounts()
        credentials = self._resolve_analysis_credentials()
        if credentials:
            config.update(credentials)
        return config

    # ------------------------------------------------------------------ #
    # 状态查询
    # ------------------------------------------------------------------ #

    async def upstream_hint(self, pinned: str = "") -> str:
        """上游是否比当前固定的版本更新；不更新或查不到时返回空串。

        Args:
            pinned: 本次实际生效的版本（commit / tag）。空串表示跟随默认分支，
                此时没有「比它更新」的概念，只提示现在没锁版本。
        """
        if not pinned:
            return "⚠️ 未固定后端版本，跟随上游默认分支，上游改动会直接生效"
        head = await git_ops.remote_head(self.repo_url)
        if not head:
            return ""
        current = pinned
        if not _COMMIT_LIKE.match(pinned):
            # 填的是 tag / 分支：先把它解析成 commit 再比，否则永远判成「有新版本」
            resolved = await git_ops.remote_head(self.repo_url, pinned)
            if not resolved:
                return ""
            current = resolved
        if head[: len(current)] != current[: len(head)]:
            return (
                f"ℹ️ 上游已有新版本 {head[:7]}（当前固定 {pinned[:12]}）。"
                f"想升级就把「后端代码版本」改成 {head[:7]} 再执行 ow后端 更新"
            )
        return ""

    async def get_status(self) -> DeployStatus:
        """获取当前部署状态快照。"""
        await self.refresh_accounts()
        # 顺手把状态同步到配置页字段：管理员/面板查状态时，页面上的「后端状态」
        # 不会停在上一轮加载的旧值（值没变时不落盘）。
        # 尝试获取最新 commit hash
        commit = self._git_commit
        if self._backend_dir.exists() and (self._backend_dir / ".git").exists():
            try:
                commit = await git_ops.get_commit_hash(self._backend_dir)
                self._git_commit = commit
            except Exception:
                pass

        return DeployStatus(
            state=self._state,
            mode=self.mode,
            backend_dir=str(self._backend_dir) if self._backend_dir.exists() else "",
            venv_dir=str(self._venv_dir) if venv_ops.exists(self._venv_dir) else "",
            backend_port=self.backend_port,
            backend_host=self.backend_host,
            git_commit=commit,
            process_alive=self._runner.is_alive,
            process_pid=self._runner._process.pid if (self._runner._process and self._runner._process.returncode is None) else None,
            last_deploy_time=self._last_deploy_time,
            last_error=self._last_error,
        )

    def get_logs(self, lines: int = 50) -> list[str]:
        """获取最近的后端运行日志（内存缓冲）。"""
        return self._runner.get_recent_logs(lines)

    def get_backend_logs(self, lines: int = 10) -> list[str]:
        """从持久化日志文件中获取最新的 N 行后端日志。

        与 get_logs 不同，此方法读取专用日志文件，
        日志跨后端重启保留，容量上限 300 条。
        """
        return self._runner.get_file_logs(lines)

    @property
    def log_file_path(self) -> Path:
        """持久化日志文件路径。"""
        return self._log_file

    @property
    def extra_log_file_path(self) -> Optional[Path]:
        """配置项 backend_log_extra_file 指定的额外日志文件路径。

        未配置时返回 None；相对路径按后端代码目录解析。
        """
        raw = str(self._config.get("backend_log_extra_file", "") or "").strip()
        if not raw:
            return None
        try:
            path = Path(raw).expanduser()
        except (OSError, ValueError):
            return None
        if not path.is_absolute():
            path = self._backend_dir / path
        return path

    def get_extra_log_lines(self, lines: int = 10) -> list[str]:
        """读取配置项指定日志文件的最后 N 行。

        未配置或文件不可读时返回空列表。
        """
        path = self.extra_log_file_path
        if path is None:
            return []
        return _read_tail_lines(path, lines)

    def _set_state(self, state: str, error: str = "") -> None:
        self._state = state
        if error:
            self._last_error = error
        elif state in (STATE_RUNNING, STATE_IDLE):
            self._last_error = ""
        self._ui_state = self._ui_state_for_runtime(keep_failure=bool(error))
        self._persist_state()

    # ------------------------------------------------------------------ #
    # 全流程部署
    # ------------------------------------------------------------------ #

    async def deploy(self) -> DeployResult:
        """执行完整部署流程：git clone/pull → venv → install → config → start → health check。

        Returns:
            DeployResult
        """
        start_time = time.time()
        async with self._deploy_lock:
            self._set_state(STATE_DEPLOYING)
            logs: list[str] = []
            await self.refresh_accounts()

            try:
                # 1. 校验账号配置（缺账号不阻止部署：后端会先用占位账号启动，
                #    查询时再提示去填；这样用户可以先装环境、后补账号）
                ok, msg = config_writer.validate_accounts(self._config)
                if ok:
                    logs.append(f"[1/6] 账号校验: {msg}")
                else:
                    logs.append(f"[1/6] 账号校验: {msg}（先部署，填好账号后 /ow后端重启 生效）")

                # 2. 检测 git
                git_ok = await git_ops.check_git_available()
                if not git_ok:
                    msg = "未检测到 git 命令，请先安装 git 并确保在 PATH 中可用。"
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append("[2/6] git 可用性检测: 通过")

                # 3. clone 或 pull
                if self._backend_dir.exists() and (self._backend_dir / ".git").exists():
                    if self.repo_ref:
                        # 配置了固定版本就切到该版本，而不是拉最新——
                        # 上游默认分支随时可能被改动，装进来的必须是审计过的那一版
                        logs.append(f"[3/6] 已锁定后端版本 {self.repo_ref}，切换到该版本...")
                        ok, msg = await git_ops.checkout_ref(self._backend_dir, self.repo_ref)
                        if not ok:
                            self._set_state(STATE_FAILED, msg)
                            return DeployResult(False, f"切换后端版本失败: {msg}", logs, time.time() - start_time)
                        logs.append(f"[3/6] 版本切换: {msg}")
                        self._git_commit = await git_ops.get_commit_hash(self._backend_dir)
                        logs.append(f"[3/6] 当前 commit: {self._git_commit}")
                    else:
                        logs.append("[3/6] 检测到已有后端代码，执行 git pull 更新...")
                        ok, msg = await git_ops.pull(self._backend_dir)
                        if not ok:
                            # pull 失败尝试强制重置
                            logs.append(f"[3/6] git pull 失败: {msg}，尝试强制重置...")
                            ok, msg = await git_ops.fetch_and_reset(self._backend_dir)
                            if not ok:
                                self._set_state(STATE_FAILED, msg)
                                return DeployResult(False, f"代码更新失败: {msg}", logs, time.time() - start_time)
                        logs.append(f"[3/6] 代码更新: {msg}")
                else:
                    logs.append(f"[3/6] 首次部署，正在克隆仓库: {self.repo_url}")
                    if self.repo_ref:
                        logs.append(f"[3/6] 锁定后端版本: {self.repo_ref}")
                    else:
                        logger.warning(
                            "[OverwatchStats][部署] 未配置「后端代码版本」，将安装上游默认分支最新代码；"
                            "建议填一个已审计的 tag / commit 以固定版本"
                        )
                    ok, msg = await git_ops.clone(self.repo_url, self._backend_dir, self.repo_ref)
                    if not ok:
                        self._set_state(STATE_FAILED, msg)
                        return DeployResult(False, msg, logs, time.time() - start_time)
                    logs.append(f"[3/6] 代码克隆: {msg}")

                self._git_commit = await git_ops.get_commit_hash(self._backend_dir)
                logs.append(f"[3/6] 当前 commit: {self._git_commit}")

                # 4. 创建/复用 venv
                logs.append("[4/6] 准备虚拟环境...")
                base_python = str(self._config.get("backend_python", "") or "").strip() or None
                ok, msg = await venv_ops.create(self._venv_dir, base_python)
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append(f"[4/6] 虚拟环境: {msg}")

                # 5. 安装依赖
                logs.append("[5/6] 安装依赖（可能需要 1-3 分钟，请耐心等待）...")
                index_url = self._get_pypi_index()
                extra_args = self._get_pip_extra_args()
                ok, msg = await venv_ops.install_requirements(
                    self._venv_dir,
                    self._requirements_file,
                    index_url=index_url,
                    extra_args=extra_args,
                )
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, f"依赖安装失败: {msg}", logs, time.time() - start_time)
                logs.append(f"[5/6] 依赖安装: {msg}")

                # 6. 生成配置并启动
                logs.append("[6/6] 生成配置文件并启动后端...")
                ok, msg = config_writer.write_config(self._backend_dir, await self.backend_config())
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append(f"[6/6] 配置生成: {msg}")

                # 启动进程
                venv_python = venv_ops.get_venv_python(self._venv_dir)
                ok, msg = await self._runner.start(self._backend_dir, venv_python, self.backend_host, self.backend_port)
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append(f"[6/6] 进程启动: {msg}")

                # 健康检查
                ok, msg = await self._runner.wait_for_health(self.backend_host, self.backend_port, timeout=40.0)
                # 无论健康检查结果如何，把运行日志带上
                logs.extend(self._runner.get_recent_logs(30))
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)

                self._last_deploy_time = time.time()
                self._set_state(STATE_RUNNING)
                logs.append(f"[完成] 部署成功，后端服务已就绪: http://{self.backend_host}:{self.backend_port}")
                hint = await self.upstream_hint(self.repo_ref)
                if hint:
                    logs.append(f"[版本] {hint}")
                return DeployResult(True, (msg + ("\n" + hint if hint else "")), logs, time.time() - start_time)

            except Exception as e:
                err = f"部署过程中发生未预期异常: {e}"
                logger.exception("[OverwatchStats] deploy 异常")
                self._set_state(STATE_FAILED, err)
                logs.append(f"[异常] {err}")
                return DeployResult(False, err, logs, time.time() - start_time)

    # ------------------------------------------------------------------ #
    # 生命周期管理
    # ------------------------------------------------------------------ #

    async def start(self) -> DeployResult:
        """启动已部署的后端（不重新部署）。"""
        start_time = time.time()
        async with self._deploy_lock:
            if self._runner.is_alive:
                return DeployResult(True, "后端进程已在运行", [], 0.0)

            if not (self._backend_dir / "run.py").exists():
                return DeployResult(False, "后端代码未部署，请先执行 /ow后端部署", [], 0.0)

            if not venv_ops.exists(self._venv_dir):
                return DeployResult(False, "虚拟环境未创建，请先执行 /ow后端部署", [], 0.0)

            # 确保配置文件是最新的
            ok, msg = config_writer.write_config(self._backend_dir, await self.backend_config())
            if not ok:
                return DeployResult(False, msg, [], time.time() - start_time)

            venv_python = venv_ops.get_venv_python(self._venv_dir)
            ok, msg = await self._runner.start(self._backend_dir, venv_python, self.backend_host, self.backend_port)
            if not ok:
                self._set_state(STATE_FAILED, msg)
                return DeployResult(False, msg, [], time.time() - start_time)

            ok, msg = await self._runner.wait_for_health(self.backend_host, self.backend_port, timeout=40.0)
            logs = self._runner.get_recent_logs(30)
            if not ok:
                self._set_state(STATE_FAILED, msg)
                return DeployResult(False, msg, logs, time.time() - start_time)

            self._set_state(STATE_RUNNING)
            return DeployResult(True, msg, logs, time.time() - start_time)

    async def stop(self) -> DeployResult:
        """停止后端进程。"""
        ok, msg = await self._runner.stop()
        if ok:
            self._set_state(STATE_STOPPED)
        return DeployResult(ok, msg, [], 0.0)

    async def restart(self) -> DeployResult:
        """重启后端：先停止再启动。"""
        await self.stop()
        await asyncio.sleep(1.0)
        return await self.start()

    async def update(self) -> DeployResult:
        """更新后端：git pull + 重新安装依赖 + 重新生成配置 + 重启。"""
        start_time = time.time()
        async with self._deploy_lock:
            logs: list[str] = []

            if not (self._backend_dir / ".git").exists():
                return DeployResult(False, "后端代码未部署，无法更新，请先执行 /ow后端部署", logs, time.time() - start_time)

            self._set_state(STATE_DEPLOYING)
            try:
                # 1. 停止运行中的进程
                if self._runner.is_alive:
                    logs.append("[1/5] 停止运行中的后端进程...")
                    await self._runner.stop()
                    logs.append("[1/5] 已停止")

                # 2. 切到目标版本
                if self.repo_ref:
                    # 固定版本时**不能** pull：一是 detached HEAD 上 pull 本身会失败，
                    # 二是 pull 会把上游最新代码直接装进来，等于版本锁定形同虚设。
                    # 配置里改了版本才会真的换版本，否则就是重装同一条 commit。
                    logs.append(f"[2/5] 固定版本 {self.repo_ref}，切换到该版本（不跟随上游）...")
                    ok, msg = await git_ops.checkout_ref(self._backend_dir, self.repo_ref)
                    if not ok:
                        self._set_state(STATE_FAILED, msg)
                        return DeployResult(False, f"切换后端版本失败: {msg}", logs, time.time() - start_time)
                else:
                    logs.append("[2/5] 拉取最新代码...")
                    ok, msg = await git_ops.pull(self._backend_dir)
                    if not ok:
                        logs.append(f"[2/5] git pull 失败: {msg}，尝试强制重置...")
                        ok, msg = await git_ops.fetch_and_reset(self._backend_dir)
                        if not ok:
                            self._set_state(STATE_FAILED, msg)
                            return DeployResult(False, f"代码更新失败: {msg}", logs, time.time() - start_time)
                logs.append(f"[2/5] {msg}")

                self._git_commit = await git_ops.get_commit_hash(self._backend_dir)
                logs.append(f"[2/5] 当前 commit: {self._git_commit}")

                # 3. 重新安装依赖（处理依赖变更）
                logs.append("[3/5] 检查并安装依赖...")
                index_url = self._get_pypi_index()
                extra_args = self._get_pip_extra_args()
                ok, msg = await venv_ops.install_requirements(
                    self._venv_dir,
                    self._requirements_file,
                    index_url=index_url,
                    extra_args=extra_args,
                )
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, f"依赖安装失败: {msg}", logs, time.time() - start_time)
                logs.append(f"[3/5] {msg}")

                # 4. 重新生成配置
                logs.append("[4/5] 重新生成配置文件...")
                ok, msg = config_writer.write_config(self._backend_dir, await self.backend_config())
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append(f"[4/5] {msg}")

                # 5. 启动
                logs.append("[5/5] 启动后端...")
                venv_python = venv_ops.get_venv_python(self._venv_dir)
                ok, msg = await self._runner.start(self._backend_dir, venv_python, self.backend_host, self.backend_port)
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)
                logs.append(f"[5/5] {msg}")

                ok, msg = await self._runner.wait_for_health(self.backend_host, self.backend_port, timeout=40.0)
                logs.extend(self._runner.get_recent_logs(30))
                if not ok:
                    self._set_state(STATE_FAILED, msg)
                    return DeployResult(False, msg, logs, time.time() - start_time)

                self._last_deploy_time = time.time()
                self._set_state(STATE_RUNNING)
                logs.append(f"[完成] 更新成功，commit={self._git_commit}")
                hint = await self.upstream_hint(self.repo_ref)
                if hint:
                    logs.append(f"[版本] {hint}")
                return DeployResult(True, (msg + ("\n" + hint if hint else "")), logs, time.time() - start_time)

            except Exception as e:
                err = f"更新过程中发生未预期异常: {e}"
                logger.exception("[OverwatchStats] update 异常")
                self._set_state(STATE_FAILED, err)
                logs.append(f"[异常] {err}")
                return DeployResult(False, err, logs, time.time() - start_time)

    # ------------------------------------------------------------------ #
    # 自动启动 & 清理
    # ------------------------------------------------------------------ #

    async def maybe_auto_start(self) -> None:
        """插件加载时准备后端（自托管模式下才有意义）。

        - 显式「一键安装」请求被触发：跑一次部署，已部署则只启动；
        - 已部署：只启动（秒级），不碰 git / pip；
        - **未部署：这里不装**——首次安装改为「按需触发」，等第一条需要后端的
          指令进来时由 ``owstats/autodeploy.py`` 在后台装。装完插件 Core 不再
          卡在几分钟的 clone/pip 上，用户也能立刻看到「正在安装」的提示。

        仅执行一次；「后端地址」填了（manual）就什么都不做，由用户自己维护后端。
        """
        # 账号池来自数据库：先物化一次，后面「有没有账号」的判断才准
        await self.refresh_accounts()
        if self._auto_started:
            return
        self._auto_started = True

        if not self.is_auto_mode:
            if self._install_requested:
                logger.info("[OverwatchStats] 已填写「后端地址」，不自动安装（后端由你自行维护）")
            return

        if self._install_requested:
            await self._handle_install_request()
            return

        if not self._is_deployed():
            logger.info(
                "[OverwatchStats] 还没部署后端：首条需要后端的指令会自动触发安装"
                "（也可手动执行 ow后端 部署）"
            )
            return

        logger.info("[OverwatchStats] 后端已就绪，自动启动...")
        try:
            result = await self.start()
        except Exception as e:
            logger.warning(f"[OverwatchStats] 自动启动异常: {e}（可手动执行 ow后端 部署）")
            return
        if result.success:
            logger.info(f"[OverwatchStats] 自动启动成功: {result.message}")
        else:
            logger.warning(f"[OverwatchStats] 自动启动失败: {result.message}（可手动执行 ow后端 部署）")

    async def _handle_install_request(self) -> None:
        """执行一次显式「一键安装」请求。

        已就绪只返回；已部署只启动；否则完整部署。没填大神账号也照跑
        （后端用占位账号起来，查询侧再提示补账号）。
        """
        await self.refresh_accounts()
        try:
            if self.is_backend_ready:
                logger.info("[OverwatchStats] 一键安装：后端已在运行，跳过")
                return
            if self._is_deployed():
                logger.info("[OverwatchStats] 一键安装：代码与虚拟环境已就绪，只启动后端")
                result = await self.start()
            else:
                if not config_writer.has_valid_accounts(self._config):
                    logger.warning(
                        "[OverwatchStats] 数据库里还没有可用的大神账号，后端会先用占位账号启动；"
                        "有人发 ow扫码 登录后自动生效"
                    )
                logger.info("[OverwatchStats] 一键安装：开始克隆代码并安装依赖（耗时数分钟）...")
                result = await self.deploy()
            if result.success:
                logger.info(f"[OverwatchStats] 一键安装完成：{result.message}")
            else:
                logger.warning(f"[OverwatchStats] 一键安装失败：{result.message}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[OverwatchStats] 一键安装异常：{e}")

    async def cleanup(self):
        """插件卸载/停用时调用，停止后端进程。"""
        try:
            await self._runner.cleanup()
        except Exception as e:
            logger.warning(f"[OverwatchStats] cleanup 异常: {e}")

    # ------------------------------------------------------------------ #
    # 后端卸载（独立于插件卸载，实现安全隔离）
    # ------------------------------------------------------------------ #

    def get_uninstaller(self) -> uninstaller.BackendUninstaller:
        """获取后端卸载器实例。"""
        return uninstaller.BackendUninstaller(
            backend_dir=self._backend_dir,
            venv_dir=self._venv_dir,
            process_runner=self._runner,
        )

    async def uninstall_backend(
        self,
        delete_code: bool = True,
        delete_venv: bool = True,
        force: bool = False,
    ) -> uninstaller.UninstallResult:
        """卸载后端资源（代码 + venv），与插件卸载逻辑隔离。

        严格按照「停止进程 → 删除文件」顺序，确保数据库安全。
        卸载后重置内部状态。

        Args:
            delete_code: 是否删除后端代码目录（含数据库）
            delete_venv: 是否删除虚拟环境
            force: 是否强制卸载（进程停止失败时仍继续删除文件）
        """
        uni = self.get_uninstaller()
        result = await uni.uninstall(
            delete_code=delete_code,
            delete_venv=delete_venv,
            force=force,
        )

        # 卸载后重置状态
        if result.success or force:
            self._set_state(STATE_IDLE)
            self._git_commit = "unknown"
            self._last_deploy_time = 0.0
            self._auto_started = False
            # 清空日志缓冲
            self._runner.clear_logs()

        return result

    def get_uninstall_preview(self) -> dict:
        """获取卸载预览信息（不实际执行删除）。"""
        return self.get_uninstaller().preview()
