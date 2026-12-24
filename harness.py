#!/usr/bin/env python
"""harness — 多 harness 适配层（技能发现 + 使用日志）

支持：
  opencode   ~/.config/opencode/skills + ~/.agents/skills；用量来自 opencode.db
  codex      ~/.codex/skills + ~/.agents/skills + 插件技能；用量来自 sessions/*.jsonl(.zst)
  qwenwork   ~/.qwenworkcn/skills + ~/.agents/skills；用量来自 %APPDATA%/QwenWorkCN/data/agents.db

每个适配器只做两件事：discover（技能目录）和 usage（历史调用）。
触发测试（skillcheck.py）的 runner 也在 skillcheck 里按 harness 分发。
"""
import collections
import glob
import io
import itertools
import json
import os
import re
import sqlite3
import sys

HOME = os.path.expanduser("~")

HARNESS_ORDER = ["opencode", "codex", "qwenwork"]
HARNESS_LABELS = {"opencode": "opencode", "codex": "Codex", "qwenwork": "千问办公"}
HARNESS_COLORS = {"opencode": "#4f8cff", "codex": "#3ecf8e", "qwenwork": "#a78bfa"}
HARNESS_RUNNERS = {
    "opencode": "opencode run --format json",
    "codex": "codex exec --json",
    "qwenwork": "qoderclicn -p --output-format stream-json",
}

EXCLUSION_KEYS = ("不用于", "不要用于", "别用于", "不适用", "do not use", "not for",
                  "does not apply", "don't use")


# ---------------------------------------------------------------- 文本工具

