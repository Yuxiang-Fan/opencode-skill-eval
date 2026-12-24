# skill-eval — 多 harness 技能体检与触发回归

任何技能（下载的、自己写的）装完或改完，用这个工具体检，回答三个问题：

1. 结构有没有硬伤（缺 description、引用文件不存在、ID 不规范）？
2. 明确该触发的还触发吗？
3. 有没有开始误触发（本来不该加载技能的任务）？

不依赖 Claude 账号，不依赖 `claude -p`，测的就是你实际使用的 opencode 环境。

> **可视化面板**：`skill-panel.py` 把审计结果渲染成单文件 HTML（能力地图 / 使用热力 / 耦合关系图 / 修复清单），双击即开。示例页面（GitHub Pages）：<https://yuxiang-fan.github.io/opencode-skill-eval/>

## 三件套

| 层 | 谁 | 管什么 |
|---|---|---|
| 触发 | `AGENTS.md` 的「🧪 技能改动」一节 | 什么时候必须测 |
| 测量 | `skillcheck.py` | 怎么测（确定性） |
| 判断 | 你 + 模型 | 用例好不好、失败怎么改 |

测量永远由脚本执行，所以结论可复现；模型只负责出题（`gen`）和判读。

## 用法

```powershell
cd C:\Users\Administrator\.config\opencode\skill-eval

# 1. 静态体检，不花 token，<1 秒
& "D:\anaconda\python.exe" skillcheck.py validate "C:\Users\Administrator\.config\opencode\skills\prompt-master"

# 2. 没有用例就先出题（模型读 description 生成正例 + 近邻负例）
& "D:\anaconda\python.exe" skillcheck.py gen "C:\Users\Administrator\.config\opencode\skills\sympy"

# 3. 人工过一遍负例，再跑
& "D:\anaconda\python.exe" skillcheck.py run "C:\Users\Administrator\.config\opencode\skills\sympy"

# 稳定性 / 多模型
& "D:\anaconda\python.exe" skillcheck.py run "<dir>" --repeat 3
& "D:\anaconda\python.exe" skillcheck.py run "<dir>" --model "tongji-agi/DeepSeek-V4.1-Flash,zhipu/glm-4.6"
```

`run` 会自动和**同技能、同模型**的上一份报告对比，打印回归 diff：

```
回归：上次 14/14（20261211-102217） → 本次 12/14
发生变化：
  p03: 命中 → 漏触发
```

**跑之前先确认 key 还有额度**。2026-12-15 那次 14 条正例全「漏触发」，看着像描述改坏了，实际是 `tongji-agi` 的套餐额度用尽（429），每条用例模型零返回，70 秒纯重试。现在脚本会数零返回条数，过半就直接报「链路问题，不是技能问题」，报告标 `invalid`、不进回归对比、不写检查日志；这类报告也不会被当成基线。

验证一条就够：

```powershell
& "$env:APPDATA\npm\node_modules\opencode-ai\bin\opencode.exe" run "只回答两个字：可用" -m "tongji-agi-2/DeepSeek-V4.1-Flash"
```

看到 429 就换 key 跑：`--model "tongji-agi-2/DeepSeek-V4.1-Flash"`。同一个模型、不同 key 的报告**不互相做回归对比**（`model` 字段不同），所以换 key 等于重开基线。

## 文件

```
skillcheck.py
cases\<技能ID>.json      # 每个技能一份用例
reports\<时间>-<技能ID>.json
```

用例格式：

```json
{ "cases": [
  { "id": "p01", "expect": true,  "note": "为什么该触发", "query": "……" },
  { "id": "n01", "expect": false, "note": "为什么不该触发", "query": "……" },
  { "id": "x01", "expect": "any", "note": "触发或反问都算合理", "query": "……" },
  { "id": "t13", "expect": true, "also": ["interview-me"], "note": "还要求联动调用", "query": "……" },
  { "id": "t14", "expect": true, "also_not": ["interview-me"], "note": "禁止联动调用", "query": "……" },
  { "id": "p08", "expect": true, "require_tool": ["subagent"],
    "fixture": { "tests/a.test.js": "test('a', () => {});\n" },
    "note": "加载技能之外，还要求真的调用了这个工具", "query": "……" }
]}
```

