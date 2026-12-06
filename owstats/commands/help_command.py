"""帮助指令：`ow帮助` 出图，`ow速查` 出文本。

帮助内容只在 :mod:`owstats.help.data` 维护一份，图片由 :mod:`owstats.help.render`
渲染；渲染不可用（缺 Pillow / 宿主 API 变动）时自动退回同一份数据生成的文本，
所以「图」和「文本」永远不会各说一套。
"""

from __future__ import annotations

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..help import QUICK_GUIDE, help_text, render_help
from ..reply import send_image, send_text

sv_ow_help = SV("ow帮助", priority=5)


@sv_ow_help.on_fullmatch(
    ("帮助", "help"),
    block=True,
    to_ai="""查看本插件全部指令的一览图（分组、图标、示例）。
用户问「这个插件能干什么」「守望战绩怎么查」「有哪些指令」「怎么用」时调用。
会生成一张图片资源，需要你立刻发给用户，不要复述图里的列表。

Args:
    text: 无需参数，留空即可。
""",
    timeout=120,
    background=True,
    covers=[
        "本插件的指令总览图",
    ],
    aliases=[
        "守望先锋·帮助",
        "守望先锋·有哪些指令",
    ],
)
async def ow_help(bot: Bot, ev: Event):
    """完整指令表：优先发图片，渲染失败发文本。所有人拿到的是同一张图。"""
    image = await render_help()
    if image is not None:
        await send_image(bot, ev, image)
        return
    await send_text(bot, ev, help_text())


@sv_ow_help.on_fullmatch(
    "速查",
    block=True,
    to_ai="""查看最常用指令的一句话速查（不用出图，直接给文本）。
用户问「最常用的是什么」「速查」「怎么快速上手」时调用。

Args:
    text: 无需参数，留空即可。
""",
    timeout=60,
    background=True,
    covers=[
        "本插件的高频指令速查图",
    ],
    aliases=[
        "守望先锋·速查",
        "守望先锋·常用指令",
    ],
)
async def ow_quick_guide(bot: Bot, ev: Event):
    await send_text(bot, ev, QUICK_GUIDE)
