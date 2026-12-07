"""Overstats 配置文件生成器。

Overstats 的 config/config.py 是纯 Python 文件，loader.py 仅对 host/port/stream 等少量字段
支持环境变量覆盖，DASHEN_ACCOUNTS 必须写入文件。因此采用直接生成完整 config.py 的策略：
从 AstrBot 配置读取用户填写的值，程序化生成合法的 Python 配置文件并覆盖写入。

账号来源：数据库里各用户自己的凭据，由 DeployManager 汇总后以 `dashen_accounts`
注入（配置页已不再保存账号）。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from gsuid_core.logger import logger

# 上游后端在启动时就会校验 DASHEN_ACCOUNTS 非空（config/loader.py 的
# _normalize_accounts），空列表直接抛 ValueError、进程起不来。所以「没填账号
# 也能先部署」只能靠这个占位账号让服务先跑起来；它取不到任何数据，真实的
# 查询会在插件侧被拦下并提示去填账号。
PLACEHOLDER_ACCOUNT = {
    "name": "placeholder",
    "role_id": 1,
    "token": "placeholder-fill-in-real-account",
}


# Overstats 默认配置文件的模板（与原项目 config/config.py 保持一致，
# 仅占位值由本生成器动态填充）。
_CONFIG_TEMPLATE = '''from __future__ import annotations

# ======================= Core Service ====================== #
API_HOST = {host!r}
API_PORT = {port}
USE_STREAM_RESPONSE = {use_stream_response}
ENABLE_DATABASE_WRITE = {enable_database_write}

# ======================= Dashen Upstream ====================== #
# Configure at least one account.
DASHEN_ACCOUNTS = {accounts}

DASHEN_DTS = {dts}
DASHEN_SERVER = {server}
DASHEN_ACCOUNT_MAX_REQUESTS_PER_SECOND = {dashen_account_max_rps}
DASHEN_ACCOUNT_RATE_LIMIT_WINDOW_SECONDS = {dashen_rate_limit_window}
DASHEN_CLIENT_TYPE = "60"
DASHEN_ORIGIN = "https://act.ds.163.com"
DASHEN_REFERER = "https://act.ds.163.com/"
DASHEN_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/108.0.0.0 Safari/537.36 "
    "app/df_client dfVersion/100111"
)
DASHEN_ACCOUNT_FAILURE_COOLDOWN_SECONDS = {dashen_failure_cooldown}
DASHEN_MAX_CONCURRENT_REQUESTS = {dashen_max_concurrent}
DASHEN_MAX_ACCEPTED_REQUESTS = max(len(DASHEN_ACCOUNTS) * 4, 1)

# Optional proxy settings.
DASHEN_INTERNATIONAL_PROXY = {dashen_proxy!r}
DASHEN_NETEASE_PROXIES = [
    None,
]

# OW esports PandaScore API key.
OW_ESPORTS_API_KEY = {ow_esports_api_key!r}

# Optional external OW guess asset pack root.
OW_GUESS_ASSET_ROOT = {ow_guess_asset_root!r}

# ======================= Dashen Season ====================== #
DASHEN_CURRENT_SEASON = {dashen_current_season}
DASHEN_HISTORY_START_SEASON = {dashen_history_start_season}

# ======================= OW Hero Leaderboard ====================== #
OW_HERO_LEADERBOARD_CN_SEASON = {ow_hero_leaderboard_cn_season}

# ======================= Match Analysis ====================== #
# 凭据来自 GsCore 已配置的模型（openai 兼容那一套），插件不再单独存一份。
ANALYSIS_BASE_URL = {analysis_base_url!r}
ANALYSIS_API_KEY = {analysis_api_key!r}
ANALYSIS_PROXY = {analysis_proxy!r}

ANALYSIS_OPENAI_MODEL = {analysis_model!r}

ANALYSIS_PERSONA_PROMPT = {persona_prompt!r}
'''


def _collect_accounts(config: dict) -> list[dict]:
    """取后端账号池：由部署管理器从数据库物化后注入到 ``dashen_accounts``。

    账号不再来自配置页（那里已删除该项），而是每个用户各自登录后存进数据库，
    由 ``DeployManager.backend_config()`` 汇总成这个形状传进来。
    这里只做去重与有效性过滤，不碰存储。
    """
    raw = config.get("dashen_accounts", []) or []
    accounts: list[dict] = []
    seen: set[int] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        # 兼容可重复组读回来的 {字段: GsConfig} 形态（历史数据/手工调用时可能出现）
        plain = {k: getattr(v, "data", v) for k, v in item.items()}
        try:
            role_id = int(plain.get("role_id", 0))
        except (TypeError, ValueError):
            role_id = 0
        token = str(plain.get("token") or "").strip()
        if role_id <= 0 or not token or role_id in seen:
            continue
        seen.add(role_id)
        accounts.append(
            {
                "name": str(plain.get("name") or f"ow{role_id}"),
                "role_id": role_id,
                "token": token,
            }
        )
    return accounts


def _format_accounts(accounts: list[dict] | None) -> str:
    """将 template_list 形式的大神账号配置格式化为 Python 列表字面量。

    每个账号含 name/role_id/token。role_id 必须为正整数，token 必须非空。
    一个有效账号都没有时写占位账号，让上游后端能先启动（见 PLACEHOLDER_ACCOUNT）。
    """
    lines = ["["]
    used_names: set[str] = set()
    for acc in accounts or []:
        if not isinstance(acc, dict):
            continue
        name = str(acc.get("name") or "account").strip() or "account"
        try:
            role_id = int(acc.get("role_id", 0))
        except (TypeError, ValueError):
            role_id = 0
        token = str(acc.get("token") or "").strip()
        if not token or role_id <= 0:
            # 跳过无效账号
            logger.warning(f"[OverwatchStats][部署] 跳过无效账号配置: name={name}")
            continue
        # 后端启动时会拒绝重名账号（config/loader.py 抛 ValueError、进程直接退出），
        # 而备注是用户自己填的、迁移来的旧记录常常整批同名，这里统一补成唯一名字。
        if name in used_names:
            suffix = f"-{role_id}"
            name = f"{name[: max(1, 32 - len(suffix))]}{suffix}"
        used_names.add(name)
        # 用 repr 确保安全转义
        lines.append(f"    {{'name': {name!r}, 'role_id': {role_id}, 'token': {token!r}}},")

    if len(lines) == 1:
        logger.info("[OverwatchStats][部署] 未配置大神账号，后端先用占位账号启动（查询会提示去填账号）")
        lines.append(
            f"    {{'name': {PLACEHOLDER_ACCOUNT['name']!r}, "
            f"'role_id': {PLACEHOLDER_ACCOUNT['role_id']}, "
            f"'token': {PLACEHOLDER_ACCOUNT['token']!r}}},"
        )
    lines.append("]")
    return "\n".join(lines)


def _as_bool(value: object, default: bool = False) -> bool:
    """容错解析 bool（配置文件可能被手改成 "true"/"false"）。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if value is None:
        return default
    return bool(value)


