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
| `on_fullmatch` | 整条完全相等 | 无参数指令（`ow速查`、`ow帮助`） |
| `on_prefix` | 前缀匹配（不带余下文本解析） | 少用，参数解析统一走 `ev.text` |
| `on_keyword` | 包含即命中 | 不用于指令；会误伤聊天 |
| `on_regex` | 正则，捕获进 `ev.regex_dict` | 本项目未使用 |
| `on_message` | 所有消息 | 不做指令；如需被动能力先与用户确认 |
| `on_file` | 收到文件 | 本项目未使用 |

分发顺序由 Core 决定（`trigger.dispatch_sort_key`）：`(无前缀优先, 优先级, 类型 rank, -关键字长度)`，即**全匹配先于命令、同类型里关键字长者先跑**，命中后 `block=True` 即停止分发。

因此「包含关系」的处理是：

- 短的那条用 `on_command` 时可以共存（`ow扫码` 与 `ow扫码状态` 靠长度排序区分），但**依赖 Core 的排序**，属于隐式约定；
- 需要精确相等语义、或不想依赖排序时，用 `on_fullmatch`（本项目 `ow速查` / `ow帮助` 都是这么写的）；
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
- 关键词无序、可省略、可混用（`快速` / `竞技` / `青铜`…`英杰` / `全员关`），映射表在 `args.KEYWORD_MAP`；新增关键词加表，不在命令里写 `if "快速" in text`。「锐评开」这类**功能还没开放**的关键词也要登记：不认得的话会被当成英雄名 / 战网 ID 静默丢掉，用户只会以为指令坏了。
- 「查谁」只有一条路径：`context.resolve_target(ev, arg)`，优先级 `显式战网 ID > @某人 > 自己绑定`；不带 ID 就查自己。
  一人可绑多个战网 ID 时，「自己」指**当前账号**（`is_default` 那条），切换走 `ow账号 序号`。
  宿主只把**最后一个**被 @ 的人写进 `ev.at`，完整顺序在 `ev.at_list`；所以单目标指令收到多个 @ 时明确拒绝
  （「一次只能 @ 一个人」），多出来的 @ 不静默丢弃。
- 需要两个人的 `ow同玩` / `ow对比` 走 `context.resolve_pair_targets(ev, explicit, usage=...)`：
  显式战网 ID 在前、被 @ 的人在后（按 `at_list` 顺序），只有一个人时补自己的当前账号；
  @ 了 3 个人、混用两组来源、两个人解析成同一账号都直接给明确错误。
- 账号表（`overwatchaccount`）的序号一律按 **`id`（插入顺序）** 生成，且与「谁是当前账号」无关：
  默认标记一变就把列表重排，用户照着列表发的序号就会指向别人。
- **一行 = 一个账号**（战网 + 它的 role_id/token）。切换只按账号走，赛季自然跟着切；
  不要在指令层再单独维护一份「当前大神」，也不要用 `update_data(user_id, bot_id, ...)`（会改到该用户所有行）。
- 账号类操作归 `commands/account.py`（`ow账号`，`ow我的` 是同一个触发器的别名）；`ow绑定` / `ow解绑` 仍在 `commands/bind.py`。
- 请求与出图走 `context.render(...)`（含进度提示、超时、错误文案、群级开关）；**命令里禁止直接 `httpx`**。
- 纯文本回复走 `reply.send_text`，图片走 `reply.send_image`，不要直接 `bot.send`（会绕过 @ 开关与体积保护）。
- 慢指令（出图、部署、扫码）先回一条进度提示，进度风格由配置 `progress_style` 与群级开关 `progress` 控制，不要在命令里自造。
  默认 `progress_style=none`（不发中间消息）：GsCore 只能发文字，AstrBot 版那种「贴表情」在 GsCore 没有对应下行段类型，见 [`config.md`](config.md)。
- 只读指令在装饰器上挂 `to_ai` 开放给 AI（说明要写清触发语 / 参数 / 返回形态）；写凭据、改群配置、运维类**不挂**。同一触发器靠 `ev.command` 区分模式时不能直接桥接（桥接固定用主关键字），要拆成独立触发器——细则见 [`ai.md`](ai.md) §2 / §9。账号的「列表 / 切换 / 绑定」是例外：不桥接原触发器，走 `@ai_tools`（切换与绑定需二次确认）；`ow扫码` 可桥接，因为真正写凭据前必须本人手机扫码。

## 5. 帮助：一份数据，两条路径

帮助内容只写在 `owstats/help/data.py` 的 `HELP_SECTIONS` 里，其余全是它的派生：

