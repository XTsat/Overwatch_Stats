"""帮助指令。"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..reply import send_text

sv_ow_help = SV("ow帮助", priority=5)

HELP_TEXT = """🎯 守望先锋国服数据查询
所有指令都以 ow 开头，多数指令可以附加别人的「昵称#数字」查询。

【绑定】
ow绑定 昵称#12345   绑定自己的战网（可绑多个）
ow解绑 [序号]       解除绑定（不给序号就是当前账号）
ow我的              查看自己的全部账号

【大神账号】（一人一条，存在数据库里）
ow账号              列出战网/大神账号，切换当前账号：ow账号 2
ow扫码              发二维码到聊天，扫完自动识别 role_id（推荐）
ow登录              给一次性网页链接，扫码 / 手机号密码 / 手动粘贴都能用
ow扫码状态          查看上一次扫码的进度（没扫完 / 已扫码 / 已失效）
 ow赛季 需要先登录自己的大神账号

【战绩】
ow今日 / ow昨日 / ow本周 / ow赛季
ow数据 [快速|竞技]     玩家详情卡片
ow对局 [序号] [英雄]   最近对局 / 直接看某局
ow单局 [序号] [英雄] [锐评开|锐评关] [全员关]
ow段位 [起始赛季] [结束赛季]
ow同玩 战网A 战网B     开黑胜率

【进阶】
ow快速强度 / ow竞技强度 [对局数 3-12]
ow快速云图 / ow竞技云图 [赛季] / ow地图云图
ow威能 英雄名 / ow英雄 英雄名 [快速|竞技] [段位]
ow分布 [快速|竞技] [段位]
ow对比 战网A 战网B [英雄] [快速|竞技] [赛季]
ow百科 英雄名 [问题]

【榜单与资讯】
ow省榜 省份 tank|dps|healer|open
ow绝活榜 省份 英雄名 [开放]
ow商店 / ow赛事 / ow活动 / ow更新 [latest|small|big]
owbanpick [快速|竞技] [段位] / owmappick / ow皮肤 关键词
ow猜猜

【订阅与群配置】
ow订阅 / ow退订     每天定时推送今日战绩（先绑定）
ow群配置            按群开关进度提示 / 回复 @（需群管理员）

【管理】（需要管理员）
ow后端部署 / ow后端状态 / ow后端更新
ow后端停止 / ow后端重启 / ow后端部署日志 / ow后端日志
ow后端连通 / ow账号同步
ow维护 开|关
ow封禁 / ow解封 <用户ID> <指令名> / ow黑名单
ow管理帮助          管理指令的完整说明

【帮助】
ow帮助 / ow全部     这条完整清单
ow速查              一句话快速指南
"""


@sv_ow_help.on_fullmatch(("帮助", "help"), block=True)
async def ow_help(bot: Bot, ev: Event):
    await send_text(bot, ev, HELP_TEXT)

QUICK_GUIDE = """📌 快速指南

🔗 ow绑定 昵称#12345
🗂 ow账号 · ow账号 2（两个号时切当前账号）
🔑 ow扫码 登录自己的大神账号（ow赛季 必需）
📊 ow今日 · ow昨日 · ow本周 · ow赛季
📈 ow数据 · ow对局 · ow单局
💪 ow快速强度 · ow竞技强度
☁️ ow快速云图 · ow竞技云图 · ow地图云图
📖 ow百科 英雄名 · ow威能 英雄名
📋 全部功能发 ow帮助

💡 大部分指令都能带「战网ID」查别人，不用重新绑定
"""


@sv_ow_help.on_fullmatch("速查", block=True)
async def ow_quick_guide(bot: Bot, ev: Event):
    await send_text(bot, ev, QUICK_GUIDE)


@sv_ow_help.on_fullmatch("全部", block=True)
async def ow_all_commands(bot: Bot, ev: Event):
    await send_text(bot, ev, HELP_TEXT)