def _season_entries(backend_dir: str | Path) -> dict[int, dict]:
    """汇总后端 query_tool 资源里的赛季条目：{赛季号: 条目}。

    来源是 `res/query_tool.json`（Git 管理）与 `res/query_tool.runtime.json`
    （运行时从网易远程拉取的缓存）。两处可能不同步，运行时缓存里的条目覆盖静态的。
    """
    entries: dict[int, dict] = {}
    for name in ("res/query_tool.json", "res/query_tool.runtime.json"):
        path = Path(backend_dir) / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for key, value in (data.get("seasonList") or {}).items():
            try:
                season = int(str(key))
            except (TypeError, ValueError):
                continue
            if season > 0:
                entries[season] = value if isinstance(value, dict) else {}
    return entries


def resolve_latest_season(backend_dir: str | Path) -> int | None:
    """解析最新的赛季编号。

    先看 `seasonList` 的键，再看 `AIEvaluateConfig[].seasonIdList`（两个字段都出现新赛季
    的情况都有），取最大值；读不到时返回 None，由调用方回退。
    """
    season_ids = set(_season_entries(backend_dir))

    for name in ("res/query_tool.json", "res/query_tool.runtime.json"):
        path = Path(backend_dir) / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for item in data.get("AIEvaluateConfig") or []:
            if not isinstance(item, dict):
                continue
            for raw in item.get("seasonIdList") or []:
                try:
                    season = int(str(raw))
                except (TypeError, ValueError):
                    continue
                if season > 0:
                    season_ids.add(season)

    return max(season_ids) if season_ids else None