def read_text(path):
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def parse_frontmatter(text):
    m = re.search(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return "", "", None
    fm = m.group(1)
    name = ""
    nm = re.search(r"^name:\s*(.+)$", fm, re.M)
    if nm:
        name = nm.group(1).strip().strip("\"'")
    desc = ""
    dm = re.search(r"description:\s*(.+?)(?=\n[a-zA-Z_-]+:|\Z)", fm, re.S)
    if dm:
        desc = " ".join(dm.group(1).split()).strip("\"'")
    return name, desc, m


def has_exclusion(text):
    low = text.lower()
    return any(k in low for k in EXCLUSION_KEYS)


def disp_path(p):
    """写进 graph / 报告前把家目录缩成 ~，不把本机用户名带出去。"""
    try:
        if os.path.abspath(p).startswith(HOME):
            return "~" + os.path.abspath(p)[len(HOME):]
    except Exception:
        pass
    return p


def _p(*parts):
    return os.path.join(HOME, *parts)


def _appdata(*parts):
    return os.path.join(os.environ.get("APPDATA", ""), *parts)


# ---------------------------------------------------------------- 技能发现

def skill_dir_specs():
    """每个 harness 扫描的目录，priority 越小优先级越高（同名覆盖低优先级）。"""
    return {
        "opencode": [
            {"path": _p(".config", "opencode", "skills"), "tag": "config",
             "priority": 0, "managed": True, "kind": "user"},
            {"path": _p(".agents", "skills"), "tag": "agents",
             "priority": 1, "managed": True, "kind": "user"},
        ],
        "codex": [
            {"path": _p(".codex", "skills"), "tag": "codex",
             "priority": 0, "managed": True, "kind": "user"},
            {"path": _p(".agents", "skills"), "tag": "agents",
             "priority": 1, "managed": True, "kind": "user"},
        ],
        "qwenwork": [
            {"path": _p(".qwenworkcn", "skills"), "tag": "qwenwork",
             "priority": 0, "managed": False, "kind": "app"},
            {"path": _p(".agents", "skills"), "tag": "agents",
             "priority": 1, "managed": True, "kind": "user"},
        ],
    }


def _codex_plugin_skills():
    """Codex 插件缓存里的技能（只读、非用户管理）：.../plugins/cache/<market>/<plugin>/<ver>/skills/<name>/SKILL.md"""
    root = _p(".codex", "plugins", "cache")
    best = {}
    for p in glob.glob(os.path.join(root, "*", "*", "*", "skills", "*", "SKILL.md")):
        rel = os.path.relpath(p, root).split(os.sep)
        if len(rel) < 6:
            continue
        version, sid = rel[2], rel[4]
        key = (version, os.path.getmtime(p))
        if sid not in best or key > best[sid][0]:
            best[sid] = (key, p)
    out = []
    for sid, (_, p) in best.items():
        out.append({"id": sid, "path": p, "source": "plugin", "harness": "codex",
                    "managed": False, "kind": "plugin", "shadowed": []})
    return out


def _read_skill_rec(sid, path, harness, spec):
    text = read_text(path)
    _, desc, fm_match = parse_frontmatter(text)
    return {
        "id": sid, "harness": harness,
        "source": spec["tag"], "path": path,
        "managed": spec["managed"], "kind": spec["kind"],
        "shadowed": [],
        "bytes": len(text.encode("utf-8")),
        "mtime": os.path.getmtime(path),
        "description": desc, "desc_len": len(desc),
        "exclusion_desc": has_exclusion(desc),
        "exclusion_body": has_exclusion(text),
        "body": text, "has_fm": fm_match is not None,
    }


def discover_skills():
    """跨 harness 发现技能，按技能 ID 合并；同 harness 内低优先级副本记进 shadowed。

    返回 (skills, dup_names)：
      skills[sid] 保留 opencode 优先的生效副本字段，并附加
      harnesses / sources / managed / primary_harness。
    """
    specs = skill_dir_specs()
    per_harness = {h: {} for h in HARNESS_ORDER}

    for h in HARNESS_ORDER:
        eff = per_harness[h]
        for spec in sorted(specs[h], key=lambda s: s["priority"]):
            d = spec["path"]
            if not os.path.isdir(d):
                continue
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for name in names:
                p = os.path.join(d, name, "SKILL.md")
                if not os.path.isfile(p):
                    continue
                if name in eff:
                    # 同名低优先级副本：只有 opencode 的 config/agents 遮蔽算"装了两份"，
                    # 其它 harness 与 ~/.agents 共用目录是正常现象。
                    if h == "opencode":
                        eff[name]["shadowed"].append(
                            {"source": spec["tag"], "path": p, "harness": h})
                    continue
                try:
                    eff[name] = _read_skill_rec(name, p, h, spec)
                except OSError:
                    continue

    # Codex 插件技能：不影响用户技能，只补进 codex 视图
    for rec in _codex_plugin_skills():
        sid = rec["id"]
        if sid in per_harness["codex"]:
            continue
        try:
            text = read_text(rec["path"])
        except OSError:
            continue
        _, desc, fm_match = parse_frontmatter(text)
        per_harness["codex"][sid] = {
            "id": sid, "harness": "codex", "source": "plugin", "path": rec["path"],
            "managed": False, "kind": "plugin", "shadowed": [],
            "bytes": len(text.encode("utf-8")), "mtime": os.path.getmtime(rec["path"]),
            "description": desc, "desc_len": len(desc),
            "exclusion_desc": has_exclusion(desc),
            "exclusion_body": has_exclusion(text),
            "body": text, "has_fm": fm_match is not None,
        }

    all_ids = sorted(set().union(*(set(per_harness[h]) for h in HARNESS_ORDER)))
    skills = {}
    dup_names = {}
    for sid in all_ids:
        recs = [(h, per_harness[h][sid]) for h in HARNESS_ORDER if sid in per_harness[h]]
        primary_h, primary = recs[0]
        merged = {k: primary[k] for k in (
            "id", "source", "path", "shadowed", "bytes", "mtime", "description",
            "desc_len", "exclusion_desc", "exclusion_body", "body", "has_fm")}
        merged["harnesses"] = [h for h, _ in recs]
        merged["primary_harness"] = primary_h
        merged["managed"] = any(r["managed"] for _, r in recs)
        merged["sources"] = [
            {"harness": h, "source": r["source"], "path": disp_path(r["path"]),
             "managed": r["managed"], "kind": r["kind"]}
            for h, r in recs
        ]
        if primary.get("shadowed"):
            dup_names[sid] = [primary["source"]] + [s["source"] for s in primary["shadowed"]]
        skills[sid] = merged
    return skills, dup_names


# ---------------------------------------------------------------- 用量加载

def _new_per():
    return {"uses": 0, "reads": 0, "sessions": set(), "first": None, "last": None, "errors": 0}


def _touch(rec, ts, sid, kind="uses", error=False):
    rec[kind] += 1
    if error:
        rec["errors"] += 1
    if ts:
        rec["first"] = ts if not rec["first"] else min(rec["first"], ts)
        rec["last"] = ts if not rec["last"] else max(rec["last"], ts)
    if sid:
        rec["sessions"].add(sid)


def _co_from_sessions(sess_skills):
    co = collections.Counter()
    for ss in sess_skills.values():
        if len(ss) < 2:
            continue
        for a, b in itertools.combinations(sorted(ss), 2):
            co[(a, b)] += 1
    return co


def load_opencode_usage():
    db = _p(".local", "share", "opencode", "opencode.db")
    per = collections.defaultdict(_new_per)
    sess_skills = collections.defaultdict(set)
    if not os.path.isfile(db):
        return per, collections.Counter(), {"available": False, "error": "opencode.db 不存在"}
    con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True)
    cur = con.cursor()
    try:
        try:
            rows = cur.execute(
                "select session_id, data from part where data like '%\"tool\":\"skill\"%' "
                "or (data like '%\"tool\":\"read\"%' and data like '%SKILL.md%')"
            ).fetchall()
        except Exception:
            rows = cur.execute("select session_id, data from part").fetchall()
    except Exception as exc:
        con.close()
        return per, collections.Counter(), {"available": False, "error": str(exc)}
    for sid, data in rows:
        if not data:
            continue
        try:
            d = json.loads(data)
        except Exception:
            continue
        if d.get("type") != "tool":
            continue
        tool = d.get("tool")
        st = d.get("state") or {}
        t = (st.get("time") or {}).get("start") or 0
        if tool == "read":
            p = (st.get("input") or {}).get("filePath") or ""
            m = re.search(r"skills[\\/]+([^\\/]+)[\\/]+SKILL\.md$", p)
            if m:
                _touch(per[m.group(1)], t, sid, "reads")
            continue
        if tool != "skill":
            continue
        name = (st.get("input") or {}).get("name")
        if not name:
            continue
        _touch(per[name], t, sid, "uses", st.get("status") == "error")
        if sid:
            sess_skills[sid].add(name)
    con.close()
    return per, _co_from_sessions(sess_skills), {"available": True, "error": None}


