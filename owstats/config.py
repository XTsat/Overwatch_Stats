"""插件配置：全部开关都在这里声明，GsCore 网页控制台会自动渲染成配置页。

设计要点：
- **配置项即开关**：每个可调行为都是一个独立配置项，默认值可直接用，不改也能跑。
- **敏感项 masked**：token / api_key 用 ``secret=True``，写进配置文件但网页只显示掩码。
- **常用前置**：基础组只放「开箱必填 + 常用开关」，进阶项沉到「数据」「高级」，
  用 ``GsDivider`` 分组，避免配置页一屏看不到重点。
"""

from __future__ import annotations

from typing import Any

from gsuid_core.utils.plugins_config.gs_config import StringConfig
from gsuid_core.utils.plugins_config.models import (
    ButtonState,
    GsBoolConfig,
    GsButtonConfig,
    GsDivider,
    GsFloatConfig,
    GsIntConfig,
    GsListStrConfig,
    GsRepeatGroupConfig,
    GsStrConfig,
)

from .const import (
    CONFIG_PATH,
    DEFAULT_BACKEND_HOST,
    DEFAULT_BACKEND_PORT,
    DEFAULT_BACKEND_REPO,
)

# 大神账号子配置（可重复组的一项）。role_id 是数字，token 是长串，因此都要能留空。
DASHEN_ACCOUNT_TEMPLATE = {
    "role_id": GsIntConfig("role_id", "大神 role_id（数字），与已绑定的战网账号对应", 0),
    "token": GsStrConfig("token", "大神业务令牌（抓包获取，见文档）", "", secret=True),
    "note": GsStrConfig("备注", "方便区分多个账号，可留空", ""),
}

