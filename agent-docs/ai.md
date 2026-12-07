# AI 集成（GsCore AI Core）

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：把插件能力接进 GsCore 的 AI —— 触发器桥接、工具注册、知识库 / 别名 / 图片实体、临时 Agent、Skills。
> 不在自动注入范围内，需要时用 `read` 打开。

**当前状态**：本插件已接入**只读指令的 `to_ai` 桥接**（27 条触发器），知识库与别名注册在 [`../owstats/ai.py`](../owstats/ai.py)。本页既描述现状，也是后续加工具时必守的规则；落地范围与「绝不接」清单见 §9。

**权威来源**（写代码前打开对应页，API 口径以官方文档为准，不凭印象写）：

| 主题 | 文档 |
|---|---|
| 插件开发者总览（导入速查、`@ai_tools`、分类、`create_agent`、知识库、内置工具、Prompt / Persona / Memory） | <https://docs.sayu-bot.com/AIFeatures/ai_core_api_for_plugins.html> |
| 触发器桥接 `to_ai` | <https://docs.sayu-bot.com/AIFeatures/TriggerBridge.html> |
| 工具注册 | <https://docs.sayu-bot.com/AIFeatures/Tools.html> |
| 知识库注册 | <https://docs.sayu-bot.com/AIFeatures/KnowledgeBase.html> |
| Agent 创建 | <https://docs.sayu-bot.com/AIFeatures/Agent.html> |
| 别名注册 | <https://docs.sayu-bot.com/AIFeatures/Alias.html> |
| Skills 系统 | <https://docs.sayu-bot.com/AIFeatures/Skills.html> |
| 内置工具清单 | <https://docs.sayu-bot.com/AIFeatures/BuiltinTools.html> |

文档滞后于代码时，以**本机正在运行的 `gsuid_core` 源码**（`ai_core/register.py`、`ai_core/trigger_bridge.py`、`ai_core/gs_agent.py`、`ai_core/skills/`）为准，并在汇报里注明「按 0.12.x 源码核对」。

---

## 1. 两条接入路线

| 路线 | 写法 | 什么时候用 |
|---|---|---|
| **桥接**（首选） | 给已有触发器加 `to_ai="""…"""` | 指令逻辑已经写好，只想让 AI 也能用；零改造、不过滤、权限与原触发器一致 |
| **工具包装** | `@ai_tools(category="common")` 包一个 async 函数 | 需要 AI 专属的参数签名（不是一句 `text`）、需要独立的权限判定、或者要把多个指令合成一个工具 |

**硬规则：AI 是既有实现的第二入口，不是第二套业务逻辑。** 先有被指令调用的函数，再把它包成 AI 工具。任何「只在 AI 里存在」的请求、解析、存储逻辑都要搬回下层模块（`context` / `backend` / `accounts`），让指令与 AI 共用。

## 2. 桥接：`to_ai`

```python
from gsuid_core.ai_core.trigger_bridge import ai_return

@sv_ow_summary.on_command(
    "今日",
    block=True,
    to_ai="""
查询某个战网账号今天的守望先锋战绩图。
Args:
    text: 战网 ID，形如 "昵称#12345"；留空表示查说话人自己绑定的账号。
""",
    timeout=600,
)
async def ow_today(bot: Bot, ev: Event):
    ...
    if not target:
        ai_return("这个用户还没绑定战网 ID，建议先让他发 ow绑定 昵称#12345。")
        await send_text(bot, ev, "❌ 请先绑定：ow绑定 昵称#12345")
        return
```

机制（按 0.12.4 源码核对，`trigger_bridge._register_trigger_as_ai_tool`）：

- 工具签名是 `(ctx, text: str, image_id: str = "", audio_id: str = "", at_user_id: str = "")`：`text` 就是要填的那句参数，`at_user_id` 可指定被 @ 的人（会写进 `ev.at` / `ev.at_list`）；`to_ai` 的正文是模型看到的**唯一**说明。
- `on_command` 的 `text` 是**必填**参数（只有 `on_fullmatch` 默认空串），所以说明里必须写「留空即可 / 不带参数」。
- AI 调用时 `bot` 换成 MockBot：`bot.send` 的图片登记进 RM 并返回资源 ID、文本被收集成返回值，**不会真的发到群里**；模型随后调内置 `send_message_by_ai` 把图发出去（旧文档里的 `send_trigger_images` 已不存在）。
- `ai_return(text)` 只在 AI 调用时有意义：把「结论 / 错误 / 下一步建议」交给模型；真实用户触发时它什么也不做。本插件没有额外调用它——`send_text` 发出的文案本来就进返回值。
- **`timeout` 默认 60 秒且会真的掐断**：出图指令必须按后端耗时显式放宽（本插件出图统一 600；本周/赛季/单局/对比 900；纯文本的 `ow帮助` 120、`ow速查` 60）。
- 带 `to_ai` 的触发器同时进 MCP 注册表，外部 MCP 客户端也能调。
- 支持 `covers=[...]`、`aliases=[...]`、`timeout=`、`background=`（后两个只对 AI 调用生效）。
- 注册发生在**插件加载时**，且要求 Core 已开启 AI；先关后开必须重载插件，否则工具不出现。