`expect`：`true` 必须触发 / `false` 必须不触发 / `"any"` 不判定。
`expect: false` 只检查**被测技能**是否出现；别的技能被调用不算误触发（全局技能目录始终可见，
`--with` 挂载的技能也会出现在 `called` 里）。
`also`：除被测技能外，还必须调用这些技能；`also_not`：这些技能不能出现。

### 加载 ≠ 执行：`require_tool` 与 `fixture`

只测"技能有没有被加载"会漏掉一种最常见的假成功：**模型嘴上说"我用并行/我派两个代理"，但一条 `subagent` 调用都没发**，最后自己一个个做完了。

- `require_tool: ["subagent"]`：除命中技能外，这条会话里还必须出现这个工具调用，否则判 `加载未执行`（`task` 视同 `subagent`，兼容旧 CLI）；
- `fixture: {相对路径: 内容}`：跑之前在工作目录里造出这些文件。没有真实文件，"并行修三个测试"这种用例模型根本无从下手，测出来的是空的。

报告里每条用例都带 `tools` 字段，能看到那次会话实际用了哪些工具。这套是给 `parallel-api` 建的，因为它是唯一一个"触发成功但没动作等于失败"的技能。

## 联动测试（技能之间的耦合）

`also` / `also_not` 只有在被点名的技能**真的可用**时才有意义，所以要把它一起挂载：

```powershell
& "D:\anaconda\python.exe" skillcheck.py run "<prompt-master 目录>" `
    --cases "cases\prompt-master.json" `
    --with "<interview-me 目录>"
```

`--with` 可以逗号分隔多个。挂载后 `called` 里会同时出现两个技能的名字，
判定按 `also` / `also_not` 逐条检查。

## 行为探针（触发之后验行为）

触发测试只证明技能被调用。要验"它有没有真的照做"，得看工具调用。

conductor 的例子：临时目录放三份材料，发一句"由你作为主策划，把三份材料分下去"，
然后统计 JSONL 里 `"tool":"task"` 的次数，并检查三个 `task` 事件是否落在**同一个 step** 内
（同一个 `step_start` 之后、下一个 `step_start` 之前 = 并发）。

两个坑：

1. 临时 `OPENCODE_CONFIG` 只写 `{"skills":[...]}` 时，模型会退回 opencode 自家的付费网关（403）。
   必须显式传 `--model`。
2. 题材别指向真实外部目录。模型会去读 `~/.config/opencode` 之类的地方，非交互模式 auto-reject 后直接退出。



`opencode run --format json` 输出 JSONL 事件流，技能调用长这样：

```json
{"type":"tool_use","part":{"type":"tool","tool":"skill","state":{"input":{"name":"sympy"}}}}
```

脚本只解析这一行，所以判定是确定性的，不依赖模型自我报告。

## 能力缺口自发现（2026-12-13）

用户要求：复杂任务里，agent 自己判断"该不该去生态里找个技能"，不用等用户开口。

**第一版写错了。** 初稿把触发条件写成"任务复杂（≥3 步 / 跨文件）+ 领域有工具链"，探针 0/3 全不触发。
查注入是通的（它能原样引用那节第一句），所以不是可见性问题，是**可执行性**问题：
"先问自己一句"不是动作，模型会默认"我自己也能写"。

**第二版改成关键词命中**，不再让它判断难度：

- 列一张领域→关键词表（测试 / 文档表格 / 可视化 / 容器 / 前端 / 音视频 / 安全 / 设计转代码 / 爬虫）；
- 加一句反跳过："不许用'我自己也会写'当借口——能写 ≠ 写得比几万人用过的技能更全"；
- 硬性开头："**这不是可选项。** 命中清单时第一个动作是跑命令，不是先写代码"。