CONFIG_DEFAULT = {
    # ────────────────────────── 基础 ──────────────────────────
    "div_basic": GsDivider("基础", "开箱必填与常用开关", "① 基础"),
    "deploy_mode": GsStrConfig(
        "后端来源",
        "auto：插件自动安装并托管 Overstats 后端（默认，装完即可用）；"
        "manual：连接你已有的后端（后端在别的机器/多人共用时选这个）",
        "auto",
        options=["auto", "manual"],
    ),
    "auto_install": GsBoolConfig(
        "启动时自动准备后端",
        "auto 模式下插件加载时自动检查：没装就装、没跑就启动（默认开）。"
        "关掉后不会自动安装，但仍可用 ow后端部署 手动装",
        True,
    ),
    "overstats_api_url": GsStrConfig(
        "后端地址",
        "manual 模式下的后端地址，形如 http://127.0.0.1:18081/api/v2；auto 模式留默认即可",
        f"http://{DEFAULT_BACKEND_HOST}:{DEFAULT_BACKEND_PORT}/api/v2",
    ),
    "dashen_accounts": GsRepeatGroupConfig(
        "大神账号",
        "查战绩必需的凭据，可配多个；至少填一组 role_id + token",
        [],
        template=DASHEN_ACCOUNT_TEMPLATE,
    ),
    "dashen_accounts_bulk": GsStrConfig(
        "账号批量导入",
        "每行一条，格式 role_id,token；填了就优先于上方列表导入（三条来源按 role_id 去重合并）",
        "",
    ),
    "click_deploy_button": GsButtonConfig(
        "一键安装后端",
        "点击后自动克隆、建虚拟环境、装依赖、写配置并启动后端；进度会在下方显示",
        ButtonState(),
        endpoint="/api/overwatchstats/deploy",
        label="立即安装并启动",
    ),
    "click_check_button": GsButtonConfig(
        "检查后端状态",
        "探测后端健康状态与凭据可用性",
        ButtonState(),
        endpoint="/api/overwatchstats/check",
        label="检查状态",
    ),
    "reply_at_sender": GsBoolConfig(
        "回复时 @ 提问的人",
        "群里回复时带上 @，方便对齐是谁在查",
        False,
    ),
    "progress_style": GsStrConfig(
        "处理中的提示风格",
        "处理较慢的查询先回一条进度提示；none 表示不回复中间步骤",
        "emoji",
        options=["emoji", "text", "none"],
    ),

    # ────────────────────────── 输出 ──────────────────────────
    "div_output": GsDivider("输出", "出图与发送行为", "② 输出"),
    "save_image_locally": GsBoolConfig(
        "出图先存本地",
        "把后端返回的图片另存一份到插件数据目录，便于排查；平时不用开",
        False,
    ),
    "send_as_base64": GsBoolConfig(
        "以 base64 发送图片",
        "部分适配器不支持本地文件/字节发送时可开；默认关闭（直接发字节，最快）",
        False,
    ),
    "max_image_bytes": GsIntConfig(
        "单图体积上限（KB）",
        "超过该体积的图片直接拒绝发送并提示，避免撑爆消息体；0 表示不限制",
        8192,
        max_value=20480,
    ),

    # ────────────────────────── 数据 ──────────────────────────
    "div_data": GsDivider("数据", "后端与查询参数", "③ 数据"),
    "dashen_season_auto": GsBoolConfig(
        "自动跟随赛季与年份",
        "从后端读取当前赛季编号与赛事年份，无需手改",
        True,
    ),
    "dashen_current_season": GsIntConfig("当前赛季编号", "关闭自动跟随后使用；自动模式下由插件维护", 24),
    "dashen_dts": GsIntConfig("赛事年份", "关闭自动跟随后使用；自动模式下由插件维护", 2026),
    "dashen_history_start_season": GsIntConfig("历史数据起点赛季", "查历史榜单时最早回溯到哪个赛季", 15),
    "dashen_server": GsIntConfig("区服编号", "国服固定为 1", 1),
    "ow_hero_leaderboard_cn_season": GsIntConfig("英雄榜赛季", "英雄榜使用的赛季参数", 4),
    "ow_guess_asset_root": GsStrConfig(
        "猜猜资源目录",
        "猜猜玩法使用的英雄立绘目录；留空则用插件内置素材",
        "",
    ),

    "div_backend": GsDivider("后端服务", "仅 auto 托管模式生效", ""),
    "backend_repo_url": GsStrConfig("后端代码地址", "一键安装时克隆的仓库", DEFAULT_BACKEND_REPO),
    "backend_host": GsStrConfig("后端监听地址", "默认只监听本机；容器部署可改 0.0.0.0", DEFAULT_BACKEND_HOST),
    "backend_port": GsIntConfig("后端监听端口", "与「后端地址」里的端口保持一致", DEFAULT_BACKEND_PORT),
    "backend_python": GsStrConfig(
        "后端 Python 解释器",
        "留空则用当前 GsCore 的 Python；单独指定可避免依赖冲突",
        "",
    ),

    "div_pip": GsDivider("安装源", "一键安装后端时用", ""),
    "pip_index_url": GsStrConfig(
        "PyPI 镜像",
        "安装后端依赖时使用的镜像源，留空用内置默认",
        "https://mirrors.aliyun.com/pypi/simple/",
    ),
    "pip_extra_args": GsStrConfig("额外 pip 参数", "如 --trusted-host mirrors.aliyun.com，可留空", ""),

    "div_limit": GsDivider("接口限流", "避免上游把账号限流", ""),
    "dashen_max_concurrent_requests": GsIntConfig("后端并发上限", "同时进行的上游请求数", 2),
    "dashen_account_rate_limit_window_seconds": GsFloatConfig(
        "限流统计窗口（秒）", "配合单账号每秒上限使用", 1.0, min_value=0.1, max_value=60.0
    ),
    "dashen_account_max_requests_per_second": GsIntConfig("单账号每秒请求上限", "同一大神账号每窗口允许的请求数", 5),
    "dashen_account_failure_cooldown_seconds": GsIntConfig("失败后冷却（秒）", "上游失败后该账号暂停多久", 60),

    # ────────────────────────── 高级 ──────────────────────────
    "div_analysis": GsDivider("AI 锐评", "给战绩图加一段点评", "④ 高级"),
    "analysis_base_url": GsStrConfig(
        "自定义接口地址",
        "OpenAI 兼容接口，如 https://api.openai.com/v1；留空则用 GsCore 已配的模型",
        "",
    ),
    "analysis_api_key": GsStrConfig("自定义接口密钥", "仅自定义接口模式需要", "", secret=True),
    "analysis_model": GsStrConfig("自定义模型名", "如 gpt-4o-mini", ""),
    "analysis_proxy": GsStrConfig("自定义接口代理", "形如 http://127.0.0.1:7890，可留空", ""),
    "analysis_persona_prompt": GsStrConfig(
        "点评人设",
        "控制锐评的语气与立场；越具体越稳定",
        "请保持客观中立，拒绝一味夸奖：亮点讲清楚，问题直接指出，并给一条可执行的改进建议。",
    ),
    "ai_review_auto_enabled": GsBoolConfig("默认就带锐评", "不开则只在用户显式要求时加点评", False),
    "ai_review_limit_enabled": GsBoolConfig("限制每日次数", "按用户统计，防止刷接口", True),
    "ai_review_daily_limit": GsIntConfig("每天最多几次", "超过后当天不再生成锐评", 3),
    "ai_review_reset_hour": GsIntConfig("次数几点重置", "0-23，默认凌晨 4 点", 4, max_value=23),

    "div_extra": GsDivider("备用地址", "主后端不可达时的兜底", ""),
    "overstats_api_extra_urls": GsStrConfig(
        "备用后端地址",
        "每行一个，最多两个；主地址连接失败时按顺序切换（业务错误不切换）",
        "",
    ),
    "privileged_backend_enabled": GsBoolConfig("白名单走单独后端", "给管理员/白名单使用独立后端，限流互不影响", False),
    "privileged_backend_url": GsStrConfig("单独后端地址", "形如 http://127.0.0.1:18082/api/v2", ""),
    "backend_log_extra_file": GsStrConfig("额外日志文件", "tail 后端日志时额外读这个文件，可留空", ""),

    "div_proxy": GsDivider("代理与加速", "网络环境受限时使用", ""),
    "github_proxy_enabled": GsBoolConfig("下载后端时用加速", "从 GitHub 克隆/更新后端时套加速前缀", False),
    "github_proxy_primary": GsStrConfig("主加速地址", "如 https://gh.llkk.cc/", "https://gh.llkk.cc/"),
    "github_proxy_fallback": GsStrConfig("备用加速地址", "主加速失败时尝试", "https://gh-proxy.com/"),
    "github_proxy_custom": GsStrConfig("自定义加速地址", "填了则优先使用它", ""),
    "dashen_international_proxy": GsStrConfig("大神接口代理", "形如 http://127.0.0.1:7890，可留空", ""),
    "patch_notes_use_international_proxy": GsBoolConfig("补丁说明也走代理", "补丁说明接口在海外时开启", False),
    "patch_notes_international_proxy": GsStrConfig("补丁说明代理地址", "可留空", ""),
    "ow_esports_api_key": GsStrConfig("赛事接口 Key", "查赛事/皮肤时可能需要", ""),

    "div_web": GsDivider("网页", "一键登录与网页控制台地址", ""),
    "web_base_url": GsStrConfig(
        "网页地址",
        "机器人所在机器的 GsCore 网页控制台地址，如 http://192.168.1.10:8080；"
        "留空则用 GsCore 配置里的监听地址。容器部署必须填宿主机可达地址",
        "",
    ),

    "div_subscribe": GsDivider("订阅推送", "每天定时把今日战绩推到订阅的群/私聊", ""),
    "subscribe_enabled": GsBoolConfig("启用定时推送", "关闭后 ow订阅 仍可登记，但不会真的推送", False),
    "subscribe_hour": GsIntConfig("推送时间（点）", "每天几点推送，0-23", 21, max_value=23),

    "div_maintenance": GsDivider("维护与豁免", "临时关闭查询入口", ""),
    "maintenance_lock": GsBoolConfig("维护模式", "开启后普通用户查询直接返回维护提示，管理员免拦", False),
    "maintenance_tip": GsStrConfig(
        "维护提示文案",
        "维护模式下返回给用户的文字",
        "🛠 正在维护，稍后再试",
    ),
    "whitelist_users": GsListStrConfig("豁免用户", "维护模式与限流豁免的用户 ID 列表", []),
    "whitelist_groups": GsListStrConfig("豁免群", "维护模式豁免的群号列表", []),
}

