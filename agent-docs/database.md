# 数据表与迁移

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：表模型怎么写、为什么必须 `extend_existing`、建表与补列在哪跑、网页「数据库管理」页怎么出现、什么该进数据库。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 什么该进数据库

| 数据 | 存哪 | 理由 |
|---|---|---|
| 用户账号（战网 + 大神凭据） | `GsData.db` 的 `overwatchaccount` | **一行 = 一个账号**：`uid` 战网 ID、`role_id` / `token` 大神凭据、`is_default` 当前账号 |
| 群级偏好（进度提示、回复 @） | `data/OverwatchStats/group_config.json` | 量小、读写频繁、管理员可直接看 |
| 锐评每日计数 | `data/OverwatchStats/ai_review_usage.json` | 按天滚动，丢了不影响正确性 |
| 部署状态 | `data/OverwatchStats/backend_state.json` | 排障用，随部署重写 |

判断顺序：**用户级 → 数据库表；群级/瞬态 → 数据目录 JSON；插件级且全局唯一 → 配置项**。

插件配置里**禁止**存用户级数据：配置全局只有一份，谁写谁覆盖（这正是大神凭据从配置搬进数据库的原因）。

## 2. 表模型：继承 `BaseModel`（不是 `Bind`），加 `extend_existing`

```python
from typing import Any, Dict, Optional
from gsuid_core.utils.database.base_models import BaseModel
from sqlmodel import Field


class OverwatchAccount(BaseModel, table=True):
    __table_args__: Dict[str, Any] = {"extend_existing": True}

    uid: Optional[str] = Field("", title="战网ID")
    role_id: Optional[str] = Field("", title="大神role_id")
    token: Optional[str] = Field("", title="大神token")
    note: Optional[str] = Field("", title="备注")
    is_default: Optional[int] = Field(0, title="是否当前账号")
```

三条必须遵守：

- **`__table_args__ = {"extend_existing": True}`**：插件热重载会**重新 import 本模块**，没有这行 sqlalchemy 抛 `Table 'x' is already defined`，整个插件 import 失败（指令与路由一起消失，现象是「插件没了」）。
- **继承 `BaseModel`**：自带 `user_id` / `bot_id` 列与 `select_rows` / `insert_data` / `update_data_by_xx` / `delete_row` 等基类方法，天然多平台多 Bot 隔离；业务语义列复用 `uid`。
  **不要用 `Bind`**：它只是 `BaseModel` + 一个 `group_id`，那是给「按群绑定」的插件用的（同一个 QQ 在不同群绑不同号）。本插件的账号属于**人**、跨群通用，留这一列只会让管理页多一列空白并误导使用者。历史库上残留的 `group_id` 由 `migrate.prune_unused_columns()` 启动时删掉。
- **新列一律可空**（`Optional[...] = Field(None)` 或默认值）：老表里已有数据，补列时带 `NOT NULL` 会直接失败。

已发布的列**不改名、不改类型**：Core 不会替你做数据迁移，改名等于把老用户数据留在旧列里静默失效。

## 3. 建表与补列：`schema.py`

GsCore 只在 **Core 启动**时跑一次 `SQLModel.metadata.create_all`；插件的「安装」「点重载」走的是 `reload_plugin_async`，**不会**再建表。所以带新表的插件在装完之后仍然要重启容器才有表——除非插件自己建。

本项目的做法（照 XutheringWavesUID / RoverReminder 的约定）：

1. 新表模型加进 `owstats/schema.py` 的 `MODELS`（`create_all(tables=...)` 与补列都从这里取）；
2. 建表 + 补列在 `@on_core_start` 钩子里调 `ensure_schema()`：`create_all` 只建缺失的表，`missing_columns` 算出差集，逐条 `ALTER TABLE ... ADD COLUMN`（可空）；
3. 幂等：重复执行无副作用。

要点：

- 钩子用 `on_core_start`（不是 `on_core_start_before`）：插件安装与热重载都会重跑，因此「装完插件」「点重载」即可生效。
- 建表失败**不能**阻断其余功能：`owstats/__init__.py` 里 catch 住记 error，让指令与路由先起来。
- 引擎未初始化时要给人话：`ensure_schema()` 在 engine 还是空字符串时抛「GsCore 数据库引擎尚未初始化，无法建表」，而不是 `AttributeError`。
- 模块级**不要**碰数据库（import 期引擎可能还没就绪）；一切放到钩子或请求期。

## 4. 网页「数据库管理」页要单独登记

那个页面**不看**表结构，只列 `site.plugins_page` 里注册过的 `GsAdminModel`——没登记的表在页面上根本不存在（表里有没有数据都一样）。

```python
# owstats/admin_models.py
from gsuid_core.webconsole.mount_app import GsAdminModel, PageSchema, site

from .accounts import OverwatchAccount

@site.register_admin
class OverwatchAccountAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="账号", icon="fa fa-id-card")  # type: ignore - 宿主类型未声明 icon
    model = OverwatchAccount
```

- 插件名由 Core 从调用栈路径推出（`plugins/OverwatchStats/...`），不用手写。
- 热重载时 Core 先 `unregister_plugin_admins` 清旧的，重复 import 不会累积。
- `label` 用中文业务名（用户能认出来的叫法），`icon` 用 FontAwesome 类名。
- 新增表 = `MODELS` 加一项 + `admin_models.py` 加一个 `GsAdminModel`，**两处都要**。

## 5. 查询写法

- 一律 `await` 基类方法（`select_data` / `insert_data` / `update_data` / `delete_data`），不自己拼 SQL、不开 session。
- 账号表（`overwatchaccount`）一人多行：读全部用 `select_rows(user_id=..., bot_id=...)`，
  排序**只按 `id`（插入顺序）**——不能把默认那条提到最前，否则切一次账号列表顺序就变了，
  `ow账号 2` 前后指向的就不是同一个账号。当前账号靠 `is_default` 找，不靠位置。
- **一行 = 一个账号**：`uid` 是战网 ID、`role_id`/`token` 是挂在它上面的大神凭据。
  `ow赛季` 直接读当前账号这一行，不需要 join，也不存在「战网和大神对不上」。
- 改单行**必须**按主键（`accounts._update_row()` 就是唯一入口：`update_data_by_xx({"user_id": …, "bot_id": …, "id": row_id}, **data)`）或 `delete_row(**data)`；
  ⚠️ `update_data(user_id, bot_id, **data)` 会更新该用户的**全部行**，多行表里用它等于数据事故。
- 跨 ORM 边界时转成 `@dataclass(frozen=True)` 快照（见 `accounts.Account`），不要把 row 对象传到别的层。
- 旧的两张表（`overwatchbind` / `overwatchdashen`）在插件启动时由 `migrate.merge_legacy_accounts()`
  合并进账号表（幂等；新表非空就跳过），之后代码不再读写它们。
- 数据库异常要兜住，**但别一律当「没有数据」**：读列表失败可以退化成空（`accounts._rows` 记 `error` 后返回 `[]`，一次读库抖动不该让整条查询指令崩），而**写凭据失败必须报错**——把失败当成功，用户会以为已经登录成功。判据：这一步失败会不会让用户做出错误决定。

## 6. 反例

```python
# ❌ 漏 extend_existing：热重载时整个插件 import 失败
class OverwatchBind(Bind, table=True):
    uid: Optional[str] = Field(None)

# ❌ 新表只加模型，忘了登记 MODELS → 装完插件后表不存在
# ❌ 新表只登记 MODELS，没加 admin_models → 网页里看不到、排障得进容器
# ❌ 把 token 存进插件配置：全局一份，谁登录谁覆盖
```