def resolve_latest_season_year(backend_dir: str | Path) -> int | None:
    """从最新赛季的条目里推出「赛事年份」（DTS）。

    赛季条目的 `desc` 形如 `Y2026S1`，`startTime` 形如 `2026.4.15`，两条路取一条：
    先认 `desc` 里的四位年份，没有就取 `startTime` 的年份。都取不到返回 None。
    """
    entries = _season_entries(backend_dir)
    if not entries:
        return None

    latest = entries[max(entries)]
    desc = str(latest.get("desc") or "")
    match = re.search(r"Y(\d{4})", desc, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))

    start = str(latest.get("startTime") or "")
    match = re.search(r"(\d{4})", start)
    if match:
        return int(match.group(1))
    return None


def generate_config(config: dict) -> str:
    """根据 AstrBot 配置生成完整的 config.py 文件内容。

    Args:
        config: AstrBot 插件配置字典

    Returns:
        合法的 Python 配置文件内容字符串
    """
    host = str(config.get("backend_host", "127.0.0.1") or "")
    port = int(config.get("backend_port", 18081) or 18081)
    accounts = _collect_accounts(config)
    dts = int(config.get("dashen_dts", 2026) or 2026)
    server = int(config.get("dashen_server", 1) or 1)
    # 大神接口代理：插件内可覆盖，留空则跟随 GsCore / 环境变量
    from ..net import resolve_proxy

    dashen_proxy = resolve_proxy(str(config.get("dashen_international_proxy", "") or ""))
    ow_esports_api_key = str(config.get("ow_esports_api_key", "") or "")
    analysis_base_url = str(config.get("analysis_base_url", "") or "")
    analysis_api_key = str(config.get("analysis_api_key", "") or "")
    analysis_model = str(config.get("analysis_model", "") or "")
    persona_prompt = str(config.get("analysis_persona_prompt", "") or "")

    # 其余可调项（回退到上游默认值）
    use_stream_response = bool(config.get("use_stream_response", True))
    enable_database_write = bool(config.get("enable_database_write", True))
    dashen_account_max_rps = int(config.get("dashen_account_max_requests_per_second", 5) or 5)
    dashen_rate_limit_window = float(config.get("dashen_account_rate_limit_window_seconds", 1.0) or 1.0)
    dashen_failure_cooldown = int(config.get("dashen_account_failure_cooldown_seconds", 60) or 60)
    dashen_max_concurrent = int(config.get("dashen_max_concurrent_requests", 2) or 2)
    ow_guess_asset_root = str(config.get("ow_guess_asset_root", "ow_guess_assets") or "")
    dashen_current_season = int(config.get("dashen_current_season", 24) or 24)
    dashen_history_start_season = int(config.get("dashen_history_start_season", 15) or 15)
    ow_hero_leaderboard_cn_season = int(config.get("ow_hero_leaderboard_cn_season", 4) or 4)
    # AI 锐评的出口跟随同一套代理规则
    analysis_proxy = resolve_proxy()

    return _CONFIG_TEMPLATE.format(
        host=host,
        port=port,
        accounts=_format_accounts(accounts),
        dts=dts,
        server=server,
        dashen_proxy=dashen_proxy,
        ow_esports_api_key=ow_esports_api_key,
        analysis_base_url=analysis_base_url,
        analysis_api_key=analysis_api_key,
        analysis_model=analysis_model,
        persona_prompt=persona_prompt,
        use_stream_response=use_stream_response,
        enable_database_write=enable_database_write,
        dashen_account_max_rps=dashen_account_max_rps,
        dashen_rate_limit_window=dashen_rate_limit_window,
        dashen_failure_cooldown=dashen_failure_cooldown,
        dashen_max_concurrent=dashen_max_concurrent,
        ow_guess_asset_root=ow_guess_asset_root,
        dashen_current_season=dashen_current_season,
        dashen_history_start_season=dashen_history_start_season,
        ow_hero_leaderboard_cn_season=ow_hero_leaderboard_cn_season,
        analysis_proxy=analysis_proxy,
    )