def _parse_iso_ms(s):
    if not s:
        return None
    try:
        from datetime import datetime, timezone
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return None


def _iter_codex_lines(path):
    """流式读 .jsonl / .jsonl.zst，逐行产出。"""
    if path.endswith(".zst"):
        try:
            import zstandard as zstd
        except ImportError:
            raise RuntimeError("缺少 zstandard，读不了 .jsonl.zst（pip install zstandard）")
        with open(path, "rb") as raw:
            dctx = zstd.ZstdDecompressor()
            with dctx.stream_reader(raw) as reader:
                with io.TextIOWrapper(reader, encoding="utf-8", errors="ignore") as text:
                    for line in text:
                        yield line
    else:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                yield line


_SKILL_MD_RE = re.compile(r"skills[\\/]+([A-Za-z0-9_.\-]+)[\\/]+SKILL\.md")


def load_codex_usage():
    root = _p(".codex", "sessions")
    per = collections.defaultdict(_new_per)
    sess_skills = collections.defaultdict(set)
    files = sorted(glob.glob(os.path.join(root, "*", "*", "*", "*.jsonl.zst")))
    files += sorted(glob.glob(os.path.join(root, "*", "*", "*", "*.jsonl")))
    if not os.path.isdir(root):
        return per, collections.Counter(), {"available": False, "error": "sessions 目录不存在", "files": 0}
    errors = []
    for path in files:
        fname = os.path.basename(path)
        sid = fname[:-9] if fname.endswith(".jsonl.zst") else fname[:-6] if fname.endswith(".jsonl") else fname
        try:
            for line in _iter_codex_lines(path):
                low = line.lower()
                if "skill.md" not in low and '"skill"' not in low and "load_skill" not in low:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                ts = _parse_iso_ms(o.get("timestamp"))
                pl = o.get("payload")
                if not isinstance(pl, dict):
                    continue
                ptype = pl.get("type")
                if ptype not in ("function_call", "custom_tool_call", "local_shell_call", "mcp_tool_call"):
                    continue
                name = str(pl.get("name") or pl.get("tool") or "").lower()
                arg = pl.get("arguments") or pl.get("input") or ""
                if isinstance(arg, dict):
                    arg = json.dumps(arg, ensure_ascii=False)
                arg = str(arg)
                if name in ("skill", "load_skill", "use_skill"):
                    try:
                        d = json.loads(arg)
                    except Exception:
                        d = {}
                    sname = d.get("name") or d.get("skill") or d.get("skill_id") or d.get("skillId")
                    if isinstance(sname, str) and sname:
                        _touch(per[sname], ts, sid, "uses")
                        sess_skills[sid].add(sname)
                if "SKILL.md" in arg:
                    for sname in sorted(set(_SKILL_MD_RE.findall(arg))):
                        _touch(per[sname], ts, sid, "reads")
                        sess_skills[sid].add(sname)
        except Exception as exc:
            errors.append("%s: %s" % (fname, exc))
    meta = {"available": bool(files), "error": "; ".join(errors[:3]) if errors else None,
            "files": len(files)}
    return per, _co_from_sessions(sess_skills), meta


