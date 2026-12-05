# AGENTS.md — OverwatchStats（GsCore 插件）

> 本文件是任何 AI 编码代理（agent）进入本仓库时的**必读入口**：身份、必须遵守的硬规则、细则索引。
> 规范正文按主题外置在 `agent-docs/`，**动手前按索引读对应页**（不在自动注入范围内，用 `read` 打开）。
>
> 适用项目：**GsCore（`gsuid_core`）插件**，Python ≥3.10，package 布局，指令前缀 `ow`。
>
> **规范版本**：v1.1.0（2026-12-05） —— 回填项目内容时**不改本行**；只有从上游合并到新版本时才更新它。
> **上游基线**：`templates/astrbot-plugin` **v0.4.2（2026-12-04）** —— 版本号一致 ≠ 正文齐全：锚点类别（日志来源、多会话并行、禁止整文件覆盖、更新流程）要能在正文里逐条搜到，缺一条就是那一类规则静默失效。
> **来源**：入口 + `agent-docs/` 外置的骨架照 [agent-templates](https://github.com/XTsat/agent-templates) 的 `templates/astrbot-plugin`（`generic` 兜底），**规则按 GsCore 口径重写**——本仓库是 GsCore 插件，不是 AstrBot 插件。宿主 API 的权威来源是官方文档：<https://docs.sayu-bot.com/>（AI 能力见 [AI Core 插件开发](https://docs.sayu-bot.com/AIFeatures/ai_core_api_for_plugins.html)）。
> 用户说「更新 AGENTS」时：拉取上游模板最新版 → 与本地逐节比对（**含 `agent-docs/` 各页**），同时对照现状代码与本机 `gsuid_core` 源码复核事实性描述 → 合并（保留本项目已回填的插件名、前缀、目录结构与特有约定）→ 展示 diff 与改动清单，等用户确认后落盘，并把头部「规范版本」与「上游基线」改成合并到的版本。上游 `tools/sync-check.sh` 按 AstrBot 口径写死（要求 `from astrbot.api import logger`），**本仓库不能直接跑**，等价自查命令见 [`agent-docs/code.md`](agent-docs/code.md)。**`agent-docs/` 必须整个带走**（缺页 = 那类规则静默失效）；**禁止整文件覆盖**。

---

## 1. 项目概览

守望先锋国服战绩查询插件：绑定战网 ID 后，群内发 `ow今日` 就能拿到战绩图。
**图片全部由后端（Overstats）渲染**，插件只做三件事：解析指令 → 请求后端 → 把图发出去；插件自己不画战绩图。

**只支持 GsCore**（AstrBot 版在原仓库 `astrbot_plugin_overwatch_stats` 独立维护）。跨端移植的想法先与用户确认，不默认双端同仓。

模块清单与各层职责见 [`agent-docs/structure.md`](agent-docs/structure.md)。

## 2. 目录结构与架构

硬约束：

- **package 布局**：根目录 `__init__.py` 只做「带进子包 + 启动钩子」，实现在同名子包 `owstats/`。**不改用 nested**（nested 要求子目录名与插件目录名逐字一致，仓库改名即断）。
- **目录名即插件名**：仓库目录必须叫 `OverwatchStats`，与 `Plugins(name="OverwatchStats")`、`register_help("OverwatchStats", ...)` 一致。
- **依赖方向单向**：入口 / `commands/` → `context`、`reply`、`args` → `backend`、`accounts` → `config`、`const`；模块级不反向 import 指令模块（`context`/`reply` 现有的函数内延迟 import 是已知妥协，改群配置时抽走）。

新增文件按 [`agent-docs/structure.md`](agent-docs/structure.md) 的归属表归位，照相邻相似文件的写法动手。

## 3. 技术栈与依赖

Python ≥3.10（GsCore 容器实测 3.12）、`httpx` 是唯一硬依赖、`ruff`（line-length 120）+ 既有 `pytest` 用例做验证（**只跑存量，不新增**，见 §11）。
重依赖**惰性加载**：`playwright`（扫码登录）、`PIL`（图片压缩、帮助图标）延迟到启动钩子或函数内 import，缺失时给可读提示，不让插件加载失败。
不引渲染库、ORM 之外的框架或日志库；依赖只进 `pyproject.toml`。细则见 [`agent-docs/code.md`](agent-docs/code.md)。

## 4. 核心代码规范

硬规则（细节与正反例见 [`agent-docs/code.md`](agent-docs/code.md)）：

- **日志唯一来源** `from gsuid_core.logger import logger`，每条以 `[OverwatchStats]` 开头并可带域（`[OverwatchStats][部署]`）；禁用 `import logging` 与第三方日志库。**存量代码同样受检**：不因「历史遗留 / 早先写法」豁免——仓库内（跳过 `.runs/`、`venv` / `.venv`、`__pycache__`、`site-packages`）不得出现 `import logging`、`logging.getLogger(`、`loguru`，自查命令见 [`agent-docs/code.md`](agent-docs/code.md)。
- **类型**：函数签名全量注解；跨模块契约写具体类型；`Any` 只留给「后端 JSON / 宿主未标类型」，`# type: ignore` 只用于宿主类型声明与实际不符处并同行注明原因。
- **禁止阻塞事件循环**：git / pip / 起进程一律 `asyncio.create_subprocess_exec`；浏览器、PIL 重处理走 `asyncio.to_thread`。
- **错误**：外部 IO 必须 try/except 并记日志；空 `except` 仅限幂等清理/兜底路径且同行写明理由；用户可见错误文案统一进 `const.FRIENDLY_UPSTREAM_ERRORS`。
- **敏感信息**：`token` / 密码不进日志、不进聊天、不进 URL 查询串；`role_id` 只在本人查自己状态时展示（`ow我的`），不做群广播、不写日志；凭据类配置项必须 `secret=True`。
- **用户数据只落** `data/OverwatchStats/`（`const.DATA_DIR`）；**禁止写插件自身目录**（更新/重装会覆盖）。
- **文案**：用户可见文本中文、动词开头，状态用项目既有 emoji 前缀（✅ 成功 / ❌ 失败 / ℹ️ 无内容 / 🛠 维护中）。

## 5. 指令与触发器

- 所有指令挂在 `ow` 前缀下，`allow_empty_prefix=False`，**不注册裸指令**（避免和别的插件撞车）。
- 分发顺序是「全匹配优先 → 优先级 → 关键字长度降序」，且命中后 `block=True` 即停：`on_command` 是 **startswith**、余下文本进 `ev.text`，所以 `ow扫码状态` 会先于 `ow扫码` 命中（走长度排序）。要表达精确相等就用 `on_fullmatch`（如 `ow速查` / `ow帮助`），别依赖注册顺序；一个域的子动作收进同一条 `on_command` + `ev.text` 更省触发器（`ow后端 <动作>` 就是这样）。
- 管理类指令用 `SV(..., pm=1)` 限制为管理员（GsCore 权限是 `user_pm`，0 = 主人、数字越大越低；**没有 AstrBot 那种 `@filter.permission_type` 装饰器**）。
- 新增 / 删除指令同步两处：`owstats/help/data.py` 的 `HELP_SECTIONS`（`ow帮助` 的图片与文本兜底都由它派生；**只有一张图**，管理组和其他组一样上同一张图、不按 `pm` 分版本、不另设管理帮助指令；别名只列一次）、README 指令表。

注册写法、参数解析、帮助同步、群配置与定时推送细则见 [`agent-docs/commands.md`](agent-docs/commands.md)。

## 6. 配置与数据表

- 全部配置项在 `owstats/config.py` 的 `CONFIG_DEFAULT` 里声明（GsCore `StringConfig` 家族），网页控制台自动渲染——**配置页就是这份字典，没有第二个地方**。
- 配置页**平铺**：不加 `GsDivider`、不放按钮（动作交给指令）、敏感项 `secret=True`。
- **能复用 GsCore 的就不重复声明**：模型凭据走 Core 的 AI 配置、Git 加速走 Core 镜像源、HTTP 代理走环境变量；只保留 GsCore 没有的（大神专用代理、备用后端地址、限流参数）。
- 新增配置项**三处同步**：`CONFIG_DEFAULT` + `get_config` 读取点 + README 配置表。
- 新增数据表**两处登记**：`owstats/schema.py` 的 `MODELS`（建表 + 补列）与 `owstats/admin_models.py` 的 `@site.register_admin`（否则网页「数据库管理」页看不到它）。

配置字段格式见 [`agent-docs/config.md`](agent-docs/config.md)，表模型与迁移见 [`agent-docs/database.md`](agent-docs/database.md)。

## 7. 后端与部署

后端（Overstats）是**图片的生产者**，契约只有一条：`POST` 端点 → 图片字节或结构化错误码（只认 200、校验图片魔数、超时默认 600s）。地址归一化、备用地址切换、错误码映射见 [`agent-docs/backend.md`](agent-docs/backend.md)。

部署子系统（`owstats/deploy/`）在本机克隆仓库、建 venv、装依赖、起进程、健康检查，是**唯一**允许起子进程的地方且全部异步；改动前先读 `agent-docs/backend.md` 的「部署与运维」节。

**什么时候装**：启动钩子只「已部署就启动」，未部署不在启动阶段安装；首次安装由 `owstats/autodeploy.py` 在**首条需要后端的指令**上按需触发（探活 → 就地起 / 后台装 / 冷却期只提示）。「后端地址」填了就是用户自己维护，一概跳过。新增需要后端的能力走 `context.render()` 即自动获得这层兜底。

## 8. AI 集成（GsCore AI Core）

**当前状态：已接入**——27 条只读触发器与 `ow扫码` 都带 `to_ai`（共 28 条），另有 3 个 `@ai_tools`（账号列表 / 切换 / 绑定）；知识与别名在 `owstats/ai.py` 注册。`ow登录`、解绑/删号/退登、运维、群配置、订阅、猜猜一律不接。落地清单见 [`agent-docs/ai.md`](agent-docs/ai.md) §9。

AI 能力的 API 口径**只以官方文档为准**，并以本机运行中的 `gsuid_core` 源码复核（文档滞后处按源码写）：<https://docs.sayu-bot.com/AIFeatures/ai_core_api_for_plugins.html>。

硬约束：

- AI 工具是**指令实现的包装**，不是第二套业务逻辑：先有函数被指令调用，再把它包成 `@ai_tools` 或给触发器加 `to_ai=`。
- 插件的 `category` 只能用 `common` / `default`（`self` / `buildin` / `meta` 是核心特权分类，插件声明会被重定向）。
- 有副作用的动作（部署、重启、封禁、登录写凭据）不给 AI 直接执行；给出对应指令让用户自己发。**例外**：切换当前账号、绑定战网（只改默认标记 / 新增一条记录，可逆，均需二次确认）、扫码登录（`ow扫码`，必须本人用手机扫码确认，token 不经过聊天）；解绑/删号/退登、网页登录链接与 token 提交仍不开放。
- 工具返回给模型的是**文本结论**，图片走 `bot.send` 发出，不把 base64 塞回上下文。

`to_ai` 桥接、工具注册、知识库与别名、`create_agent`、Skills 注册细则见 [`agent-docs/ai.md`](agent-docs/ai.md)。

## 9. 网页控制台

- 自定义页面 / 接口走 `from gsuid_core.web_app import app` 的 FastAPI 路由，路径带插件小写名（`/overwatchstats/...`）。
- 登录链接**一次性、限时、绑定发起人**；凭据回写数据库，不落配置、不回显给聊天。
- 数据表展示走 `@site.register_admin`；插件图标是仓库根的 `ICON.png`。

安全与页面细则见 [`agent-docs/web.md`](agent-docs/web.md)。

## 10. 文档维护规范（强制）

**未同步 `README.md` = 任务未完成。** README 的读者是插件使用者，只写「能做什么、怎么装、怎么配、怎么用」。

| 要做的事 | 先读 |
|---|---|
| 写 / 改 `README.md`（写作视角、板块结构） | [`agent-docs/readme.md`](agent-docs/readme.md) |
| 发版、改版本号、写变更说明 | [`agent-docs/release.md`](agent-docs/release.md) |
| 写代码（命名、类型、日志、并发、错误） | [`agent-docs/code.md`](agent-docs/code.md) |
| 定目录结构、新文件放哪 | [`agent-docs/structure.md`](agent-docs/structure.md) |
| 加 / 改指令与触发器 | [`agent-docs/commands.md`](agent-docs/commands.md) |
| 加 / 改配置项 | [`agent-docs/config.md`](agent-docs/config.md) |
| 加 / 改数据表、补列、迁移 | [`agent-docs/database.md`](agent-docs/database.md) |
| 改后端契约、部署与运维 | [`agent-docs/backend.md`](agent-docs/backend.md) |
| 加 AI 工具、知识库、Skill | [`agent-docs/ai.md`](agent-docs/ai.md) |
| 改网页页面 / 登录链路 / 管理页 | [`agent-docs/web.md`](agent-docs/web.md) |
| 写 PR 描述、留会话记录 | [`agent-docs/notes.md`](agent-docs/notes.md) |
| 提交信息（type / scope / subject / 粒度） | [`agent-docs/commit.md`](agent-docs/commit.md) |
| 收尾自查（三档清单） | [`agent-docs/checklist.md`](agent-docs/checklist.md) |

**多会话并行**：改 `README.md` 这类多人共享的文件前必须先读当前内容，只做**定位式追加**，**严禁整文件覆盖**（会盖掉他人条目）。协议本身见 [`agent-docs/release.md`](agent-docs/release.md) 的「多会话并行开发」节——该文件缺失时本句只是残缺提醒，协议失效。

## 11. 提交与发布流程

- **功能完整做完就主动展示提交方案**：任务目标全部达成、验证跑通、README 已同步、改动可单独描述与回滚时，**不等用户开口**：待提交文件清单 + `git diff --stat` + **2–3 个候选提交标题**（注明侧重并标出推荐项），用户选定后才 commit。
- **功能未完整就不提提交**：中间态、验证未过、有未完成子项或待用户拍板取舍时，只汇报进度与下一步，不提提交、也不问「要不要提交」；禁止「需要提交的话告诉我，我给候选提交标题」式被动等待。判定口径见 [`agent-docs/commit.md`](agent-docs/commit.md)「何时展示提交方案」。
- **禁止自动推送**：commit 后停手汇报。推送须复述用户本轮原话、展示待推提交（hash + 标题）与目标分支/tag，取得本轮确认后才推；授权一次性（确认 commit ≠ 授权 push）。
- **版本号只在发版时递增**：唯一来源 `owstats/version.py`，`pyproject.toml` 与 README 版本字样同步。
- **测试默认不写**：不主动新建测试文件、不为每次改动补用例、不把测试当提交门槛——只有用户明确要求「写测试 / 加单测」时才写；**禁止为「防止某实现被改回去」写测试**锁死内部细节（函数名、日志字符串、私有结构、触发器清单这类锚点），那会让正常重构变红。既有 `tests/` 跑到全绿即可；存量里锁死实现的用例，改到该模块时放宽或删除（`tests/test_ai_wiring.py` 是已知一例）。
- 提交信息的内容标准、SemVer 档位、提交前验证命令见 [`agent-docs/commit.md`](agent-docs/commit.md)。

## 12. 最终检查清单

三档清单（每次改动完成时 / 提交前 / 按需）见 [`agent-docs/checklist.md`](agent-docs/checklist.md)。每次收尾至少自查三条：日志来源只有 `gsuid_core.logger`（含存量扫描）、README 已同步、`ruff check .` 与既有 `pytest` 用例已跑（**本次没有新增用例**）。
