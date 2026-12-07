# 网页侧（控制台路由与登录页）

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：自定义路由怎么挂、登录页的一次性链接与安全约束、管理页登记、图标。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 路由怎么挂

GsCore 的网页控制台是同一个 FastAPI 应用，插件在 import 期直接注册路由：

```python
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from gsuid_core.web_app import app

@app.get("/overwatchstats/login/{token}")
async def login_page(token: str) -> HTMLResponse: ...
```

约定：

- 路径**带插件小写名**前缀（`/overwatchstats/...`），避免与别的插件、Core 自带页面撞路径。
- `owstats/web/__init__.py` 里 import 各模块（import 即注册）；新增网页模块必须加进去，否则文件在仓库里但路由不存在。
- 返回值显式标类型（`HTMLResponse` / `JSONResponse`）；入参用 `Request` / 路径参数，不用 `**kwargs` 吞参数。
- 页面 HTML 内联在 Python 里（本项目现状）：**不引第三方 CDN 脚本**，不写 `target="_blank"`、不用 `localStorage`，避免被沙箱 iframe 或平台策略拦掉。

## 2. 登录链路的安全模型

本插件的登录页不是「点一下就好」，而是把一段脚本交给用户，在**大神自己的页面**里跑——因为取 token 依赖 `ds.163.com` 页面上下文里的 WASM 签名模块，我们的页面里没有它。设计约束：

| 约束 | 做法 |
|---|---|
| 链接一次性 | 生成随机 `token` → 进程内 `_sessions` 保存（发起人、过期时间、一次性标记）；提交成功即作废 |
| 限时 | `login_ttl_seconds`（默认 600s）到期返回 410，不续期 |
| 绑定发起人 | 会话记录 `user_id` + `bot_id`，凭据只能写到发起人名下 |
| 凭据不外传 | 页面不回显 token，日志不打印 token，聊天消息里只有链接 |
| 无二次依赖 | 页面无第三方脚本；即使页面挂掉，扫码与手动粘贴两条路仍在 |

排障要点：链接打不开九成是「机器人所在机器地址用户访问不到」（容器部署），让用户把配置项 `login_url` 填成可达域名后重发 `ow登录`。

**没配 `login_url` 时的回落规则**：`resolve_login_base()` 只在 HOST / 本机网卡是内网地址时拼 `http://<内网IP>:<PORT>`；一旦探测到**公网 IP**（单网卡云服务器常见）就返回空串、拒绝下发——链接里带着一次性 token、回传的又是 role_id / token，明文 http 发到公网等于交给链路上所有人。这种机器必须显式填 https 域名。

**停机 / 热重载要收会话**：扫码与代填密码的会话各自开着一个后台线程 + 一个无头 Chromium。daemon 线程会被解释器退出掐死，浏览器子进程不会——不清理就会攒孤儿进程。`runtime.py` 的关停钩子先 `cancel_all_login_sessions()`（cancel + join，线程的 finally 负责关浏览器、删临时配置目录），再停后端。

## 3. 三种登录方式的关系

| 方式 | 入口 | 依赖 | 说明 |
|---|---|---|---|
| 扫码 | `ow扫码` | `playwright` + Chromium | 出码、轮询、换 token 必须在**同一个浏览器会话**里完成；缺依赖时给安装提示并退回网页方式 |
| 网页 | `ow登录` | 用户的浏览器 | 走 §2 的一次性链接；适合扫码不可用时 |
| 手动 | 登录页内表单 | 无 | 用户自己填 role_id + token，同样落到自己的记录里 |

三条路的终点只有一个：写入账号表的**当前账号**那一行（`overwatchaccount`，见 [`database.md`](database.md)），随后由 `pool.py` 决定要不要让后端账号池立即生效。**新增登录方式时复用同一条写入路径**，不要另开一套存储。

## 4. 管理页与图标

- 数据表在网页「数据库管理」页的展示需要 `@site.register_admin`，见 [`database.md`](database.md) 第 4 节。
- 插件列表 / `core帮助` 的图标是仓库根的 `ICON.png`；读取失败要退回 Core 默认图标并记 `warning`（见 `owstats/help/__init__.py`），不要让图标缺失阻断帮助注册。

## 5. 网页侧的红线

- **不在路由里做长阻塞任务**：扫码登录用 `asyncio.to_thread`（playwright 是同步库），耗时代码要返回「处理中」而不是挂住 HTTP 请求。
- **不把内部异常原文抛给前端**：`except` 里记日志，返回结构化 `{"ok": false, "msg": "..."}`，msg 是给用户看的中文。
- **不信任前端传来的身份**：写凭据时以会话里记录的 `user_id` / `bot_id` 为准，不用表单里的字段。
- **不新增无鉴权的写接口**：任何能改数据或触发外部动作的路由，都要有一致性校验（一次性 token、`user_pm <= 1`、或只接受本机来源）。