def resolve_effective_dts(backend_dir: str | Path, config: dict) -> int:
    """按开关决定写进后端的赛事年份（DTS）。

    开：用最新赛季条目推出的年份；推不出来就沿用配置值。
    关：直接用配置值，不做任何推断。
    """
    local = int(config.get("dashen_dts", 2026) or 2026)
    if not _as_bool(config.get("dashen_season_auto", True), True):
        return local

    inferred = resolve_latest_season_year(backend_dir)
    if inferred is None:
        logger.info("[OverwatchStats][部署] 未推出赛季年份，沿用配置里的赛事年份 %s", local)
        return local
    if inferred != local:
        logger.info(f"[OverwatchStats][部署] 自动跟随赛事年份: {local} → {inferred}")
    return inferred


def resolve_effective_season(backend_dir: str | Path, config: dict) -> int:
    """按「自动跟随最新赛季」开关决定写进后端的赛季号。

    开：读后端仓库自带的 query_tool 资源，取配置值与资源里的较大值（只会往上调，
    不会把用户手填的更大值降下来）；读不到资源时沿用配置值。
    关：直接用配置值，不做任何推断。
    """
    local = int(config.get("dashen_current_season", 24) or 24)
    if not _as_bool(config.get("dashen_season_auto", True), True):
        return local

    latest = resolve_latest_season(backend_dir)
    if latest is None:
        logger.info("[OverwatchStats][部署] 未读到后端的 query_tool 赛季信息，沿用配置里的赛季 %s", local)
        return local
    if latest > local:
        logger.info(f"[OverwatchStats][部署] 自动跟随最新赛季: {local} → {latest}")
    return max(local, latest)


def write_config(backend_dir: str | Path, config: dict) -> tuple[bool, str]:
    """生成并写入 config/config.py 到后端目录。

    Args:
        backend_dir: Overstats 后端根目录
        config: AstrBot 插件配置字典

    Returns:
        (success, message)
    """
    backend = Path(backend_dir)
    config_dir = backend / "config"
    config_file = config_dir / "config.py"

    effective = dict(config)
    effective["dashen_current_season"] = resolve_effective_season(backend_dir, effective)
    effective["dashen_dts"] = resolve_effective_dts(backend_dir, effective)

    try:
        config_dir.mkdir(parents=True, exist_ok=True)
        content = generate_config(effective)
        # 先校验语法再落盘：语法错误或写一半被中断，都会让后端拿着一个
        # 起不来的 config.py 启动失败，而那次失败发生在重启之后、很难归因。
        try:
            compile(content, str(config_file), "exec")
        except SyntaxError as e:
            logger.error(f"[OverwatchStats][部署] 生成的 config.py 语法错误: {e}")
            return False, f"生成的 config.py 语法错误: {e}"
        tmp_file = config_file.with_name(f"{config_file.name}.tmp")
        tmp_file.write_text(content, encoding="utf-8")
        try:
            # 这份文件里是全实例账号的明文 token（开了「共享模型凭据」还有 api_key）：
            # 只让运行用户读写，同机的其他用户不该能读到
            os.chmod(tmp_file, 0o600)
        except OSError:  # Windows / 受限文件系统不支持改权限，跳过
            pass
        tmp_file.replace(config_file)
    except Exception as e:
        logger.error(f"[OverwatchStats][部署] 写入 config.py 失败: {e}")
        return False, f"写入配置文件失败: {e}"

    return True, f"配置文件已写入: {config_file}"


def _is_valid_account(acc: dict) -> bool:
    """单条账号是否可用：role_id 为正整数且 token 非空。"""
    try:
        role_id = int(acc.get("role_id", 0))
    except (TypeError, ValueError):
        role_id = 0
    return role_id > 0 and bool(str(acc.get("token") or "").strip())


def has_valid_accounts(config: dict) -> bool:
    """是否至少配置了一个真实可用的大神账号（占位账号不算）。"""
    return any(
        isinstance(acc, dict) and _is_valid_account(acc)
        for acc in _collect_accounts(config)
    )


def validate_accounts(config: dict) -> tuple[bool, str]:
    """校验大神账号配置是否至少包含一个有效账号。

    合并面板账号列表与批量导入文本后，检查是否至少有一个有效账号。
    缺账号不再阻止部署（后端先用占位账号起来），但返回 False 用于提示用户。

    Returns:
        (valid, message)
    """
    valid_count = sum(
        1
        for acc in _collect_accounts(config)
        if isinstance(acc, dict) and _is_valid_account(acc)
    )

    if valid_count == 0:
        return False, "还没有可用的大神账号：用户发 ow扫码 登录后即自动进入账号池"
    return True, f"已配置 {valid_count} 个有效账号"