_SKILL_ID_KEYS = ("skillId", "skillName", "skill_id", "skill_name")


def _walk_qw(obj, out):
    if isinstance(obj, dict):
        t = str(obj.get("type") or "").lower()
        nm = str(obj.get("name") or obj.get("tool") or "").lower()
        if t in ("tool_use", "tool_call", "function_call", "skill") or nm in ("skill", "load_skill", "use_skill"):
            inp = obj.get("input") or obj.get("arguments") or {}
            if isinstance(inp, str):
                try:
                    inp = json.loads(inp)
                except Exception:
                    inp = {}
            if isinstance(inp, dict) and (nm in ("skill", "load_skill", "use_skill") or t in ("skill", "tool_use", "tool_call", "function_call")):
                s = inp.get("name") or inp.get("skill") or inp.get("skillId") or inp.get("skill_id")
                if isinstance(s, str) and s and len(s) < 80:
                    out.append(("use", s))
            for k in ("filePath", "file_path", "path"):
                fp = inp.get(k) if isinstance(inp, dict) else None
                if isinstance(fp, str):
                    m = re.search(r"skills[\\/]+([^\\/]+)[\\/]+SKILL\.md$", fp)
                    if m:
                        out.append(("read", m.group(1)))
        for k in _SKILL_ID_KEYS:
            v = obj.get(k)
            if isinstance(v, str) and v and len(v) < 80:
                out.append(("use", v))
        for v in obj.values():
            _walk_qw(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_qw(v, out)


def load_qwenwork_usage():
    """千问办公用量（实验性）：读 agents.db 的会话事件/轨迹表。

    本机没产生会话时这些表是空的；有数据后从 payload 里找 skill 工具调用。
    """
    db = _appdata("QwenWorkCN", "data", "agents.db")
    per = collections.defaultdict(_new_per)
    sess_skills = collections.defaultdict(set)
    if not os.path.isfile(db):
        return per, collections.Counter(), {"available": False, "error": "agents.db 不存在"}
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True)
        cur = con.cursor()
    except Exception as exc:
        return per, collections.Counter(), {"available": False, "error": str(exc)}
    tables = {r[0] for r in cur.execute("select name from sqlite_master where type='table'")}
    rows_total = 0
    for table, idcol in (("session_event_log", "session_id"), ("agent_trajectory_log", "sub_chat_id")):
        if table not in tables:
            continue
        try:
            rows = cur.execute("select %s, payload, occurred_at from [%s]" % (idcol, table)).fetchall()
        except Exception:
            continue
        rows_total += len(rows)
        for sid, payload, occurred_at in rows:
            if isinstance(payload, (bytes, bytearray)):
                text = bytes(payload).decode("utf-8", "ignore")
            else:
                text = str(payload or "")
            if "skill" not in text.lower():
                continue
            try:
                obj = json.loads(text)
            except Exception:
                continue
            ts = None
            if isinstance(occurred_at, (int, float)):
                ts = int(occurred_at if occurred_at > 1e11 else occurred_at * 1000)
            elif occurred_at:
                ts = _parse_iso_ms(occurred_at)
            found = []
            _walk_qw(obj, found)
            for kind, sname in found:
                _touch(per[sname], ts, str(sid), "uses" if kind == "use" else "reads")
                sess_skills[str(sid)].add(sname)
    con.close()
    meta = {"available": True, "error": None, "rows": rows_total}
    return per, _co_from_sessions(sess_skills), meta


