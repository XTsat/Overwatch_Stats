"""指令模块：import 即注册（SV 在模块级声明）。"""

from . import (
    admin,
    bind,
    charts,
    group_config,
    guess,
    help_command,
    info,
    login,
    players,
    qr,
    subscribe,
    summary,
)  # noqa: F401

__all__ = [
    "admin",
    "bind",
    "charts",
    "group_config",
    "guess",
    "help_command",
    "info",
    "login",
    "players",
    "qr",
    "subscribe",
    "summary",
]