CONFIG = StringConfig("OverwatchStats", CONFIG_PATH, CONFIG_DEFAULT)


def get_config(key: str) -> Any:
    """读单个配置项的值（统一入口，避免各处反复写 ``.data``）。"""
    return CONFIG.get_config(key).data


def get_dashen_accounts() -> list[dict[str, Any]]:
    """合并三条来源的账号配置：批量文本 > 列表 > 空。

    返回按 role_id 去重后的列表，每项形如 ``{"role_id": 123, "token": "...", "note": "..."}``。
    """
    merged: dict[int, dict[str, Any]] = {}
    bulk = str(get_config("dashen_accounts_bulk") or "").strip()
    if bulk:
        for line in bulk.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.replace("，", ",").split(",")]
            if len(parts) < 2 or not parts[0].isdigit():
                continue
            merged[int(parts[0])] = {
                "role_id": int(parts[0]),
                "token": parts[1],
                "note": parts[2] if len(parts) > 2 else "批量导入",
            }
    for item in get_config("dashen_accounts") or []:
        if not isinstance(item, dict):
            continue
        try:
            role_id = int(item.get("role_id") or 0)
        except (TypeError, ValueError):
            continue
        token = str(item.get("token") or "").strip()
        if role_id <= 0 or not token:
            continue
        merged.setdefault(role_id, {"role_id": role_id, "token": token, "note": str(item.get("note") or "")})
    return list(merged.values())


def has_dashen_accounts() -> bool:
    return bool(get_dashen_accounts())
