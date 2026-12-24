#!/usr/bin/env python
"""skill-audit — 技能卫生审计 + 修复计划

不只是"看"，而是闭环：
  审计发现 → 生成带编号的修复项 → 你挑 → --apply 同步决定进 SKILL.md → 再审计验证

数据源：
  1. 技能目录（SKILL.md frontmatter + 正文）
  2. opencode.db 的 part 表（历史 skill 调用）
  3. skill-registry.json（能力 ID / 别名 / 声明式耦合 / 排除条款）

用法：
  python skill-audit.py                      # 审计 + 写报告 + 生成修复计划
  python skill-audit.py --json               # JSON 到 stdout
  python skill-audit.py --plan               # 只打印修复计划
  python skill-audit.py --apply F01,F03      # 执行机械项
  python skill-audit.py --check-install docx # 装前查重：本地有没有同能力技能
"""
import argparse
import collections
import itertools
import json
import os
import re
import shutil
import sqlite3
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import harness  # noqa: E402  多 harness 适配层（opencode / codex / qwenwork）

HOME = os.path.expanduser("~")
# 兼容旧代码：opencode 扫描目录的常量仍在，多 harness 发现统一走 harness.py
SKILL_DIRS = [
    os.path.join(HOME, ".config", "opencode", "skills"),
    os.path.join(HOME, ".agents", "skills"),
]
DB = os.path.join(HOME, ".local", "share", "opencode", "opencode.db")
AGENTS = os.path.join(HOME, ".config", "opencode", "AGENTS.md")
REGISTRY = os.path.join(BASE, "skill-registry.json")
REPORTS = os.path.join(BASE, "reports")
CHECKLOG = os.path.join(BASE, "checklog.jsonl")
FIRSTSEEN = os.path.join(BASE, "skill-firstseen.json")
GAPS = os.path.join(BASE, "gaps.jsonl")
ARCHIVE = os.path.join(BASE, "archive")
BACKUPS = os.path.join(BASE, "backups")

FORMAT_WORDS = {"docx", "xlsx", "pdf", "pptx", "csv", "html", "json"}
EXCLUSION_KEYS = ("不用于", "不要用于", "别用于", "不适用", "do not use", "not for",
                  "does not apply", "don't use")


# ---------------------------------------------------------------- 基础读写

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


def mentions(text, name):
    """text 是否把 name 当技能引用。防 `(pdf/xlsx/docx/pptx)` 这类格式词假阳性。"""
    if not name:
        return False
    if re.search(r"`" + re.escape(name) + r"`", text):
        return True
    for m in re.finditer(re.escape(name), text):
        i, j = m.start(), m.end()
        left = text[i - 1] if i > 0 else " "
        right = text[j] if j < len(text) else " "
        # 路径分隔符 / 扩展名点 / 连字符和下划线都说明它在别的标识符里：
        # `python-docx`、`pdf/xlsx/docx/pptx`、`skill.md` 都不是"引用 docx 技能"
        if left in "/.\\-_" or right in "/.\\-_":
            continue
        if left.isalnum() and left.isascii():
            continue
        if right.isalnum() and right.isascii():
            continue
        return True
    return False


# ---------------------------------------------------------------- 数据加载

def load_registry():
    if not os.path.isfile(REGISTRY):
        return {"skills": {}, "retired": {}, "categories": {}}
    return json.loads(read_text(REGISTRY))


def load_skills():
    """多 harness 发现技能，按 ID 合并（opencode 优先为生效副本）。

    同 harness 内低优先级副本（如 opencode 的 config 覆盖 agents）记进 shadowed；
    跨 harness 的同一技能记进 sources / harnesses，不算重复安装。
    """
    return harness.discover_skills()


def load_usage():
    """返回 (聚合用量, 共现, 分 harness 用量, harness 元信息)。

    「调用」是走 skill 工具的次数；「直读」是直接读 SKILL.md 的次数。
    Codex 没有 skill 工具，读 SKILL.md 就是加载技能，因此记在直读里。
    """
    return harness.load_all_usage()


def load_checklog():
    last = {}
    if not os.path.isfile(CHECKLOG):
        return last
    for line in read_text(CHECKLOG).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("skill") and rec.get("time"):
            last[rec["skill"]] = max(last.get(rec["skill"], 0), rec["time"])
    return last


