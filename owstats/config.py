"""插件配置：全部开关都在这里声明，GsCore 网页控制台会自动渲染成配置页。

排版约定（与其它 Gs 插件一致）：
- **不用 GsDivider 分割线**：配置页按「填了就生效」的顺序平铺，标题即分组。
  大多数 Gs 插件都是平铺的，分割线只在本插件里出现过，反而显得异类。
- **不放按钮**：一键安装/检查这类动作交给指令（``ow后端部署`` / ``ow后端状态``），
  配置页只承载「设置」。
- **能复用 GsCore 的就不重复配置**：模型走 GsCore 的 AI 配置、Git 加速走
  GsCore 的镜像设置、HTTP 代理走环境变量；只有 GsCore 没有的（如大神专用代理）
  才单独留一项。
- **敏感项 masked**：token / api_key 用 ``secret=True``。
"""

from __future__ import annotations

from typing import Any

from gsuid_core.utils.plugins_config.gs_config import StringConfig
from gsuid_core.utils.plugins_config.models import (
    GsBoolConfig,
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
    "token": GsStrConfig("token", "大神业务令牌（扫码或网页登录自动获取）", "", secret=True),
    "note": GsStrConfig("备注", "方便区分多个账号，可留空", ""),
}

CONFIG_DEFAULT = {
    # ── 大神账号 ──────────────────────────────────────────────
    "dashen_accounts": GsRepeatGroupConfig(
        "大神账号",
        "查战绩必需的凭据。role_id 可以扫码自动识别；token 全年有效，"
        "需要在「大神 App」里取一次填进来（网页端接口不接受浏览器签名）",
        [],
        template=DASHEN_ACCOUNT_TEMPLATE,
    ),
    "dashen_accounts_bulk": GsStrConfig(
        "账号批量导入",
        "每行一条，格式 role_id,token；填了就优先于上方列表（按 role_id 去重合并）",
        "",
    ),

    # ── 登录 ──────────────────────────────────────────────────
    "login_url": GsStrConfig(
        "登录页地址",
        "对外提供登录页的地址，形如 https://ow.example.com。"
        "留空则自动用 Core 的 HOST/PORT 并探测公网 IP；"
        "反向代理或容器部署时填你的域名",
        "",
    ),
    "login_send_qr": GsBoolConfig(
        "登录链接转二维码",
        "开启后把登录链接转成二维码图片发送，适合手机点链接不方便的场景",
        False,
    ),
    "login_forward": GsBoolConfig(
        "登录链接用合并转发",
        "开启后把登录消息包进合并转发，避免部分平台拦截链接",
        False,
    ),
    "login_ttl_seconds": GsIntConfig(
        "登录链接有效期（秒）",
        "用户收到链接后多久内必须完成登录，超时作废",
        600,
        max_value=3600,
    ),

    # ── 后端 ──────────────────────────────────────────────────
    "overstats_api_url": GsStrConfig(
        "后端地址",
        "填了就连接这个已有的 Overstats 后端（后端在别的机器/多人共用时用）；"
        "留空则由插件自己安装并托管，装完即可用",
        "",
    ),
    "backend_host": GsStrConfig("自托管监听地址", "留空的后端地址时才用；容器部署可改 0.0.0.0", DEFAULT_BACKEND_HOST),
    "backend_port": GsIntConfig("自托管端口", "与「后端地址」里的端口保持一致", DEFAULT_BACKEND_PORT),
    "backend_repo_url": GsStrConfig("后端代码地址", "自托管时克隆的仓库", DEFAULT_BACKEND_REPO),
    "backend_python": GsStrConfig(
        "后端 Python 解释器",
        "留空则用当前 GsCore 的 Python；单独指定可避免依赖冲突",
        "",
    ),
    "pip_index_url": GsStrConfig(
        "PyPI 镜像",
        "安装后端依赖时使用的镜像源，留空用内置默认",
        "https://mirrors.aliyun.com/pypi/simple/",
    ),
    "pip_extra_args": GsStrConfig("额外 pip 参数", "如 --trusted-host mirrors.aliyun.com，可留空", ""),

    # ── 输出 ──────────────────────────────────────────────────
    "reply_at_sender": GsBoolConfig("回复时 @ 提问的人", "群里回复时带上 @，方便对齐是谁在查", False),
    "progress_style": GsStrConfig(
        "处理中的提示风格",
        "处理较慢的查询先回一条进度提示；none 表示不回复中间步骤",
        "emoji",
        options=["emoji", "text", "none"],
    ),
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

    # ── 查询参数 ──────────────────────────────────────────────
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
    "ow_esports_api_key": GsStrConfig("赛事接口 Key", "查赛事/皮肤时可能需要，可留空", ""),

    # ── 限流 ──────────────────────────────────────────────────
    "dashen_max_concurrent_requests": GsIntConfig("后端并发上限", "同时进行的上游请求数", 2),
    "dashen_account_rate_limit_window_seconds": GsFloatConfig(
        "限流统计窗口（秒）", "配合单账号每秒上限使用", 1.0, min_value=0.1, max_value=60.0
    ),
    "dashen_account_max_requests_per_second": GsIntConfig("单账号每秒请求上限", "同一大神账号每窗口允许的请求数", 5),
    "dashen_account_failure_cooldown_seconds": GsIntConfig("失败后冷却（秒）", "上游失败后该账号暂停多久", 60),

    # ── AI 锐评 ───────────────────────────────────────────────
    "ai_review_auto_enabled": GsBoolConfig("默认就带锐评", "不开则只在用户显式要求时加点评", False),
    "analysis_persona_prompt": GsStrConfig(
        "点评人设",
        "控制锐评的语气与立场；越具体越稳定",
        "请保持客观中立，拒绝一味夸奖：亮点讲清楚，问题直接指出，并给一条可执行的改进建议。",
    ),
    "ai_review_limit_enabled": GsBoolConfig("限制每日次数", "按用户统计，防止刷接口", True),
    "ai_review_daily_limit": GsIntConfig("每天最多几次", "超过后当天不再生成锐评", 3),
    "ai_review_reset_hour": GsIntConfig("次数几点重置", "0-23，默认凌晨 4 点", 4, max_value=23),

    # ── 网络 ──────────────────────────────────────────────────
    "dashen_international_proxy": GsStrConfig(
        "大神接口代理",
        "形如 http://127.0.0.1:7890，可留空。"
        "Git 加速直接用 GsCore 的「Git镜像源」，HTTP 代理默认读环境变量，不用在这里重复配",
        "",
    ),

    # ── 备用地址 ──────────────────────────────────────────────
    "overstats_api_extra_urls": GsStrConfig(
        "备用后端地址",
        "每行一个，最多两个；主地址连接失败时按顺序切换（业务错误不切换）",
        "",
    ),
    "privileged_backend_enabled": GsBoolConfig("白名单走单独后端", "给管理员/白名单使用独立后端，限流互不影响", False),
    "privileged_backend_url": GsStrConfig("单独后端地址", "形如 http://127.0.0.1:18082/api/v2", ""),
    "backend_log_extra_file": GsStrConfig("额外日志文件", "tail 后端日志时额外读这个文件，可留空", ""),

    # ── 订阅推送 ──────────────────────────────────────────────
    "subscribe_enabled": GsBoolConfig("启用定时推送", "关闭后 ow订阅 仍可登记，但不会真的推送", False),
    "subscribe_hour": GsIntConfig("推送时间（点）", "每天几点推送，0-23", 21, max_value=23),

    # ── 维护 ──────────────────────────────────────────────────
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


def _leaf_value(value: Any) -> Any:
    """取配置叶子项的实际值。

    ``GsRepeatGroupConfig`` 读回来是 ``{字段名: GsConfig 对象}``（不是纯值），
    而写回时又要纯值。这里统一抹平两种形态，避免「写得进、读不出」。
    """
    return getattr(value, "data", value)


def _plain_accounts() -> list[dict[str, Any]]:
    """把「大神账号」可重复组读成纯值字典列表（抹平 GsConfig 包装）。"""
    items = get_config("dashen_accounts") or []
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        out.append({key: _leaf_value(value) for key, value in item.items()})
    return out


def get_dashen_accounts(*, require_token: bool = True) -> list[dict[str, Any]]:
    """合并两条来源的账号配置：批量文本 > 列表。

    返回按 role_id 去重后的列表，每项形如
    ``{"role_id": 123, "token": "...", "note": "...", "has_token": True}``。

    ``require_token=True``（默认）只返回有 token 的账号——那才是能真正查数据的。
    传 ``False`` 则连「只识别到 role_id、还没配 token」的条目一起返回，
    供指令层区分「完全没配置」和「缺 token」两种状态。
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
                "has_token": bool(parts[1]),
            }
    for item in _plain_accounts():
        try:
            role_id = int(item.get("role_id") or 0)
        except (TypeError, ValueError):
            continue
        token = str(item.get("token") or "").strip()
        if role_id <= 0:
            continue
        if not token and require_token:
            continue
        merged.setdefault(
            role_id,
            {
                "role_id": role_id,
                "token": token,
                "note": str(item.get("note") or ""),
                "has_token": bool(token),
            },
        )
    return list(merged.values())


def has_dashen_accounts() -> bool:
    """是否已有可直接查数据的账号（role_id + token 齐全）。"""
    return bool(get_dashen_accounts())


def has_dashen_role_id() -> bool:
    """是否至少识别/填过一个 role_id（哪怕还没有 token）。"""
    return bool(get_dashen_accounts(require_token=False))


def save_dashen_account(role_id: int, token: str = "", note: str = "") -> bool:
    """把一条凭据写进「大神账号」配置（按 role_id 覆盖）。返回是否新写入。

    登录链路（扫码 / 网页 / 控制台脚本）共用这一处，避免三份重复的合并逻辑。
    **token 允许为空**：网页端拿不到 token 是已知限制，此时先把 role_id 存下来，
    等用户在 App 侧取到 token 再补，免得每次扫码都要重新识别一次。
    写回时用纯值字典：``set_config`` 会按 template 重新包成 GsConfig 对象。
    """
    if role_id <= 0:
        return False
    accounts = _plain_accounts()
    replaced = False
    for item in accounts:
        try:
            if int(item.get("role_id") or 0) == role_id:
                if token:
                    item["token"] = token
                if note:
                    item["note"] = note
                replaced = True
                break
        except (TypeError, ValueError):
            continue
    if not replaced:
        accounts.append(
            {"role_id": role_id, "token": token, "note": note or ("登录自动写入" if token else "扫码识别，待补 token")}
        )
    CONFIG.set_config("dashen_accounts", accounts)
    return not replaced


def is_self_hosted() -> bool:
    """是否由插件自己托管后端：没填「后端地址」就是自托管。"""
    return not str(get_config("overstats_api_url") or "").strip()
