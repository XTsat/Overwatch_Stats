# 最终检查清单

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：三档清单——每次改动完成时、提交前、按需（改动涉及该区域时）。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 每次改动完成时（写完代码就查）

- [ ] 归位：新文件放在 [`structure.md`](structure.md) 归属表指定的目录，`commands/__init__.py` / `web/__init__.py` 已把新模块带进来
- [ ] 日志：来源只有 `gsuid_core.logger`，以 `[OverwatchStats]` 开头（可带域），无 `import logging` / 第三方日志库；空 `except` 都有同行理由
- [ ] 日志存量：[`code.md`](code.md) §3 的全仓扫描命令跑过且**无输出**（老文件不豁免）
- [ ] 异步：没有新增同步阻塞（`subprocess.run`、`time.sleep`、同步 httpx、同步浏览器）
- [ ] 文案：用户可见错误来自 `const.FRIENDLY_UPSTREAM_ERRORS`；一次性提示中文、动词开头、emoji 前缀一致
- [ ] 敏感：新增的 token / 密码 / role_id 没有进日志、进聊天、进 URL 查询串；配置项是 `secret=True`
- [ ] 数据：新落盘只写 `const.DATA_DIR` 或数据库，没写插件自身目录；文本 IO 是 `utf-8`，写文件用原子写
- [ ] 注释：只写 non-obvious 的原因，无被注释掉的旧代码、无「临时」中间态
- [ ] 测试：**没有新增测试文件 / 用例**（除非用户要求）；既有 `tests/` 跑到全绿：`python -m pytest tests -q`（缺 sqlalchemy 时同时 `--ignore=tests/test_schema.py --ignore=tests/test_accounts.py`，这两个都 import 了 sqlalchemy）
- [ ] 静态检查：`ruff check .` 无输出、`python -m compileall -q owstats` 通过

## 提交前（只在 commit 前查一次，不提交就不用过）

- [ ] README：用户可感知的变化已同步（指令表 / 配置表 / 数据文件表 / 权限表至少一处）
- [ ] 帮助：`owstats/help/data.py` 的条目与 README 指令表一致，`tests/test_help.py` 通过（若改了指令）
- [ ] 提交信息：Conventional Commits + 内容标准——type 按「使用者得到什么」选、scope 取词表、subject ≤ 28 汉字且只讲一件事、正文只在 diff 看不出来时写
- [ ] 提交粒度：一个提交一件事，代码与文档同提交，无半成品
- [ ] 提交时机：功能完整、验证跑通、README 已同步才提提交（**主动给候选，不等用户问**）；功能未完整时**没有**提提交
- [ ] 提交前展示：文件清单 + `git diff --stat` + 2–3 个候选标题，已取得本轮明确确认
- [ ] 推送：未在本轮取得 push 授权就不推，commit 后停手汇报
- [ ] 版本号：日常提交**没有**动 `owstats/version.py`（除非本次是发版）

## 按需检查（只在改动涉及该区域时）

- [ ] 改了指令 → 前缀 `ow` 下注册、`block=True`、管理类用 `SV(pm=1)`、包含关系要么靠关键字长度排序要么改 `on_fullmatch`、帮助数据 `help/data.py` 已同步、`ow速查` 是否需要跟着改（[`commands.md`](commands.md)）
- [ ] 改了配置 → 三处同步（`CONFIG_DEFAULT` + 读取点 + README 表）、有默认值与非法值回退、页面仍是平铺无按钮（[`config.md`](config.md)）
- [ ] 改了数据表 → 模型有 `extend_existing`、新表进 `schema.MODELS`、注册了 `GsAdminModel`、新列可空（[`database.md`](database.md)）
- [ ] 改了后端契约 / 部署 → 只用 POST、只认 200、图片校验魔数、错误码进映射表、子进程全异步、状态写进 `backend_state.json`（[`backend.md`](backend.md)）
- [ ] 加了 AI 工具 → `category` 只有 `common` / `default`、docstring 写了触发语与参数、错误用返回值表达、副作用动作**没有**接 AI、没复用内置工具（[`ai.md`](ai.md)）
- [ ] 改了网页 → 路径带 `/overwatchstats/` 前缀、一次性 token 仍然一次性、写接口有身份校验、长任务没堵 HTTP 请求（[`web.md`](web.md)）
- [ ] 发版 → 只改 `owstats/version.py` 并同步 `pyproject.toml` 与 README 版本字样，验证已跑，tag 另行授权（[`release.md`](release.md)）
- [ ] 新加了数据目录 JSON → 走 `owstats/tinyjson.py`（按路径加锁 + pid/tid tmp + `os.replace`），不再手写 `_load/_save`；协程里的大块写盘用 `asyncio.to_thread`（[`code.md`](code.md)）
- [ ] 碰了账号表行 → 字段进 `accounts._AccountRow`（`Protocol`），别在调用点散写 `getattr(row, "x", "")`；`pyright` 无新增报错（[`code.md`](code.md)）
- [ ] 多会话并行 → 改共享文件前读过当前内容、只做定位式追加、没有覆盖他人条目
- [ ] 首次进入项目 → 规范里的项目特定内容已回填，无残留占位