**探针结果 3/3 符合预期**（`probe_gap_v3.py`，4 条）：

| 探针 | 预期 | 实际 |
|---|---|---|
| 引用规则原文 | 能引到 | 引到「**这不是可选项。**」 |
| 生成交互式 HTML 图表 | 搜 `chart` | 搜了，没装（见下） |
| 生成带图表的 Word 报告 | 搜 + 可信源自动装 | 搜 `docx`，**装了 `anthropics/skills@docx`** |
| 改 README 里一个词 | 不搜 | 没搜 |

补上"关键词要具体"这条后重跑图表任务：搜 `data-visualization`，**装了
`anthropics/knowledge-work-plugins@data-visualization`（16.6K，官方源）**；改错字那条仍然不搜。
说明问题确实出在关键词粒度，不在自主度设定。

**两处校准**：

1. `chart` 这个词撞车严重——14.1K 的是组织架构图，13.2K 的是 Kubernetes Helm Chart。
   规则里补了"关键词要具体（`data-visualization` / `echarts`），宁可多打一个词"。
2. 自主安装的日志那一步探针没执行（模型装完就继续干活了），事后补记。说明"装完记一行"
   这种收尾动作，靠规则约束不如靠事后核对。

**副产品**：`~/.agents/skills/docx` 是这次装上的，官方源（anthropics，238.2K 装），
含 OOXML schema 校验脚本，比手写 python-docx 稳。



**1. 项目目录里不能有 `.opencode`**

实测：空目录跑 `opencode run` 4 秒返回；目录里只要有 `.opencode`（哪怕空的），进程永不返回、零输出。

所以技能不能放 `<项目>/.opencode/skills/`。改用 `OPENCODE_CONFIG` 环境变量指向临时配置：

```json
{ "skills": ["<临时目录>/_skillsrc"] }
```

实测可用，且全局配置是**合并**而非替换，provider 不受影响。

**2. 输出不能走 PIPE**

`opencode run` 会拉起本地 server 子进程，子进程继承 stdout 句柄，PIPE 永远等不到 EOF，`subprocess.run` 挂到超时。改成写文件再读。

**3. 没有 prompt 权限时会卡死**

技能要读外部目录时，非交互模式会 auto-reject，但有的路径会让模型反复重试直到超时。用例里尽量别引用真实的外部绝对路径。

## 技能卫生：定期整理，别等它乱

`skillcheck` 管单个技能的结构和触发；下面两个脚本管**整柜技能**的健康度。

```powershell
cd C:\Users\Administrator\.config\opencode\skill-eval

# 1. 审计：读技能目录 + opencode.db 历史调用 + 分类台账
& "D:\anaconda\python.exe" skill-audit.py

# 2. 出面板：单文件 HTML，双击就开
& "D:\anaconda\python.exe" skill-panel.py --open
```

### 闭环：发现 → 你挑 → 脚本/agent 改 → 再审计

审计不是只出报告，它同时生成**带编号的修复计划**。面板第一页就是这张清单：
每条一个复选框，勾完自动拼出命令，复制到终端即可。

```powershell
# 看计划
& "D:\anaconda\python.exe" skill-audit.py --plan

# 执行机械项（面板上"脚本可自动"的那些）
& "D:\anaconda\python.exe" skill-audit.py --apply F01,F03

# 装前查本地覆盖：词从当前任务里抽，不查固定表
& "D:\anaconda\python.exe" skill-audit.py --gaps 图表 "video transcribe" kubernetes

# 装完把当时用的词写回台账，词表自动长大
& "D:\anaconda\python.exe" skill-audit.py --learn data-visualization 图表

# 准备装某个具体技能时查重
& "D:\anaconda\python.exe" skill-audit.py --check-install 图表
```

改完再跑一次审计，那一项消失才算真修好。`--apply` 会先把文件备份到 `backups/`
（`copy2` 保留 mtime），归档的目录移到 `archive/`，都能捞回来。

