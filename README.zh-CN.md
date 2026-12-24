# skill-eval

[English](README.md) | 简体中文

看看你装在 opencode、Codex 和千问办公里的技能，哪些真的会被触发，哪些一次都没用过，哪两个在抢同一件事。

![生成的面板：能力地图视图](docs/panel-map.jpeg)

## 它解决什么问题

装技能很容易，管技能不容易。从 skills.sh 和自己写的 `SKILL.md` 攒到十几个之后，有些问题不会自己暴露出来：

- 同一技能在 `~/.agents/skills` 和 `~/.config/opencode/skills` 各有一份，实际生效的是后者，你改的那份根本没被读到
- 某个技能三周只被加载过一次，或者一次都没有
- 两个技能管同一类任务，模型每次挑的不一样
- 改了一句 description，昨天还能触发的说法今天就不灵了
- 同一个技能 opencode、Codex、千问办公都能看到，但只有一个 harness 真的会去读它

skill-eval 用脚本、本地使用日志和真实的触发测试会话检查这些问题，不靠感觉。

## 包含什么

四个 Python 文件，没有服务端，也不用构建。

| 文件 | 做什么 |
|---|---|
| `skillcheck.py` | 单个技能的静态校验（不花 token），以及触发回归测试：每条用例在真实的 opencode / Codex / 千问办公会话里跑一遍，再和上一份报告对比。 |
| `skill-audit.py` | 扫描所有已装技能和本地使用记录，生成带编号的修复计划（`fix-plan.md`）、`skill-graph.json` 和一份 Markdown 报告。 |
| `skill-panel.py` | 把审计结果渲染成一个自包含的 HTML 文件，双击就能打开，不需要起服务。 |
| `harness.py` | 三个 harness 的适配层：技能目录、来源标签、是否用户管理、使用日志解析。 |

### 面板

![生成的面板：耦合关系视图](docs/panel-graph.jpeg)

四个视图共用同一份 `skill-graph.json`，顶部多了一条 harness 筛选（全部 / opencode / Codex / 千问办公）：

- **修复清单**：每条待修项带一个复选框。勾上能自动处理的项目，页面会拼出完整的 `--apply F01,F03` 命令。需要判断的项目给一段提示词，复制到 agent 会话里就能用。
- **能力地图**：按分类或来源分组，每张卡片有中文名、一句话说明、调用次数、直读次数、harness 标签和健康标记。
- **使用热力**：条形长度按调用次数的平方根缩放，避免排第一的技能把其余的都压成一条线。同一技能在多个 harness 里用过时，会分 harness 显示次数。
- **耦合关系**：力导向图。紫色实线是声明过的工作流，橙色虚线是声明了但从没一起出现过，蓝线是共同调用，灰色虚线是跨类组合，红线是疑似重叠。

截图里的数据来自我本机：3 个 harness 共 88 个技能（opencode 20、Codex 48、千问办公 37），1401 次使用记录（795 次工具调用 + 606 次直读），12 条待修项。

## 快速开始

需要 Python 3（在 Windows + 3.11 上测试过）。`skill-audit.py`、`skill-panel.py` 和 `harness.py` 只用标准库；`zstandard` 是可选依赖，装上后审计才能读 Codex 压缩过的 `.jsonl.zst` 会话日志。`skillcheck.py` 额外依赖 PyYAML。

```powershell
git clone https://github.com/Yuxiang-Fan/opencode-skill-eval.git
cd opencode-skill-eval
pip install pyyaml zstandard

python skill-audit.py          # 扫描技能目录和使用日志，写出 skill-graph.json、fix-plan.md、reports/
python skill-panel.py --open   # 生成 skill-panel.html 并在浏览器里打开
```

仓库里的 `skill-registry.json` 是我自己的台账（中文名、分类、别名），也可以当作填写示例。没有登记过的技能会在修复清单里显示为未登记，补上条目后就会消失。千问办公自带技能和 Codex 插件技能标为不由用户管理，会计数并显示在面板里，但不会被要求登记，也不会被自动归档。

不想装也可以直接打开在线演示：<https://yuxiang-fan.github.io/opencode-skill-eval/>

## 触发测试

`skillcheck.py` 查两件事：技能结构有没有硬伤，以及该触发的时候模型到底会不会加载它。

```powershell
# 静态检查：frontmatter、description 长度、引用文件、安装位置。不到一秒，不花 token。
python skillcheck.py validate "$HOME\.config\opencode\skills\sympy"

# 还没有用例时，让模型读 description 生成正例和近邻负例。
python skillcheck.py gen "$HOME\.config\opencode\skills\sympy"

# 在真实 opencode 会话里跑用例，并和上一份报告对比。
python skillcheck.py run "$HOME\.config\opencode\skills\sympy"

# 同一份用例换成 Codex 或千问办公（千问办公为实验性）。
python skillcheck.py run "$HOME\.codex\skills\sympy" --harness codex --only p04 --repeat 1
python skillcheck.py run "$HOME\.config\opencode\skills\sympy" --harness qwenwork --only p04
```

`run` 会和同技能、同 harness、同模型的上一份报告对比，打印回归 diff：

```
回归：上次 14/14（20261211-102217） → 本次 12/14
发生变化：
  p03: 命中 → 漏触发
```

常用参数：