def load_firstseen(skills):
    """技能的"存在时长"不能拿 mtime 算 —— 改一次 description 就归零了。

    首次见到时把 mtime 当出生时间记下来，之后冻结。
    改过文件的技能，从 backups/ 里同名的旧副本取更早的 mtime（copy2 保留元数据）。
    """
    data = {}
    if os.path.isfile(FIRSTSEEN):
        try:
            data = json.loads(read_text(FIRSTSEEN))
        except Exception:
            data = {}
    baks = []
    if os.path.isdir(BACKUPS):
        baks = os.listdir(BACKUPS)
    changed = False
    for sid, s in skills.items():
        cands = [s["mtime"]]
        for fn in baks:
            if fn.startswith(sid + "-SKILL.md"):
                try:
                    cands.append(os.path.getmtime(os.path.join(BACKUPS, fn)))
                except OSError:
                    pass
        born = int(min(cands) * 1000)
        # 已有记录更早则保留；没有则用推算值
        if sid not in data or born < data[sid]:
            data[sid] = born
            changed = True
    if changed:
        with open(FIRSTSEEN, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return data


def load_gaps(days=60):
    """读 gaps.jsonl，返回 (最近记录, 未覆盖词频)。"""
    recs = []
    if not os.path.isfile(GAPS):
        return recs, []
    cutoff = (time.time() - days * 86400) * 1000
    for line in read_text(GAPS).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("time", 0) >= cutoff and r.get("missing"):
            recs.append(r)
    freq = collections.Counter()
    for r in recs:
        for w in r["missing"]:
            freq[w] += 1
    return recs[-20:], freq.most_common(15)


def fmt_ts(ms):
    return "-" if not ms else time.strftime("%Y-%m-%d", time.localtime(ms / 1000))


# ---------------------------------------------------------------- 主审计

def build():
    reg = load_registry()
    reg_skills = reg.get("skills", {})
    retired = reg.get("retired", {})
    cats = reg.get("categories", {})

    skills, dup_names = load_skills()
    usage, co, per_harness, hmeta = load_usage()
    checked = load_checklog()
    firstseen = load_firstseen(skills)
    agents_text = read_text(AGENTS) if os.path.isfile(AGENTS) else ""
    now = time.time()

    nodes = []
    for sid, s in skills.items():
        u = usage.get(sid, {})
        meta = reg_skills.get(sid, {})
        n = u.get("uses", 0)
        nread = u.get("reads", 0)
        last = u.get("last")
        managed = s.get("managed", True)
        by_harness = {}
        for h in s.get("harnesses", []):
            rec = per_harness.get(h, {}).get("per", {}).get(sid)
            if rec and (rec.get("uses") or rec.get("reads")):
                by_harness[h] = {
                    "uses": rec["uses"], "reads": rec["reads"],
                    "sessions": len(rec.get("sessions", ())),
                    "first_use": fmt_ts(rec.get("first")),
                    "last_use": fmt_ts(rec.get("last")),
                }
        flags = []
        # 直接 read SKILL.md 也算用过：内容进了上下文，只是没走 skill 工具
        if n == 0 and nread == 0:
            flags.append("zero_use")
        # 卫生检查只针对用户管理的技能；千问办公内置 / Codex 插件技能不要求登记与排除条款
        if managed and not s["exclusion_desc"]:
            flags.append("no_exclusion_desc")
        if managed and not meta:
            flags.append("unregistered")
        elif managed and not meta.get("capability"):
            flags.append("no_capability")
        if sid in dup_names:
            flags.append("duplicate_name")
        nodes.append({
            "id": sid,
            "zh": meta.get("zh", sid),
            "category": meta.get("category", "unclassified"),
            "note": meta.get("note", ""),
            "capability": meta.get("capability", ""),
            "aliases": meta.get("aliases", []),
            "not_for": meta.get("not_for", ""),
            "couples_with": meta.get("couples_with", []),
            "description": s["description"],
            "source": s["source"],
            "harnesses": s.get("harnesses", []),
            "primary_harness": s.get("primary_harness", "opencode"),
            "sources": s.get("sources", []),
            "managed": managed,
            "path": disp_path(s["path"]),
            "shadowed": [{"source": x["source"], "path": disp_path(x["path"])}
                         for x in s["shadowed"]],
            "bytes": s["bytes"],
            "mtime": s["mtime"],
            "first_seen": fmt_ts(firstseen.get(sid)),
            "age_days": round((now * 1000 - firstseen.get(sid, s["mtime"] * 1000)) / 86400000, 1),
            "uses": n,
            "reads": nread,
            "total_use": n + nread,
            "by_harness": by_harness,
            "sessions": len(u.get("sessions", ())),
            "first_use": fmt_ts(u.get("first")),
            "last_use": fmt_ts(last),
            "days_since_use": round((now * 1000 - last) / 86400000, 1) if last else None,
            "errors": u.get("errors", 0),
            "exclusion_desc": s["exclusion_desc"],
            "exclusion_body": s["exclusion_body"],
            "last_checked": fmt_ts(checked.get(sid)),
            "flags": flags,
        })

    ghosts = []
    for name, u in usage.items():
        if name in skills:
            continue
        r = retired.get(name, {})
        total = u.get("uses", 0) + u.get("reads", 0)
        if not total:
            continue
        ghost_h = [h for h in harness.HARNESS_ORDER
                   if name in per_harness.get(h, {}).get("per", {})
                   and (per_harness[h]["per"][name]["uses"] or per_harness[h]["per"][name]["reads"])]
        ghosts.append({
            "id": name, "zh": r.get("zh", name), "uses": total,
            "harnesses": ghost_h,
            "first_use": fmt_ts(u.get("first")), "last_use": fmt_ts(u.get("last")),
            "replaced_by": r.get("replaced_by"), "note": r.get("note", ""),
        })
    ghosts.sort(key=lambda x: -x["uses"])

    ids = sorted(skills)

    # 正文引用边（A 提到 B）：只算用户管理的技能，内置/插件技能不参与耦合图
    managed_ids = [sid for sid in ids if skills[sid].get("managed", True)]
    ref_edges = []
    for a in managed_ids:
        for b in managed_ids:
            if a == b:
                continue
            if b in FORMAT_WORDS and not re.search(r"`" + re.escape(b) + r"`", skills[a]["body"]):
                continue
            if mentions(skills[a]["body"], b):
                ref_edges.append({"from": a, "to": b, "kind": "reference"})

    # 声明式工作流边：这是"耦合"的正解，不是统计出来的
    workflow_edges = []
    for n in nodes:
        for c in n.get("couples_with") or []:
            to = c.get("to")
            if to not in skills:
                continue
            workflow_edges.append({
                "from": n["id"], "to": to,
                "when": c.get("when", ""),
                "kind": c.get("kind", "invoke"),
            })

    # 统计共现：跨类=组合，同类=可能打架
    use_map = {n["id"]: n["total_use"] for n in nodes}
    cat_map = {n["id"]: n["category"] for n in nodes}
    non_managed = {n["id"] for n in nodes if not n.get("managed", True)}
    co_edges = []
    for (a, b), c in co.most_common():
        if a in non_managed or b in non_managed:
            continue
        declared = any(e["from"] == a and e["to"] == b for e in workflow_edges) or \
                   any(e["from"] == b and e["to"] == a for e in workflow_edges)
        referenced = any(e["from"] == a and e["to"] == b for e in ref_edges) or \
                     any(e["from"] == b and e["to"] == a for e in ref_edges)
        same_cat = cat_map.get(a) and cat_map.get(a) == cat_map.get(b)
        if declared:
            kind = "workflow"
        elif referenced:
            kind = "collab"
        elif same_cat and c >= 2:
            kind = "suspicious"
        elif a not in cat_map or b not in cat_map:
            kind = "ghost_pair"
        else:
            kind = "composition"
        co_edges.append({"a": a, "b": b, "count": c, "kind": kind,
                         "same_category": bool(same_cat)})

    # 声明了耦合但从未一起出现
    #
    # 只查 kind=invoke 的边。"引用"（正文里提一句"细节看它"）本来就不该强制加载，
    # 拿它当断链会误报——conductor 对 parallel-api 就是这种。
    co_pairs = {(e["a"], e["b"]): e["count"] for e in co_edges}
    broken = []
    for e in workflow_edges:
        if e.get("kind") != "invoke":
            continue
        a, b = e["from"], e["to"]
        if use_map.get(a, 0) < 3:
            continue
        if co_pairs.get((a, b), 0) == 0 and co_pairs.get((b, a), 0) == 0:
            broken.append({"from": a, "to": b, "from_uses": use_map.get(a, 0),
                           "when": e.get("when", "")})

    # 同 capability = 重复装（只看用户管理的技能）
    by_cap = collections.defaultdict(list)
    for n in nodes:
        if n.get("managed", True) and n["capability"]:
            by_cap[n["capability"]].append(n["id"])
    dup_caps = {k: v for k, v in by_cap.items() if len(v) > 1}

    inbound = collections.Counter(e["to"] for e in ref_edges)
    inbound.update(e["to"] for e in workflow_edges)
    orphans = [{"id": n["id"], "uses": n["total_use"]} for n in nodes
               if n.get("managed", True) and not inbound[n["id"]]
               and not mentions(agents_text, n["id"])]

    harnesses = harness.harness_meta(per_harness, hmeta, nodes)
    source_counts = collections.Counter(n.get("source", "") for n in nodes)

    graph = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "categories": cats,
        "harnesses": harnesses,
        "harness_order": list(harness.HARNESS_ORDER),
        "source_counts": dict(source_counts),
        "nodes": nodes,
        "ghosts": ghosts,
        "ref_edges": ref_edges,
        "workflow_edges": workflow_edges,
        "co_edges": co_edges,
        "broken_links": broken,
        "orphans": orphans,
        "duplicate_capabilities": dup_caps,
        "duplicate_names": dup_names,
        "stats": {
            "skills": len(nodes),
            "managed_skills": len([n for n in nodes if n.get("managed", True)]),
            "invocations": sum(n["uses"] for n in nodes),
            "total_use": sum(n["total_use"] for n in nodes),
            "reads": sum(n["reads"] for n in nodes),
            "ghosts": len(ghosts),
            "zero_use": len([n for n in nodes if "zero_use" in n["flags"]]),
            "missing_exclusion": len([n for n in nodes
                                      if n.get("managed", True) and not n["exclusion_desc"]]),
            "unregistered": len([n for n in nodes if "unregistered" in n["flags"]]),
            "suspicious_pairs": len([e for e in co_edges if e["kind"] == "suspicious"]),
            "composition_pairs": len([e for e in co_edges if e["kind"] == "composition"]),
            "workflow_edges": len(workflow_edges),
            "duplicate_caps": len(dup_caps),
        },
    }
    graph["fix_plan"] = build_fix_plan(graph, reg)
    gap_recs, gap_freq = load_gaps()
    graph["recent_gaps"] = gap_recs
    graph["gap_words"] = gap_freq
    return graph