审计会写这些东西：

| 文件 | 用途 |
|---|---|
| `reports\skill-audit-<时间>.md` | 人读的整理清单（8 节） |
| `fix-plan.md` | 修复计划，`--apply` 的编号来源 |
| `skill-graph.json` | 面板的数据源，也可给别的脚本吃 |
| `checklog.jsonl` | 每个技能"最近检查"的时间戳 |
| `skill-firstseen.json` | 技能首次被发现的时间（算"存在多久"用，改文件不会归零） |
| `gaps.jsonl` | `--gaps` 记录：哪些词本地没覆盖。反复出现的词就是该装技能的信号 |

### 词表为什么不是写死的

固定关键词表只能覆盖你想到过的领域，所以它不是入口，只是提示。真正的入口是：

1. **从任务里抽词**（领域 / 产物 / 工具，1–3 个），agent 负责译成英文；
2. `--gaps` 查本地 `capability` + `aliases` + `zh` + `note`，输出 `[COVERED]` 或 `[GAP]`；
3. `[GAP]` 才去 `npx skills find`；装完 `--learn` 把词写进 aliases。

第 3 步是**词表自增长**的唯一途径：装一次学一次，下次同样的说法直接命中。没覆盖的词进
`gaps.jsonl`，审计报告第 9 节按次数排序——连着三次缺同一个词，说明这个领域真该补技能了。

### 判定口径（踩过的坑，别改回去）

**共现 ≠ 打架。** 跨类共现是正常组合：写中文报告时读一张图，`humanizer-zh` 和
`image-vision` 同时出现，这不是边界冲突。真正的冲突只在**同类技能之间**
（两个都该管同一件事），所以 `suspicious` 要求「同分类 + 无显式引用 + 共现 ≥2」。
第一版没加同分类条件，把 8 对正常组合全标成打架，全是噪音。

**耦合要声明，不能靠统计猜。** "什么时候 A 会去调 B"写在台账的 `couples_with` 里，
分三种：`invoke`（主动加载）、`handoff`（把产物交给下游）、`reference`（只是指路，
不强制加载）。统计共现只能验证它有没有真的跑通——`invoke` 声明了但从未共现，
就是断链，进修复计划。

**只查 `invoke` 型断链。** `conductor` 正文写的是"机制细节看它"（reference），
拿它当断链会误报。

**"存在多久"不能用 mtime。** 改一次 description，mtime 就变成今天，零使用 32 天
瞬间变 0 天，归档项凭空消失。`skill-firstseen.json` 记录首次发现时间并冻结；
首次推算时取 `backups/` 里旧副本的 mtime（`copy2` 保留了元数据），能还原真实年龄。

**"零使用"要把直读算进去。** agent 常常不走 `skill` 工具，直接 `read` SKILL.md——内容一样进了
上下文，只是没走加载器。只统计调用次数会把这类技能标成"零使用"，面板就在说谎。
统计两个数：`uses`（走工具）和 `reads`（直接读），两者都 0 才算零使用。

**description 词汇重叠不能当边界指标。** 实测 17 个技能两两最高只有 0.038，
说明用词分得很开；边界冲突体现在**适用场景**重叠，不体现在词汇。

**引用匹配要防假阳性。** 技能名里 `docx` / `pdf` 这类也是格式词，
`(pdf/xlsx/docx/pptx)` 这种列举会被朴素子串匹配当成"引用了 docx 技能"，
`python-docx` 也会。脚本要求反引号包裹、或作为独立 token 且左右不是 `/ . \ - _`。

**同名技能装两份，高优先级是 `~/.config/opencode/skills`。** 实测模型看到的
description 来自 config 那份，`~/.agents/skills` 里的同名副本被遮蔽——改它等于白改。
审计会把被遮蔽的副本记进 `shadowed`，并给出"归档被遮蔽副本"的修复项。
扫描顺序必须反过来（先 agents 后 config），否则记录的是不生效的那份。

