# 代码规范

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：技术栈、命名与类型、日志、并发、错误与降级、验证命令。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 技术栈与验证命令

| 项 | 值 |
|---|---|
| Python | ≥3.10（`pyproject.toml`）；GsCore 容器实测 3.12 |
| HTTP | `httpx`（异步 client），唯一硬依赖 |
| 日志 | `gsuid_core.logger`（宿主提供，**不要**进依赖） |
| 单测 | `pytest`（`tests/`，离线桩）；**只跑存量、不新增**（见 §9） |
| 静态检查 | `ruff`（`line-length = 120`、`select = E,F,W,I`、忽略 `E501`） |

改动收尾前跑这些（在项目根）：

```bash
ruff check .                                   # 静态检查（I 规则 = import 排序）
python -m compileall -q owstats                # 语法 / 字节码
python -m pytest tests -q                      # 离线单测
```

类型检查**按需**（装了 pyright 才跑，不在三条必跑里；配置见仓库根 `pyrightconfig.json`）：

```bash
pyright                                        # 读 pyrightconfig.json，只查 owstats/ 与 __init__.py
```

宿主的 `gsuid_core` / `fastapi` / `playwright` 没装进当前解释器时，`reportMissingImports` 已在配置里关掉；
此时 `owstats/accounts.py` 的 `class OverwatchAccount(BaseModel, table=True)` 会剩 2 条假阳性
（宿主的 `__init_subclass__` 解析不到 `table=`）——在装了 `gsuid_core` 的环境里应降到 0 条。

`tests/test_schema.py` 与 `tests/test_accounts.py` 需要真实 `sqlalchemy`（前者 import `owstats/schema.py`，
后者 import `owstats/migrate.py`，两个模块顶部都 `from sqlalchemy import ...`）。环境里没有 sqlalchemy 时用
`python -m pytest tests -q --ignore=tests/test_schema.py --ignore=tests/test_accounts.py` 跑其余用例，
并在汇报里说明跳过了哪两支。

这三条是**验证**，不是测试要求：`pytest` 只跑仓库里既有的用例，**不新增用例**（规则见 §9）。

## 2. 命名与类型

- 模块、函数、变量 `snake_case`；类 `PascalCase`；模块级常量 `UPPER_SNAKE`；SV 服务变量 `sv_ow_<域>`（如 `sv_ow_summary`）。
- **函数签名全量注解**，包括 `-> None`；`async def` 与 `def` 分开想清楚（见 §4）。
- 跨模块契约写具体类型：`-> tuple[str | None, str | None]`、`dict[str, bool]`、数据表列 `Optional[str]`。
- `Any` 只出现在「后端 JSON」「宿主未标类型」这类无法静态描述的位置；用了就在相邻一条注释里说明为什么。
- 「宿主未标类型」收在**一个**地方：`accounts._AccountRow`（`Protocol`）描述表行字段，`_rows()` 里 `cast` 一次，其余代码用属性访问。新增字段先加进这个 Protocol，别再往调用点上散 `getattr(row, "x", "")`——那是字段名写错也不会报的写法。
- `# type: ignore` 只在**宿主类型声明与实际不符**时使用（例：`PageSchema(icon=...)`），同行注明原因；不用它压自己的类型错。
- 私有函数 `_leading_underscore`；同一模块内的工具函数不上抬到上层模块，除非真的被两个指令用。

## 3. 日志

唯一来源：

```python
from gsuid_core.logger import logger
```

硬规则：

- 每条日志带 `[OverwatchStats]` 前缀；域内可再细分，如 `[OverwatchStats][部署]`。
- 异常必须记录**可定位的上下文**（端点、状态码、错误码、用户无关的入参摘要），不记 token / role_id / 密码 / 完整 URL 查询串。
- **把外部进程的输出转发到聊天前必须脱敏**：`ow后端 日志` / `ow后端 部署日志` 走 `commands/admin.py::_redacted_log_text`（`redact_text()` + `pool.known_secrets()`）。后端 stdout 里一旦出现配置，就是全实例明文 token 进群；新加任何「把子进程输出发给人」的入口也要过这一层。
- 失败路径用 `warning`（可降级）/ `error`（功能不可用）；`info` 只写状态转折（启动、部署阶段、登录成功），不写每请求流水。
- 禁止 `import logging`、`logging.getLogger()`（含「SDK 缺失时退回标准库」这类降级分支），禁止 `loguru` 等第三方日志库。
- **存量代码同样受检**：老文件、早先写法没有豁免，改到哪一段就迁哪一段。收尾时在项目根跑下面这条，**必须无输出**——它是上游 `tools/sync-check.sh`「代码」栏的 GsCore 等价物（上游那份按 `from astrbot.api import logger` 写死，本仓库跑不了）：无输出才说明日志规则真的落地，而不是「新写的这段没写错」。

```bash
grep -rnE '(^|[[:space:]])(import[[:space:]]+logging([[:space:],]|$)|from[[:space:]]+logging[[:space:]]+import|import[[:space:]]+loguru|from[[:space:]]+loguru[[:space:]]+import)|logging\.getLogger[[:space:]]*\(' \
  --include='*.py' --exclude-dir=.runs --exclude-dir=venv --exclude-dir=.venv \
  --exclude-dir=__pycache__ --exclude-dir=site-packages .
```

## 4. 异步与阻塞

事件循环是全局共享的，一次阻塞会拖慢整个 Core（所有插件、所有群）。