# ---------------------------------------------------------------- 修复计划

WS = os.path.join(HOME, ".config", "opencode")
AUDIT_PY = os.path.join(BASE, "skill-audit.py")


def disp_path(p):
    """写进 graph / 报告前把家目录缩成 ~，不把本机用户名带出去。"""
    try:
        if os.path.abspath(p).startswith(HOME):
            return "~" + os.path.abspath(p)[len(HOME):]
    except Exception:
        pass
    return p

KIND_ZH = {
    "duplicate_install": "重复安装", "duplicate_capability": "同能力重复",
    "sync_not_for": "补排除条款", "decide_not_for": "待定排除条款",
    "archive_zero_use": "零使用归档", "fix_broken_link": "断链未接通",
    "add_route": "补路由", "probe_pair": "鉴别探针",
    "register": "未登记", "add_capability": "缺能力 ID",
}


def make_prompt(it):
    """给用户的"复制给 agent"提示词：带上工作区、原动作、验证条件。

    用户在面板上复制这一段，粘到新会话里，agent 不用问就能开工。
    """
    L = [
        "工作区：%s" % WS,
        "",
        "请处理技能体检项 %s（%s）。" % (it["id"], KIND_ZH.get(it["kind"], it["kind"])),
        "涉及技能：%s" % "、".join(it["skills"]),
        "要做：%s" % it["action"],
    ]
    if it.get("verify"):
        L.append("验证：%s" % it["verify"])
    L += [
        "",
        '先跑 & "%s" "%s" --plan 看这一项的完整原文。' % (sys.executable, AUDIT_PY),
        "改完再跑一次 skill-audit.py，确认这一项从 fix_plan 里消失。",
        "只动这一项，不要顺手改别的技能。",
    ]
    return "\n".join(L)


