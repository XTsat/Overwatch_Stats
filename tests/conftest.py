"""测试环境：把 GsCore 的可选依赖桩掉，使纯逻辑可离线单测。

这些测试**不**启动 GsCore，只覆盖本插件自己的纯函数与配置结构；
与运行时强耦合的部分（指令派发、网页路由）由容器内的冒烟脚本覆盖。
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest


class _Any:
    """万能桩：任何属性访问/调用都返回自身，足以让 import 通过。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __getattr__(self, name: str) -> "_Any":
        return _Any()

    def __call__(self, *args: Any, **kwargs: Any) -> "_Any":
        return _Any()

    def __iter__(self):
        return iter(())

    def __int__(self) -> int:
        return 0

    def __float__(self) -> float:
        return 0.0

    def __bool__(self) -> bool:
        return False


def _module(name: str, **attrs: Any) -> None:
    if name in sys.modules:
        return
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module


class _Logger:
    def __getattr__(self, name: str):
        return lambda *a, **k: None


# ── gsuid_core 桩 ────────────────────────────────────────────────
_module("gsuid_core")
# 让 gsuid_core 成为真正的包，才能挂子模块
sys.modules["gsuid_core"].__path__ = []  # type: ignore[attr-defined]
_module("gsuid_core.logger", logger=_Logger())
_module("gsuid_core.data_store", get_res_path=lambda *a, **k: __import__("pathlib").Path("/tmp/owstats_test"))
_module("gsuid_core.bot", Bot=_Any)
_module("gsuid_core.models", Event=_Any)
class _MessageSegment:
    """MessageSegment 的桩：真实实现是带静态方法的类，插件用 MessageSegment.text(...)。"""

    @staticmethod
    def text(content: str) -> dict:
        return {"type": "text", "data": content}

    @staticmethod
    def image(data: object) -> dict:
        return {"type": "image", "data": data}

    @staticmethod
    def node(nodes: object) -> dict:
        return {"type": "node", "data": nodes}


_module("gsuid_core.segment", MessageSegment=_MessageSegment)

# 触发器注册记录：结构测试用来断言「哪些指令开放给 AI、危险指令是否被排除」。
SV_CALLS: list[dict[str, Any]] = []


class _SV:
    """SV 的桩：注册装饰器原样返回被装饰函数，并记下触发器的注册参数。"""

    def __init__(self, name: Any = "", **kwargs: Any) -> None:
        self.name = str(name)

    def __getattr__(self, name: str):
        def _decorator(*args: Any, **kwargs: Any):
            def _wrap(func: Any) -> Any:
                SV_CALLS.append(
                    {
                        "sv": self.name,
                        "type": name,
                        "keyword": args[0] if args else kwargs.get("keyword"),
                        "func": getattr(func, "__name__", ""),
                        "to_ai": str(kwargs.get("to_ai") or ""),
                        "timeout": kwargs.get("timeout"),
                    }
                )
                return func

            return _wrap

        return _decorator


_module("gsuid_core.sv", SV=_SV, Plugins=_Any)

# ── GsCore AI Core 桩：知识/别名/工具注册与 LLM 上下文 ──────────
_module("gsuid_core.ai_core")
sys.modules["gsuid_core.ai_core"].__path__ = []  # type: ignore[attr-defined]
_module("gsuid_core.ai_core.models", KnowledgePoint=lambda **kwargs: dict(kwargs), ToolContext=_Any)


def _ai_tools(func: Any = None, **kwargs: Any) -> Any:
    """``@ai_tools`` 的桩：原样返回函数，测试直接调用工具函数本身。"""
    if func is None:
        return lambda inner: inner
    return func


_module(
    "gsuid_core.ai_core.register",
    ai_tools=_ai_tools,
    ai_entity=lambda *args, **kwargs: None,
    ai_alias=lambda *args, **kwargs: None,
)
_module("pydantic_ai", RunContext=_Any)
_module("gsuid_core.server", on_core_start=lambda *a, **k: (lambda f: f), on_core_start_before=lambda *a, **k: (lambda f: f))
class _FakeApp:
    """FastAPI app 的桩：记录注册的路由装饰器即可。"""

    def __init__(self) -> None:
        self.routes: list[str] = []

    def get(self, path: str, **kwargs: Any):
        self.routes.append(("GET", path))
        return lambda func: func

    def post(self, path: str, **kwargs: Any):
        self.routes.append(("POST", path))
        return lambda func: func


FAKE_APP = _FakeApp()
_module("gsuid_core.web_app", app=FAKE_APP)


class _PageSchema:
    def __init__(self, label: str = "", icon: str = "") -> None:
        self.label = label
        self.icon = icon