LOADERS = {
    "opencode": load_opencode_usage,
    "codex": load_codex_usage,
    "qwenwork": load_qwenwork_usage,
}


def load_all_usage():
    """返回 (aggregated, co, per_harness, meta)。

    aggregated[name] 含 uses/reads/sessions(set, 带 harness 前缀)/first/last/errors；
    per_harness[h]["per"] 保留分 harness 明细；co 为跨 harness 合并后的共现。
    """
    per_harness = {}
    meta = {}
    agg = collections.defaultdict(_new_per)
    co = collections.Counter()
    for h in HARNESS_ORDER:
        try:
            per, hco, hmeta = LOADERS[h]()
        except Exception as exc:
            per, hco, hmeta = collections.defaultdict(_new_per), collections.Counter(), {
                "available": False, "error": str(exc)}
        per_harness[h] = {"per": per, "meta": hmeta}
        meta[h] = hmeta
        co.update(hco)
        for name, rec in per.items():
            a = agg[name]
            a["uses"] += rec["uses"]
            a["reads"] += rec["reads"]
            a["errors"] += rec["errors"]
            if rec["first"]:
                a["first"] = rec["first"] if not a["first"] else min(a["first"], rec["first"])
            if rec["last"]:
                a["last"] = rec["last"] if not a["last"] else max(a["last"], rec["last"])
            for sid in rec["sessions"]:
                a["sessions"].add("%s:%s" % (h, sid))
    return agg, co, per_harness, meta


def harness_meta(per_harness, meta, nodes):
    """给面板用的 harness 摘要。"""
    out = {}
    specs = skill_dir_specs()
    for h in HARNESS_ORDER:
        hs = [n for n in nodes if h in n.get("harnesses", [])]
        inv = sum(n.get("by_harness", {}).get(h, {}).get("uses", 0) +
                  n.get("by_harness", {}).get(h, {}).get("reads", 0) for n in hs)
        out[h] = {
            "id": h,
            "label": HARNESS_LABELS[h],
            "color": HARNESS_COLORS[h],
            "skills": len(hs),
            "managed_skills": len([n for n in hs if n.get("managed")]),
            "invocations": inv,
            "skill_dirs": [disp_path(s["path"]) for s in specs[h]],
            "usage_source": {
                "opencode": "~/.local/share/opencode/opencode.db",
                "codex": "~/.codex/sessions/**/*.jsonl(.zst)",
                "qwenwork": "%APPDATA%/QwenWorkCN/data/agents.db",
            }[h],
            "usage_available": bool(meta.get(h, {}).get("available")),
            "usage_error": meta.get(h, {}).get("error"),
            "usage_files": meta.get(h, {}).get("files"),
            "trigger_runner": HARNESS_RUNNERS[h],
        }
    return out