def build_fix_plan(g, reg):
    """每条都是可执行的动作，不是"注意一下"。

    auto=True 表示 --apply 能机械做完；auto=False 需要 agent 动手或你拍板。
    """
    items = []
    reg_skills = reg.get("skills", {})
    node_map = {n["id"]: n for n in g["nodes"]}

    def add(kind, severity, skills, action, auto=False, verify=""):
        items.append({
            "id": "F%02d" % (len(items) + 1),
            "kind": kind, "severity": severity, "skills": skills,
            "action": action, "auto": auto, "verify": verify,
        })

    def workspace_for(skills):
        for sid in skills:
            n = node_map.get(sid) or {}
            ph = n.get("primary_harness")
            if ph == "codex":
                return os.path.join(HOME, ".codex")
            if ph == "qwenwork":
                return os.path.join(HOME, ".qwenworkcn")
        return WS

    # 0. 同名技能装了两份（最坑：改了不生效）—— 只看 opencode 的 config/agents 遮蔽
    for n in g["nodes"]:
        if not n.get("shadowed") or n.get("primary_harness") != "opencode":
            continue
        allp = [n["path"]] + [s["path"] for s in n["shadowed"]]
        add("duplicate_install", "hi", [n["id"]],
            "同一技能装了两份：%s。实测 `~/.config/opencode/skills` 优先级更高，"
            "被遮蔽的那份改了不生效——这是最容易白干半天的一类问题。"
            "把被遮蔽的副本归档到 skill-eval/archive/。" % "、".join("`%s`" % p for p in allp),
            auto=True, verify="skillcheck validate 不再报同名 WARN")

    # 1. 同能力重复装
    for cap, members in sorted(g["duplicate_capabilities"].items()):
        ranked = sorted(members, key=lambda s: -next(
            (n["total_use"] for n in g["nodes"] if n["id"] == s), 0))
        add("duplicate_capability", "hi", members,
            "同一能力 `%s` 有 %d 个技能：%s。保留 `%s`（调用最多），"
            "其余二选一：退役（registry.retired 写 replaced_by）或改 capability 划清区别。"
            % (cap, len(members), "、".join("`%s`" % m for m in members), ranked[0]),
            verify="再跑 skill-audit.py，duplicate_caps 应为 0")

    # 2. 排除条款：registry 里有 not_for 但 description 没写 → 可机械同步
    for n in g["nodes"]:
        if not n.get("managed", True) or n["exclusion_desc"] or not n["not_for"]:
            continue
        add("sync_not_for", "md", [n["id"]],
            "把 registry 里的 not_for 追加进 description：「不用于：%s」" % n["not_for"],
            auto=True, verify="skillcheck.py validate <dir>")

    # 3. 排除条款：连 registry 都没有 not_for → 要人想清楚
    for n in g["nodes"]:
        if not n.get("managed", True) or n["exclusion_desc"] or n["not_for"]:
            continue
        add("decide_not_for", "md", [n["id"]],
            "先决定它不该管什么，填进 registry.not_for，再 --apply 同步进 description。"
            "（当前 description 没有任何排除条款，边界全靠猜）",
            verify="registry.not_for 非空")

    # 4. 零使用且存在超过 14 天（刚装的先不动，可能只是还没用到）
    #    只归档 opencode 独占的用户技能；多 harness 共用/其它 harness 的不自动动。
    for n in g["nodes"]:
        if not n.get("managed", True) or n.get("harnesses") != ["opencode"]:
            continue
        if "zero_use" in n["flags"] and n["age_days"] > 14:
            add("archive_zero_use", "md", [n["id"]],
                "零使用 %.0f 天（首次发现 %s）。二选一：归档到 skill-eval/archive/（可恢复），"
                "或补进 AGENTS.md 路由让它能被触发。" % (n["age_days"], n["first_seen"]),
                auto=True, verify="skill 清单里不再出现")

    # 5. 声明了 invoke 耦合但从未一起出现
    for b in g["broken_links"]:
        add("fix_broken_link", "md", [b["from"], b["to"]],
            "`%s` 声明了 invoke 耦合（%s），但调用 %d 次从未真的加载过 `%s`。"
            "二选一：把上游正文改成明确指令（「先加载 `%s`」），"
            "或把 registry 里这条的 kind 改成 reference（承认它只是参考资料）。"
            % (b["from"], b.get("when", ""), b["from_uses"], b["to"], b["to"]),
            verify="再审计，broken_links 里没有这一对")

    # 6. 高调用孤儿：description 自己能触发，但没进路由表
    for o in g["orphans"]:
        if o["uses"] >= 10:
            add("add_route", "lo", [o["id"]],
                "调用 %d 次却没有任何路由（AGENTS.md 没提、别的技能也没引用）。"
                "建议补进 AGENTS.md 的对应章节，明确什么时候用它。" % o["uses"],
                verify="orphans 里不再有它")

    # 7. 同类共现 → 跑鉴别探针
    for e in g["co_edges"]:
        if e["kind"] != "suspicious":
            continue
        add("probe_pair", "hi", [e["a"], e["b"]],
            "同类技能共现 %d 次且无声明。写一句只该触发 `%s` 的提示词，"
            "看会不会误触发 `%s`；会误触发就补排除条款或合并。"
            % (e["count"], e["a"], e["b"]),
            verify="skillcheck run 该技能，负例不误触发")

    # 8. 未登记 / 缺 capability
    unreg = [n["id"] for n in g["nodes"] if "unregistered" in n["flags"]]
    if unreg:
        add("register", "md", unreg,
            "这 %d 个技能不在 registry 里：%s。补 zh/category/capability/aliases/not_for。"
            % (len(unreg), "、".join("`%s`" % u for u in unreg)))
    nocap = [n["id"] for n in g["nodes"] if "no_capability" in n["flags"]]
    if nocap:
        add("add_capability", "md", nocap,
            "缺 capability，无法参与查重：%s。补一个能力 ID。"
            % "、".join("`%s`" % u for u in nocap))

    order = {"hi": 0, "md": 1, "lo": 2}
    items.sort(key=lambda x: (order.get(x["severity"], 3), x["id"]))
    for i, it in enumerate(items):
        it["id"] = "F%02d" % (i + 1)
        it["workspace"] = workspace_for(it["skills"])
        it["prompt"] = make_prompt(it)
    return items


