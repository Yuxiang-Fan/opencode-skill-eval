#!/usr/bin/env python3
"""skillcheck — AI agent 技能的体检与触发回归工具（多 harness）。

三个子命令：
    validate <dir>   静态校验（frontmatter、description、引用文件），不花 token
    run <dir>        跑触发测试，输出 X/Y，并和上一次报告做回归对比
    gen <dir>        让模型读技能描述，生成正例 + 近邻负例，写进 cases/<id>.json

支持 --harness opencode（默认）| codex | qwenwork（千问办公，实验性）。
审计/面板只读磁盘，不启动 harness；本脚本的 run / gen 才真正调用 CLI、消耗额度。

设计原则：测量必须可复现，所以跑分永远由脚本执行；模型只负责"出题"和"判读"。

用法：
    python skillcheck.py validate "C:\\...\\skills\\prompt-master"
    python skillcheck.py run      "C:\\...\\skills\\prompt-master" --repeat 3
    python skillcheck.py run      "C:\\...\\skills\\prompt-master" --harness codex
    python skillcheck.py gen      "C:\\...\\skills\\新技能" --out cases\\新技能.draft.json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

try:
    import yaml
except ImportError:  # PyYAML 缺失时降级为正则解析
    yaml = None

ROOT = Path(__file__).resolve().parent
CASES_DIR = ROOT / "cases"
REPORTS_DIR = ROOT / "reports"

HARNESSES = ("opencode", "codex", "qwenwork")
HARNESS_LABELS = {"opencode": "opencode", "codex": "Codex", "qwenwork": "千问办公（实验性）"}
# opencode 用 provider/model；codex 用 config.toml 里的 model（省略 -m 即用默认）；
# qwenwork 的模型由 qoderclicn 自己决定，除非显式 --model。
DEFAULT_MODELS = {
    "opencode": "tongji-agi/DeepSeek-V4.1-Flash",
    "codex": "",
    "qwenwork": "",
}

SKILL_SOURCES = [
    Path.home() / ".config" / "opencode" / "skills",
    Path.home() / ".agents" / "skills",
    Path.home() / ".codex" / "skills",
    Path.home() / ".qwenworkcn" / "skills",
]

# 每个 harness 实际会扫描的目录。放在别处（如只放在 ~/.codex/skills 的技能对 opencode 不可见），
# 模型看不到，description 写得再好也不会触发。
SCANNED_BY_HARNESS = {
    "opencode": [Path.home() / ".config" / "opencode" / "skills",
                 Path.home() / ".agents" / "skills"],
    "codex": [Path.home() / ".codex" / "skills",
              Path.home() / ".agents" / "skills",
              Path.home() / ".codex" / "plugins" / "cache"],
    "qwenwork": [Path.home() / ".qwenworkcn" / "skills",
                 Path.home() / ".agents" / "skills"],
}
SCANNED = SCANNED_BY_HARNESS["opencode"]

# Codex 通过 exec_command 读 SKILL.md 来加载技能（没有专用 skill 工具）
_SKILL_MD_RE = re.compile(r"skills[\\/]+([A-Za-z0-9_.\-]+)[\\/]+SKILL\.md")


def is_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False

OK, WARN, FAIL = "OK", "WARN", "FAIL"


# --------------------------------------------------------------------------- 公共

def find_opencode() -> str:
    env = os.environ.get("OPENCODE_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("opencode")
    if found and found.lower().endswith(".exe"):
        return found
    fallback = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    if fallback.exists():
        return str(fallback)
    raise SystemExit("找不到 opencode 可执行文件，请设置 OPENCODE_BIN")


def find_codex() -> str:
    env = os.environ.get("CODEX_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("codex")
    if found:
        return found
    # Codex 桌面版把 CLI 放在 %LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "OpenAI" / "Codex" / "bin"
    hits = sorted(glob.glob(str(base / "*" / "codex.exe")), key=os.path.getmtime, reverse=True)
    if hits:
        return hits[0]
    raise SystemExit("找不到 codex 可执行文件，请设置 CODEX_BIN")


def find_qoderclicn() -> str:
    env = os.environ.get("QODERCLICN_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("qoderclicn")
    if found:
        return found
    patterns = [
        r"D:\Qwen\QwenWorkCN\*\resources\bin\qoderclicn.exe",
        r"C:\Program Files\Qwen\QwenWorkCN\*\resources\bin\qoderclicn.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "QwenWorkCN" / "*" / "resources" / "bin" / "qoderclicn.exe"),
    ]
    hits = []
    for pat in patterns:
        hits += glob.glob(pat)
    hits = sorted(set(hits), key=os.path.getmtime, reverse=True)
    if hits:
        return hits[0]
    raise SystemExit("找不到 qoderclicn 可执行文件（千问办公自带 CLI），请设置 QODERCLICN_BIN")


def find_exe(harness: str) -> str:
    return {"opencode": find_opencode, "codex": find_codex,
            "qwenwork": find_qoderclicn}[harness]()


def read_skill_md(skill_dir: Path) -> str:
    return (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.DOTALL)
    if not match:
        return {}, text
    raw, body = match.group(1), match.group(2)
    if yaml is None:
        meta = {}
        for line in raw.splitlines():
            m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
            if m:
                meta[m.group(1)] = m.group(2).strip()
        return meta, body
    try:
        meta = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise SystemExit(f"frontmatter 不是合法 YAML: {exc}")
    return (meta if isinstance(meta, dict) else {}), body


def skill_id_of(skill_dir: Path) -> str:
    return skill_dir.resolve().name


def _run_opencode(exe: str, query: str, model: str, timeout: int,
                  skill_dirs: list[Path] | None,
                  fixture: dict | None = None) -> dict:
    """跑一个独立 opencode 会话，返回是否调用了技能。

    skill_dirs 可以是多个：第一个是被测技能，其余是联动技能。
    fixture 是 {相对路径: 内容}，用来造出「真的能并行」的工作目录。
    """
    project = Path(tempfile.mkdtemp(prefix="skillcheck-"))
    env = None
    expected = None
    try:
        work = project / "_work"
        work.mkdir()
        for rel, content in (fixture or {}).items():
            fp = work / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(str(content), encoding="utf-8")
        dirs = [Path(d) for d in (skill_dirs or [])]
        if dirs:
            # 注意：不能放 <project>/.opencode/skills —— 目录里只要有 .opencode，
            # opencode run 在非交互模式下永不返回。改用 OPENCODE_CONFIG 挂载。
            src = project / "_skillsrc"
            src.mkdir()
            for d in dirs:
                shutil.copytree(d, src / skill_id_of(d))
            expected = skill_id_of(dirs[0])
            cfg = project / "_cfg.json"
            cfg.write_text(json.dumps({"skills": [str(src)]}), encoding="utf-8")
            env = dict(os.environ)
            env["OPENCODE_CONFIG"] = str(cfg)

        out_path = project / "_stdout.jsonl"
        err_path = project / "_stderr.txt"
        cmd = [exe, "run", query, "--format", "json", "-m", model, "--dir", str(work)]

        started = time.time()
        timed_out = False
        try:
            with open(out_path, "wb") as fout, open(err_path, "wb") as ferr:
                subprocess.run(cmd, cwd=str(work), stdin=subprocess.DEVNULL,
                               stdout=fout, stderr=ferr, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            timed_out = True

        raw = out_path.read_text(encoding="utf-8", errors="replace") if out_path.exists() else ""
        err = err_path.read_text(encoding="utf-8", errors="replace") if err_path.exists() else ""

        called: list[str] = []
        tools: list[str] = []
        texts: list[str] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            part = event.get("part") or {}
            if event.get("type") == "tool_use":
                tname = str(part.get("tool") or "")
                if tname and tname not in tools:
                    tools.append(tname)
                if tname == "skill":
                    payload = (part.get("state") or {}).get("input") or {}
                    name = payload.get("name") or payload.get("id") or payload.get("skill")
                    if name:
                        called.append(str(name))
            elif event.get("type") == "text" and part.get("text"):
                texts.append(part["text"])

        return {
            "called": list(dict.fromkeys(called)),
            "tools": tools,
            "expected": expected,
            "text": "".join(texts),
            "timed_out": timed_out,
            "error": None,
            "stderr_tail": err.strip()[-300:],
            "duration_s": round(time.time() - started, 1),
        }
    finally:
        shutil.rmtree(project, ignore_errors=True)


def _run_codex(exe: str, query: str, model: str, timeout: int,
               skill_dirs: list[Path] | None,
               fixture: dict | None = None) -> dict:
    """跑一个独立 Codex 会话。用临时 CODEX_HOME 隔离被测技能。

    Codex 没有 skill 工具：模型通过 exec_command 读 SKILL.md 来加载技能，
    所以 called 从 command_execution 的 command 里提取。
    -s workspace-write：Windows 上默认只读沙箱的 unified exec helper 会报
    orchestrator_helper_exit_nonzero，workspace-write 能正常执行。
    """
    project = Path(tempfile.mkdtemp(prefix="skillcheck-codex-"))
    expected = None
    try:
        work = project / "_work"
        work.mkdir()
        for rel, content in (fixture or {}).items():
            fp = work / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(str(content), encoding="utf-8")

        codex_home = project / "_codex_home"
        (codex_home / "skills").mkdir(parents=True)
        src_home = Path.home() / ".codex"
        for fname in ("config.toml", "models.json", "auth.json"):
            src = src_home / fname
            if src.exists():
                shutil.copy2(src, codex_home / fname)
        dirs = [Path(d) for d in (skill_dirs or [])]
        for d in dirs:
            shutil.copytree(d, codex_home / "skills" / skill_id_of(d))
        if dirs:
            expected = skill_id_of(dirs[0])
        env = dict(os.environ)
        env["CODEX_HOME"] = str(codex_home)

        out_path = project / "_stdout.jsonl"
        err_path = project / "_stderr.txt"
        cmd = [exe, "exec", "--json", "--skip-git-repo-check",
               "-s", "workspace-write", "-C", str(work)]
        if model:
            cmd += ["-m", model]
        cmd.append(query)

        started = time.time()
        timed_out = False
        try:
            with open(out_path, "wb") as fout, open(err_path, "wb") as ferr:
                subprocess.run(cmd, cwd=str(work), stdin=subprocess.DEVNULL,
                               stdout=fout, stderr=ferr, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            timed_out = True

        raw = out_path.read_text(encoding="utf-8", errors="replace") if out_path.exists() else ""
        err = err_path.read_text(encoding="utf-8", errors="replace") if err_path.exists() else ""

        called: list[str] = []
        tools: list[str] = []
        texts: list[str] = []
        error = None
        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = event.get("type")
            if etype in ("error", "turn.failed"):
                msg = event.get("message") or (event.get("error") or {}).get("message") \
                    if isinstance(event.get("error"), dict) else event.get("message")
                error = str(msg or event)[:500]
                continue
            if etype != "item.completed":
                continue
            item = event.get("item") or {}
            itype = str(item.get("type") or "")
            if itype == "agent_message":
                if item.get("text"):
                    texts.append(str(item["text"]))
            elif itype == "command_execution":
                if "exec_command" not in tools:
                    tools.append("exec_command")
                command = str(item.get("command") or "")
                if "SKILL.md" in command:
                    for sname in _SKILL_MD_RE.findall(command):
                        called.append(sname)
            elif itype in ("mcp_tool_call", "tool_call"):
                tname = str(item.get("tool") or item.get("name") or "")
                if tname and tname not in tools:
                    tools.append(tname)
                blob = json.dumps(item, ensure_ascii=False)
                if "SKILL.md" in blob:
                    for sname in _SKILL_MD_RE.findall(blob):
                        called.append(sname)

        return {
            "called": list(dict.fromkeys(called)),
            "tools": tools,
            "expected": expected,
            "text": "".join(texts),
            "timed_out": timed_out,
            "error": error,
            "stderr_tail": err.strip()[-300:],
            "duration_s": round(time.time() - started, 1),
        }
    finally:
        shutil.rmtree(project, ignore_errors=True)


def _qw_walk(obj, texts: list, tools: list, called: list, state: dict) -> None:
    """递归解析 qoderclicn stream-json（事件结构未公开，按 tool_use/text/result 兼容）。"""
    if isinstance(obj, dict):
        t = str(obj.get("type") or "").lower()
        if t == "result":
            if obj.get("is_error"):
                errs = obj.get("errors")
                msg = obj.get("result") or obj.get("error")
                if not msg and isinstance(errs, list) and errs:
                    msg = errs[0]
                if not msg:
                    msg = "qoderclicn error"
                if obj.get("error_code"):
                    msg = f"{msg} (code {obj['error_code']})"
                state["error"] = str(msg)[:500]
            elif isinstance(obj.get("result"), str) and obj["result"].strip():
                state["result"] = obj["result"]
        if t in ("tool_use", "tool_call", "function_call"):
            nm = str(obj.get("name") or obj.get("tool") or "")
            if nm:
                if nm not in tools:
                    tools.append(nm)
                inp = obj.get("input") or obj.get("arguments") or {}
                if isinstance(inp, str):
                    try:
                        inp = json.loads(inp)
                    except Exception:
                        inp = {"raw": inp}
                if isinstance(inp, dict):
                    low = nm.lower()
                    if low in ("skill", "load_skill", "use_skill"):
                        sn = inp.get("skill") or inp.get("name") or inp.get("skillId") or inp.get("skill_id")
                        if sn:
                            called.append(str(sn))
                    for k in ("file_path", "filePath", "path", "command"):
                        v = inp.get(k)
                        if isinstance(v, str) and "SKILL.md" in v:
                            for sname in _SKILL_MD_RE.findall(v):
                                called.append(sname)
        if t == "text" and isinstance(obj.get("text"), str):
            texts.append(obj["text"])
        for v in obj.values():
            _qw_walk(v, texts, tools, called, state)
    elif isinstance(obj, list):
        for v in obj:
            _qw_walk(v, texts, tools, called, state)


def _run_qwenwork(exe: str, query: str, model: str, timeout: int,
                  skill_dirs: list[Path] | None,
                  fixture: dict | None = None) -> dict:
    """跑一个独立千问办公（qoderclicn）会话（实验性）。

    qoderclicn 没有挂载技能目录的参数，技能来自 ~/.qwenworkcn/skills 与
    ~/.agents/skills，因此无法像 opencode/codex 那样做目录隔离。
    """
    project = Path(tempfile.mkdtemp(prefix="skillcheck-qw-"))
    expected = skill_id_of(Path(skill_dirs[0])) if skill_dirs else None
    try:
        work = project / "_work"
        work.mkdir()
        for rel, content in (fixture or {}).items():
            fp = work / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(str(content), encoding="utf-8")

        out_path = project / "_stdout.jsonl"
        err_path = project / "_stderr.txt"
        cmd = [exe, "-p", "--output-format", "stream-json", "--no-session-persistence",
               "-w", str(work)]
        if model:
            cmd += ["-m", model]
        cmd.append(query)

        started = time.time()
        timed_out = False
        try:
            with open(out_path, "wb") as fout, open(err_path, "wb") as ferr:
                subprocess.run(cmd, cwd=str(work), stdin=subprocess.DEVNULL,
                               stdout=fout, stderr=ferr, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True

        raw = out_path.read_text(encoding="utf-8", errors="replace") if out_path.exists() else ""
        err = err_path.read_text(encoding="utf-8", errors="replace") if err_path.exists() else ""

        called: list[str] = []
        tools: list[str] = []
        texts: list[str] = []
        state: dict = {"error": None, "result": ""}
        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            _qw_walk(event, texts, tools, called, state)
        if not texts and state.get("result"):
            texts.append(state["result"])

        return {
            "called": list(dict.fromkeys(called)),
            "tools": tools,
            "expected": expected,
            "text": "".join(texts),
            "timed_out": timed_out,
            "error": state.get("error"),
            "stderr_tail": err.strip()[-300:],
            "duration_s": round(time.time() - started, 1),
        }
    finally:
        shutil.rmtree(project, ignore_errors=True)


def run_session(harness: str, exe: str, query: str, model: str, timeout: int,
                skill_dirs: list[Path] | None,
                fixture: dict | None = None) -> dict:
    fn = {"opencode": _run_opencode, "codex": _run_codex,
          "qwenwork": _run_qwenwork}[harness]
    return fn(exe, query, model, timeout, skill_dirs, fixture)


# --------------------------------------------------------------------------- validate

def cmd_validate(args) -> int:
    skill_dir = Path(args.dir).resolve()
    if not (skill_dir / "SKILL.md").exists():
        print(f"{FAIL} {skill_dir} 下没有 SKILL.md")
        return 1
    harness = getattr(args, "harness", "opencode") or "opencode"
    scanned = SCANNED_BY_HARNESS[harness]
    hlabel = HARNESS_LABELS[harness]

    findings: list[tuple[str, str]] = []
    text = read_skill_md(skill_dir)
    meta, body = parse_frontmatter(text)

    findings.append((OK, f"SKILL.md 存在（{len(text)} 字符，正文 {len(body)} 字符）"))

    desc = str(meta.get("description") or "").strip()
    name = str(meta.get("name") or "").strip()

    if not desc:
        findings.append((FAIL, "缺 description：opencode 不会把它列给模型，技能等于不存在"))
    else:
        findings.append((OK, f"description {len(desc)} 字符"))
        if len(desc) < 40:
            findings.append((WARN, "description 过短，语义不足以支撑匹配"))
        if len(desc) > 700:
            findings.append((WARN, "description 过长，语义被稀释，建议压到 300 字符内"))
        if not re.search(r"(use when|use this|trigger|when the user|当用户|用户说|出现.*时|时激活|用于)", desc, re.I):
            findings.append((WARN, "description 里没看到触发条件的表述（如“当用户说…时使用”）"))

    if not name:
        findings.append((WARN, "缺 name：显示名会退化成目录名，可接受但不好看"))

    sid = skill_id_of(skill_dir)
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", sid):
        findings.append((WARN, f"目录名 {sid} 不是规范的 kebab-case，技能 ID 由目录名决定"))

    if not any(is_under(skill_dir, root) for root in scanned):
        roots = " 或 ".join(str(r) for r in scanned)
        findings.append((FAIL, f"不在 {hlabel} 扫描的目录里（{roots}）——"
                               f"模型根本看不到它，description 写得再好也不会触发"))

    if len(body.strip()) < 200:
        findings.append((WARN, "正文过短，多半没有可执行内容"))

    refs = set(re.findall(r"(?:references|scripts|assets)/[\w\-.\\/]+", body))
    missing = [r for r in sorted(refs) if not (skill_dir / r.replace("\\", "/")).exists()]
    if refs and not missing:
        findings.append((OK, f"正文引用的 {len(refs)} 个附属文件都在"))
    for m in missing:
        findings.append((WARN, f"正文提到 {m}，但文件不存在"))

    others = []
    for src in SKILL_SOURCES:
        candidate = src / sid
        if candidate.exists() and candidate.resolve() != skill_dir:
            others.append(str(candidate))
    if others:
        findings.append((WARN, f"同名技能还存在于：{'; '.join(others)}（后者按优先级可能覆盖，注意改哪一份）"))

    print(f"Harness: {hlabel}")
    width = max(len(m) for _, m in findings)
    for level, msg in findings:
        print(f"[{level:4s}] {msg}")
    bad = sum(1 for lv, _ in findings if lv == FAIL)
    warn = sum(1 for lv, _ in findings if lv == WARN)
    print(f"\n{FAIL} {bad} 项  {WARN} {warn} 项")
    return 1 if bad else 0


# --------------------------------------------------------------------------- run

def load_cases(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    for c in cases:
        c.setdefault("expect", "any")
        c.setdefault("note", "")
    return cases


def judge(case: dict, called: list[str], expected: str | None,
          tools: list[str] | None = None) -> tuple[bool, str]:
    expect = case.get("expect", "any")
    hit = (expected in called) if expected else bool(called)
    if expect == "any":
        return True, "不判定"
    if expect is True:
        if not hit:
            return False, "漏触发"
        missing = [a for a in (case.get("also") or []) if a not in called]
        if missing:
            return False, "缺联动:" + ",".join(missing)
        extra = [a for a in (case.get("also_not") or []) if a in called]
        if extra:
            return False, "误联动:" + ",".join(extra)
        # 技能加载了，但动作没真发生（"嘴上并行"）：单独判，别混进"命中"。
        need = case.get("require_tool") or []
        if need:
            have = set(tools or [])
            lack = [t for t in need if t not in have and not (t == "subagent" and "task" in have)]
            if lack:
                return False, "加载未执行:" + ",".join(lack)
        # 反向：明确说了"不要直接执行"，就不许派活。
        forbid = case.get("forbid_tool") or []
        if forbid:
            have = set(tools or [])
            bad = [t for t in forbid if t in have or (t == "subagent" and "task" in have)]
            if bad:
                return False, "越界派活:" + ",".join(bad)
        return True, "命中"
    return (True, "正确未触发") if (expected not in called) else (False, "误触发")


def latest_report(skill_id: str, model: str) -> Path | None:
    if not REPORTS_DIR.exists():
        return None
    hits = []
    for p in REPORTS_DIR.glob("*-%s.json" % skill_id):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("model") == model:
            hits.append((p.stat().st_mtime, p, data))
    if not hits:
        return None
    hits.sort(key=lambda x: x[0])
    return hits[-1][1]


def bigrams(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def check_near_neighbors(cases: list[dict]) -> None:
    """负例和正例的字符重合太低，说明不是近邻，测不出边界。"""
    pos = [c for c in cases if c.get("expect") is True]
    neg = [c for c in cases if c.get("expect") is False]
    if not pos or not neg:
        return
    pos_sets = [(p["id"], bigrams(p["query"])) for p in pos]
    weak = []
    for n in neg:
        nb = bigrams(n["query"])
        if not nb:
            continue
        best, best_id = 0.0, ""
        for pid, pb in pos_sets:
            if not pb:
                continue
            score = len(nb & pb) / min(len(nb), len(pb))
            if score > best:
                best, best_id = score, pid
        if best <= 0.0:
            weak.append((n["id"], best, best_id))
    if weak:
        print("负例和所有正例没有任何共同词组，多半是无关题（测不出边界）：")
        for cid, score, pid in weak:
            print(f"  {cid}")
        print("  建议补一条「只差一个词」的近邻负例，或把这类题降级为 expect=any。\n")


def cmd_run(args) -> int:
    skill_dir = Path(args.dir).resolve() if args.dir else None
    if skill_dir and not (skill_dir / "SKILL.md").exists():
        print(f"{FAIL} {skill_dir} 下没有 SKILL.md")
        return 1
    sid = skill_id_of(skill_dir) if skill_dir else "(基线)"

    cases_path = Path(args.cases) if args.cases else CASES_DIR / f"{sid}.json"
    if not cases_path.exists():
        print(f"{FAIL} 找不到用例文件 {cases_path}")
        print("  先跑：python skillcheck.py gen <dir>")
        return 1
    cases = load_cases(cases_path)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        cases = [c for c in cases if c["id"] in wanted]
        if not cases:
            print(f"{FAIL} --only 没匹配到任何用例")
            return 1
    check_near_neighbors(cases)

    skill_dirs = [skill_dir] if skill_dir else []
    if getattr(args, "with_", None):
        for raw in args.with_.split(","):
            raw = raw.strip()
            if not raw:
                continue
            extra = Path(raw).resolve()
            if not (extra / "SKILL.md").exists():
                print(f"{FAIL} --with 找不到 SKILL.md：{extra}")
                return 1
            skill_dirs.append(extra)

    harness = getattr(args, "harness", "opencode") or "opencode"
    hlabel = HARNESS_LABELS[harness]
    exe = find_exe(harness)
    if args.model is not None:
        models = [m.strip() for m in args.model.split(",") if m.strip()]
    else:
        models = [DEFAULT_MODELS[harness]]
    model_labels = [m or "(harness 默认)" for m in models]
    print(f"技能  : {sid}")
    print(f"Harness: {hlabel}")
    print(f"模型  : {', '.join(model_labels)}")
    print(f"用例  : {len(cases)} 条 × {args.repeat} 次 × {len(models)} 模型\n")

    # 每条结果立刻落盘：后台任务被杀时不至于全部白跑
    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    partial = REPORTS_DIR / f"{stamp}-{sid}.partial.jsonl"

    rows = []
    for model in models:
        model_label = model or "(harness 默认)"
        for case in cases:
            for idx in range(args.repeat):
                r = run_session(harness, exe, case["query"], model, args.timeout, skill_dirs,
                                case.get("fixture"))
                err = r.get("error")
                if err:
                    ok, verdict = False, "链路错误"
                else:
                    ok, verdict = judge(case, r["called"], r["expected"], r["tools"])
                empty = not (r["called"] or (r["text"] or "").strip())
                row = {
                    "case": case["id"], "model": model_label, "run": idx + 1,
                    "expect": case["expect"], "verdict": verdict, "pass": ok,
                    "called": r["called"], "tools": r["tools"],
                    "duration_s": r["duration_s"],
                    "timed_out": r["timed_out"], "note": case["note"],
                    "empty": empty, "error": err,
                }
                rows.append(row)
                with open(partial, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    fh.flush()
                flag = " TIMEOUT" if r["timed_out"] else (" ERROR" if err else "")
                shown = ",".join(r["called"]) or "-"
                used = ",".join(r["tools"]) or "-"
                print(f"[{'PASS' if ok else 'FAIL'}] {case['id']} #{idx + 1}  {verdict:8s}  "
                      f"called={shown:20s} {r['duration_s']:>5.1f}s{flag}")
                if err:
                    print(f"{'':>28}error={err[:160]}")
                if case.get("require_tool"):
                    print(f"{'':>28}tools={used}")

    total = len(rows)
    passed = sum(1 for r in rows if r["pass"])
    empties = sum(1 for r in rows if r.get("empty"))
    errs = sum(1 for r in rows if r.get("error"))
    # 一次都没返回内容 = 模型侧挂了（常见 429 额度用尽、网络断），
    # 这时「正例全漏触发、负例全对」是假象，不能当成绩，也不能当基线。
    invalid = empties >= max(2, total // 2) or errs >= max(1, total // 2)
    if invalid:
        if errs:
            print(f"\n{FAIL} {errs}/{total} 条用例链路报错——这是 harness 调用问题，不是技能问题。")
            if harness == "qwenwork":
                print("   先单独验一次：qoderclicn -p --output-format json \"只回答两个字：可用\"")
                print("   看到 Not logged in 就在终端跑 qoderclicn login 后再测。")
                print("   已登录仍报 No models / Sorry, something went wrong，是账号没有可用模型（qoderclicn --list-models 为空），不是技能问题。")
            elif harness == "codex":
                print("   先单独验一次：codex exec --json --skip-git-repo-check \"只回答两个字：可用\"")
                print("   检查 ~/.codex/config.toml 的 model_provider / env_key 和对应 API key 环境变量。")
            else:
                print("   先单独验一次：opencode run \"只回答两个字：可用\" -m <model>")
                print("   看到 429「套餐额度已用尽」就换一个 key（如 tongji-agi-2）重跑。")
            print("   本次报告标记为 invalid，不参与回归对比，也不写检查日志。")
        else:
            print(f"\n{FAIL} {empties}/{total} 条用例模型没有返回任何内容——这是链路问题，不是技能问题。")
            print("   先单独验一次：opencode run \"只回答两个字：可用\" -m <model>")
            print("   看到 429「套餐额度已用尽」就换一个 key（如 tongji-agi-2）重跑。")
            print("   本次报告标记为 invalid，不参与回归对比，也不写检查日志。")
    print(f"\n通过 {passed}/{total}  ({passed / total * 100:.0f}%)")
    for label in ("漏触发", "误触发"):
        bad = sorted({r["case"] for r in rows if r["verdict"] == label})
        if bad:
            print(f"{label}: {', '.join(bad)}")

    report = {
        "skill": sid, "dir": str(skill_dir) if skill_dir else None,
        "harness": harness,
        "model": ",".join(model_labels), "time": stamp,
        "cases_file": str(cases_path),
        "total": total, "passed": passed, "rows": rows,
        "empty": empties, "errors": errs, "invalid": invalid,
    }
    out = REPORTS_DIR / f"{stamp}-{sid}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.unlink(missing_ok=True)

    # 回归对比：只和「同一技能 + 同一模型」的上一份报告比
    prev_path = None
    candidates = sorted(REPORTS_DIR.glob("*-%s.json" % sid))
    for p in candidates:
        if p == out:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if d.get("invalid"):
            continue
        if d.get("harness", "opencode") != harness:
            continue
        if d.get("model") == report["model"]:
            prev_path = p
    if prev_path:
        prev = json.loads(prev_path.read_text(encoding="utf-8"))
        prev_map = {}
        for r in prev.get("rows", []):
            prev_map.setdefault(r["case"], []).append(r["verdict"])
        changed = []
        for r in rows:
            old = prev_map.get(r["case"])
            if old and r["verdict"] not in old:
                changed.append((r["case"], "/".join(old), r["verdict"]))
        print(f"\n回归：上次 {prev['passed']}/{prev['total']}（{prev['time']}） → "
              f"本次 {passed}/{total}")
        if changed:
            print("发生变化：")
            for cid, old, new in changed:
                print(f"  {cid}: {old} → {new}")
        else:
            print("逐条结论与上次一致")
    else:
        print("\n（首次运行，已作为基线保存）")

    print(f"报告已写入 {out}")

    # 记检查日志：面板的"最近检查"读这里。
    # skill-audit.py 写 type=audit（机械体检），这里写 type=eval（真跑了用例）。
    if not invalid:
        try:
            with open(ROOT / "checklog.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "skill": sid,
                    "time": int(time.time() * 1000),
                    "type": "eval",
                    "harness": harness,
                    "model": report["model"],
                    "passed": passed,
                    "total": total,
                }, ensure_ascii=False) + "\n")
        except Exception:
            pass
    return 0 if passed == total else 1


# --------------------------------------------------------------------------- gen

GEN_PROMPT = """你在为一个 AI agent 技能设计「触发测试用例」。