写 `to_ai` 的三条：

1. **写清触发语**：模型靠这段文字决定要不要调（「用户说今日战绩、今天打得怎么样、今天赢了几把时调用」比「查询今日战绩」命中率高得多）。
2. **写清参数格式与默认值**：`text` 留空 = 查自己绑定，这句必须写。
3. **写清返回什么**：一句「会直接发送战绩图」或「返回文本结论」，避免模型复述图片内容。

## 3. 工具包装：`@ai_tools`

```python
from pydantic_ai import RunContext
from gsuid_core.ai_core.models import ToolContext
from gsuid_core.ai_core.register import ai_tools


@ai_tools(category="common", timeout=120.0)
async def ow_player_card(ctx: RunContext[ToolContext], bnet_id: str = "") -> str:
    """查询守望先锋玩家详情卡片（数据 / 段位 / 常玩英雄），直接发送图片。

    用户说「查一下某人战绩」「这个人什么水平」「看看我的数据」时调用。
    Args:
        bnet_id: 战网 ID，形如 "昵称#12345"；留空表示查说话人自己绑定的账号。
    """
    ev = ctx.deps.ev
    target, error = await resolve_target(ev, bnet_id)
    if error:
        return error
    ...
    return f"已发送 {target} 的玩家详情图。"
```

契约（以官方文档第 2 节为准）：

- 被装饰函数**必须是 async**；第一个参数支持 `RunContext[ToolContext]`（推荐，取 `ctx.deps.bot` / `ctx.deps.ev`）、裸 `ToolContext`、或不带上下文。
- 参数注解为 `Bot` / `Event` 时由框架注入，**不会暴露给模型**。
- docstring 就是给模型看的全部信息：第一句讲做什么，再写「什么时候调用」，最后写 `Args:`（每个参数的含义与格式）。
- 返回 `str` / `Message` / `bytes`；**错误也用返回值表达**（返回一句可执行的中文提示），不要把异常抛给模型——模型看不懂 traceback，用户也拿不到建议。
- `check_func(ev) -> tuple[bool, str]`（可同步可异步）做权限校验，`Bot` / `Event` 会自动注入。
- 可选元数据：`covers=[...]`（数据覆盖面陈述）、`capability_domain="…"`（能力域，用于自我认知聚合）、`aliases=[...]`、`brief="…"`、`approval="…"`（需要审批的高风险动作）。**只写你确实要用的**，数量堆上去反而降低召回。

### category 只能用两个

| category | 谁能用 |
|---|---|
| `common` | 插件常用能力（默认推荐）：主 Agent 按需装配 |
| `default` | 子 Agent / 文件与代码执行类场景 |
| `self` / `buildin` / `meta` | **核心特权**，插件声明会被**自动重定向回 `common`** |

不要为了「让工具常驻」去抢特权分类；需要稳定召回就把 docstring 与 `covers` 写实。

## 4. 权限与安全红线

- 管理类工具必须自己校验：`getattr(ev, "user_pm", 6) <= 1`，否则返回「这个操作需要管理员权限，请让管理员发 `ow…`」。
- **有副作用的动作不给 AI 执行**：`ow后端 <动作>`（部署/更新/重启/停止/同步）/ `ow封禁` / `ow解封` / `ow登录`（一次性链接与 token 提交）一律不挂 `to_ai`、不包 `@ai_tools`。AI 只能说「请发 `ow后端 重启`」。**例外**：切换当前账号、绑定战网（只改默认标记 / 新增一条记录，可逆，均需二次确认）、扫码登录（`ow扫码`，必须本人用手机扫码确认，token 不经过聊天）；解绑/删号/退登仍不开放。
- 工具返回给模型的文本里**禁止出现 token / 密码**；`role_id` 只在用户查自己的状态时可以出现在面向用户的回复里，不作为工具返回值外传。
- 图片不要转 base64 塞回模型上下文：图片走 `bot.send`（或桥接的 MockBot 收集），返回一句「已发送图片」。
- 每次调用都要走真实的业务链路（含维护模式、限流、封禁判定），不要在 AI 工具里绕过 `context` 的闸门。