# ---------------------------------------------------------------- 执行

def backup_file(path):
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(BACKUPS, os.path.basename(os.path.dirname(path)) + "-" +
                       os.path.basename(path) + "." + stamp + ".bak")
    shutil.copy2(path, dst)
    return dst


def apply_sync_not_for(item, reg, skills):
    sid = item["skills"][0]
    meta = reg.get("skills", {}).get(sid, {})
    not_for = meta.get("not_for", "").strip()
    if not not_for:
        return "跳过：registry 没有 not_for"
    path = skills[sid]["path"]
    text = read_text(path)
    m = re.search(r"^(description:\s*)(.+)$", text, re.M)
    if not m:
        return "跳过：找不到单行 description"
    line = m.group(0)
    # 多行 description 不敢动，容易破坏 YAML
    after = text[m.end():m.end() + 1]
    if after and after not in ("\n",):
        return "跳过：description 不是单行，需手工改"
    addition = " 不用于：" + not_for.rstrip("。") + "。"
    if any(k in line for k in ("不用于", "不要用于", "别用于", "Do NOT", "do not use", "not for")):
        return "跳过：已有排除条款"
    if line.rstrip().endswith('"') and '"' in line.split(":", 1)[1]:
        new_line = line.rstrip()[:-1] + addition + '"'
    else:
        new_line = line.rstrip() + addition
    backup_file(path)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text[:m.start()] + new_line + text[m.end():])
    return "已追加到 description"


def apply_archive_zero_use(item, reg, skills):
    sid = item["skills"][0]
    src = os.path.dirname(skills[sid]["path"])
    os.makedirs(ARCHIVE, exist_ok=True)
    dst = os.path.join(ARCHIVE, sid)
    if os.path.exists(dst):
        dst = dst + "-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.move(src, dst)
    return "已归档到 %s" % dst


def apply_archive_shadowed(item, reg, skills):
    sid = item["skills"][0]
    s = skills.get(sid)
    if not s:
        return "跳过：找不到技能"
    moved = []
    for sh in s["shadowed"]:
        src = os.path.dirname(sh["path"])
        if not os.path.isdir(src):
            continue
        os.makedirs(ARCHIVE, exist_ok=True)
        dst = os.path.join(ARCHIVE, "%s-%s" % (sid, sh["source"]))
        if os.path.exists(dst):
            dst = dst + "-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.move(src, dst)
        moved.append(dst)
    if not moved:
        return "跳过：没有可归档的副本"
    return "已归档 %d 份被遮蔽副本" % len(moved)


