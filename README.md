# skill-eval

[English](README.md) | [简体中文](README.zh-CN.md)

Find out which of your opencode skills actually fire, which ones never do, and which two are fighting over the same job.

![Capability map view of the generated skill panel](docs/panel-map.jpeg)

## The problem

Installing skills is easy. Keeping track of them is not. After a dozen skills from skills.sh and your own `SKILL.md` folders, a few things go quietly wrong:

- a skill sits in `~/.agents/skills` while an older copy in `~/.config/opencode/skills` shadows it, so your edits never take effect
- a skill was loaded once in three weeks, or never
- two skills cover the same task, and the model picks the wrong one
- you edit a description, and a trigger that worked yesterday stops firing

skill-eval checks these with scripts and real `opencode run` sessions, not with vibes.

## What's in the box

Three Python scripts. No server, no build step.

| File | What it does |
|---|---|
| `skillcheck.py` | Static validation of one skill (no tokens) and trigger regression tests that run each case in a real opencode session, then diff the result against the previous report. |
| `skill-audit.py` | Scans every installed skill plus your `opencode.db` usage history, then writes a numbered fix plan (`fix-plan.md`), `skill-graph.json` and a Markdown report. |
| `skill-panel.py` | Renders the audit into a single self-contained HTML file you can open with a double-click, no server needed. |

### The panel

![Coupling graph view of the generated skill panel](docs/panel-graph.jpeg)

Four views, all from the same `skill-graph.json`:

- **Fix plan**: each open issue gets a checkbox. Tick the mechanical ones and the page builds the exact `--apply F01,F03` command for you. Judgement calls come with a prompt you can paste into an agent session.
- **Capability map**: every skill grouped by category, with its Chinese name, one-line note, tool-call count, direct-read count and health flags.
- **Usage heatmap**: bar length scales with the square root of use count, so the top skill doesn't flatten the rest.
- **Coupling graph**: force-directed. Solid purple edges are declared workflows, dashed orange edges are declared but never observed together, blue edges are co-use, grey dashed edges are cross-category pairs, red edges are suspected overlap.

The screenshots use data from my own machine: 17 skills, 748 recorded invocations, 1 open fix item.

## Quick start

Requires Python 3 (tested on 3.11, Windows). `skill-audit.py` and `skill-panel.py` use only the standard library; `skillcheck.py` also needs PyYAML.

```powershell
git clone https://github.com/Yuxiang-Fan/opencode-skill-eval.git
cd opencode-skill-eval
pip install pyyaml

python skill-audit.py          # scan skills + opencode.db, write skill-graph.json, fix-plan.md, reports/
python skill-panel.py --open   # build skill-panel.html and open it in your browser
```

`skill-registry.json` in this repo is my own registry (Chinese display names, categories, aliases). It doubles as an example. Skills that aren't registered show up as "unregistered" in the fix plan until you add an entry for them.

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
```

`run` prints a regression diff against the last report for the same skill and model:

```
回归：上次 14/14（20261211-102217） → 本次 12/14
发生变化：
  p03: 命中 → 漏触发
```

Useful flags:

- `--repeat 3` runs each case three times. A single run is noisy; one flipped case isn't evidence.
- `--model provider/model` overrides the default (`tongji-agi/DeepSeek-V4.1-Flash`); comma-separate several models to compare them.
- `--with <skill-dir>` mounts another skill alongside the one under test, so `also` / `also_not` cases can verify that a skill really calls its partner.
- Cases can require a tool call (`require_tool: ["subagent"]`) and create fixture files before the run. This catches "the skill loaded but the model never did the thing".
- If most cases come back empty (usually a 429 quota error), the report is marked `invalid`, skipped by regression comparison, and never used as a baseline.

`gen` and `run` shell out to the `opencode` CLI (found via `OPENCODE_BIN`, `PATH`, or the global npm install) and spend model calls. `validate` is free.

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

- Skills are read from `~/.config/opencode/skills` and `~/.agents/skills` (frontmatter and body of every `SKILL.md`). When the same skill exists in both, the `~/.config/opencode` copy wins.
- Usage comes from `~/.local/share/opencode/opencode.db`: both `skill` tool calls and direct `read`s of a `SKILL.md`, because agents often read the file without going through the loader. A skill counts as unused only when both are zero.
- `skill-registry.json` is the one file you maintain by hand: `zh`, `category`, `note`, `capability`, `aliases`, `couples_with`, `not_for`.
- Coupling is declared, not guessed. `couples_with` entries have a `kind`: `invoke`, `handoff` or `reference`. Only `invoke` edges are checked for broken links.
- Suspected overlap requires the same category, no declared reference, and at least two co-occurrences. Cross-category co-occurrence is normal (reading a chart while writing a report isn't a conflict).
- "How long has this existed" is frozen in `skill-firstseen.json` on first sight, so editing a file doesn't reset its age to zero.

Design notes and the measured results behind these rules are in [docs/notes.md](docs/notes.md).

## Limitations

- Built for opencode. The skill directories and the SQLite path are hard-coded to opencode's layout; other agent harnesses would need changes.
- Tested on Windows with Python 3.11. The scripts are pure Python and should run on macOS/Linux, but I haven't tried.
- The panel and the generated reports are in Chinese.
- No LLM-as-judge quality score. It checks structure, triggers, usage and overlap; whether a skill's advice is any good is still on you.
- Trigger tests run in your real environment, so global `AGENTS.md` routing rules are part of what's being measured. A skill can pass because of the routing rule rather than its description.
- `gen` and `run` need a working model provider and remaining quota.

## License

MIT