class _AdminSite:
    """site 的桩：register_admin 原样返回被装饰类，并记录插件页。"""

    def __init__(self) -> None:
        self.plugins_page: dict[str, list] = {}
        self.registered: list = []

    def register_admin(self, *admin_cls):
        self.registered.extend(admin_cls)
        return admin_cls[0] if admin_cls else (lambda cls: cls)


_module(
    "gsuid_core.webconsole",
)
_module(
    "gsuid_core.webconsole.mount_app",
    GsAdminModel=type("GsAdminModel", (), {"model": None, "pk_name": "id", "page_schema": None}),
    PageSchema=_PageSchema,
    site=_AdminSite(),
)
_module("gsuid_core.utils")
_module("gsuid_core.utils.database")
class _BindBase:
    """Bind 基类的桩：能被子类继承，忽略 table= 之类的类关键字。"""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__()


_module("gsuid_core.utils.database.base_models", Bind=_BindBase, BaseModel=_BindBase)
_module("gsuid_core.utils.plugins_config")
_module("gsuid_core.utils.plugins_config.gs_config", StringConfig=_Any)
_module(
    "gsuid_core.utils.plugins_config.models",
    ButtonState=_Any,
    GsBoolConfig=_Any,
    GsButtonConfig=_Any,
    GsDivider=_Any,
    GsFloatConfig=_Any,
    GsIntConfig=_Any,
    GsListStrConfig=_Any,
    GsRepeatGroupConfig=_Any,
    GsStrConfig=_Any,
)
_module("gsuid_core.utils.plugins_config.button_action", ButtonReport=_Any, register_config_button=lambda *a, **k: None)
_module("gsuid_core.config", core_config=_Any())
class _Gss:
    """GsServer 单例的桩：真实对象有 active_bot 字典，插件后台推送依赖它。"""

    def __init__(self) -> None:
        self.active_bot: dict[str, Any] = {}


GSS = _Gss()
_module("gsuid_core.gss", gss=GSS)
_module("gsuid_core.subscribe", gs_subscribe=_Any())


class _Scheduler:
    """scheduler 桩：装饰器原样返回函数，get_jobs 返回空。"""

    def scheduled_job(self, *args, **kwargs):
        return lambda func: func

    def get_jobs(self):
        return []


_module("gsuid_core.aps", scheduler=_Scheduler())
_module("sqlmodel", Field=lambda *a, **k: None, SQLModel=_Any)

_module("gsuid_core.help")
_module("gsuid_core.help.utils", register_help=lambda *a, **k: None)
_module("PIL")
_module("PIL.Image", Image=_Any)


# ── 内存表夹具：让「多行」语义可离线单测 ──────────────────────
class _FakeRow:
    """模拟一条 ORM 行：任意列都能读写成属性。"""

    def __init__(self, **fields):
        self.__dict__.update(fields)


@pytest.fixture()
def fake_table(monkeypatch):
    """把表模型换成内存实现，支持 select_rows / insert_data / update_data_by_uid / delete_row。

    只用列名做等值过滤，足以覆盖本插件所有读写路径；返回行列表，供断言检查。
    """
    def _install(model):
        rows: list[_FakeRow] = []

        def _match(row, data):
            return all(getattr(row, key, None) == value for key, value in data.items())

        async def _select_rows(**data):
            return [row for row in rows if _match(row, data)]

        async def _insert_data(user_id, bot_id, **data):
            rows.append(_FakeRow(id=len(rows) + 1, user_id=str(user_id), bot_id=str(bot_id), **data))
            return 0

        async def _update_data_by_uid(uid, bot_id=None, **_ignored):
            data = _ignored
            for row in rows:
                if getattr(row, "uid", None) != uid:
                    continue
                if bot_id is not None and getattr(row, "bot_id", None) != bot_id:
                    continue
                for key, value in data.items():
                    setattr(row, key, value)
            return 0

        async def _update_data_by_xx(by, **data):
            for row in rows:
                if all(getattr(row, key, None) == value for key, value in by.items()):
                    for key, value in data.items():
                        setattr(row, key, value)
            return 0

        async def _delete_row(**data):
            before = len(rows)
            rows[:] = [row for row in rows if not _match(row, data)]
            return 1 if len(rows) != before else 0

        async def _get_all_data():
            return list(rows)

        for name, fn in (
            ("select_rows", _select_rows),
            ("insert_data", _insert_data),
            ("update_data_by_uid", _update_data_by_uid),
            ("update_data_by_xx", _update_data_by_xx),
            ("delete_row", _delete_row),
            ("get_all_data", _get_all_data),
        ):
            monkeypatch.setattr(model, name, fn, raising=False)
        return rows

    return _install


@pytest.fixture()
def sv_calls() -> list[dict[str, Any]]:
    """本进程内注册过的触发器（由 ``_SV`` 桩记录），供 AI 接线结构测试断言。"""
    return SV_CALLS
