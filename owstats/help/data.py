"""帮助内容的唯一数据源。

``ow帮助`` 的图片与文本兜底、``ow速查`` 全部由这里的 ``HELP_SECTIONS`` 生成——
改指令只改这一处，不再出现「图里改了、文本没改」的两套清单。

图片渲染需要 GsCore 的 ``get_new_help`` 与 Pillow；文本兜底不依赖它们，
渲染失败时 ``ow帮助`` 自动退回纯文本，任何环境下都能看到指令表。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DEFAULT_ICON = "common"
ICON_DIR: Path = Path(__file__).parent / "icons"


@dataclass(frozen=True, slots=True)
class HelpItem:
    """帮助里的一条指令。

    Attributes:
        name: 展示名，可带参数写法（``绑定 昵称#12345``）。
        desc: 一句话说明，告诉用户这条能做什么。
        eg: 触发写法，**不含** ``ow`` 前缀（前缀由宿主按插件配置拼接）。
        icon: ``help/icons/`` 下的图标文件名（不含扩展名）。
        need_ck: 是否需要先登录大神账号。
        need_admin: 是否只有管理员能用。
    """

    name: str
    desc: str
    eg: str
    icon: str = DEFAULT_ICON
    need_ck: bool = False
    need_admin: bool = False


@dataclass(frozen=True, slots=True)
class HelpSection:
    """帮助里的一个分组。

    Attributes:
        title: 分组标题。
        desc: 分组副标题（图里跟在标题右边）。
        items: 组内指令。
    """

    title: str
    desc: str
    items: tuple[HelpItem, ...]


# ── 全部分组：不再按权限过滤，所有人看到同一张图 ──────────────────
HELP_SECTIONS: tuple[HelpSection, ...] = (
    HelpSection(
        "绑定账号",
        "先绑战网，赛季总结还要登录大神",
        (
            HelpItem("绑定 昵称#12345", "绑定自己的战网账号，可以绑多个", "绑定 昵称#12345", "bind"),
            HelpItem("解绑 [序号]", "解除绑定，不给序号就解绑当前账号", "解绑 2", "bind"),
            HelpItem("账号", "列出账号并切换当前账号（ow我的 同义）", "账号 2", "account"),
            HelpItem("扫码", "私聊可用；发二维码到聊天，扫完自动登录", "扫码", "qr"),
            HelpItem("登录", "私聊可用；一次性链接，打不开就发 登录 脚本 补凭据", "登录", "login"),
            HelpItem("扫码状态", "查看上一次扫码的进度", "扫码状态", "qr"),
            HelpItem("账号 退登 序号", "退出某个账号的大神登录", "账号 退登 1", "login"),
        ),
    ),
    HelpSection(
        "战绩总结",
        "今日 / 昨日 / 本周 / 赛季",
        (
            HelpItem("今日 [战网ID]", "今天的对局总结", "今日", "stats"),
            HelpItem("昨日 [战网ID]", "昨天的对局总结", "昨日", "stats"),
            HelpItem("本周 [战网ID]", "本周的对局总结", "本周", "stats"),
            HelpItem("赛季 [战网ID]", "本赛季总结长图，需要先登录大神", "赛季", "stats", need_ck=True),
        ),
    ),
    HelpSection(
        "玩家数据",
        "详情卡、对局、段位、同玩",
        (
            HelpItem("数据 [快速|竞技]", "玩家详情卡片", "数据 快速", "data"),
            HelpItem("对局 [序号] [英雄]", "最近对局，带序号直接看某局", "对局 3 猎空", "match"),
            HelpItem("单局 [序号] [英雄]", "单局详情，可加锐评开关", "单局 1 锐评开", "match"),
            HelpItem("段位 [起始] [结束]", "段位变化曲线", "段位 12 18", "rank"),
            HelpItem("同玩 战网A 战网B", "两人开黑胜率，也可 @ 两人", "同玩 A#123 B#456", "rank"),
            HelpItem("对比 战网A 战网B", "两名玩家指标对比，也可 @ 两人", "对比 A#123 B#456 猎空", "data"),
        ),
    ),
    HelpSection(
        "强度与分布",
        "英雄池与天梯环境",
        (
            HelpItem("快速强度 [局数]", "快速模式强度指数（3-12 局）", "快速强度 8", "strength"),
            HelpItem("竞技强度 [局数]", "竞技模式强度指数（3-12 局）", "竞技强度 10", "strength"),
            HelpItem("快速云图 [赛季]", "快速英雄出场云图", "快速云图 18", "treemap"),
            HelpItem("竞技云图 [赛季]", "竞技英雄出场云图", "竞技云图", "treemap"),
            HelpItem("地图云图", "地图选择分布", "地图云图", "treemap"),
            HelpItem("威能 英雄名", "英雄威能数据", "威能 猎空", "data"),
            HelpItem("英雄 英雄名", "英雄历史数据", "英雄 猎空 竞技 钻石", "data"),
            HelpItem("分布 [模式] [段位]", "全服天梯环境分布", "分布 竞技 钻石", "strength"),
        ),
    ),
    HelpSection(
        "榜单与资讯",
        "省榜、绝活榜、商店与赛事",
        (
            HelpItem("省榜 省份 职责", "省榜，职责 tank/dps/healer/open", "省榜 北京 tank", "leaderboard"),
            HelpItem("绝活榜 省份 英雄", "英雄专精绝活榜，可加开放", "绝活榜 北京 猎空", "leaderboard"),
            HelpItem("百科 英雄名", "英雄机制与玩法资料，可追问一句", "百科 猎空 怎么打", "wiki"),
            HelpItem("商店", "当前商店内容", "商店", "shop"),
            HelpItem("赛事", "赛事信息", "赛事", "news"),
            HelpItem("更新 [范围]", "补丁说明 latest/small/big；ow活动 等同 big", "更新 big", "update"),
            HelpItem("banpick [模式]", "选禁用榜", "banpick 竞技 钻石", "leaderboard"),
            HelpItem("猜猜", "分阶段出题猜英雄，15 秒一档", "猜猜", "guess"),
        ),
    ),
    HelpSection(
        "订阅与群配置",
        "定时推送与按群开关",
        (
            HelpItem("订阅", "每天定时推送今日战绩", "订阅", "subscribe"),
            HelpItem("退订", "取消定时推送", "退订", "subscribe"),
            HelpItem("群配置", "查看本群的开关状态", "群配置", "config"),
            HelpItem("群配置 at_sender", "本群回复时 @ 提问的人", "群配置 at_sender 开", "config"),
        ),
    ),
    HelpSection(
        "帮助",
        "指令表本身",
        (
            HelpItem("帮助", "这张完整清单（图片）", "帮助", "help"),
            HelpItem("速查", "一句话快速指南", "速查", "help"),
        ),
    ),
    HelpSection(
        "后端运维",
        "一条 ow后端 <动作>，动作见示例",
        (
            HelpItem("后端 部署", "克隆代码、建环境、装依赖并启动", "后端 部署", "admin", need_admin=True),
            HelpItem("后端 状态", "后端与账号池状态", "后端 状态", "admin", need_admin=True),
            HelpItem("后端 更新", "拉取最新代码并重启", "后端 更新", "update", need_admin=True),
            HelpItem("后端 日志", "看后端运行日志", "后端 日志", "news", need_admin=True),
            HelpItem("后端 部署日志", "看部署过程日志", "后端 部署日志", "news", need_admin=True),
            HelpItem("后端 重启", "停掉再拉起后端", "后端 重启", "admin", need_admin=True),
            HelpItem("后端 停止", "停掉后端进程", "后端 停止", "admin", need_admin=True),
            HelpItem("后端 连通", "探测后端是否可达", "后端 连通", "admin", need_admin=True),
            HelpItem("后端 同步", "个人账号同步进后端账号池", "后端 同步", "account", need_admin=True),
        ),
    ),
    HelpSection(
        "维护与风控",
        "临时关停、封禁",
        (
            HelpItem("维护 开|关", "临时关闭普通用户查询", "维护 开", "admin", need_admin=True),
            HelpItem("封禁 用户 指令", "禁该用户这条指令 12 小时", "封禁 10086 今日", "admin", need_admin=True),
            HelpItem("解封 用户 指令", "解除封禁", "解封 10086 今日", "admin", need_admin=True),
            HelpItem("封禁（不带参数）", "看生效中的黑名单", "封禁", "admin", need_admin=True),
        ),
    ),
)

# 管理分组：图里和普通分组一起出（不按权限过滤），这里只是按名字切出来给文本版单测用。
ADMIN_SECTION_TITLES: tuple[str, ...] = ("后端运维", "维护与风控")
ADMIN_SECTIONS: tuple[HelpSection, ...] = tuple(
    section for section in HELP_SECTIONS if section.title in ADMIN_SECTION_TITLES
)

# `ow速查` 是人工挑过的短清单，不跟全量表联动：它只回答「最常用的几条怎么发」
QUICK_GUIDE = """📌 快速指南