技能 ID：{sid}
技能描述（description，模型只凭它判断要不要加载技能）：
{desc}

技能正文节选：
{body}

请输出 JSON，不要解释，不要代码围栏，格式：
{{"positive":[{{"query":"...","note":"..."}}],"negative":[{{"query":"...","note":"..."}}]}}

要求：
- positive 8 条：真实用户会怎么说才需要这个技能。必须覆盖：①最直接的祈使句 ②换一种措辞 ③一条英文 ④一条很短的 ⑤一条带具体文件路径或参数的。
- negative 6 条：必须是**近邻负例**，判定标准是"把 query 里的一个词换掉，它就该变成正例"。逐条覆盖：
  ① 同一批关键词，但意图是评价或诊断，不是动手改；
  ② 同一领域，但只是讨论方法、要建议；
  ③ 提到技能名或技能能力，但问的是"它怎么用"；
  ④ 同类产出，但语言或载体不对（比如要求写英文、写代码注释）；
  ⑤ 明确说"不用改，只是问问"；
  ⑥ 顺带提到相关话题的闲聊。
  **禁止**写完全无关的负例（比如问天气、问吃什么），那种测不出边界，是废题。
- 每条 query 20–60 字（英文那条除外），要像真人说话，不要写"示例：xxx"这种占位符。
- note 用一句话说明为什么该触发/不该触发；负例的 note 要指出它和哪条正例"只差一个词"。
"""


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("输出里找不到 JSON")
    return json.loads(text[start:end + 1])


def cmd_gen(args) -> int:
    skill_dir = Path(args.dir).resolve()
    if not (skill_dir / "SKILL.md").exists():
        print(f"{FAIL} {skill_dir} 下没有 SKILL.md")
        return 1
    sid = skill_id_of(skill_dir)
    meta, body = parse_frontmatter(read_skill_md(skill_dir))
    desc = str(meta.get("description") or "").strip()
    if not desc:
        print(f"{FAIL} 没有 description，没法生成用例")
        return 1

    prompt = GEN_PROMPT.format(sid=sid, desc=desc, body=body[:2000])
    harness = getattr(args, "harness", "opencode") or "opencode"
    exe = find_exe(harness)
    if args.model is not None:
        model = args.model.split(",")[0].strip()
    else:
        model = DEFAULT_MODELS[harness]
    print(f"正在让 {model or '(harness 默认模型)'} 出题（技能 {sid} · {HARNESS_LABELS[harness]}）…")
    r = run_session(harness, exe, prompt, model, args.timeout, None)
    if r["timed_out"]:
        print(f"{FAIL} 超时")
        return 1
    try:
        data = extract_json(r["text"])
    except Exception as exc:
        print(f"{FAIL} 解析失败：{exc}")
        print("原始输出尾部：", r["text"][-500:])
        return 1

    cases = []
    for i, item in enumerate(data.get("positive", [])[:10], 1):
        cases.append({"id": f"p{i:02d}", "expect": True,
                      "note": item.get("note", ""), "query": item.get("query", "")})
    for i, item in enumerate(data.get("negative", [])[:10], 1):
        cases.append({"id": f"n{i:02d}", "expect": False,
                      "note": item.get("note", ""), "query": item.get("query", "")})
    cases = [c for c in cases if c["query"].strip()]
    if not cases:
        print(f"{FAIL} 模型没给出有效用例")
        return 1

    CASES_DIR.mkdir(exist_ok=True)
    out = Path(args.out) if args.out else CASES_DIR / f"{sid}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"skill": sid, "cases": cases}, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    for c in cases:
        mark = "正例" if c["expect"] is True else "负例"
        print(f"  [{mark}] {c['id']}  {c['query'][:40]}…  — {c['note']}")
    print(f"\n{len(cases)} 条用例已写入 {out}")
    print("先人工过一遍（尤其看负例是不是真的近邻），再跑：")
    print(f"  python skillcheck.py run \"{skill_dir}\" --cases \"{out}\"" +
          ("" if harness == "opencode" else f" --harness {harness}"))
    return 0


# --------------------------------------------------------------------------- 入口

def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(prog="skillcheck", description="AI agent 技能体检与触发回归（opencode / Codex / 千问办公）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="静态校验，不花 token")
    v.add_argument("dir")
    v.add_argument("--harness", choices=HARNESSES, default="opencode",
                   help="按哪个 harness 的扫描目录校验（默认 opencode）")
    v.set_defaults(func=cmd_validate)

    r = sub.add_parser("run", help="跑触发测试并做回归对比")
    r.add_argument("dir", nargs="?", help="技能目录；配合 --no-skill 时省略")
    r.add_argument("--cases")
    r.add_argument("--harness", choices=HARNESSES, default="opencode",
                   help="用哪个 harness 跑触发测试（默认 opencode；qwenwork 为实验性）")
    r.add_argument("--model", default=None,
                   help="可用逗号分隔多个；默认 opencode=tongji-agi/DeepSeek-V4.1-Flash，codex/qwenwork 用各自配置")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--timeout", type=int, default=240)
    r.add_argument("--only")
    r.add_argument("--with", dest="with_", help="联动技能目录，逗号分隔；用于测技能之间的调用")
    r.set_defaults(func=cmd_run)

    g = sub.add_parser("gen", help="生成正例与近邻负例")
    g.add_argument("dir")
    g.add_argument("--harness", choices=HARNESSES, default="opencode",
                   help="用哪个 harness 生成用例（默认 opencode）")
    g.add_argument("--out")
    g.add_argument("--model", default=None)
    g.add_argument("--timeout", type=int, default=180)
    g.set_defaults(func=cmd_gen)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
