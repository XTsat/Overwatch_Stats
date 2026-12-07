# 目录结构与架构

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：GsCore 插件布局判定、本仓库模块归属表、依赖方向、新增文件放哪。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 布局由 GsCore 判定，不由我们选

`gsuid_core` 装载插件时按**固定顺序**判定布局：`single`（单个 `.py`）→ `full`（仓库根有 `__full__.py`）→ `nested`（有 `__nest__.py`，或存在与插件目录同名（去 `-dev` 后缀）的子目录）→ `package`（有 `__init__.py`）。

本仓库用 **package**：

```
OverwatchStats/            # 目录名 = 插件名 = Plugins(name=...)（改一个必须同改另外两个）
├── __init__.py            # 只做：from .owstats import ...（把子包带进来触发注册）
├── owstats/__init__.py    # 真正的注册入口：Plugins(...) + 启动钩子 + import 子模块
├── owstats/…              # 实现（见归属表）
├── ICON.png               # 网页插件列表 / 全局帮助图标
├── pyproject.toml
├── AGENTS.md
├── agent-docs/
└── tests/
```

根目录只放这些（新增文件先看这张表，业务实现一律进 `owstats/`）：

| 文件 / 目录 | 必选 | 职责 |
|---|---|---|
| `__init__.py` | ✅ | 把 `owstats/` 带进来（只做 import，不写逻辑） |
| `owstats/` | ✅ | 插件实现（注册入口 + 各层模块，见 §2 归属表） |
| `README.md` | ✅ | 用户文档（写法见 [`readme.md`](readme.md)） |
| `AGENTS.md` | ✅ | agent 入口（动手前读它，细则按索引进 `agent-docs/`） |
| `agent-docs/` | ✅ | 细则页（缺页 = 那类规则静默失效，整目录随模板带走） |
| `ICON.png` | ✅ | 插件图标（网页插件列表 / `core帮助`） |
| `pyproject.toml` | ✅ | 依赖、ruff 配置、版本同步位 |
| `tests/` | 可选 | 既有离线用例（**默认不新增**，见 [`code.md`](code.md) §9） |
| `.runs/` | 本地 | 探测脚本、截图、运行报告（`.gitignore`，不进仓库） |

为什么不用 nested：nested 要求子目录名与**插件目录名逐字一致**，仓库改名、克隆成 `OverwatchStats-dev` 之外的名字都会导致子包找不到；package 布局只看 `__init__.py`，改名不影响加载。

**判定顺序的坑**：仓库根一旦出现 `__full__.py`，「package」这个分支就永远走不到——子目录里的 `__full__.py` 也不算，只在仓库根算数。新增此类文件前先想清楚。

## 2. 模块归属表（新增文件先在这里找位置）

| 路径 | 职责 | 不该放进来的 |
|---|---|---|
| `owstats/__init__.py` | 声明 `Plugins`、注册启动钩子、import 子模块 | 业务逻辑 |
| `owstats/config.py` | 全部配置项（`CONFIG_DEFAULT`）+ `get_config` + 模式判定 | 业务逻辑、IO |
| `owstats/const.py` | 常量、数据路径、超时、上游错误码 → 用户文案映射、模式文案 | 可变状态 |
| `owstats/backend.py` | 后端 HTTP 客户端：地址归一化、请求、错误分类、图片魔数校验 | 指令层文案 |
| `owstats/net.py` | 网络出口：复用 GsCore 的 WebFetch 代理 → 环境变量 → 直连 | 业务请求 |
| `owstats/context.py` | 指令共用上下文：解析查谁 / 维护拦截 / 出图发送 | 某个指令特有的参数解析 |
| `owstats/args.py` | 参数与关键词解析（`tokenize` / `parse_int` / 关键词表） | 业务请求 |
| `owstats/reply.py` | 发文本 / 发图：@ 开关、体积保护与压缩、发送异常兜底 | 业务判断 |
| `owstats/accounts.py` | 账号表模型 + 增删改查（一行 = 战网 + 大神凭据） | 登录流程 UI、指令 |
| `owstats/migrate.py` | 旧两表 → 账号表的一次性合并迁移 | 账号表结构 |
| `owstats/pool.py` | 把数据库凭据物化成后端账号池（何时重启后端） | 登录链路 |
| `owstats/tinyjson.py` | 数据目录小 JSON 的统一读写（按路径加锁、pid/tid tmp 名、`os.replace`） | 业务语义（谁存什么由调用方决定） |
| `owstats/redact.py` | 把已知明文凭据从「要发到聊天 / 写进日志」的文本里抹掉（转发后端日志前必须过一遍） | 判哪些值算凭据（那是 `pool.known_secrets()` 的事） |
| `owstats/ai.py` | AI 知识与别名注册（指令清单、账号链路、限制说明）；工具的 `to_ai` 写在指令上，不在这里 | 第二套业务逻辑 |
| `owstats/ai_tools.py` | 账号与绑定类 AI 工具（列表只读，切换 / 绑定需二次确认）；import 即注册 | 知识/别名、指令实现 |
| `owstats/violation.py` | 违规封禁保险（手动标记后禁用该指令 12 小时） | 自动风控 |
| `owstats/runtime.py` | 运行期单例（部署管理器）与配置快照 | 具体部署动作 |
| `owstats/autodeploy.py` | 按需自动安装：发请求前探活，探不到就装/起；单飞任务、文件锁、失败冷却 | 具体 git/venv/进程动作（在 `deploy/`）、某个指令特有的逻辑 |
| `owstats/schema.py` | 建表 + 补列（安装 / 热重载即生效） | 业务查询 |
| `owstats/admin_models.py` | 把表注册进网页「数据库管理」页 | 表结构定义 |
| `owstats/help/` | 帮助子系统：`data.py` 指令数据、`render.py` 出图、`icons/` 与 `textures/` 素材、`__init__.py` 注册 `core帮助` | 业务查询 |
| `owstats/version.py` | 版本号唯一来源 | — |
| `owstats/commands/` | 每个文件一个 SV 服务：参数解析 + 调 `context`/`backend` + 发结果 | 跨指令复用的逻辑（提到上层模块） |
| `owstats/deploy/` | 后端安装与运维子系统（git / venv / 配置写入 / 进程 / 卸载） | 指令文案 |
| `owstats/web/` | 网页侧：登录页、二维码扫码、手机号密码登录 | 业务查询 |
| `tests/` | 离线纯逻辑单测（桩掉 `gsuid_core`） | 需要真实 GsCore / 网络 / 浏览器的测试 |