**节点标签要避让。** 力导向布局下标签默认会互相压、也会被 svg 裁掉。
`placeLabels()` 给每个标签试右/左/上/下四个方位，挑重叠面积最小的；
布局用固定随机种子，每次打开位置一致。

### 面板的四块

| 视图 | 看什么 |
|---|---|
| 修复清单 | 待修项 + 复选框 + 生成命令；判断项带「复制给 agent 的提示词」（含工作区、原文、验证条件）。体检明细折叠在页面底部，不用常看 |
| 能力地图 | 按分类分组，每张卡片带中文名、说明、调用次数、直读次数、健康标记 |
| 使用热力 | 按 √调用次数 缩放（否则最高那个压平其余全部） |
| 耦合关系 | 力导向图：紫实线=声明的工作流、橙虚线=声明了没接通、蓝线=协作、灰虚线=跨类组合、红线=疑似打架 |

### 分类台账

`skill-registry.json` 是唯一要手维护的文件。每个技能六个字段：

| 字段 | 作用 |
|---|---|
| `zh` / `category` / `note` | 面板显示 |
| `capability` | 能力 ID。两个技能同 ID = 重复装，审计会报 |
| `aliases` | 用户可能说的词。`--check-install` 用它查重，也用来对齐"能力描述 vs 技能描述" |
| `couples_with` | 工作流耦合：`{to, when, kind}`，`kind` = invoke / handoff / reference |
| `not_for` | 排除条款，`--apply` 会把它追加进 description |

删掉的技能挪进 `retired` 并写 `replaced_by`，这样幽灵技能在报告里能显示"被谁取代"。

## 多 harness 扩展（2026-12-24）

从 opencode 扩到 opencode、Codex、千问办公（QwenWork）。审计/面板仍然只读磁盘和本地日志，不启动 harness、不耗额度；只有 `skillcheck.py run/gen` 会真正调用 CLI。

### 适配层 `harness.py`

每个 harness 在 `harness.py` 里只做两件事：发现技能目录、读取历史用量。

| Harness | 扫描目录（优先级从高到低） | 用量来源 | 触发测试 |
|---|---|---|---|
| opencode | `~/.config/opencode/skills`、`~/.agents/skills` | `~/.local/share/opencode/opencode.db` | `opencode run --format json` |
| Codex | `~/.codex/skills`、`~/.agents/skills`、`~/.codex/plugins/cache/**/skills/*/SKILL.md` | `~/.codex/sessions/**/*.jsonl(.zst)` | `codex exec --json` |
| 千问办公 | `~/.qwenworkcn/skills`、`~/.agents/skills` | `%APPDATA%/QwenWorkCN/data/agents.db`（实验性） | `qoderclicn -p --output-format stream-json`（实验性） |

口径：

- 同名技能跨 harness 只建一个节点，节点上带 `harnesses`、`sources`（每个 harness 实际生效的路径）和 `by_harness`（分 harness 的 uses / reads / sessions / first / last）。`~/.agents/skills` 是共享目录，同时被三个 harness 看到，不算重复安装。
- `shadowed` 只记同一个 harness 内被高优先级目录遮蔽的副本（目前只有 opencode 的 config 覆盖 agents），避免把跨 harness 副本误判成"装了两份"然后自动归档。
- `managed: false` 的技能不参与登记/排除条款/重复能力检查，也不会被 `archive_zero_use` 自动归档：千问办公自带的 35 个应用技能、Codex 插件缓存里的 26 个技能都属于这一类；Codex 用户技能（`~/.codex/skills`）和 `~/.agents/skills` 共享技能算用户管理。
- Codex 没有 `skill` 工具，模型通过 `exec_command` 读 `SKILL.md` 来加载技能，所以 Codex 的加载次数记在"直读"里，从命令字符串用 `skills[\\/]+<name>[\\/]+SKILL\.md` 提取。opencode 的 `skill` 工具调用记在"调用"里。两者相加为 0 才算零使用。
- Codex App 会把 `sessions` 里的 `.jsonl` 压成 `.jsonl.zst`（`state_5.sqlite` 的 `rollout_path` 仍指向旧 `.jsonl`）。读取时用 `zstandard` 流式解压，按行先预筛 `SKILL.md` / `"skill"` 再 `json.loads`，117 个文件约 5 秒扫完；缺少 `zstandard` 时跳过并给出提示。
- 千问办公本地 `agents.db` 的 `session_event_log` / `agent_trajectory_log` 目前是空表（桌面端还没产生本地会话记录），用量解析是 best-effort 递归查找 payload 里的 `skill` 工具调用，标为实验性。

