# 配置项

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：配置在哪里声明、字段怎么写、页面排版约定、读取方式、三处同步、能复用 Core 就不重复配。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 配置就是一份字典

`owstats/config.py`：

```python
CONFIG_DEFAULT = {
    "login_url": GsStrConfig("登录页地址", "对外提供登录页的地址，形如 https://ow.example.com", ""),
    "subscribe_hour": GsIntConfig("推送时间（点）", "每天几点推送，0-23", 21, max_value=23),
}
CONFIG = StringConfig("OverwatchStats", CONFIG_PATH, CONFIG_DEFAULT)   # CONFIG_PATH = data/OverwatchStats/config.json

def get_config(key: str) -> Any:
    return CONFIG.get_config(key).data
```

- **没有第二处声明**：网页控制台的配置页由这份字典渲染，`data/OverwatchStats/config.json` 是它的落盘副本。改配置项只改这里。
- 参数顺序固定：`(中文标题, 说明, 默认值[, 约束])`。标题是用户在页面上看到的那一行，说明是标题下的小字；默认值必须能在「用户什么都不改」时正常工作。
- 读取统一 `cfg.get_config("key")`，不在业务代码里碰 `CONFIG.config[...]`（唯一例外是 `runtime.config_snapshot()` 拍平给部署子系统）。

## 2. 可用字段类型

| 类型 | 用途 | 本项目例子 |
|---|---|---|
| `GsStrConfig` | 字符串、地址、路径 | `overstats_api_url`、`login_url` |
| `GsIntConfig` | 整数，可带 `max_value` / `min_value` | `backend_port`、`subscribe_hour` |
| `GsBoolConfig` | 开关 | `subscribe_enabled`、`maintenance_lock` |
| `GsFloatConfig` | 小数 | 限流参数 |
| `GsListStrConfig` | 字符串列表（每行一项） | `whitelist_users`、`whitelist_groups` |

GsCore 还提供 `GsButtonConfig`（按钮回调）、`GsDivider`（分割线）、`GsRepeatGroupConfig`（可重复组）、`options=[...]`（下拉）、`regex=`（校验）、`secret=True`（掩码）等能力。**本项目只用其中一部分**（见下节），需要新能力时先确认 Core 版本支持，再同步 README 说明。

## 3. 页面排版约定（与其它 Gs 插件一致）

- **平铺**，按「填了就生效」的顺序排：登录 → 后端/部署 → 输出 → 查询参数与赛季 → AI 锐评 → 高级（代理、备用地址、日志） → 订阅 → 维护与白名单（顺序即 `CONFIG_DEFAULT` 的书写顺序）。标题即分组，**不加 `GsDivider`**。
- **不放按钮**：一键安装、检查状态这类动作交给指令（`ow后端 部署` / `ow后端 状态`），配置页只承载「设置」。
- **敏感项必须 `secret=True`**：本项目现在的凭据（token / role_id）都在数据库里、不进配置，所以当前**没有** `secret=True` 的项；将来一旦往配置里加 token / 密码 / api_key，必须 `secret=True`，且记住掩码只影响展示、落盘仍是明文 JSON——日志里同样不能打印。
- 下拉项用 `options=[...]`（如 `progress_style` 的 `emoji/text/none`），不要留自由文本让用户猜。
- **GsCore 没有「贴表情」**：下行消息段只有 text/image/at/node/record/video/file 这些，AstrBot 版用 `set_msg_emoji_like` 在消息上贴表情，GsCore 侧没有对应接口（核心也不提供任意 API 透传）。所以 `progress_style` 只能是文字形态，默认 `none`，别在说明里承诺表情反馈。

## 4. 能复用 GsCore 的就不重复声明

| 能力 | 用谁的配置 | 插件侧做法 |
|---|---|---|
| 模型凭据（AI 锐评） | Core 的 AI 配置（`data/ai_core/<provider>/`） | `deploy/manager.py` 直接读 Core 的 provider 配置 |
| HTTP(S) 代理 | Core 的 WebFetch 代理 | `net.py`：Core 代理 → 环境变量 → 直连 |
| Git 加速 | Core 的「Git 镜像源」 | `deploy/git_ops.py` 读取，没配时用内置公共前缀 |

判断标准：**同一个值如果 Core 已经让用户配过一次，就不再要第二遍**。插件只保留 Core 没有的东西（大神专用代理、备用后端地址、限流参数、业务开关）。

## 5. 新增配置项：三处同步

1. `CONFIG_DEFAULT` 加条目（标题、说明、默认值、约束）；
2. 代码里的读取点用 `cfg.get_config("key")`，并对非法值给回退（`int(x or 默认)` + 范围钳制，见 `ai_limit._today_key`、`subscribe._push_hour`）；
3. `README.md` 的配置表加一行（默认值要与代码一致）。

其中 README 只收「必填 + 用户会主动改」的项（尺度见 [`readme.md`](readme.md)），纯内部/自动推断项不进 README，但**配置项自带的说明必须写清**——那是用户在配置页上唯一能看到的解释。引用配置项时统一写「中文名（`key`）」，中文名取配置项的标题（不是说明），见 [`readme.md`](readme.md) §4。

改名 / 删除配置项同样三处一起改；旧 JSON 里遗留的 key 由 Core 侧忽略，不需要迁移脚本，但**不能复用一个语义已变的 key**（用户手里的旧值会被当成新语义生效）。

## 6. 读取约定

- 读取点集中在使用处，不做「启动时把所有配置读进全局变量」——配置改完点保存后应立即生效，不要求重启。
- 每个读取点都要假设值可能为空 / 是旧版本写入的类型（JSON 里 `"21"` 是字符串）：转换失败用默认值并记 `warning`，不抛异常。
- 不要在 import 期读配置做副作用决策（如「注册哪几个触发器」）；需要的话在 `@on_core_start` 里做。
- 需要「一次读一批」时（部署子系统）用 `runtime.config_snapshot()` 拍平，避免部署过程中配置抖动。

## 7. 反例

```python
# ❌ 在命令里硬编码阈值，用户改不了
if used >= 3:

# ✅ 配置项 + 回退
limit = int(cfg.get_config("ai_review_daily_limit") or 3)

# ❌ 配置页加分割线与按钮，和别的 Gs 插件风格不一致
GsDivider(), GsButtonConfig("一键部署", ...)

# ✅ 动作交给指令
# owstats/commands/admin.py: @sv_ow_admin.on_command("后端")  # ow后端 <动作>
```
