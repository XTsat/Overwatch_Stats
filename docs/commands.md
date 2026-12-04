# 指令与触发器

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：SV 服务、前缀语义、触发器类型选择、权限、参数解析、帮助三处同步、群配置与定时推送。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 一个域一个 SV

```python
from gsuid_core.sv import SV
sv_ow_summary = SV("ow战绩总结", priority=5)          # 普通域
sv_ow_admin = SV("ow管理", pm=1, priority=3)          # 管理域：只有 pm <= 1 能用
```

- 变量名 `sv_ow_<域>`，中文名给控制台看（每个 SV 会出现在网页的「服务管理」里，可单独开关）。
- `priority` 小的先处理；管理域用 3，普通域用 5（沿用现状，不要每个新域都换一个数字）。
- `pm` 是**整域**权限：值为 `n` 表示 `user_pm <= n` 才能触发。GsCore 的 `user_pm`：0 = 主人，数字越大权限越低，普通成员默认 6。
- 需要在域内做更细的判定（如「只有群管理员能改本群配置」）时，在函数里读 `ev.user_pm` 判断，不要为一条指令单开一个 SV。

## 2. 前缀是注册期拼的，不要写进关键词

`Plugins(name="OverwatchStats", force_prefix=["ow"], allow_empty_prefix=False)` 决定了：

- 关键词写 `on_command("今日")`，实际触发词是 `ow今日`——**关键词里不带 `ow`**；
- `allow_empty_prefix=False` 时不注册裸指令，避免与其它插件撞车；
- `prefix=False` 才会注册不带前缀的裸关键词，本项目不用。

## 3. 触发器类型怎么选

| 类型 | 语义 | 用在本项目的场景 |
|---|---|---|
| `on_command` | **startswith**，后面剩余文本进 `ev.text` | 绝大多数带参数的指令（`ow绑定 昵称#12345`） |
| `on_fullmatch` | 整条完全相等 | 无参数指令、以及与前缀有包含关系的指令（`ow后端部署` vs `ow后端部署日志`、`ow速查`） |
| `on_prefix` | 前缀匹配（不带余下文本解析） | 少用，参数解析统一走 `ev.text` |
| `on_keyword` | 包含即命中 | 不用于指令；会误伤聊天 |
| `on_regex` | 正则，捕获进 `ev.regex_dict` | 本项目未使用 |
| `on_message` | 所有消息 | 不做指令；如需被动能力先与用户确认 |
| `on_file` | 收到文件 | 本项目未使用 |

分发顺序由 Core 决定（`trigger.dispatch_sort_key`）：`(无前缀优先, 优先级, 类型 rank, -关键字长度)`，即**全匹配先于命令、同类型里关键字长者先跑**，命中后 `block=True` 即停止分发。

因此「包含关系」的处理是：

- 短的那条用 `on_command` 时可以共存（`ow扫码` 与 `ow扫码状态` 靠长度排序区分），但**依赖 Core 的排序**，属于隐式约定；
- 需要精确相等语义、或不想依赖排序时，用 `on_fullmatch`（本项目 `ow后端部署日志` / `ow速查` 都是这么写的）；
- 任何情况下都带 `block=True`，否则同一条消息会被多条指令重复处理。

`block=True` 表示命中后不再派发给同一条消息的后续触发器，本项目所有指令都带 `block=True`。

## 4. 指令实现骨架

四条约定：**先拦维护 → 再解析 → 再解析查谁 → 最后出图**，公共部分只在 `context.py` 里有一份。

```python
@sv_ow_summary.on_command("今日", block=True)
async def ow_today(bot: Bot, ev: Event):
    await _summary(bot, ev, "/dashen-summary/today/image", "今日总结", "今日")
```

实现要点：

- `ev.text` 是**去掉指令本身后**的剩余文本；解析用 `args.tokenize(ev.text)`，不要自己 `split()`。
- 关键词无序、可省略、可混用（`快速` / `竞技` / `青铜`…`英杰` / `锐评开`…），映射表在 `args.KEYWORD_MAP`；新增关键词加表，不在命令里写 `if "快速" in text`。
- 「查谁」只有一条路径：`context.resolve_target(ev, arg)`，优先级 `显式战网 ID > @某人 > 自己绑定`；不带 ID 就查自己。
  一人可绑多个战网 ID 时，「自己」指**当前账号**（`is_default` 那条），切换走 `ow账号 序号`。
