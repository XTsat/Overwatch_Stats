"""网页子模块：扫码登录、一键登录页与配置页按钮。"""

from . import buttons, login, qr_login  # noqa: F401 - import 即注册路由与按钮

__all__ = ["buttons", "login", "qr_login"]