def cmd_apply(ids, g):
    reg = load_registry()
    skills, _ = load_skills()
    plan = {it["id"]: it for it in g["fix_plan"]}
    picked = [i.strip().upper() for i in ids.replace(" ", ",").split(",") if i.strip()]
    done, skipped, manual = 0, 0, []
    for pid in picked:
        it = plan.get(pid)
        if not it:
            print("[?] %s 不存在" % pid)
            continue
        if not it["auto"]:
            manual.append(it)
            continue
        if it["kind"] == "sync_not_for":
            msg = apply_sync_not_for(it, reg, skills)
        elif it["kind"] == "archive_zero_use":
            msg = apply_archive_zero_use(it, reg, skills)
        elif it["kind"] == "duplicate_install":
            msg = apply_archive_shadowed(it, reg, skills)
        else:
            msg = "跳过：这类不自动执行"
        if msg.startswith("已"):
            done += 1
            print("[OK] %s %s — %s" % (pid, it["kind"], msg))
        else:
            skipped += 1
            print("[--] %s %s — %s" % (pid, it["kind"], msg))
    if manual:
        print("\n需要 agent 动手（--apply 不做）：")
        for it in manual:
            print("  %s [%s] %s" % (it["id"], it["kind"], it["action"][:90]))
    print("\n执行 %d 项，跳过 %d 项，需人工 %d 项" % (done, skipped, len(manual)))
    return 0


def _hay(sid, meta):
    hay = [sid, meta.get("zh", ""), meta.get("capability", ""), meta.get("note", "")]
    hay += meta.get("aliases", [])
    return [h.lower() for h in hay if h]


def _bigrams(s):
    s = re.sub(r"\s+", "", s.lower())
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _matches(word, sid, meta):
    """返回命中的字段原文列表（空 = 没覆盖）。

    两个方向都算命中：查询里含已知说法（`符号积分` ⊃ 别名 `积分`），
    或已知说法含查询词（查 `转写` 命中 `课程视频转写`）。
    英文只做包含匹配——二元组会把 `docker` 和 `derivation-checker` 凑成 0.6。
    中文才用二元组兜底，且要求至少重合 2 个二元组、占比 0.75。
    """
    w = word.lower().strip()
    if not w:
        return []
    hay = _hay(sid, meta)
    hit = [h for h in hay if w in h or (len(h) >= 2 and h in w)]
    if hit:
        return hit
    if not re.search(r"[\u4e00-\u9fff]", w):
        return []
    qb = _bigrams(w)
    if not qb:
        return []
    for h in hay:
        hb = _bigrams(h)
        if not hb:
            continue
        common = len(qb & hb)
        if common >= 2 and common / len(qb) >= 0.75:
            hit.append(h)
    return hit


def _hit(word, sid, meta):
    return bool(_matches(word, sid, meta))


def cmd_gaps(words):
    """动态覆盖检查：拿任务里抽出的词，问本地有没有能力接。

    这是"词表写死"的解药——查询词来自当前任务，不是来自固定表。
    没覆盖的词记进 gaps.jsonl，攒起来能看出你反复缺什么。
    """
    reg = load_registry()
    skills, _ = load_skills()
    reg_skills = reg.get("skills", {})
    covered, missing = [], []
    for w in words:
        hits = []
        for sid, meta in reg_skills.items():
            if sid not in skills:
                continue
            why = _matches(w, sid, meta)
            if why:
                hits.append((sid, why[0]))
        if hits:
            covered.append((w, hits))
        else:
            missing.append(w)

    for w, hits in covered:
        detail = ", ".join("%s(%s)" % (sid, h[:24]) for sid, h in hits)
        print("[COVERED] %s -> %s" % (w, detail))
    for w in missing:
        print("[GAP    ] %s -> no local skill" % w)

    if missing:
        print("\nsearch: npx --yes skills find %s" % " ".join(missing))
        print("after install: skill-audit.py --learn <skill-id> \"%s\"" % missing[0])
    else:
        print("\nall covered, do not install anything")

    # 记缺口：以后能看出哪些领域反复缺
    try:
        with open(GAPS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": int(time.time() * 1000), "words": words,
                                 "covered": [w for w, _ in covered],
                                 "missing": missing}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return 0 if not missing else 1


def cmd_learn(sid, words):
    """装完把"你当时说的词"写进 aliases，词表就自动长大了。"""
    reg = load_registry()
    meta = reg.get("skills", {}).get(sid)
    if not meta:
        print("[ERR] %s not in registry; add zh/category/capability first" % sid)
        return 1
    cur = meta.get("aliases", [])
    added = []
    for w in words:
        w = w.strip()
        if w and w not in cur:
            cur.append(w)
            added.append(w)
    meta["aliases"] = cur
    with open(REGISTRY, "w", encoding="utf-8") as fh:
        json.dump(reg, fh, ensure_ascii=False, indent=2)
    print("learned: %s += %s" % (sid, ", ".join(added) if added else "(nothing new)"))
    return 0


