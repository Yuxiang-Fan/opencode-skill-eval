# skill-eval

[English](README.md) | 简体中文

看看你装的 opencode 技能里，哪些真的会被触发，哪些一次都没用过，哪两个在抢同一件事。

![生成的面板：能力地图视图](docs/panel-map.jpeg)

## 它解决什么问题

装技能很容易，管技能不容易。从 skills.sh 和自己写的 `SKILL.md` 攒到十几个之后，有些问题不会自己暴露出来：

- 同一技能在 `~/.agents/skills` 和 `~/.config/opencode/skills` 各有一份，实际生效的是后者，你改的那份根本没被读到
- 某个技能三周只被加载过一次，或者一次都没有
- 两个技能管同一类任务，模型每次挑的不一样
- 改了一句 description，昨天还能触发的说法今天就不灵了

skill-eval 用脚本和真实的 `opencode run` 会话检查这些问题，不靠感觉。

## 包含什么

三个 Python 脚本，没有服务端，也不用构建。

| 文件 | 做什么 |
|---|---|
| `skillcheck.py` | 单个技能的静态校验（不花 token），以及触发回归测试：每条用例在真实 opencode 会话里跑一遍，再和上一份报告对比。 |
| `skill-audit.py` | 扫描所有已装技能，加上 `opencode.db` 里的调用历史，生成带编号的修复计划（`fix-plan.md`）、`skill-graph.json` 和一份 Markdown 报告。 |
| `skill-panel.py` | 把审计结果渲染成一个自包含的 HTML 文件，双击就能打开，不需要起服务。 |

### 面板

![生成的面板：耦合关系视图](docs/panel-graph.jpeg)

四个视图，数据都来自同一份 `skill-graph.json`：

- **修复清单**：每条待修项带一个复选框。勾上能自动处理的项目，页面会拼出完整的 `--apply F01,F03` 命令。需要判断的项目给一段提示词，复制到 agent 会话里就能用。
- **能力地图**：按分类分组，每张卡片有中文名、一句话说明、调用次数、直读次数和健康标记。
- **使用热力**：条形长度按调用次数的平方根缩放，避免排第一的技能把其余的都压成一条线。
- **耦合关系**：力导向图。紫色实线是声明过的工作流，橙色虚线是声明了但从没一起出现过，蓝线是共同调用，灰色虚线是跨类组合，红线是疑似重叠。

截图里的数据来自我本机：17 个技能，748 次调用记录，1 条待修项。

## 快速开始

需要 Python 3（在 Windows + 3.11 上测试过）。`skill-audit.py` 和 `skill-panel.py` 只用标准库，`skillcheck.py` 额外依赖 PyYAML。

```powershell
git clone https://github.com/Yuxiang-Fan/opencode-skill-eval.git
cd opencode-skill-eval
pip install pyyaml

python skill-audit.py          # 扫描技能目录和 opencode.db，写出 skill-graph.json、fix-plan.md、reports/
python skill-panel.py --open   # 生成 skill-panel.html 并在浏览器里打开
```

仓库里的 `skill-registry.json` 是我自己的台账（中文名、分类、别名），也可以当作填写示例。没有登记过的技能会在修复清单里显示为未登记，补上条目后就会消失。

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
```

`run` 会和同技能、同模型的上一份报告对比，打印回归 diff：

```
回归：上次 14/14（20261211-102217） → 本次 12/14
发生变化：
  p03: 命中 → 漏触发
```

常用参数：

- `--repeat 3`：每条用例跑三次。单次结果有噪声，一条用例翻转说明不了问题。
- `--model provider/model`：覆盖默认模型（`tongji-agi/DeepSeek-V4.1-Flash`），逗号分隔可以同时测多个模型。
- `--with <skill-dir>`：把另一个技能一起挂载，`also` / `also_not` 用例可以验证被测技能是否真的调用了搭档技能。
- 用例可以要求出现某个工具调用（`require_tool: ["subagent"]`），也可以预先造出 fixture 文件。这能抓住「技能加载了，但模型没动手」的情况。
- 如果多数用例返回为空（通常是 429 额度用尽），报告会标成 `invalid`，不参与回归对比，也不会被当成基线。

`gen` 和 `run` 会调用 `opencode` 命令行（依次找 `OPENCODE_BIN`、`PATH` 和 npm 全局安装目录），要花模型调用次数。`validate` 不花钱。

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

- 技能目录读 `~/.config/opencode/skills` 和 `~/.agents/skills`，解析每个 `SKILL.md` 的 frontmatter 和正文。同名技能两处都有时，以 `~/.config/opencode` 那份为准。
- 使用记录来自 `~/.local/share/opencode/opencode.db`，同时统计 `skill` 工具调用和直接 `read` 一个 `SKILL.md`，因为 agent 经常不走加载器直接读文件。两者都是 0 才算没用过。
- `skill-registry.json` 是唯一需要手维护的文件，字段有 `zh`、`category`、`note`、`capability`、`aliases`、`couples_with`、`not_for`。
- 耦合关系靠声明，不靠统计猜。`couples_with` 里的 `kind` 分 `invoke`、`handoff`、`reference` 三种，只有 `invoke` 会检查断链。
- 疑似重叠要同时满足同分类、没有声明引用、共现至少两次。跨类共现是正常组合，写报告时读一张图不算冲突。
- 「存在多久」在第一次发现时记进 `skill-firstseen.json` 并冻结，改文件不会把年龄清零。

这些规则背后的设计过程和实测结果写在 [docs/notes.md](docs/notes.md)。

## 局限

- 只面向 opencode。技能目录和 SQLite 路径按 opencode 的布局写死，换别的 agent 框架要改代码。
- 只在 Windows + Python 3.11 上测过。脚本是纯 Python，macOS 和 Linux 上应该能跑，但我没试过。
- 面板和生成的报告是中文的。
- 不评判技能内容写得好不好。它查的是结构、触发、使用和重叠，建议本身有没有用还得自己看。
- 触发测试跑在真实环境里，全局 `AGENTS.md` 的路由规则也参与判定。一个技能通过，可能是路由规则的功劳，不一定是 description 写得好。
- `gen` 和 `run` 需要可用的模型服务，并且账号还有额度。

## 许可证

MIT