| 输出 | 来源 | 说明 |
|---|---|---|
| `ow帮助` | `render_help()` 出的图 | 走 GsCore 的 `get_new_help`，贴图在 `owstats/help/textures/`（`banner_bg.jpg` 是真实游戏截图裁的头图，尺寸固定 1545×380，宽度与宿主默认 banner 一致、高度按版面加高），图标在 `owstats/help/icons/` |
| `ow帮助`（兜底） | `help_text()` | 渲染失败（缺 Pillow / 宿主 API 变动）时发同一份数据的文本版，内容与图一致 |
| `ow速查` | `QUICK_GUIDE` | **人工挑过的短清单**，不跟全量表联动 |
| `core帮助` 入口 | `owstats/help/__init__.py` 的 `register_ow_help()` | 只在首次接入时配，指令增删不用动 |

### 只有一张图，不按权限分版本

**不给管理指令单独做图，也不按 `user_pm` 分版本**：「后端运维」「维护与风控」两组就是
`HELP_SECTIONS` 里的普通分组，和其余分组一次渲染、一张图。分组不传 `pm`，宿主就不会
按权限跳过任何一组，所有人（含普通成员）收到的图完全相同，缓存也只有一份。

- 权限靠 `SV(..., pm=1)` 在**触发层**拦，图上只是列出「有这么条指令」，发不动的用户
  发出来会被权限挡掉——这和「图里藏起来」是两回事；
- `ADMIN_SECTIONS` 只是为了给文本版单测按标题切一份视图，不参与渲染；
- 文本兜底与图同源：`help_text()` 直接渲染全量 `HELP_SECTIONS`，不再接受 pm 过滤；
- 改了 `HELP_SECTIONS` 后让用户**重载插件**——Core 重载时会调 `clean_plugin_help` 清缓存图。

### 子动作收进一条指令

同域的子动作（部署 / 状态 / 更新 / 停止 / 重启 / 日志 / 部署日志 / 连通 / 同步）不要拆成 N 条
指令：每条都要重复「取管理器 → 判空 → 报错 → 执行」的骨架，`admin.py` 里这段
曾被复制了 9 遍。正确做法是一条 `on_command("后端")` + 动作表分派：

```python
@sv_ow_admin.on_command("后端", block=True)
async def ow_backend(bot: Bot, ev: Event):
    tokens = tokenize(ev.text)
    action = _ACTION_ALIASES.get(tokens[0] if tokens else "")
    if action is None:
        await _usage(bot, ev)
        return
    await _BACKEND_HANDLERS[action](bot, ev)
```

- `on_command` 是 startswith，所以老写法 `ow后端部署`（不带空格）把「部署」整段
  塞进 `ev.text`，仍然命中同一个动作——收敛指令不会破坏用户习惯；
- 动作表 `BACKEND_ACTIONS`（帮助里列什么）与 `_ACTION_ALIASES`（怎么解析）由
  `tests/test_admin_shape.py` 保证一致，避免「图上写了却发不动」；
- 别名只许指向已列出的动作，同样有单测盯着。

### 新增 / 删除指令时改两处

1. `owstats/help/data.py` 里对应分组的 `HelpItem`（`eg` **不写 `ow` 前缀**，前缀由宿主按 `force_prefix` 拼）；
2. `README.md` 的指令表。

数据层的硬约束（标 ✅ 的三条由 `tests/test_help.py` 盯着，其余靠肉眼与自查）：

- 卡片标题按宿主的宽度算法（CJK 1 / 字母数字 0.5 / 其他 0.3）必须 `< 8`，超了会被截成半句
  ——没有测试，改完自己发一次 `ow帮助` 看有没有被截；
- ✅ 每张图内 `eg` 不重复——重复条目是凑网格的痕迹，比留白更糟；
- ✅ 每条 `icon` 必须在 `help/icons/<name>.png` 存在；
- ✅ 分组不带 `pm`：带了宿主就会按权限跳过它，图和文本就会各说一套；
- 别名只列一次：`ow我的` 并进 `ow账号`、`ow活动` 并进 `ow更新`，不再单独占一张卡片；
- 贴图边距对着宿主几何算：卡片 x 为 `45 + i*490`（490 宽），所以 `item.png` 的可见面板内缩 10px
  才会在卡片之间留出 20px 缝；`cag_bg.png` 的可见面板也要缩到同样的 `55..1995`，
  否则标题条贴边、卡片内缩，左右会错位。

渲染参数（列数、副标题、缓存）在 `owstats/help/render.py`。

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