def cmd_check_install(keyword):
    """装前查重：把模型的口径翻译成 capability/aliases 的查表。"""
    reg = load_registry()
    skills, _ = load_skills()
    kw = keyword.lower()
    hits = []
    for sid, meta in reg.get("skills", {}).items():
        if sid not in skills:
            continue
        hay = [sid, meta.get("zh", ""), meta.get("capability", ""), meta.get("note", "")]
        hay += meta.get("aliases", [])
        if any(kw in h.lower() for h in hay if h):
            hits.append((sid, meta.get("zh", ""), meta.get("capability", ""), meta.get("note", "")))
    if hits:
        print("本地已有 %d 个技能覆盖「%s」：" % (len(hits), keyword))
        for sid, zh, cap, note in hits:
            print("  %-28s %-12s capability=%-20s %s" % (sid, zh, cap, note[:40]))
        print("\n结论：不要装。已有能力覆盖，重复装会造成触发打架。")
        return 1
    print("本地没有覆盖「%s」的技能，可以搜生态：" % keyword)
    print("  npx --yes skills find %s" % keyword)
    return 0


# ---------------------------------------------------------------- 渲染

def render_md(g):
    L, a = [], None
    a = L.append
    st = g["stats"]
    a("# 技能卫生报告 · %s\n" % g["generated_at"])
    a("技能 %d 个（用户管理 %d）· 历史调用 %d 次（含直读）· 幽灵 %d · 零使用 %d · 缺排除条款 %d · "
      "未登记 %d · 疑似打架 %d · 声明耦合 %d · 重复能力 %d\n"
      % (st["skills"], st.get("managed_skills", st["skills"]), st.get("total_use", st["invocations"]),
         st["ghosts"], st["zero_use"],
         st["missing_exclusion"], st["unregistered"], st["suspicious_pairs"],
         st["workflow_edges"], st["duplicate_caps"]))
    if g.get("harnesses"):
        a("Harness：" + " · ".join(
            "%s %d 个技能 / %d 次" % (h["label"], h["skills"], h["invocations"])
            for h in g["harnesses"].values()) + "\n")

    a("\n## 1. 幽灵技能（目录已删，历史还在）\n")
    if g["ghosts"]:
        a("| 技能 | 调用 | 最后使用 | 被谁取代 |")
        a("|---|---|---|---|")
        for x in g["ghosts"]:
            a("| `%s` | %d | %s | %s |" % (x["id"], x["uses"], x["last_use"],
                                           x["replaced_by"] or "—"))
    else:
        a("无。")

    a("\n## 2. 零使用技能\n")
    zero = [n for n in g["nodes"] if "zero_use" in n["flags"]]
    if zero:
        a("| 技能 | 分类 | 建了多久 | 说明 |")
        a("|---|---|---|---|")
        for n in sorted(zero, key=lambda x: -x["age_days"]):
            a("| `%s` | %s | %.0f 天 | %s |" % (n["id"], n["category"], n["age_days"], n["note"]))
    else:
        a("无。")

    a("\n## 3. 声明式耦合（工作流依赖）\n")
    a("这是**声明**的，不是统计出来的：什么情况下 A 会去调 B。\n")
    if g["workflow_edges"]:
        a("| 上游 | 下游 | 什么时候 | 类型 |")
        a("|---|---|---|---|")
        for e in g["workflow_edges"]:
            a("| `%s` | `%s` | %s | %s |" % (e["from"], e["to"], e["when"], e["kind"]))
    else:
        a("无声明。")

    a("\n## 4. 断链（声明了但没接上）\n")
    if g["broken_links"]:
        a("| 上游 | 下游 | 上游调用 |")
        a("|---|---|---|")
        for x in g["broken_links"]:
            a("| `%s` | `%s` | %d |" % (x["from"], x["to"], x["from_uses"]))
    else:
        a("无。")

    a("\n## 5. 同会话共现\n")
    a("跨类=组合，同类=可能打架，有声明=工作流。\n")
    a("| A | B | 共现 | 判定 |")
    a("|---|---|---|---|")
    for e in g["co_edges"]:
        label = {"workflow": "工作流（已声明）", "collab": "协作（正文有引用）",
                 "suspicious": "**疑似打架**", "composition": "跨类组合",
                 "ghost_pair": "含幽灵技能"}.get(e["kind"], e["kind"])
        a("| `%s` | `%s` | %d | %s |" % (e["a"], e["b"], e["count"], label))

    a("\n## 6. 排除条款覆盖\n")
    miss = [n for n in g["nodes"] if n.get("managed", True) and not n["exclusion_desc"]]
    managed_total = len([n for n in g["nodes"] if n.get("managed", True)])
    a("%d / %d 的用户管理技能 description 没有排除条款。registry 里有 not_for 的可以 --apply 机械同步。\n"
      % (len(miss), managed_total))
    if miss:
        a("| 技能 | registry 有 not_for | 调用 |")
        a("|---|---|---|")
        for n in sorted(miss, key=lambda x: -x["total_use"]):
            a("| `%s` | %s | %d |" % (n["id"], "是" if n["not_for"] else "否", n["total_use"]))

    a("\n## 7. 使用总览\n")
    a("「调用」是走 skill 工具的次数；「直读」是直接读 SKILL.md 的次数（Codex 靠直读加载技能）——"
      "内容一样进上下文，所以零使用判定按两者之和。\n")
    a("| 技能 | 中文名 | harness | 分类 | capability | 调用 | 直读 | 最后使用 | 最近检查 |")
    a("|---|---|---|---|---|---|---|---|---|")
    for n in sorted(g["nodes"], key=lambda x: (-x["total_use"], x["id"])):
        a("| `%s` | %s | %s | %s | %s | %d | %d | %s | %s |"
          % (n["id"], n["zh"], ",".join(n.get("harnesses", [])), n["category"],
             n["capability"] or "—",
             n["uses"], n.get("reads", 0), n["last_use"], n["last_checked"]))

    a("\n## 8. 修复计划\n")
    a("编号对应 `skill-audit.py --apply F01,F03`。auto 列 ✅ 表示脚本能机械做完。\n")
    a("| # | 级别 | 技能 | 动作 | auto |")
    a("|---|---|---|---|---|")
    for it in g["fix_plan"]:
        a("| %s | %s | %s | %s | %s |"
          % (it["id"], it["severity"], "、".join("`%s`" % s for s in it["skills"]),
             it["action"], "✅" if it["auto"] else "—"))

    a("\n## 9. 覆盖缺口（`--gaps` 记录，近 60 天）\n")
    a("词表不是写死的：每次任务开工前用 `--gaps` 查一次，没覆盖的词记在这里。"
      "反复出现的词说明这个领域真的缺技能。\n")
    if g.get("gap_words"):
        a("| 词 | 出现次数 |")
        a("|---|---|")
        for w, c in g["gap_words"]:
            a("| `%s` | %d |" % (w, c))
    else:
        a("还没有记录。")
    return "\n".join(L) + "\n"


