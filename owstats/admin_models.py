"""把本插件的表注册到 GsCore 网页控制台的「数据库管理」页面。

为什么需要这个文件：那个页面**不看**表结构，只列 ``site.plugins_page`` 里注册过的
``GsAdminModel``（见 ``gsuid_core/utils/database/admin_api.py:_collect_admin_models``）。
没注册的插件在页面里根本不出现，表里有没有数据都一样。

注册靠 ``@site.register_admin`` 装饰器，插件名由 GsCore 从调用栈路径推出
（``gsuid_core/plugins/<插件目录>``），所以这里的类会挂到 OverwatchStats 名下；
热重载时 GsCore 会先 ``unregister_plugin_admins`` 清掉旧的，不会重复累积。
"""

from __future__ import annotations

from gsuid_core.webconsole.mount_app import GsAdminModel, PageSchema, site

from .binding import OverwatchBind
from .dashen import OverwatchDashen


@site.register_admin
class OverwatchBindAdmin(GsAdminModel):
    """战网 ID 绑定表（用户 ↔ 昵称#12345）。"""

    pk_name = "id"
    page_schema = PageSchema(label="战网绑定", icon="fa fa-link")  # type: ignore - icon 未在宿主类型里声明
    model = OverwatchBind


@site.register_admin
class OverwatchDashenAdmin(GsAdminModel):
    """用户级大神凭据（一人一条：role_id + token）。"""

    pk_name = "id"
    page_schema = PageSchema(label="大神账号", icon="fa fa-key")  # type: ignore - 同上，宿主类型缺 icon 字段
    model = OverwatchDashen