## 5. 知识库 / 别名 / 图片实体

```python
from gsuid_core.ai_core.models import KnowledgePoint
from gsuid_core.ai_core.register import ai_entity, ai_alias, ai_image

ai_entity(KnowledgePoint(
    id="overwatchstats-command-season",
    plugin="OverwatchStats",
    type="command",
    category="指令",
    title="ow赛季：整赛季长图",
    content="用法 ow赛季 [赛季号]。需要先用 ow扫码 登录自己的大神账号，否则会被拦下并提示登录。",
    tags=["守望先锋", "赛季", "战绩"],
))

ai_alias("守望先锋", ["ow", "守望", "Overwatch"])
```

- 字段：`id`（全局唯一，建议带插件名前缀）、`plugin`、`type`、`category`、`title`、`content`、`tags`；`source` 由框架填 `plugin`。
- **该注册的**：指令用法、赛季机制、玩法规则、常见报错与处置这类**稳定知识**。
- **不该注册的**：会随时间变的战绩数据（AI 需要时调工具现取）、重复 README 全文、大段实现细节。
- 知识库同步到向量库需要 Core 侧启用 AI 与 embedding；没有启用时不报错，只是搜不到。
- `ai_image(ImageEntity(id=..., plugin=..., path=..., tags=[...], content=...))` 让「按描述搜图」可用；图片路径必须在插件仓库或数据目录里长期存在。
- `ai_alias(正式名, [别名...], scope=...)` 用于把「ow / 守望 / 守望先锋」这类说法对齐到同一实体；scope 传插件自己的业务域，避免通用词串味。
- 手工知识用 `add_manual_knowledge` / `update_manual_knowledge`（不参与插件同步）；插件知识用 `ai_entity`，**两者不要混用**。

## 6. 临时 Agent：`create_agent`

```python
from gsuid_core.ai_core.gs_agent import create_agent

agent = create_agent(
    system_prompt="你是一个守望先锋战绩分析助手，只能基于给定的数字做结论。",
    task_level="low",
    is_subagent=True,
)
result = await agent.run("把这局数据总结成三句话。")
```

- 适用：**一次性的多步推理**（把结构化数据写成一段锐评、把多条错误归因）。固定流程（查战绩、出图）用工具，不要为它建 Agent。
- 关键参数：`system_prompt`、`max_tokens`、`max_iterations`、`task_level`（`high` / `low`）、`is_subagent`（日志分目录）、`session_id` / `scope_key`（关联会话与记忆作用域）、`wall_clock_budget`（硬超时）。
- 需要让用户能为这个任务单独选模型时，用 `register_ai_task_kind(...)`（`ai_core/configs/task_kinds.py`）登记任务类型，再把 `task_kind=` 传给 `create_agent`。
- Agent 的产出是文本；**发消息仍由插件决定**（走 `reply`），不要让它自己 `send_message_by_ai` 绕过 @ 开关与限流。

## 7. Skills（SKILL.md）

两种来源：

1. `data/ai_core/skills/` 下主人手放的技能目录（用户侧，不归插件管）；
2. **插件自带**：仓库里建 `skills/<skill-name>/SKILL.md`，在 `owstats/__init__.py` 顶层注册：

```python
from pathlib import Path
from gsuid_core.ai_core.register import ai_skill

ai_skill(Path(__file__).parent / "skills")   # import 即注册，热重载幂等
```

区别要记住：`@ai_tools` 是 Python 函数（按向量检索装配）；**Skill 是 Markdown 形态的操作说明**，由模型主动 `list_skills` / `load_skill` 加载，可带 `scripts/*.py` 与资源文件，由 `run_skill_script` 执行。

本项目只在「AI 需要一套多步操作规范」时才加 Skill（如「帮用户排查为什么查不到战绩」的排查树），不为单个工具写 Skill。

## 8. 别重复造内置工具

内置工具（`ai_core/buildin_tools`）已经提供：`search_knowledge`、`web_search_tool`、`web_fetch_tool`、`query_user_memory`、`get_self_persona_info`、`add_once_task` 系列定时任务、`send_message_by_ai`、文件读写与执行类（`read_file_content` / `execute_shell_command` 等，仅子 Agent 用）。

- 抓网页用 `web_fetch_tool`（复用 Core 的代理配置），不要自己写抓取工具。
- 发消息用 `send_message_by_ai` 之前先想清楚是否需要（本项目统一由指令链路发送）。
- 插件声明里**不要**重复注册同义工具（名字相近会让召回互相打架）。