## 3. 依赖方向

```
commands/  web/  help/  admin_models.py
        │            │
        ▼            ▼
   context.py   runtime.py   pool.py
        │  ╲         │
        │   ▼        ▼
        │  autodeploy.py  deploy/
        ▼            │
  backend.py  accounts.py  migrate.py  reply.py  args.py  tinyjson.py  violation.py
        │
        ▼
     config.py   const.py   net.py
```

`autodeploy.py` 在 `context` 与 `deploy/` 之间：它只做「现在该装 / 该起 / 该等」的决策与
单飞调度，真正的 git / venv / 进程动作仍在 `deploy/`，运维文案仍归 `const`。

- 箭头**单向**：上层可以 import 下层，下层不 import 上层。`config` / `const` 不认识任何人。
- `ai.py` / `ai_tools.py` 属于入口适配层（与 `commands/` 同级）：`ai_tools.py` 可以 import `commands.account` 里指令与 AI 共用的函数（`format_accounts` / `switch_account`），但指令模块不 import 它们。
- **模块级**不反向 import：需要「下层回调上层」时用参数传函数，或放进 `runtime.py` 的单例。函数内延迟 import 是允许的妥协（`context.py` / `reply.py` 取群配置就是这么做的，因为 `commands/group_config.py` 自己也依赖 `reply`）——但它会藏起真实依赖，改群配置时把偏好存取抽到独立模块即可消除。
- `commands/__init__.py` 与 `web/__init__.py` 是 import 即注册的汇总点：新增指令模块 / 网页模块必须加进去，否则代码在仓库里但从不注册（现象是「指令没反应」，且没有任何报错）。

## 4. 运行期没有「插件对象」

GsCore 的插件是 **import 即注册**：没有 `Star` 那样的实例，没有 `initialize()`。因此：

- 需要跨指令共享的东西（部署管理器、HTTP 客户端）放 `runtime.py` 的单例，由 `@on_core_start` 钩子初始化。
- 数据库在 import 期还不可用（引擎在 Core 启动后才就绪），所以建表走 `@on_core_start`，不要在模块级碰数据库。
- 热重载会**重新 import 本包**：模块级状态要能安全重建（详见 [`database.md`](database.md) 的 `extend_existing` 与 [`commands.md`](commands.md) 的幂等注册）。

## 5. 数据目录 vs 插件目录

| 位置 | 用途 | 生命周期 |
|---|---|---|
| 插件目录（本仓库） | 代码、`ICON.png`、`agent-docs/`、`tests/` | 更新/重装会整体覆盖 |
| `data/OverwatchStats/` | 配置 JSON、后端安装目录、临时图片、群配置、限次计数、部署状态 | 用户数据，永久 |
| `data/GsData.db` | 账号表（`overwatchaccount`）；旧的 `overwatchbind` / `overwatchdashen` 迁移后不再读写 | 用户数据，永久 |

路径一律从 `const.DATA_DIR` 取（内部是 `get_res_path() / "OverwatchStats"`），禁止在别处手写 `data/...` 相对路径——工作目录不是插件目录。

## 6. `tests/` 是离线单测

`tests/conftest.py` 把 `gsuid_core` 整包以及 `sqlmodel` / `PIL` 桩掉（`fastapi` 用真实包），让**纯逻辑**（参数解析、错误映射、赛季判断、限次、封禁、配置结构、表模型注册）可以脱离 GsCore 跑。

- **默认不新增用例**（[`code.md`](code.md) §9）：新增纯函数不要求配测试，只有用户明确要求「写测试 / 加单测」时才写；既有用例跑到全绿即可。
- 需要真实 GsCore / 网络 / 浏览器的验证不写成单测，改为容器内冒烟（脚本放 `.runs/`，不进仓库）。
- 桩只覆盖「import 需要」的最小面：新用到的宿主 API 若落在既有用例路径上，**补桩**，而不是在业务代码里加 `if TESTING`。