### 面板

- 顶部加 harness 筛选条（全部 / opencode / Codex / 千问办公），切换后能力地图、使用热力、耦合图、修复清单、卫生清单一起过滤。
- 每张卡片带 harness 标签；能力地图支持"按来源分组"（opencode config / 共享 agents / Codex 用户 / Codex 插件 / 千问办公）。
- 卫生清单新增"Harness 覆盖"卡片，列出每个 harness 的技能数、用户管理数、历史调用、用量来源是否可用和触发测试命令。
- 详情面板展示分 harness 的调用/直读次数与来源路径。

### 触发测试适配

`skillcheck.py` 的 `validate / run / gen` 都支持 `--harness opencode|codex|qwenwork`，默认 opencode。

- `validate` 按所选 harness 的扫描目录判断"模型看不看得到"；`--harness codex` 接受 `~/.codex/plugins/cache` 下的插件技能。
- `run --harness codex`：临时 `CODEX_HOME` 里只放被测技能和联动技能，复制 `~/.codex/config.toml` 等配置，默认用配置里的模型；`-s workspace-write`（Windows 上默认只读沙箱的 unified exec helper 会报 `orchestrator_helper_exit_nonzero`，workspace-write 能正常读技能）。解析 `item.completed` 事件里的 `command_execution.command` 提取加载的技能，`agent_message` 作为文本输出。
- `run --harness qwenwork`：调用千问办公自带的 `qoderclicn -p --output-format stream-json --no-session-persistence`。`qoderclicn` 没有挂载技能目录的参数，技能来自全局目录，隔离不了。未登录时返回 `{"type":"result","is_error":true,"result":"Not logged in · Please run /login"}`；已登录但账号无可用模型时返回 `{"type":"result","is_error":true,"errors":["Sorry, something went wrong..."],"error_code":500}`，日志里是 `No models are available in the current catalog`。脚本从 `result` 或 `errors[0]` 提取错误文本并带上 `error_code`，记为链路错误（`invalid`），不当作"正确未触发"。
- 报告增加 `harness` 字段，回归对比只在同 harness、同模型之间比较；`checklog.jsonl` 也记 `harness`。

### 本机实测（2026-12-24）

- 审计：88 个技能（用户管理 31），opencode 20 / Codex 48 / 千问办公 37；历史使用 1401 次（调用 795 + 直读 606），幽灵 12，零使用 54，待修项 12。
- Codex 触发测试：`sympy` p04 单条，1/1 命中，13.9 秒，日志里读到 `skills\sympy\SKILL.md`。
- opencode 触发测试：同一条用例 1/1 命中，27.4 秒。
- 千问办公：`qoderclicn` 1.1.75 登录成功（账号 `nick9924376362`，`personal_professional_trial`），但账号没有可用模型：`--list-models` 返回 `no models available for your account`，同一条用例在 1.5 秒内返回 500「Sorry, something went wrong…」，报告标 `invalid`。登录后的触发通路仍未实测。`system init` 事件里能看到 CLI 实际加载的技能是 `~/.agents/skills` 里的共享技能（`data-visualization`、`docx`、`find-skills`），没看到 `~/.qwenworkcn/skills` 下的内置技能。

## 基线