## 9. 本项目落地清单（已实现）

27 条只读触发器与 `ow扫码` 都带 `to_ai`（共 28 条），另有 3 个 `@ai_tools`（账号列表 / 切换 / 绑定）。存量用例只守两条不能商量的红线：`tests/test_ai_tools.py` 的「未确认不落库」，与 `tests/test_ai_wiring.py` 的「管理 / 登录 / 账号等 SV 绝不整条桥接给 AI」。**不**逐条比对桥接了哪 28 条——那是把实现抄进测试（[`code.md`](code.md) §9）。

| 指令 | 方式 |
|---|---|
| `ow今日` / `ow昨日` / `ow本周` / `ow赛季` | `to_ai`，超时 600 / 本周与赛季 900 |
| `ow数据` / `ow对局` / `ow单局` / `ow段位` / `ow同玩` | `to_ai`（单局 900） |
| `ow快速强度` / `ow竞技强度` / `ow快速云图` / `ow竞技云图` / `ow地图云图` / `ow威能` / `ow英雄` / `ow分布` | `to_ai` |
| `ow百科` / `ow省榜` / `ow绝活榜` / `ow对比` / `ow商店` / `ow赛事` / `ow更新` / `owbanpick` | `to_ai`（对比 900） |
| `ow帮助` / `ow速查` | `to_ai` + 指令清单 KP（模型可直接答「怎么用」，不必每次都调工具） |
| `ow扫码` | `to_ai`，超时 300（要启动浏览器）；二维码交给用户本人扫，结果由后台任务直接推回会话 |
| `ow账号` 的列表 / 切换、`ow绑定` | `@ai_tools`：`ow_my_accounts`（只读文本）、`ow_switch_account` / `ow_bind_bnet`（首次只提醒，`confirm=true` 才落库） |

三条实现约束：

- **不要用 `ev.command` 在同一条触发器里区分模式**：桥接固定把 `ev.command` 设成主关键字（元组里的第一个）。`ow快速强度 / 竞技强度`、`ow快速云图 / 竞技云图` 原先共用一个函数，AI 永远只能拿到「快速」；已拆成两个函数 + 共用 `_strength` / `_treemap` helper。
- **错误文案不用另写一份**：`send_text` 的内容会被 MockBot 收进返回值，模型能看懂「没绑定」「维护中」「没有可用大神账号」并转述给用户。
- **账号与绑定走 `@ai_tools`，不桥接原触发器**：`ow账号` 同一条命令挂着 `退登` 与 `删`，整条桥接等于把删号也交给模型。`ai_tools.py` 只包列表（只读）、切换与绑定（`confirm=false` 只返回提醒，第二次才落库）；没有用宿主的 `approval="user"`——确认码走私聊，群聊机器人常常私聊不到人，会把用户卡住。绑定复用 `commands/bind.py` 的 `bind_account`，切号复用 `switch_account`，工具里没有第二套写库逻辑。

`ow扫码` 的两个要点：① 它发完二维码就返回，监听在后台任务里，所以不会把工具调用卡在等扫码上；② 二维码图片走 MockBot 收集，需要模型用 `send_message_by_ai` 发出去，扫码结果由后台 `_push` 直接进会话、不经过模型。

绝不接 AI 的：`ow解绑` / `ow账号 删 N` / `ow账号 退登 N` / `ow登录`（一次性链接与 token 提交）/ `ow后端 <动作>`（运维，含同步）/ `ow维护` / `ow封禁` / `ow解封` / `ow群配置` / `ow订阅` / `ow退订` / `ow猜猜`。账号与登录里只开放：列表（只读）、切换、绑定（二次确认）、扫码发起（手机确认）——共同点是要么可逆、要么有人工确认步骤。

## 10. 反例

```python
# ❌ 在 AI 工具里重写一遍请求与解析
@ai_tools(category="common")
async def ow_today_ai(bnet_id: str) -> str:
    async with httpx.AsyncClient() as client:
        resp = await client.post(...)          # 绕过了维护模式 / 备用地址 / 错误文案

# ✅ 复用指令层的实现
@ai_tools(category="common")
async def ow_today_ai(ctx: RunContext[ToolContext], bnet_id: str = "") -> str:
    return await _summary(ctx.deps.bot, ctx.deps.ev, "/dashen-summary/today/image", "今日总结", "今日")

# ❌ 把 token 写进返回值「方便模型核对」
return f"用 {cred.role_id} / {cred.token} 查询成功"

# ✅ 只说结论与下一步
return "已用你的大神账号查询并发送赛季长图。"
```