- 账号表（`overwatchaccount`）的序号一律按 **`id`（插入顺序）** 生成，且与「谁是当前账号」无关：
  默认标记一变就把列表重排，用户照着列表发的序号就会指向别人。
- **一行 = 一个账号**（战网 + 它的 role_id/token）。切换只按账号走，赛季自然跟着切；
  不要在指令层再单独维护一份「当前大神」，也不要用 `update_data(user_id, bot_id, ...)`（会改到该用户所有行）。
- 账号类操作归 `commands/account.py`（`ow账号`）；`ow绑定` / `ow解绑` / `ow我的` 仍在 `commands/bind.py`。
- 请求与出图走 `context.render(...)`（含进度提示、超时、错误文案、群级开关）；**命令里禁止直接 `httpx`**。
- 纯文本回复走 `reply.send_text`，图片走 `reply.send_image`，不要直接 `bot.send`（会绕过 @ 开关与体积保护）。
- 慢指令（出图、部署、扫码）先回一条进度提示，进度风格由配置 `progress_style` 与群级开关 `progress` 控制，不要在命令里自造。
  默认 `progress_style=none`（不发中间消息）：GsCore 只能发文字，AstrBot 版那种「贴表情」在 GsCore 没有对应下行段类型，见 [`config.md`](config.md)。

## 5. 帮助要三处同步

新增 / 删除 / 改名指令时，四处一起改，缺一处就是「用户找不到」：

1. `owstats/commands/help_command.py` 的 `HELP_TEXT`——`ow帮助` 输出的完整清单；
2. 同文件的 `QUICK_GUIDE`（`ow速查`）——独立的一句话指南，只列最常用的几条；
3. `owstats/commands/admin.py` 的 `ow管理帮助` 文本——管理类指令的完整说明，`HELP_TEXT` 里只留一行指路；
4. `README.md` 的指令表；
4. `core帮助` 里的插件入口（`help.py` 的 `register_help("OverwatchStats", "ow帮助", ICON)`）——这条只在首次接入时配，指令增删不用动。

## 6. 群级开关

- 群偏好落 `data/OverwatchStats/group_config.json`（按群号），不落数据库：数据量小、读写频繁、管理员可以直接看。
- 可配置项只有 `FEATURES` 里的两三个（进度提示、回复 @）；新增项：加 `FEATURES` 条目 + README 说明 + 使用处默认值一致。
  「进度提示」是全局 `progress_style` 与本群开关的**与**关系：全局为 `none` 时本群开也不发，条目名里已注明这个前提。
- 判定入口只有 `get_group_option(group_id, key)`，读不到就回落到全局配置默认值；修改要求 `user_pm <= 1`。
- 写文件走「先写 `.tmp` 再 `replace`」的原子写。

## 7. 订阅与定时推送

- 订阅关系用 GsCore 的 `gs_subscribe`（**持久化在数据库里，重启不丢**），不自己存。
- 定时任务用 `from gsuid_core.aps import scheduler` 的 `@scheduler.scheduled_job("cron", ..., id=..., max_instances=1, coalesce=True)`；`id` 必须全局唯一且带插件名前缀。
- 任务体逐个目标发送、单条失败只记日志继续下一个（一条坏数据不该让全群收不到推送），目标之间 `await asyncio.sleep(1)` 避免打爆适配器。
- 总开关读配置（如 `subscribe_enabled`），关闭时任务直接 return，不要在注册期决定挂不挂任务。
- 推送目标用 `gss.active_bot` 的 `target_send(...)`，不要为推送伪造 `Event`。

## 8. 反例

```python
# ❌ 短指令用 on_command，把日志指令吃掉
@sv_ow_admin.on_command("后端部署", block=True)

# ✅ 有包含关系的一律全匹配
@sv_ow_admin.on_fullmatch("后端部署", block=True)

# ❌ 命令里自己发请求、自己写错误文案
resp = await httpx.AsyncClient().post(url, json=payload)
if resp.status_code != 200:
    await bot.send("查询失败")

# ✅ 统一走 context.render，错误码 → 文案由 const 负责
await render(bot, ev, "/dashen-summary/today/image", {"bnet_id": target}, progress="正在出图")
```