🔗 ow绑定 昵称#12345
🗂 ow账号 · ow账号 2（两个号时切当前账号）
🔑 ow扫码 登录自己的大神账号（ow赛季 必需）
📊 ow今日 · ow昨日 · ow本周 · ow赛季
📈 ow数据 · 对局 · 单局
💪 ow快速强度 · ow竞技强度
☁️ ow快速云图 · ow竞技云图 · ow地图云图
📖 ow百科 英雄名 · ow威能 英雄名
📋 全部功能发 ow帮助

💡 大部分指令都能带「战网ID」查别人，不用重新绑定
"""


def display_width(text: str) -> int:
    """按终端显示宽度算：CJK / 全角算 2，其余算 1。"""
    return sum(2 if ord(char) > 0x2E80 else 1 for char in text)


def pad(text: str, width: int) -> str:
    """按显示宽度右侧补空格，让文本版帮助的列对齐。"""
    return text + " " * max(0, width - display_width(text))


def build_plugin_help(
    sections: tuple[HelpSection, ...] = HELP_SECTIONS,
) -> dict[str, dict[str, object]]:
    """把分组数据转成 GsCore ``get_new_help`` 需要的结构。

    图标传绝对路径字符串，宿主会自己 ``Image.open``。不再给分组加 ``pm``：
    帮助图只有一张，宿主不会按权限跳过任何分组。

    Args:
        sections: 要渲染的分组，默认全部分组。

    Returns:
        形如 ``{分组名: {"desc": ..., "data": [...]}}`` 的字典。
    """
    plugin_help: dict[str, dict[str, object]] = {}
    for section in sections:
        rows: list[dict[str, object]] = []
        for item in section.items:
            row: dict[str, object] = {
                "name": item.name,
                "desc": item.desc,
                "eg": item.eg,
                "need_ck": item.need_ck,
                "need_sk": False,
                "need_admin": item.need_admin,
            }
            icon_path = ICON_DIR / f"{item.icon}.png"
            if icon_path.is_file():
                row["icon"] = str(icon_path)
            rows.append(row)
        plugin_help[section.title] = {"desc": section.desc, "data": rows}
    return plugin_help


def render_text(sections: tuple[HelpSection, ...], *, prefix: str = "ow") -> str:
    """把分组渲染成纯文本指令表（图片不可用时的兜底）。"""
    eg_width = max(
        20,
        max(display_width(f"{prefix}{item.eg}") for section in sections for item in section.items),
    )
    lines: list[str] = []
    for section in sections:
        lines.append(f"【{section.title}】{section.desc}")
        for item in section.items:
            lines.append(f"{pad(f'{prefix}{item.eg}', eg_width + 2)}{item.desc}")
        lines.append("")
    return "\n".join(lines).rstrip()


_HELP_HEADER = "🎯 守望先锋国服数据查询\n所有指令都以 ow 开头，多数指令可以附加别人的「昵称#数字」查询。\n\n"


def help_text() -> str:
    """帮助的纯文本版（图片渲染失败时的兜底），内容与图完全一致。"""
    return _HELP_HEADER + render_text(HELP_SECTIONS)


# 模块级常量只为兼容旧引用与单测
HELP_TEXT = help_text()
