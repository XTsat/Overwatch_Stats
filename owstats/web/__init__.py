"""网页子模块：扫码登录、密码登录与登录页。"""

from . import login, pwd_login, qr_login  # noqa: F401 - import 即注册路由

__all__ = ["login", "pwd_login", "qr_login"]