| 技能 | 用例 | 结果 | 日期 |
|---|---|---|---|
| prompt-master | 12（人工编写） | 36/36（×3 次，零抖动） | 2026-12-10 |
| sympy | 14（gen 生成） | **38/42（90%）**，负例 18/18 零误触发（改前 31/42） | 2026-12-11 |
| humanizer-zh | 21（按确认边界重写） | **57/63（90%）**，负例 27/27 零误触发（改前 45/63） | 2026-12-11 |
| interview-me | 19（11 正 / 7 负 / 1 不判定） | **56/57（98%）**，负例 24/24 零误触发（改前 44/54） | 2026-12-11 |
| conductor | 19（10 正 / 9 负） | **57/57（100%）**，负例 27/27 零误触发（改前 55/57） | 2026-12-12 |

`image-vision` 没有用例文件，也不该有：它的定位在 2026-12-13 变了。当天实测确认
`tongji-agi/DeepSeek-V4.1-Flash` 本身是多模态的（网关返回 `multimodal_tokens.image > 0`，
密集表格 18×7=126 格零错误），之前"看不了图"只是因为 opencode 对自定义 provider 默认填了
`capabilities.input.image: false`。补上 `attachment: true` + `modalities` 后原生 `read` 就能看图。
所以该技能从主路径降为兜底，AGENTS.md 改成"原生优先"，行为探针 3/3 直接 `read`、零次技能调用。
它的 description 现在是"模型确实没有视觉能力时才用"，跑触发用例反而会把这种降级行为当退化。

interview-me 是 upstream 技能（`addyosmani/agent-skills`，84.2K 安装），过程与踩坑记录在
`backups/interview-me-history.md`。联动用例 t13/t14 需要 `--with` 挂载两个技能，结果 10/10。
剩下的 1 条漏触发是纯自判用例（"README 重写一下"），描述层到顶；显式要求那一半靠
AGENTS.md 的「🙋 盘问」硬路由兜住。

sympy 经过三轮 description 校准，过程记录在 `backups/sympy-description-history.md`。

校准后的关键结论：

- **误触发比漏触发贵**：负例 18 次运行全部正确，正例 90%。漏触发的代价是"少了 API 细节指导"，误触发的代价是"技能劫持了本该直接回答的问题"。
- **单次跑分不可信**：B 轮单次跑出 n05 误触发，repeat 3 后是 3/3 全对；p03 单次漏触发，实际 2/3 命中。单次差值落在噪声范围内，不能当改进证据。
- **放宽描述不是单调改进**：A 轮只是删掉 `in Python` 限定词，结果从 10/14 掉到 9/14（修好 1 条，弄坏 2 条）。
- **排除条款性价比最高**：n06 从 0/3 到 3/3 只靠一句"不用于比较库 API / 解释概念"。改描述时优先想"该排除什么"。

humanizer-zh 待校准，诊断记录在下面「humanizer-zh 的诊断」一节。

## humanizer-zh 的边界与校准

### 边界（2026-12-11 用户确认）

最初的描述写成了**主题句**（"编辑中文文章…中的空话、重复"），所以模型只能按话题词猜，
两个方向都会错：问写作方法被当成改稿请求，真要求改稿但没说"润色"反而落空。

盘问 10 个边界问题后确认，这个技能的边界不在"有没有现成文本"，而在
**"要不要我产出或改写中文文本"**：

| 侧 | 情形 |
|---|---|
| 触发 | 从零起草中文报告/文档/邮件；润色去 AI 味；压缩；调语气；续写；按作者风格改写；中文论文正文措辞 |
| 不触发 | 讨论写作方法；给写作建议；评价文本好坏；判断 AI 生成/检测率；翻译；纯英文；代码注释/代码重构 |

### 用例

`cases/humanizer-zh.json`，21 条（12 正 + 9 负），按上表逐条对应。
旧的 14 条 gen 用例及其报告已移到 `reports/_v1/`，不参与回归 diff——用例换了题目，
拿不同题目做 diff 只会误导。