- `--harness opencode|codex|qwenwork`：给 `validate`、`run`、`gen` 选 harness，默认 `opencode`。`validate` 按所选 harness 的扫描目录判断能不能被看到，`run` 用该 harness 的 CLI 和事件解析。
- `--repeat 3`：每条用例跑三次。单次结果有噪声，一条用例翻转说明不了问题。
- `--model provider/model`：覆盖默认模型（opencode 默认 `tongji-agi/DeepSeek-V4.1-Flash`），逗号分隔可以同时测多个模型。Codex 和千问办公不传 `--model` 时用各自 CLI 配置里的模型。
- `--with <skill-dir>`：把另一个技能一起挂载，`also` / `also_not` 用例可以验证被测技能是否真的调用了搭档技能。
- 用例可以要求出现某个工具调用（`require_tool: ["subagent"]`），也可以预先造出 fixture 文件。这能抓住「技能加载了，但模型没动手」的情况。
- 如果多数用例返回为空或链路报错（通常是 429 额度用尽或没登录），报告会标成 `invalid`，不参与回归对比，也不会被当成基线。

`gen` 和 `run` 会调用所选 harness 的命令行并花模型调用次数，`validate` 不花钱。

- opencode：依次找 `OPENCODE_BIN`、`PATH` 和 npm 全局安装目录。
- Codex：依次找 `CODEX_BIN`、`PATH` 和 `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe`。每次运行用临时 `CODEX_HOME`，里面只放被测技能、联动技能和一份 `~/.codex/config.toml` 副本。
- 千问办公：依次找 `QODERCLICN_BIN`、`PATH` 和 `D:\Qwen\QwenWorkCN\*\resources\bin\qoderclicn.exe`。`qoderclicn` 没有挂载技能目录的参数，只能用全局已装技能，而且需要单独 `qoderclicn login`（和桌面端的登录不通用）。没登录或账号没有可用模型时，用例会记为链路错误，不会当成通过。

## 修复流程

审计不只出报告。它会生成带编号的计划，其中能机械处理的项目可以用 `--apply` 直接执行。

```powershell
python skill-audit.py --plan                    # 查看当前修复计划
python skill-audit.py --apply F01,F03           # 先备份，再执行这几项
python skill-audit.py --gaps 图表 kubernetes    # 这个能力本地覆盖了吗？没覆盖的词记进 gaps.jsonl
python skill-audit.py --learn data-visualization 图表   # 把当时用的词记成别名
python skill-audit.py --check-install 图表      # 准备装新技能前先查重
```

`--apply` 改动每个文件前会先复制到 `backups/`，归档的技能目录移到 `archive/`，都能恢复。改完再跑一次审计，那一项从计划里消失才算修好。

## 工作原理

- 技能发现：opencode 读 `~/.config/opencode/skills` 和 `~/.agents/skills`；Codex 读 `~/.codex/skills`、`~/.agents/skills` 以及 `~/.codex/plugins/cache` 下的插件技能；千问办公读 `~/.qwenworkcn/skills` 和 `~/.agents/skills`。同名技能跨 harness 合并成一个节点，带 `harnesses`、`sources` 和分 harness 的用量。遮蔽（`shadowed`）只在同一个 harness 内记，所以 opencode 的副本不会被当成 Codex 副本的重复安装。
- 使用记录：opencode 来自 `~/.local/share/opencode/opencode.db`，同时统计 `skill` 工具调用和直接 `read` 一个 `SKILL.md`。Codex 来自 `~/.codex/sessions/**/*.jsonl` 和 `.jsonl.zst`；Codex 没有 skill 工具，加载技能靠 `exec_command` 读 `SKILL.md`，记在直读里。千问办公读 `%APPDATA%/QwenWorkCN/data/agents.db`，本地事件表目前是空的，这个解析器标为实验性。调用和直读都是 0 才算没用过。
- `skill-registry.json` 是唯一需要手维护的文件，字段有 `zh`、`category`、`note`、`capability`、`aliases`、`couples_with`、`not_for`。卫生检查只针对用户管理的技能，千问办公自带技能和 Codex 插件技能只做只读盘点。
- 耦合关系靠声明，不靠统计猜。`couples_with` 里的 `kind` 分 `invoke`、`handoff`、`reference` 三种，只有 `invoke` 会检查断链。
- 疑似重叠要同时满足同分类、没有声明引用、共现至少两次。跨类共现是正常组合，写报告时读一张图不算冲突。
- 「存在多久」在第一次发现时记进 `skill-firstseen.json` 并冻结，改文件不会把年龄清零。

这些规则背后的设计过程和实测结果写在 [docs/notes.md](docs/notes.md)。

## 局限

- 只在 Windows + Python 3.11 上测过。脚本是纯 Python，macOS 和 Linux 上应该能跑，但我没试过。
- 千问办公支持是实验性的。本机 `qoderclicn` 能登录，但账号没有可用模型（`qoderclicn --list-models` 为空，发请求报 500「No models are available in the current catalog」），只验证到 CLI 调用和错误解析；用量解析读的本地数据库也是空的，还没见过真实的千问办公会话日志。
- Codex 插件技能只做只读盘点：会列出和计数，但不登记、不检查排除条款、不自动归档。读压缩的 `.jsonl.zst` 需要 `zstandard`，没装时这些日志会被跳过，并在 harness 摘要里报错。
- Codex 触发测试用临时 `CODEX_HOME` 加 `-s workspace-write`。Windows 上默认只读沙箱启动 `exec_command` 会报 `orchestrator_helper_exit_nonzero`。共享的 `~/.agents/skills` 仍然可见，因为 Codex 会全局扫描它。
- 面板和生成的报告是中文的。
- 不评判技能内容写得好不好。它查的是结构、触发、使用和重叠，建议本身有没有用还得自己看。
- 触发测试跑在真实环境里，全局 `AGENTS.md` 的路由规则也参与判定。一个技能通过，可能是路由规则的功劳，不一定是 description 写得好。
- `gen` 和 `run` 需要可用的模型服务，并且账号还有额度。

## 许可证

MIT
