"""帮助图渲染：把 :mod:`owstats.help.data` 的分组数据画成一张长图。

宿主（GsCore）自带 ``get_new_help``：banner + 分组条 + 指令卡片，贴图与字体
都由 Core 提供。这里只做三件事：

1. 把本项目的数据结构转成宿主认识的 ``PluginHelp``；
2. 传入 OW 风格的 banner / 背景 / 分组条 / 卡片贴图（``help/textures``）；
3. **任何一步失败都退回纯文本**——帮助是兜底功能，不能因为缺 Pillow 或宿主
   API 变动就完全看不到指令表。

只有一条渲染路径、一张图：管理分组和普通分组一起渲染，不给宿主传 ``pm``，
所以所有人都拿到同一张图，宿主缓存键里那个 ``pm`` 后缀也不再影响内容。
"""

from __future__ import annotations

from pathlib import Path

from gsuid_core.logger import logger

from ..const import PLUGIN_NAME
from ..version import OverwatchStatsVersion
from .data import HELP_SECTIONS, build_plugin_help

TEXTURE_DIR: Path = Path(__file__).parent / "textures"
ICON_PATH: Path = Path(__file__).parent.parent.parent / "ICON.png"

# 卡片列数：4 列在手机上仍能看清指令名，3 列会把长图拉得更高。
# 各组条目数尽量取 4 的倍数，避免末行只剩一张卡片。
COLUMN = 4


def _prefix() -> str:
    """取宿主实际生效的指令前缀；插件未注册时退回 ``ow``。

    帮助图里每条指令写成「前缀 + eg」，前缀必须与 ``Plugins(force_prefix=...)``
    一致，否则用户在群里照着图发会被当成普通聊天。
    """
    try:
        from gsuid_core.sv import get_plugin_available_prefix

        return get_plugin_available_prefix(PLUGIN_NAME) or "ow"
    except Exception:  # noqa: BLE001 - 取不到前缀时用项目默认值，不该让帮助失败
        return "ow"


def _texture(name: str):
    """读一张贴图；缺失时返回 ``None``，由宿主回落到自带的深色默认图。

    ``banner_bg.jpg`` 是真实游戏截图裁出来的头图（左侧压暗以便叠白字），
    不是程序画的装饰。
    """
    from PIL import Image

    path = TEXTURE_DIR / name
    if not path.is_file():
        return None
    return Image.open(path)


async def render_help() -> bytes | None:
    """渲染帮助图，返回 JPEG 字节。

    所有人看到的是同一张图（含管理分组），不再按 ``user_pm`` 分版本。

    Returns:
        JPEG 字节；渲染不可用（缺依赖 / 宿主 API 变动 / 无图标）时返回 ``None``，
        由调用方回退到 ``help.data.help_text()`` 的纯文本。
    """
    from gsuid_core.help.draw_new_plugin_help import get_new_help
    from PIL import Image

    plugin_help = build_plugin_help(HELP_SECTIONS)
    if not plugin_help:
        return None

    try:
        if ICON_PATH.is_file():
            plugin_icon = Image.open(ICON_PATH).convert("RGBA")
        else:
            # 宿主把图标当粘贴掩码，非 RGBA 会抛 bad transparency mask
            plugin_icon = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
            logger.warning("[OverwatchStats] 帮助图标缺失，使用占位图标")

        kwargs: dict[str, object] = {
            # 必须用 PLUGIN_NAME：宿主的帮助缓存键就是 plugin_name（图片文件名
            # ``<plugin_name>_<pm>.jpg`` + 内存 cache），写死字符串会在插件目录改名后
            # 与 clean_plugin_help(PLUGIN_NAME) 对不上——热重载清不掉旧图，改了帮助
            # 内容后用户永远看到缓存的那张。
            "plugin_name": PLUGIN_NAME,
            "plugin_info": {f"v{OverwatchStatsVersion}": ""},
            "plugin_icon": plugin_icon,
            "plugin_help": plugin_help,
            # eg 里不写前缀，由宿主拼成「ow绑定 昵称#12345」
            "plugin_prefix": _prefix(),
            "help_mode": "dark",
            "banner_sub_text": "为荣誉而战 · 数据来自 Overstats",
            "column": COLUMN,
            # 只有一张图，缓存键固定；改了 HELP_SECTIONS 记得让用户重载插件
            # （Core 重载时会调 clean_plugin_help 清掉旧图）。
            "enable_cache": True,
        }
        for key, name in (
            ("banner_bg", "banner_bg.jpg"),
            ("help_bg", "bg.jpg"),
            ("cag_bg", "cag_bg.png"),
            ("item_bg", "item.png"),
        ):
            texture = _texture(name)
            if texture is not None:
                kwargs[key] = texture

        return await get_new_help(**kwargs)  # type: ignore[arg-type]  # 宿主未给该函数的参数类型
    except ImportError as exc:
        logger.warning(f"[OverwatchStats] 帮助图依赖缺失，改用文本: {exc}")
        return None
    except Exception as exc:  # noqa: BLE001 - 帮助渲染失败必须回退文本，不能把异常抛给用户
        logger.warning(f"[OverwatchStats] 帮助图渲染失败，改用文本: {exc}")
        return None
