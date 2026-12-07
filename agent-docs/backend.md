# 后端契约与部署运维

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：插件与 Overstats 后端的 HTTP 契约、错误处理与重试、自托管部署子系统的流程与规矩。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 分工：后端出图，插件不出图

| 谁 | 负责 |
|---|---|
| 后端（Overstats，第三方仓库） | 拉大神/战网数据、渲染所有战绩图、返回图片字节 |
| 插件 | 解析指令 → 调端点 → 校验图片 → 发到聊天；不做业务计算、不画战绩图 |

因此**后端不可用 = 插件无输出**。所有「后端挂了怎么办」都要在插件侧给出可操作的提示，而不是抛异常。

## 2. 传输层约定（唯一的请求通道）

```
POST {base}{endpoint}     base 形如 http://127.0.0.1:18081/api/v2
Content-Type: application/json     body = {} 或业务参数
```

| 项 | 约定 |
|---|---|
| 方法 | **一律 POST**（没有参数也发 `{}`）；例外只有健康检查 `GET {base}/healthz` |
| 成功判定 | **只认 HTTP 200**：其它 2xx 也当失败处理（后端不会这么回） |
| 成功载荷 | 图片端点：原始图片字节（PNG / JPEG / GIF / WebP）；JSON 端点：JSON 对象 |
| 失败载荷 | `{"error": "<code>", "message": "...", "details": {...}}` |
| 超时 | 默认 600s（出图普遍慢）：`connect=10s`、`write=30s`、`read=timeout` |
| header | 不加自定义 header、不带 cookie；凭据只出现在 `/dashen-summary/season/image` 的 body 里 |

**图片必须校验魔数**再发（`backend.validate_image_bytes`）：后端偶尔在 200 里返回 JSON / HTML 错误体，直接当图发出去，用户看到的是一张裂图。

## 3. 地址解析与容错

1. 填了配置项「后端地址」→ 用它；留空 → 用插件自托管的那一份（`backend_host` + `backend_port`）。地址不含路径时自动补 `/api/v2`（面板里最常见的手误）。
2. 「备用后端地址」（每行一个，**不设数量上限**，由 `backend.candidate_urls()` 去重保序）在主地址**连接失败**时按序切换；**业务错误不切换**（换台机器也还是那个业务错误，白等 600s ×N）。
3. 瞬时错误（502/503/504/408/429 或 `error=internal_error|timeout`）重试 1 次、间隔 10s。
4. 白名单用户可走「单独后端」（`privileged_backend_*`），限流互不影响。
5. **图片回传地址只认我们自己的 host**：`/dashen-match/detail/replies` 的 `replies[]` 既可能给相对路径，也可能给**绝对 URL**（后端自报地址）。`commands/players.py::_to_backend_url` 一律**只取 path + query 重拼到 `resolve_backend_url()`**——既关掉「按后端数据 GET 任意地址」的 SSRF，也不会因为反代里后端报的是容器 IP、或用户填的是备用地址而整张图丢掉。

## 4. 错误码 → 用户文案

- 上游 `error` 码到中文文案的映射**只有一处**：`const.FRIENDLY_UPSTREAM_ERRORS`。新增错误码时加映射，不在命令里判断字符串。
- 轮播类文案里的 `{mode}` 占位由 `MODE_LABELS`（`quick` → 快速、`competitive` → 竞技）填充，翻译在 `backend._friendly()` 统一做。
- 判「软错误」（`bnet_not_found` / `summary_empty`）不是故障：前者要提示检查 ID，后者是「这段时间没有对局」的正常结论，日志用 `debug` 不刷 `warning`。
- 兜底码：`network_error`（连不上）、`invalid_image`（返回不是图）、`non_json_error`（返回非 JSON）、`retry_exhausted`（重试用尽）、`backend_not_ready`（自托管还没起来）；`internal_error` 由 `backend._friendly()` 补一句「网络波动，请重试」。

## 5. 自托管部署（`owstats/deploy/`）

流程（`DeployManager.deploy()`）：

```
git clone/pull（加速源） → 建 venv → pip install（镜像） → 写后端 config.py → 起进程 → 轮询 /healthz → 记录状态
```

| 文件 | 职责 | 规矩 |
|---|---|---|
| `git_ops.py` | clone / pull / 版本探测 | 全部 `create_subprocess_exec`，异步；复用 Core 的 Git 镜像源 |
| `venv_ops.py` | 建 venv、装依赖 | 异步子进程；`pip_index_url` / `pip_extra_args` 来自配置 |
| `config_writer.py` | 生成后端 `config.py`（账号池；`ANALYSIS_*` 恒为空串，**不写任何模型凭据**） | **先 `compile()` 校验语法，再 `.tmp` → `replace`**：截断或语法错都会让后端起不来；账号凭据从数据库取，不打印 |
| `process_runner.py` | 起 / 停 / 重启后端进程、`/healthz` 轮询、日志 tail | 只能有一个进程实例；停要等退出，超时才 kill |
| `manager.py` | 编排以上步骤、状态持久化（`backend_state.json`）、模式判定 | 对指令层只暴露 `deploy/start/stop/restart/update/status`；状态文案只从 `ui_state` / `last_failure()` 读 |
| `uninstaller.py` | 卸载后端目录 | 只删 `data/OverwatchStats/backend/`，不碰插件目录与数据库 |

