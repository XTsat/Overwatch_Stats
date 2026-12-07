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
    GsStrConfig,
)

from .const import (
    CONFIG_PATH,
    DEFAULT_BACKEND_HOST,
    DEFAULT_BACKEND_PORT,
    DEFAULT_BACKEND_REPO,
    DEFAULT_BACKEND_REPO_REF,
    PLUGIN_NAME,
)

CONFIG_DEFAULT = {
    # ── 登录 ──────────────────────────────────────────────────
    "login_url": GsStrConfig(
        "登录页地址",
        "对外提供登录页的地址，形如 https://ow.example.com。"
        "留空则自动用 Core 的 HOST/PORT 并探测本机地址；"
        "探测到的是公网 IP 时会拒绝下发登录链接（明文 http 带凭据，不能发到公网），"
        "这种机器必须填 https 域名。反向代理或容器部署时也请填你的域名",
        "",
    ),
    "login_send_qr": GsBoolConfig(
        "登录链接转二维码",
        "开启后把登录链接转成二维码图片发送，适合手机点链接不方便的场景",
        False,
    ),
    "pwd_login_enabled": GsBoolConfig(
        "网页代填密码登录",
        "开启后登录页会显示「手机号 + 密码」表单，由服务端浏览器代你提交。"
        "默认关闭：密码是明文交给网易的，风险自担；"
        "且必须把「登录页地址」配成 https 才会生效（http 直接禁用）",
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
    "backend_repo_url": GsStrConfig(
        "后端代码地址",
        "自托管时克隆的仓库，只接受 https:// 地址（ssh / 本地路径会被拒绝）",
        DEFAULT_BACKEND_REPO,
    ),
    "backend_repo_ref": GsStrConfig(
        "后端代码版本",
        "要固定的 tag / commit。默认固定到插件发布时核对过的上游 commit，"
        "上游后续的提交不会自动装进来；`ow后端 更新` 发现上游有新版本时会提示新 commit，"
        "把它填进来再更新即会切换。留空则跟随上游默认分支（不推荐）",
        DEFAULT_BACKEND_REPO_REF,
    ),
    "auto_install_backend": GsBoolConfig(
        "按需自动安装后端",
        "关闭时只有管理员发「ow后端 部署」才会下载安装；"
        "开启后管理员/白名单发查询时也可自动安装（普通用户始终不会触发下载）",
        False,
    ),
    "share_core_ai_credentials": GsBoolConfig(
        "共享 GsCore 模型凭据",
        "开启后把 GsCore 的 OpenAI 兼容地址与 api_key 明文写入后端配置以启用 AI 锐评；"
        "默认关闭，避免把本实例的密钥交给外部子项目",
        False,
    ),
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
        "处理较慢的查询先回一条进度提示。GsCore 只能发文字，"
        "做不到 AstrBot 版那种在消息上贴表情；none（默认）= 不回复中间步骤，"
        "text = 发一条「正在查询…」，emoji = 文字前带 ⏳ 图标",
        "none",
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
    "ow_esports_api_key": GsStrConfig("赛事接口 Key", "查赛事/皮肤时可能需要，可留空", "", secret=True),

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
    "subscribe_hour": GsIntConfig(
        "推送时间（点）",
        "每天几点推送，0-23。改完需要重载插件（Core 重载或重启）才会重新生效，调度任务在加载时注册",
        21,
        max_value=23,
    ),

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

# 配置名必须与 Plugins(name=...) 一致，否则配置页与插件对不上号
CONFIG = StringConfig(PLUGIN_NAME, CONFIG_PATH, CONFIG_DEFAULT)


def get_config(key: str) -> Any:
    """读单个配置项的值（统一入口，避免各处反复写 ``.data``）。"""
    return CONFIG.get_config(key).data


def is_self_hosted() -> bool:
    """是否由插件自己托管后端：没填「后端地址」就是自托管。"""
    return not str(get_config("overstats_api_url") or "").strip()
