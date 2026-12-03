"""OverwatchStats —— GsCore 插件入口（package 布局）。

GsCore 的 ``load_plugin`` 对「有 ``__init__.py``、无 ``__full__.py``/``__nest__.py``、
也没有同名子目录」的插件目录按 **单个插件包** 处理，只会 import 本文件。
所以真正实现在同名子包 ``owstats/`` 里，这里负责把它带进来完成注册。
"""

from __future__ import annotations

from .owstats import OverwatchStatsVersion  # noqa: F401
from .owstats import commands as _commands  # noqa: F401
from .owstats import web as _web  # noqa: F401

__all__ = ["OverwatchStatsVersion"]