def render_plan(g):
    out = ["# 修复计划 · %s\n" % g["generated_at"],
           "共 %d 项。机械项可以直接 `--apply`；判断项需要 agent 动手。\n" % len(g["fix_plan"])]
    for it in g["fix_plan"]:
        out.append("## %s · %s · %s\n" % (it["id"], it["severity"], it["kind"]))
        out.append("技能：%s\n" % "、".join("`%s`" % s for s in it["skills"]))
        out.append("动作：%s\n" % it["action"])
        if it["verify"]:
            out.append("验证：%s\n" % it["verify"])
        out.append("自动：%s\n" % ("可以（--apply）" if it["auto"] else "否，需 agent 执行"))
        if it.get("prompt"):
            out.append("复制给 agent：\n```text\n%s\n```\n" % it["prompt"])
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", metavar="IDS")
    ap.add_argument("--check-install", metavar="KEYWORD")
    ap.add_argument("--gaps", nargs="+", metavar="WORD",
                    help="拿任务里抽出的词查本地覆盖：有就报告，没有就记缺口并给搜索命令")
    ap.add_argument("--learn", nargs=2, metavar=("SKILL_ID", "WORD"),
                    help="装完把当时用的词写进 aliases，词表自动长大")
    args = ap.parse_args()

    if args.check_install:
        return cmd_check_install(args.check_install)

    if args.gaps:
        return cmd_gaps(args.gaps)

    if args.learn:
        return cmd_learn(args.learn[0], [args.learn[1]])

    g = build()

    if args.json:
        print(json.dumps(g, ensure_ascii=False, indent=2))
        return 0

    if args.plan:
        print(render_plan(g))
        return 0

    if args.apply:
        return cmd_apply(args.apply, g)

    os.makedirs(REPORTS, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(REPORTS, "skill-audit-%s.md" % stamp), "w", encoding="utf-8") as fh:
        fh.write(render_md(g))
    with open(os.path.join(BASE, "fix-plan.md"), "w", encoding="utf-8") as fh:
        fh.write(render_plan(g))
    with open(os.path.join(BASE, "skill-graph.json"), "w", encoding="utf-8") as fh:
        json.dump(g, fh, ensure_ascii=False, indent=2)

    now_ms = int(time.time() * 1000)
    with open(CHECKLOG, "a", encoding="utf-8") as fh:
        for n in g["nodes"]:
            fh.write(json.dumps({"skill": n["id"], "time": now_ms, "type": "audit",
                                 "flags": n["flags"]}, ensure_ascii=False) + "\n")

    st = g["stats"]
    print("skills=%d invocations=%d ghosts=%d zero_use=%d no_exclusion=%d "
          "suspicious=%d workflow=%d dup_caps=%d fix_items=%d"
          % (st["skills"], st["invocations"], st["ghosts"], st["zero_use"],
             st["missing_exclusion"], st["suspicious_pairs"], st["workflow_edges"],
             st["duplicate_caps"], len(g["fix_plan"])))
    print("report:", os.path.join(REPORTS, "skill-audit-%s.md" % stamp))
    print("plan  :", os.path.join(BASE, "fix-plan.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