**什么时候装**（`owstats/autodeploy.py`）：启动钩子只做「已部署就启动」，**不装**——
否则装完插件 Core 会卡在几分钟的 clone/pip 里。首次安装改为按需触发：每条需要后端的
指令在发请求前先探一次 `/healthz`，探不到就地装/起，并把「正在安装」用一句话告诉用户。

| 情况（自托管模式，「后端地址」留空） | 动作 |
|---|---|
| `/healthz` 通 | 直接发请求 |
| 代码 + venv 都在、只是进程没起 | 就地 `start()`，通常几秒，成功则本次查询照常继续 |
| 什么都没有 | 后台跑一次 `deploy()`，本次回复「已开始自动安装」，用户装好后重发 |
| 已有安装任务在跑（内存任务或 `provisioning.lock`） | 只提示「正在安装中」，不重复 clone/pip |
| 上次安装失败且未过冷却期（30 分钟） | 只提示失败原因 + 两条出路（`ow后端 部署` 重试 / 填「后端地址」） |

填了「后端地址」= 用户自己维护后端，这里一律跳过，连不上就按 `network_error` 报错。

硬约束：

- **不许阻塞事件循环**：pip 装依赖可能几分钟，必须异步 + 可中断。
- **状态要可解释**：每次部署结果写进 `backend_state.json`（阶段、耗时、失败原因摘要），`ow后端 状态` 与 `ow后端 部署日志` 直接读它，用户不需要进容器。
  面板口径三条：①「地址」打的是 `backend.resolve_backend_url()` 的**可访问**地址（`backend_host` 可能是 `0.0.0.0`，浏览器打不开）；
  ②「大神账号」只数有大神凭据（`role_id`）的行；③「战网绑定」单独一行数 `bnet_id`，两者不混（混了会报「已登录 8 人」而其中一半只绑了战网）。
- **失败要能重来**：部署失败留下现场（目录、日志），下一步 `ow后端 部署` 能从当前状态继续（幂等）。
- **不在部署路径里改用户数据**：账号池写入只影响后端 `config.py`，数据库是唯一真相。

## 6. 账号池（`pool.py`）

后端的 `DASHEN_ACCOUNTS` 只在进程启动时读一次，没有热更新入口。所以登录成功后：先把凭据写进后端 `config.py`（零成本），**只有当后端还在用占位账号时**才重启一次让它生效；其余情况等下一次重启/更新自然生效。

新增「让后端立即感知账号变化」的需求时，先确认后端有没有热更新接口——没有就别为了一个用户重启正在服务的后端。

**唯一例外是撤权**：退登 / 删号 / 解绑必须「重写 `config.py` + 重启后端」（`pool.revoke_backend_credentials`，指令层用 `schedule_pool_revoke` 丢后台跑，别卡住回复）。只删数据库那一行不算撤权——后端进程启动后就再也不读配置，撤掉的明文 token 会继续留在共享池里替别人查战绩。落盘前先比一次「当前配置里还有没有这几个 token」，没有就不重启，免得白抖一次。

登录链路走另一条：`sync_backend_pool()` 写完配置后用 `_config_tokens()`（`ast` 解析 `DASHEN_ACCOUNTS`）比对「写之前有哪些 token / 写之后剩哪些」，**只要少了就重启**——换号登录把旧 token 顶掉属于同一类撤权，不能等下次重启；纯新增账号不重启。

**失败要留痕**：撤权 / 同步里写盘或重启失败时调 `manager.note_warning()`（不改状态机，只写进 `backend_state.json` 的 `last_error`），`ow后端 状态` 的「最近错误」能看到——否则用户已经收到「正在重启使其失效」，失败却只躺在日志里。

**后台任务随卸载取消**：`schedule_pool_sync` / `schedule_pool_revoke` 的任务登记在 `pool._background`，由 `runtime.cleanup_manager()` 调 `pool.cancel_background_tasks()` 收掉。不取消的话，热重载后它们会攥着**旧的** DeployManager 再写一次配置、再重启一次进程（两次重启 + 状态覆盖）。

## 7. 反例

```python
# ❌ 换地址重试业务错误：多等 600s，用户拿到的还是同一句错误
for base in urls: ...

# ✅ 只有 network_error 才切地址（见 backend.request_image）

# ❌ 用 subprocess.run 装依赖，整个 Core 卡三分钟
subprocess.run([pip, "install", "-r", "requirements.txt"])

# ✅ await asyncio.create_subprocess_exec(...) + 逐行收日志

# ❌ 把上游 message 原样转给用户（夹生中文/英文堆栈）
await send_text(bot, ev, err.payload["message"])

# ✅ 走 FRIENDLY_UPSTREAM_ERRORS 映射，兜底再拼「查询失败 + 可操作建议」
```
