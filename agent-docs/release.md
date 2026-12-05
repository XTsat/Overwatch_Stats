# 变更记录与发版

> 本文件是 [`../AGENTS.md`](../AGENTS.md) 的细则页：本项目怎么记变更、版本号从哪来、发版做什么、多会话并行怎么协作。
> 不在自动注入范围内，需要时用 `read` 打开。

---

## 1. 本项目不维护 CHANGELOG.md

GsCore 插件的使用入口是 `README.md`（用户装完就看它），分版本流水账没人读、还会与 README 打架。所以本项目的变更记录是两轨：

| 轨道 | 位置 | 内容 |
|---|---|---|
| 面向用户 | `README.md` 对应板块 | 用户可感知的变化（新指令、新配置项、行为变化、限制） |
| 面向维护者 | 提交信息（Conventional Commits） | 每个改动的类型、范围、原因 |

「未同步 README」= 任务未完成；**不存在**「未写 CHANGELOG」这一项。

如果用户明确要求引入 `CHANGELOG.md`（或要发到插件市场需要版本记录），先与用户确认格式与起始版本，再把本页改成「双轨 + CHANGELOG」并同步 [`../AGENTS.md`](../AGENTS.md) 的第 10、11 节——不要在无人决策的情况下自己造一个。

## 2. 版本号

| 位置 | 角色 |
|---|---|
| `owstats/version.py` 的 `OverwatchStatsVersion` | **唯一来源**，改版本只改这里 |
| `pyproject.toml` 的 `version` | 同步位（文件里已注明「与 version.py 保持一致」） |
| `README.md` | 同步位（若有版本字样） |

SemVer 档位：新增能力 → `minor`；修 bug / 小改进 → `patch`；破坏性改动（配置项改名、指令改名、数据表不兼容）→ `major`，并在提交信息里写 `BREAKING CHANGE:`。

**只在准备发布时递增**：日常提交不碰版本号。一次发版汇总多个独立提交后才确认新版本号——逐次递增会让版本号突进，插件市场的版本历史变成噪音。

## 3. 发版步骤

1. 确认本次发布包含哪些提交（`git log --oneline <上个 tag>..HEAD`），据此定档位与新版本号；
2. 改 `owstats/version.py` → 同步 `pyproject.toml` → 同步 README 里出现版本号的位置；
3. 跑验证：`ruff check .`、`python -m compileall -q owstats`、`python -m pytest tests -q`（缺 sqlalchemy 时 `--ignore=tests/test_schema.py --ignore=tests/test_accounts.py`；**只跑存量用例，不新增**）；
4. 向用户展示：待发布提交列表、改动摘要、新版本号与候选 tag，取得确认；
5. commit（版本号变更单独一条 `chore(release): 发布 vX.Y.Z`），tag 需**单独**授权后推。

## 4. 多会话并行开发

同一个仓库可能被多个会话 / 多人同时改。共享文件（`README.md`、`agent-docs/*`、`config.py` 的配置表、`owstats/help/data.py` 的帮助条目）是冲突高发区。

### 动手前

- `git status` 看工作区是否已有别人的改动；有就先读 diff，在**别人的基础上**追加，不要覆盖。
- 读一遍要改的文件当前内容（尤其表格与清单末尾在哪）。

### 改的时候

- **只做定位式修改**：在对应小节尾部插入、或按 key 替换目标行；不重排、不重写整节、不改别人写的条目。
- 优先用「定位替换」而不是「整文件重写」。必须重写时（如文件结构大改），先展示 diff 与理由，等用户确认。
- 同一文件里新增条目时，**跟着现有顺序与格式**（表格列数、emoji、标点），不要引入第二种风格。

### 提交时

- `git diff` 自查：只包含自己的改动。发现别人的改动混在里面 → 不一起提交，先问。
- **禁止** `git checkout -- .`、`git reset --hard`、`git clean -fd`、`git push --force`（会抹掉别人未提交的工作）。
- 推送前先 `git pull --rebase`，冲突按「两边都保留」处理（重新排版或并列条目），不删他人内容。

### 交接时

- 汇报里写清：改了哪些文件、哪些是共享文件、有没有留下未完成项。
- 会话记录（`.runs/`）**不进仓库**（已在 `.gitignore`），需要长期保留的结论搬进 `agent-docs/` 或代码注释。

## 5. 反例

```
✅ chore(release): 发布 v1.1.0
✅ feat(ai): ow今日 等只读指令接入 to_ai 桥接

❌ chore: update version                                     # 无版本号、无类型信息
❌ 直接覆盖 README 全文「顺手排版」                            # 抹掉他人条目
❌ 日常功能提交里顺手把 version 从 1.0.0 改成 1.0.1            # 版本号随提交突进
```