### 基线（旧描述 × 新用例 × 3 次）

**45/63（71%）**：正例 22/36（61%），负例 23/27（85%）。

漏触发集中在描述没覆盖的动作上：邮件 0/3、压缩 0/3、续写 0/3、调语气 1/3、
"顺一顺" 1/3、"改得自然点" 2/3。误触发是 n01 诊断、n02 问方法、n04 问技能用法。

### 改法

1. description 改成条件句：触发动作逐个列出 + 字面触发语 + 排除项；
2. `metadata.trigger` 从"编辑或审阅"改成"起草或改写"；
3. 正文第 17 行从"编辑已有文本"改成"产出或改写中文文本"，补从零起草的约束；
4. 新增「从零起草」一节（确认要素、不编造、写完按 A–F 自检）；
5. 工作流程第 1 步补"从零起草"分支。

只改 description 不够——正文原话是"编辑已有文本"、流程第一步是"通读输入"，
触发对了执行也会跑偏。

完整方案与改动文本存在 `backups/humanizer-zh-plan.md`，原始文件存在
`backups/humanizer-zh-SKILL.md.orig`。

### 结果

| | 基线（旧描述） | C 轮 | D 轮（采纳） |
|---|---|---|---|
| 正例 | 22/36（61%） | 28/36（78%） | **30/36（83%）** |
| 负例 | 23/27（85%） | 27/27（100%） | **27/27（100%）** |
| 总计 | 45/63（71%） | 55/63（87%） | **57/63（90%）** |

D 轮在 C 的基础上加了一句反跳过指令（"哪怕只有一两句，也先加载本技能，不要凭经验直接写"），
把 p06 压缩、p07 调语气、p08 续写从 1/3、2/3、1/3 拉到 3/3、3/3、3/3。

完整记录（含 C/D 的 A/B 复测）在 `backups/humanizer-zh-history.md`。

### 剩下的问题

6 次漏触发全在短句改写（p04"帮我顺一顺"、p05 英文请求、p11"改得自然点"、p12 产品说明）。
描述里字面已经有这些说法，仍然会漏——模型判断"这两句我自己能改，不用翻说明书"。
这是描述层能做到的上限，再往下只能靠 AGENTS.md 硬路由，但那样每个技能都要写一条，不可扩展。

### 一个测量偏差，必须记住

测试跑在真实环境里，**AGENTS.md 的硬路由也参与了判定**。
`p01` 实验报告、`p09` 毕业论文、`p10` 季度总结在基线里就已经 3/3，而旧描述明明只覆盖
"编辑已有文本"——是 AGENTS.md 那条"写中文报告一律先加载 humanizer-zh"把它们强制拉起来的。

所以：

- 报告类任务，真正起作用的是 AGENTS.md，不是 description；
- description 校准的收益集中在硬路由覆盖不到的地方（邮件、压缩、续写、调语气）；
- 读分数时别把硬路由的功劳算到描述头上。

要单独测描述的效果，得在没有 AGENTS.md 的环境里跑，但那样测的又不是用户的真实环境。
**宁可保留这个偏差，也不要测一个不存在的环境。**

## 不做的事

- **不做文件监听自动跑**：会在你不注意时起几十个子会话烧额度，失败也没有上下文。靠 AGENTS.md 规则 + 手动命令。
- **不判"提示词质量"**：触发可以机器判，质量不行。LLM-as-judge 在这个任务上噪声极大，质量检查保留"人看一条样本"。
- **不做全技能两两组合**：10 个技能两两是 90 对，没必要。等技能多到 20 个以上再考虑 `matrix`。

## 成本

| 操作 | 会话数 | 时间 |
|---|---|---|
| validate | 0 | <1s |
| run（12 例 ×1） | 12 | ~3 min |
| run（×3） | 36 | ~9 min |
| gen | 1 | ~1 min |

成本不在钱，在**等**。适合"改完 description 跑一次"，不适合"每改一行跑一次"。
