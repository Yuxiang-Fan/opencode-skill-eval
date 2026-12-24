# skill-eval

[English](README.md) | [简体中文](README.zh-CN.md)

Find out which of your skills in opencode, Codex and QwenWork (千问办公) actually fire, which ones never do, and which two are fighting over the same job.

![Capability map view of the generated skill panel](docs/panel-map.jpeg)

## The problem

Installing skills is easy. Keeping track of them is not. After a dozen skills from skills.sh and your own `SKILL.md` folders, a few things go quietly wrong:

- a skill sits in `~/.agents/skills` while an older copy in `~/.config/opencode/skills` shadows it, so your edits never take effect
- a skill was loaded once in three weeks, or never
- two skills cover the same task, and the model picks the wrong one
- you edit a description, and a trigger that worked yesterday stops firing
- the same skill is visible to opencode, Codex and QwenWork, but only one of them ever reads it

skill-eval checks these with scripts, local usage logs and real trigger-test sessions, not with vibes.

## What's in the box

Four Python files. No server, no build step.

| File | What it does |
|---|---|
| `skillcheck.py` | Static validation of one skill (no tokens) and trigger regression tests that run each case in a real opencode, Codex or QwenWork session, then diff the result against the previous report. |
| `skill-audit.py` | Scans every installed skill plus local usage history, then writes a numbered fix plan (`fix-plan.md`), `skill-graph.json` and a Markdown report. |
| `skill-panel.py` | Renders the audit into a single self-contained HTML file you can open with a double-click, no server needed. |
| `harness.py` | Adapter layer for the three harnesses: skill directories, source labels, managed flags and usage-log parsers. |

### The panel

![Coupling graph view of the generated skill panel](docs/panel-graph.jpeg)

Four views, all from the same `skill-graph.json`, plus a harness filter bar (All / opencode / Codex / QwenWork) at the top:

- **Fix plan**: each open issue gets a checkbox. Tick the mechanical ones and the page builds the exact `--apply F01,F03` command for you. Judgement calls come with a prompt you can paste into an agent session.
- **Capability map**: every skill grouped by category or source, with its Chinese name, one-line note, tool-call count, direct-read count, harness tags and health flags.
- **Usage heatmap**: bar length scales with the square root of use count, so the top skill doesn't flatten the rest. Per-harness counts show up when a skill is used in more than one harness.
- **Coupling graph**: force-directed. Solid purple edges are declared workflows, dashed orange edges are declared but never observed together, blue edges are co-use, grey dashed edges are cross-category pairs, red edges are suspected overlap.

The screenshots use data from my own machine: 88 skills across 3 harnesses (opencode 20, Codex 48, QwenWork 37), 1,401 recorded uses (795 tool calls + 606 direct reads), 12 open fix items.

## Quick start

Requires Python 3 (tested on 3.11, Windows). `skill-audit.py`, `skill-panel.py` and `harness.py` use only the standard library, with one optional extra: `zstandard` lets the audit read Codex's compressed `.jsonl.zst` session logs. `skillcheck.py` also needs PyYAML.

```powershell
git clone https://github.com/Yuxiang-Fan/opencode-skill-eval.git
cd opencode-skill-eval
pip install pyyaml zstandard

python skill-audit.py          # scan skill dirs + usage logs, write skill-graph.json, fix-plan.md, reports/
python skill-panel.py --open   # build skill-panel.html and open it in your browser
```

`skill-registry.json` in this repo is my own registry (Chinese display names, categories, aliases). It doubles as an example. Skills that aren't registered show up as "unregistered" in the fix plan until you add an entry for them. Built-in QwenWork skills and Codex plugin skills are marked unmanaged: they are counted and shown in the panel, but never flagged for registration or auto-archived.

You can also just try the rendered demo without installing anything: <https://yuxiang-fan.github.io/opencode-skill-eval/>

## Trigger tests

`skillcheck.py` checks two things: whether a skill is structurally valid, and whether the right prompts actually make the model load it.

```powershell
# Static check: frontmatter, description length, referenced files, install location. Under a second, no tokens.
python skillcheck.py validate "$HOME\.config\opencode\skills\sympy"

# No cases yet? Let a model write positive cases and near-miss negative cases from the description.
python skillcheck.py gen "$HOME\.config\opencode\skills\sympy"

# Run the cases in real opencode sessions and compare with the previous report.
python skillcheck.py run "$HOME\.config\opencode\skills\sympy"

# Same case file, but against Codex or QwenWork (qwenwork is experimental).
python skillcheck.py run "$HOME\.codex\skills\sympy" --harness codex --only p04 --repeat 1
python skillcheck.py run "$HOME\.config\opencode\skills\sympy" --harness qwenwork --only p04
```

`run` prints a regression diff against the last report for the same skill, harness and model:

```
回归：上次 14/14（20261211-102217） → 本次 12/14
发生变化：
  p03: 命中 → 漏触发
```

Useful flags:

- `--harness opencode|codex|qwenwork` picks the harness for `validate`, `run` and `gen` (default `opencode`). `validate` checks against that harness's scan directories; `run` uses that harness's CLI and event parser.
- `--repeat 3` runs each case three times. A single run is noisy; one flipped case isn't evidence.
- `--model provider/model` overrides the default (`tongji-agi/DeepSeek-V4.1-Flash` for opencode); comma-separate several models to compare them. For Codex and QwenWork, omitting `--model` uses the model configured in that CLI.
- `--with <skill-dir>` mounts another skill alongside the one under test, so `also` / `also_not` cases can verify that a skill really calls its partner.
- Cases can require a tool call (`require_tool: ["subagent"]`) and create fixture files before the run. This catches "the skill loaded but the model never did the thing".
- If most cases come back empty or error out (usually a 429 quota error or a login problem), the report is marked `invalid`, skipped by regression comparison, and never used as a baseline.

`gen` and `run` shell out to the selected harness CLI and spend model calls. `validate` is free.

- opencode: `OPENCODE_BIN`, `PATH`, or the global npm install.
- Codex: `CODEX_BIN`, `PATH`, or `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe`. Each run gets a temporary `CODEX_HOME` containing only the skill under test, its partners, and a copy of your `~/.codex/config.toml`.
- QwenWork: `QODERCLICN_BIN`, `PATH`, or `D:\Qwen\QwenWorkCN\*\resources\bin\qoderclicn.exe`. `qoderclicn` has no flag to mount a skill directory, so this runner uses the skills already installed globally and requires `qoderclicn login` (a separate login from the desktop app). If it isn't logged in, or the account has no models available, the case is recorded as a chain error, not as a pass.

## The fix loop

The audit is not just a report. It produces a numbered plan, and `--apply` executes the mechanical items for you.

```powershell
python skill-audit.py --plan                    # print the current fix plan
python skill-audit.py --apply F01,F03           # back up, then apply those items
python skill-audit.py --gaps 图表 kubernetes    # is this capability already covered? logs gaps to gaps.jsonl
python skill-audit.py --learn data-visualization 图表   # record the word you used as an alias
python skill-audit.py --check-install 图表      # check for duplicates before installing something new
```

`--apply` copies each file it touches into `backups/` first and moves archived skills to `archive/`, so nothing is lost. Run the audit again afterward; the item disappears only when it's actually fixed.

## How it works

- Skill discovery: opencode reads `~/.config/opencode/skills` then `~/.agents/skills`; Codex reads `~/.codex/skills`, `~/.agents/skills` and plugin skills under `~/.codex/plugins/cache`; QwenWork reads `~/.qwenworkcn/skills` then `~/.agents/skills`. The same skill ID across harnesses becomes one node with `harnesses`, `sources` and per-harness usage. Shadowing (`shadowed`) is only tracked inside a single harness, so an opencode copy never gets mistaken for a duplicate of the Codex copy.
- Usage: opencode comes from `~/.local/share/opencode/opencode.db` (both `skill` tool calls and direct `read`s of a `SKILL.md`). Codex comes from `~/.codex/sessions/**/*.jsonl` and `.jsonl.zst`; Codex has no skill tool, so loading a skill means running `exec_command` to read `SKILL.md`, counted as a direct read. QwenWork reads `%APPDATA%/QwenWorkCN/data/agents.db`; that parser is experimental because the local event tables are empty on my machine. A skill counts as unused only when calls and direct reads are both zero.
- `skill-registry.json` is the one file you maintain by hand: `zh`, `category`, `note`, `capability`, `aliases`, `couples_with`, `not_for`. Hygiene checks apply only to user-managed skills; QwenWork's built-in app skills and Codex plugin skills are read-only inventory.
- Coupling is declared, not guessed. `couples_with` entries have a `kind`: `invoke`, `handoff` or `reference`. Only `invoke` edges are checked for broken links.
- Suspected overlap requires the same category, no declared reference, and at least two co-occurrences. Cross-category co-occurrence is normal (reading a chart while writing a report isn't a conflict).
- "How long has this existed" is frozen in `skill-firstseen.json` on first sight, so editing a file doesn't reset its age to zero.

Design notes and the measured results behind these rules are in [docs/notes.md](docs/notes.md).

## Limitations

- Tested on Windows with Python 3.11. The scripts are pure Python and should run on macOS/Linux, but I haven't tried.
- QwenWork support is experimental. `qoderclicn` login succeeds on my machine, but the account has no models available (`qoderclicn --list-models` is empty, prompts fail with a 500 "No models are available in the current catalog"), so the runner is verified only up to the CLI call and error parsing; its usage parser reads a local database that is empty here, so it has not seen a real QwenWork session log.
- Codex plugin skills are read-only inventory: they are listed and counted, but not registered, checked for exclusion clauses, or archived. Reading compressed `.jsonl.zst` logs needs `zstandard`; without it those logs are skipped with an error in the harness summary.
- Codex trigger tests run in a temporary `CODEX_HOME` with `-s workspace-write`. The Windows default read-only sandbox failed to start `exec_command` in my runs (`orchestrator_helper_exit_nonzero`). Shared `~/.agents/skills` stays visible because Codex scans it globally.
- The panel and the generated reports are in Chinese.
- No LLM-as-judge quality score. It checks structure, triggers, usage and overlap; whether a skill's advice is any good is still on you.
- Trigger tests run in your real environment, so global `AGENTS.md` routing rules are part of what's being measured. A skill can pass because of the routing rule rather than its description.
- `gen` and `run` need a working model provider and remaining quota.

## License

MIT