- 子进程（git / pip / 起后端进程 / tail 日志）一律 `asyncio.create_subprocess_exec`，**禁止** `subprocess.run`、`os.system`。
- 同步阻塞库（`playwright.sync_api`、大图 PIL 处理、同步文件遍历）走 `await asyncio.to_thread(...)`；现有写法见 `commands/qr.py`、`web/qr_login.py`。
- 后台任务（`asyncio.create_task`）必须登记到一个模块级集合，并在关停钩子里取消：`autodeploy` 与 `pool` 各有 `cancel_*`，`runtime.cleanup_manager()` 统一调。否则热重载后旧任务会继续用**旧的**管理器对象写盘/起进程。
- 等待用 `await asyncio.sleep(...)`，禁止 `time.sleep`。
- 并发抓取用 `asyncio.gather`；抓取失败要逐项兜底，不让一个失败炸掉整批。
- 长任务（出图、部署）必须有超时（`const.DEFAULT_TIMEOUT` 或显式传参），超时要把话讲给用户听，而不是静默挂住。

## 5. 错误处理与降级

- 外部 IO（后端、文件、数据库、子进程、浏览器）**必须** try/except 并记日志。空 `except` 只允许出现在「幂等清理 / 已在兜底路径」且**同行写了为什么可以吞**（例：`except OSError:  # 清理时文件可能刚被删`）；没有理由的 `except: pass` 一律视为吞 bug。
- `except Exception` 时把「失败后用户看到什么」一并决定：是重试、是切备用地址、还是给一句可操作的提示。
- **用户可见文案集中**：上游错误码 → 文案的映射在 `const.FRIENDLY_UPSTREAM_ERRORS`，后端异常通过 `BackendError.code` 取文案；命令里不散写「❌ xxx 失败」这类中文字符串（一次性提示除外）。
- 降级链路写清楚「首选 → 兜底 → 占位」：如代理「Core 配置 → 环境变量 → 直连」、地址「配置的后端 → 备用地址 → 自托管默认端口」。
- 把「做不到」说清楚比假装成功好：缺依赖（playwright/PIL）时给出安装命令，不吞异常。

## 6. 文件与数据

- 文本 IO 统一 `encoding="utf-8"`；**用户数据与生成的配置文件**一律「先写临时文件再 `replace`」（`deploy/manager.py` 的状态文件 / `deploy/config_writer.py` 的后端 `config.py`），半截 JSON 或截断的 Python 会让下次启动读崩。可由内容重建的滚动日志不必原子写。
- 数据目录里的**小 JSON**（群配置 / 违规封禁）统一走 `owstats/tinyjson.py`：按路径加锁 + 带 pid/tid 的 tmp 名 + `os.replace`。不要再手写第五份 `_load/_save`——固定 `.tmp` 名一旦被 `to_thread` 调用就会两个线程互相截断。
- 用户数据只落 `const.DATA_DIR`（`data/OverwatchStats/`）与 `GsData.db`，**禁止**写插件目录。
- 小偏好（群配置、偏好开关）用 JSON；跨平台、跨 Bot 的用户数据用数据库表（见 [`database.md`](database.md)）。
- 临时图片落 `const.TEMP_DIR`，不落系统临时目录（排查时要能找得到）。

## 7. 文案与交互

- 用户可见中文、动词开头、一句话讲清「发生了什么 + 怎么办」；状态前缀沿用项目既有 emoji：`✅` 成功 / `❌` 失败或需要纠正 / `ℹ️` 无内容 / `🛠` 维护中 / `⏳` 处理中。
- 指令里的「进度提示」交给 `context.render(..., progress=...)`，不要自己 `bot.send` 一条中间消息（群级开关要让用户能关掉）。
- 回复 @ 人的判定只有一处：`reply._should_at()`（群级开关优先，其次全局配置）。

## 8. 注释

- 注释写 **non-obvious 的原因**（为什么用浏览器取 token、为什么池里要有真实账号、为什么要 `extend_existing`），不写「这行在干什么」。
- 模块 docstring 讲清这个模块解决什么问题、边界在哪；函数 docstring 讲契约（入参含义、返回值、异常）。
- 不留被注释掉的旧代码、不留「临时」「TODO 待清理」的中间态。

## 9. 测试：默认不写

- **默认不写测试**：不主动新建 `tests/` 文件、不为每次改动补用例、不把测试当提交门槛——只有用户明确要求「写测试 / 加单测」时才写。
- **禁止为「防止某实现被改回去」写测试**：锁死函数名、日志字符串、私有结构、触发器清单、文案锚点，会让正常重构（改一句文案、重命名一个函数）直接变红。要守住的行为靠**规范 + 收尾自查**（§3 的存量扫描、[`checklist.md`](checklist.md)），不靠断言实现。
- 既有用例是资产不是门槛：改动后 `python -m pytest tests -q` 跑到全绿；**用例红了两条路**——改代码，或放宽 / 删掉那条用例，不能「为了让用例过」把实现改歪。
- `tests/conftest.py` 的桩（`gsuid_core` / `sqlmodel` / `PIL`）只服务已有用例：新用到的宿主 API 若落在老用例路径上，**补桩**，不要在业务代码里加 `if TESTING`。

## 10. 正反例

```python
# ✅ 阻塞库放到线程里，失败有兜底与日志
try:
    session = await asyncio.to_thread(_login_in_browser, url)
except LoginUnavailable as exc:
    logger.warning(f"[OverwatchStats] 扫码登录不可用: {exc}")
    await send_text(bot, ev, str(exc))

# ❌ 在事件循环里直接跑同步浏览器，整个 Core 卡住
session = _login_in_browser(url)

# ✅ 上游错误码 → 项目统一文案
await send_text(bot, ev, FRIENDLY_UPSTREAM_ERRORS.get(err.code, f"❌ 查询失败：{err}"))

# ❌ 每个命令自己写一套中文字符串，改文案要搜全仓
await send_text(bot, ev, "❌ 查不到这个战网账号哦，请检查一下")
```
