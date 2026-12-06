"""AI 注册：知识、别名，以及账号类专用工具。

多数能力写在指令自己的 ``to_ai`` 上；账号列表 / 切换因为原触发器混着删除与退登，
拆到 ``ai_tools.py`` 里做成两个 ``@ai_tools``（列表只读、切换需二次确认）。
这里只注册「不随时间变化」的知识与别名，避免模型为了回答「怎么用」去调出图工具。
"""

from __future__ import annotations

from typing import Any

from gsuid_core.logger import logger

from .const import PLUGIN_NAME

# 别名 scope 用插件自己的注册名，热重载时按同一 id 覆盖
ALIAS_SCOPE = PLUGIN_NAME

# 用户在自然语言里对「守望先锋」的常见叫法；scope 用插件自己的业务域，避免串味。
ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("守望先锋", ("ow", "守望", "overwatch", "守望先锋国服")),
)


def knowledge_points() -> list[dict[str, Any]]:
    """构造要注册的知识点。

    指令清单直接取 ``ow帮助`` 的同一份数据，不再维护第二套清单；
    另外两条是账号链路与限制说明，属于「问一次解释很久」的稳定知识。
    """
    from .help import help_text

    return [
        {
            "id": "overwatchstats-command-reference",
            "plugin": PLUGIN_NAME,
            "title": "守望先锋战绩查询 · 指令一览",
            "content": help_text(),
            "tags": ["守望先锋", "ow", "指令", "战绩", "帮助"],
            "entity": "守望先锋",
        },
        {
            "id": "overwatchstats-account-flow",
            "plugin": PLUGIN_NAME,
            "title": "守望先锋 · 绑定与登录链路",
            "content": (
                "1. 第一次用先发 ow绑定 昵称#12345；战网 ID 严格区分大小写，全角 ＃ 也认。"
                "AI 代绑会先复述战网 ID，用户确认后才新增账号。\n"
                "2. 一个用户可以绑多个账号：ow账号 查看列表，ow账号 序号 切换当前账号。\n"
                "3. ow今日 / ow昨日 / ow本周 / ow数据 / ow对局 / ow段位 / 同玩 / 对比 等只读查询"
                "只要绑了战网 ID 就能查，不需要大神登录。\n"
                "4. ow赛季 要用大神凭据：没发过 ow扫码 会被拦下并提示先登录；"
                "ow扫码 把二维码发到聊天，扫完自动写入 role_id 与 token。\n"
                "5. role_id 与 token 是个人凭据，只在本人查自己的账号状态时出现，"
                "不要转述给他人，也不要写进回复。\n"
                "6. 登录有两条路：ow扫码 可以由 AI 发起二维码，但必须本人用大神 App 扫码并在手机上确认，"
                "token 不经过聊天；ow登录 的网页一次性链接与聊天里贴 token 仍只认用户自己发指令，"
                "AI 不代取、不代填。"
            ),
            "tags": ["守望先锋", "ow", "绑定", "扫码", "登录", "账号"],
            "entity": "守望先锋",
        },
        {
            "id": "overwatchstats-limits",
            "plugin": PLUGIN_NAME,
            "title": "守望先锋 · 限制与常见报错",
            "content": (
                "- 战绩图由后端渲染：普通查询通常 10-60 秒，本周 / 赛季长图可能 1-2 分钟；"
                "超时就告诉用户稍后重试，不要反复重试同一请求。\n"
                "- 维护模式下普通用户会被拦并收到 🛠 文案，管理员与白名单不受影响。\n"
                "- 图片被平台判定违规（或管理员手动封禁）后，该用户在该指令上会被禁用 12 小时。\n"
                "- 单局「AI 锐评」按用户每天限次（默认 3 次，凌晨 4 点重置）；"
                "次数用完仍然出图，只是不带点评。\n"
                "- 图片过大会先压缩，压不下去才拒绝；上限由插件配置项控制。\n"
                "- 查不到后端时，请管理员发 ow后端 状态 或 ow后端 部署；AI 不代为执行运维动作。"
            ),
            "tags": ["守望先锋", "ow", "限制", "维护", "报错", "锐评"],
            "entity": "守望先锋",
        },
    ]


def register_ai_meta() -> None:
    """把知识与别名注册进 Core 的 AI 注册表；失败只记日志，不影响插件加载。

    与 ``to_ai`` 一样，Core 未启用 AI 时注册函数会直接返回；
    因此「先开 AI 再重载插件」才会生效。
    """
    try:
        from gsuid_core.ai_core.models import KnowledgePoint
        from gsuid_core.ai_core.register import ai_alias, ai_entity
    except ImportError:
        logger.debug("[OverwatchStats][AI] 当前 GsCore 没有 ai_core，跳过知识库注册")
        return
    try:
        # import 即注册账号工具；失败只影响这两个工具，不拖累知识与指令桥接。
        from . import ai_tools  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[OverwatchStats][AI] 账号工具注册失败: {exc}")
    try:
        for item in knowledge_points():
            ai_entity(KnowledgePoint(**item))
        for name, aliases in ALIASES:
            ai_alias(name, list(aliases), scope=ALIAS_SCOPE)
    except Exception as exc:  # noqa: BLE001 - AI 注册失败不能拖垮插件
        logger.warning(f"[OverwatchStats][AI] 知识/别名注册失败: {exc}")
