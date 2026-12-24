#!/usr/bin/env python
"""skill-panel — 把 skill-graph.json 渲染成单文件 HTML 面板

为什么是单文件：
  数据只在装/删技能时变，不需要常驻服务。
  生成时把 JSON 直接内联进 HTML，双击就能开，file:// 也不会撞跨域。

用法：
  python skill-panel.py            # 生成 skill-panel.html
  python skill-panel.py --open     # 生成并打开
"""
import argparse
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
GRAPH = os.path.join(BASE, "skill-graph.json")
OUT = os.path.join(BASE, "skill-panel.html")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>技能面板 · Skills</title>
<style>
  :root {
    --bg: #0e1014;
    --panel: #171a21;
    --panel2: #1e222b;
    --line: #2a2f3a;
    --text: #e6e9ef;
    --dim: #8b93a3;
    --accent: #4f8cff;
    --ok: #3ecf8e;
    --warn: #f5a524;
    --danger: #f4525f;
    --purple: #a78bfa;
    --pink: #f472b6;
    --teal: #2dd4bf;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, "Microsoft YaHei", sans-serif;
    font-size: 14px; line-height: 1.55;
  }
  header {
    padding: 22px 28px 16px; border-bottom: 1px solid var(--line);
    display: flex; align-items: flex-end; gap: 24px; flex-wrap: wrap;
  }
  h1 { margin: 0; font-size: 19px; font-weight: 600; letter-spacing: .3px; }
  .sub { color: var(--dim); font-size: 12px; margin-top: 3px; }
  .chips { display: flex; gap: 8px; flex-wrap: wrap; margin-left: auto; }
  .chip {
    background: var(--panel2); border: 1px solid var(--line); border-radius: 20px;
    padding: 3px 11px; font-size: 12px; color: var(--dim);
  }
  .chip b { color: var(--text); font-weight: 600; margin-left: 4px; }
  .chip.warn b { color: var(--warn); }
  .chip.danger b { color: var(--danger); }
  .chip.ok b { color: var(--ok); }

  /* ---- harness 筛选 ---- */
  .hbar {
    display: flex; gap: 8px; flex-wrap: wrap; align-items: center;
    padding: 11px 28px; background: var(--panel); border-bottom: 1px solid var(--line);
  }
  .hbar .hl {
    font-size: 11px; color: var(--dim); text-transform: uppercase;
    letter-spacing: 1.2px; margin-right: 4px;
  }
  .hbtn {
    display: inline-flex; align-items: center; gap: 7px; cursor: pointer;
    background: var(--panel2); border: 1px solid var(--line); color: var(--dim);
    border-radius: 20px; padding: 4px 12px; font-size: 12px; font-family: inherit;
  }
  .hbtn:hover { color: var(--text); }
  .hbtn.on { color: #fff; border-color: var(--accent); background: #1d2a44; }
  .hbtn .n { opacity: .6; }
  .hdot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
  .htag {
    font-size: 10px; line-height: 1.5; padding: 0 5px; border-radius: 4px;
    border: 1px solid; white-space: nowrap;
  }
  .card .htags { display: flex; gap: 4px; margin-left: auto; flex-wrap: wrap; justify-content: flex-end; }
  select.gsel {
    background: var(--panel); border: 1px solid var(--line); color: var(--text);
    border-radius: 7px; padding: 6px 9px; font-family: inherit; font-size: 12px;
  }

  nav {
    display: flex; gap: 2px; padding: 0 28px; border-bottom: 1px solid var(--line);
    background: var(--panel);
  }
  nav button {
    background: none; border: none; color: var(--dim); padding: 11px 16px;
    font-size: 13px; cursor: pointer; border-bottom: 2px solid transparent;
    font-family: inherit;
  }
  nav button:hover { color: var(--text); }
  nav button.on { color: var(--text); border-bottom-color: var(--accent); }

  main { padding: 24px 28px 60px; }
  .view { display: none; }
  .view.on { display: block; }

  /* ---- 能力地图 ---- */
  .toolbar { display: flex; gap: 10px; margin-bottom: 18px; flex-wrap: wrap; align-items: center; }
  input[type=search] {
    background: var(--panel); border: 1px solid var(--line); color: var(--text);
    border-radius: 7px; padding: 7px 12px; width: 240px; font-family: inherit; font-size: 13px;
    outline: none;
  }
  input[type=search]:focus { border-color: var(--accent); }
  .catbar { display: flex; gap: 6px; flex-wrap: wrap; }
  .catbtn {
    background: var(--panel); border: 1px solid var(--line); color: var(--dim);
    border-radius: 6px; padding: 5px 11px; font-size: 12px; cursor: pointer; font-family: inherit;
  }
  .catbtn.on { background: var(--accent); border-color: var(--accent); color: #fff; }
  .catbtn .n { opacity: .6; margin-left: 4px; }

  .group { margin-bottom: 26px; }
  .group h2 {
    font-size: 12px; text-transform: uppercase; letter-spacing: 1.4px;
    color: var(--dim); font-weight: 600; margin: 0 0 10px; display: flex; align-items: center; gap: 9px;
  }
  .group h2::after { content: ""; flex: 1; height: 1px; background: var(--line); }
  .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(255px, 1fr)); gap: 11px; }
  .card {
    background: var(--panel); border: 1px solid var(--line); border-radius: 9px;
    padding: 13px 14px; cursor: pointer; transition: border-color .12s, transform .12s;
    position: relative; overflow: hidden;
  }
  .card:hover { border-color: #3d4453; transform: translateY(-1px); }
  .card.sel { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .card .top { display: flex; align-items: baseline; gap: 8px; margin-bottom: 2px; }
  .card .zh { font-size: 14.5px; font-weight: 600; }
  .card .id { font-family: Consolas, "Courier New", monospace; font-size: 11px; color: var(--dim); }
  .card .note { color: var(--dim); font-size: 12px; margin: 6px 0 10px; min-height: 34px; }
  .card .foot { display: flex; align-items: center; gap: 10px; font-size: 11px; color: var(--dim); }
  .uses { font-weight: 600; color: var(--text); }
  .bar { height: 3px; background: var(--line); border-radius: 2px; overflow: hidden; flex: 1; }
  .bar i { display: block; height: 100%; background: var(--accent); }
  .flags { display: flex; gap: 4px; margin-left: auto; }
  .dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; }
  .dot.zero { background: var(--warn); }
  .dot.noex { background: #6b7280; }
  .dot.orphan { background: var(--purple); }
  .dot.unreg { background: var(--danger); }

  /* ---- 使用热力 ---- */
  .heat { max-width: 880px; }
  .hrow { display: grid; grid-template-columns: 190px 1fr 190px; gap: 12px; align-items: center; padding: 5px 0; }
  .hrow .nm { font-size: 13px; }
  .hrow .nm small { color: var(--dim); font-family: Consolas, monospace; font-size: 10.5px; display: block; }
  .htrack { height: 15px; background: var(--panel); border-radius: 3px; overflow: hidden; }
  .hfill { height: 100%; border-radius: 3px; transition: width .5s ease; }
  .hrow .meta { font-size: 11px; color: var(--dim); text-align: right; font-variant-numeric: tabular-nums; }
  .axis { display: flex; justify-content: space-between; font-size: 10.5px; color: var(--dim); margin: 6px 0 0 202px; }

  /* ---- 耦合图 ---- */
  .graphbox { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
  .side { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; align-items: start; }
  .legend { font-size: 12px; background: var(--panel); border: 1px solid var(--line); border-radius: 9px; padding: 14px; }
  .legend h3 { font-size: 11px; text-transform: uppercase; letter-spacing: 1.2px; color: var(--dim); margin: 0 0 9px; }
  .legend .row { display: flex; align-items: center; gap: 8px; margin-bottom: 7px; color: var(--dim); }
  .legend .sw { width: 22px; height: 0; border-top-width: 2px; border-top-style: solid; }
  #detail { background: var(--panel); border: 1px solid var(--line); border-radius: 9px; padding: 14px; margin-top: 16px; font-size: 12.5px; min-height: 110px; }
  #detail .dh { font-size: 15px; font-weight: 600; margin-bottom: 3px; }
  #detail .di { font-family: Consolas, monospace; font-size: 11px; color: var(--dim); margin-bottom: 10px; }
  #detail dl { margin: 0; display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; }
  #detail dt { color: var(--dim); }
  #detail dd { margin: 0; }
  #detail .edges { margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); }
  #detail .edges div { margin-bottom: 4px; color: var(--dim); }
  #detail .edges b { color: var(--text); font-weight: 500; }

  /* ---- 卫生 ---- */
  .health { display: grid; gap: 16px; max-width: 1000px; }
  .hcard { background: var(--panel); border: 1px solid var(--line); border-radius: 9px; overflow: hidden; }
  .hcard > h3 {
    margin: 0; padding: 11px 15px; font-size: 13px; font-weight: 600;
    background: var(--panel2); border-bottom: 1px solid var(--line);
    display: flex; align-items: center; gap: 9px;
  }
  .hcard > h3 .tag { font-size: 11px; font-weight: 400; color: var(--dim); margin-left: auto; }
  .hcard .body { padding: 6px 15px 12px; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th { text-align: left; color: var(--dim); font-weight: 500; font-size: 11.5px; padding: 7px 8px 5px 0; }
  td { padding: 6px 8px 6px 0; border-top: 1px solid #22262f; }
  td, th { white-space: nowrap; }
  td:last-child, th:last-child { white-space: normal; }
  td.mono { font-family: Consolas, monospace; font-size: 11.5px; }
  .sev { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 7px; }
  .sev.hi { background: var(--danger); }
  .sev.md { background: var(--warn); }
  .sev.lo { background: #6b7280; }
  .empty { color: var(--dim); padding: 12px 0; font-size: 12.5px; }

  /* ---- 修复清单（可勾选 → 生成命令） ---- */
  .fixwrap { max-width: 1060px; }
  .fixintro { font-size: 12.5px; color: #8b93a3; line-height: 1.7; margin: 0 0 16px; max-width: 780px; }
  .fixintro b { color: #c9d1dc; font-weight: 500; }
  .fitem { background: var(--panel); border: 1px solid var(--line); border-radius: 9px; padding: 13px 15px; margin-bottom: 10px; display: grid; grid-template-columns: 26px 1fr; gap: 4px 10px; }
  .fitem.checked { border-color: #2f4a6d; background: #141b26; }
  .fitem input { width: 15px; height: 15px; margin-top: 2px; accent-color: var(--accent); cursor: pointer; }
  .fitem .ft { font-size: 13px; line-height: 1.6; color: #dbe2ec; }
  .fitem .ft code { font-family: Consolas, monospace; font-size: 11.5px; background: #0e1014; padding: 1px 5px; border-radius: 3px; color: #9ec1ff; }
  .fitem .fm { font-size: 11.5px; color: var(--dim); margin-top: 5px; display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; }
  .fitem .fm .k { font-family: Consolas, monospace; }
  .badge { font-size: 10.5px; padding: 1px 7px; border-radius: 999px; border: 1px solid; }
  .badge.auto { color: #3ecf8e; border-color: #1f6b4a; background: #10241b; }
  .badge.manual { color: #f5a524; border-color: #6b4a12; background: #241b0e; }
  .badge.hi { color: #f4525f; border-color: #6b2029; background: #241014; }
  .badge.md { color: #f5a524; border-color: #6b4a12; background: #241b0e; }
  .badge.lo { color: #8b93a3; border-color: #333a47; background: #15181e; }
  .fixbar { position: sticky; bottom: 0; margin-top: 18px; background: #0f1218ee; backdrop-filter: blur(8px);
    border: 1px solid var(--line); border-radius: 10px; padding: 12px 15px; }
  .fixbar .cmd { font-family: Consolas, monospace; font-size: 11.5px; color: #9ec1ff; background: #0a0c10;
    border: 1px solid #22262f; border-radius: 6px; padding: 8px 10px; white-space: pre-wrap; word-break: break-all; }
  .fixbar .row { display: flex; gap: 8px; align-items: center; margin-top: 9px; flex-wrap: wrap; }
  .fixbar .hint { font-size: 11.5px; color: var(--dim); }
  .btn { font: inherit; font-size: 12px; padding: 5px 12px; border-radius: 6px; cursor: pointer;
    background: #1b2029; color: #c9d1dc; border: 1px solid #2c333f; }
  .btn:hover { background: #222935; }
  .btn.primary { background: #1d4ed8; border-color: #2563eb; color: #fff; }
  .btn.primary:hover { background: #2563eb; }
  .btn:disabled { opacity: .4; cursor: default; }
  .clean { background: var(--panel); border: 1px solid #1f6b4a; border-radius: 10px; padding: 28px; text-align: center; }
  .clean .big { font-size: 15px; color: #3ecf8e; margin-bottom: 6px; }
  .clean .sm { font-size: 12.5px; color: var(--dim); }

  .fitem .acts { display: flex; gap: 8px; margin-top: 9px; flex-wrap: wrap; align-items: center; }
  .fitem .ws { font-family: Consolas, monospace; font-size: 11px; color: #6f7a8b; }
  .fitem .ok { font-size: 11.5px; color: #3ecf8e; }
  .pblock { margin: 9px 0 0; padding: 10px 12px; background: #0a0c10; border: 1px solid #2c333f;
    border-radius: 7px; font-family: Consolas, monospace; font-size: 11.5px; line-height: 1.65;
    color: #c9d1dc; white-space: pre-wrap; word-break: break-all; max-height: 280px; overflow: auto; }

  details.raw { max-width: 1060px; margin-top: 26px; }
  details.raw > summary { cursor: pointer; font-size: 12.5px; color: #6f7a8b; padding: 9px 0; }
  details.raw > summary:hover { color: #9aa4b4; }
  details.raw .health { margin-top: 6px; }

  footer { color: #565d6b; font-size: 11px; padding: 0 28px 30px; }
</style>
</head>
<body>

<header>
  <div>
    <h1>技能面板</h1>
    <div class="sub" id="sub"></div>
  </div>
  <div class="chips" id="chips"></div>
</header>

<div class="hbar" id="hbar"></div>

<nav>
  <button data-view="fix" class="on" id="nav-fix">修复清单</button>
  <button data-view="map">能力地图</button>
  <button data-view="heat">使用热力</button>
  <button data-view="graph">耦合关系</button>
</nav>

<main>
  <section class="view on" id="v-fix">
    <div class="fixwrap" id="fix"></div>
    <details class="raw" id="rawbox">
      <summary>体检明细（幽灵 / 零使用 / 断链 / 孤儿 / 打架）—— 不用常看，出问题再展开</summary>
      <div class="health" id="health"></div>
    </details>
  </section>

  <section class="view" id="v-map">
    <div class="toolbar">
      <input type="search" id="q" placeholder="搜索技能名 / 中文名 / 说明…">
      <div class="catbar" id="catbar"></div>
      <select class="gsel" id="gsel" title="分组方式">
        <option value="category">按分类分组</option>
        <option value="source">按来源分组</option>
      </select>
    </div>
    <div id="groups"></div>
  </section>

  <section class="view" id="v-heat">
    <div class="heat" id="heat"></div>
  </section>

  <section class="view" id="v-graph">
    <div class="graphbox"><svg id="graph" width="100%" height="560"></svg></div>
    <div class="side">
      <div class="legend">
        <h3>边的含义</h3>
        <div class="row"><span class="sw" style="border-color:#a78bfa"></span>声明的工作流（会主动去调）</div>
        <div class="row"><span class="sw" style="border-color:#f5a524;border-top-style:dashed"></span>声明了但没接通</div>
        <div class="row"><span class="sw" style="border-color:#4f8cff"></span>协作（正文有引用）</div>
        <div class="row"><span class="sw" style="border-color:#3a4150;border-top-style:dashed"></span>跨类组合（碰巧一起出现）</div>
        <div class="row"><span class="sw" style="border-color:#f4525f"></span>疑似打架</div>
        <h3 style="margin-top:18px">节点大小 / 颜色</h3>
        <div class="row">圆越大 = 历史调用越多</div>
        <div id="catlegend"></div>
      </div>
      <div id="detail"><span style="color:#8b93a3">点一个节点看详情</span></div>
    </div>
  </section>

</main>

<footer id="foot"></footer>

<script>
const DATA = __DATA__;

const CATCOLOR = {
  clarify: "#4f8cff", orchestrate: "#a78bfa", writing: "#f472b6",
  document: "#2dd4bf", compute: "#f5a524", ops: "#3ecf8e",
  meta: "#94a3b8", unclassified: "#6b7280"
};

const HORDER = DATA.harness_order || Object.keys(DATA.harnesses || {});
const HMETA = DATA.harnesses || {};
const HLABEL = {}, HCOLOR = {};
HORDER.forEach(h => {
  HLABEL[h] = (HMETA[h] && HMETA[h].label) || h;
  HCOLOR[h] = (HMETA[h] && HMETA[h].color) || "#8b93a3";
});
const SOURCE_LABEL = {
  config: "opencode · config", agents: "共享 · ~/.agents", codex: "Codex 用户技能",
  plugin: "Codex 插件（内置）", qwenwork: "千问办公（内置）"
};
const SOURCE_ORDER = ["config", "agents", "codex", "plugin", "qwenwork"];

let activeHarness = null, groupBy = "category";
function visNode(n) { return !activeHarness || (n.harnesses || []).includes(activeHarness); }
function totalUse(n) { return n.total_use != null ? n.total_use : (n.uses + (n.reads || 0)); }
function harnessTags(n) {
  return (n.harnesses || []).map(h =>
    `<span class="htag" style="color:${HCOLOR[h] || "#8b93a3"};border-color:${HCOLOR[h] || "#8b93a3"}66">${HLABEL[h] || h}</span>`).join("");
}

const maxUses = Math.max(1, ...DATA.nodes.map(totalUse));
const byId = {};
DATA.nodes.forEach(n => byId[n.id] = n);

function catName(c) { return (DATA.categories && DATA.categories[c]) || c; }

/* ---------- header ---------- */
const USAGE_SHORT = { opencode: "opencode.db", codex: "Codex sessions", qwenwork: "千问办公 agents.db" };
const srcs = HORDER.filter(h => HMETA[h] && HMETA[h].usage_available)
  .map(h => USAGE_SHORT[h] || h);
document.getElementById("sub").textContent =
  "生成于 " + DATA.generated_at + " · " + DATA.stats.skills + " 个技能 / " +
  HORDER.length + " 个 harness · 数据源：SKILL.md + " + srcs.join(" + ") + " + skill-registry.json";
const st = DATA.stats;
document.getElementById("chips").innerHTML = [
  ["技能", st.skills, ""],
  ["历史调用", st.total_use != null ? st.total_use : st.invocations, ""],
  ["待修项", (DATA.fix_plan || []).length, (DATA.fix_plan || []).length ? "warn" : "ok"],
  ["幽灵", st.ghosts, st.ghosts ? "warn" : "ok"],
  ["零使用", st.zero_use, st.zero_use ? "warn" : "ok"],
  ["疑似打架", st.suspicious_pairs, st.suspicious_pairs ? "danger" : "ok"],
].map(([k, v, cls]) => `<span class="chip ${cls}">${k}<b>${v}</b></span>`).join("");
document.getElementById("foot").textContent =
  "由 skill-eval/skill-panel.py 生成。改完技能跑一次 skill-audit.py 再跑本脚本即可刷新。";

/* ---------- harness 筛选 ---------- */
function renderHbar() {
  const total = DATA.nodes.length;
  const btn = (id, label, color, count) =>
    `<button class="hbtn ${activeHarness === id ? "on" : ""}" data-h="${id}">` +
    (color ? `<span class="hdot" style="background:${color}"></span>` : "") +
    `${label}<span class="n">${count}</span></button>`;
  let html = `<span class="hl">Harness</span>` + btn("", "全部", "", total);
  HORDER.forEach(h => {
    const cnt = DATA.nodes.filter(n => (n.harnesses || []).includes(h)).length;
    html += btn(h, HLABEL[h], HCOLOR[h], cnt);
  });
  const box = document.getElementById("hbar");
  box.innerHTML = html;
  box.querySelectorAll(".hbtn").forEach(b => b.onclick = () => {
    activeHarness = b.dataset.h || null;
    renderAll();
  });
}

/* ---------- 能力地图 ---------- */
const FLAG_LABEL = {
  zero_use: "零使用", no_exclusion_desc: "无排除条款",
  unregistered: "未登记", duplicate_name: "重名"
};
let activeCat = null, query = "";

function renderCatbar() {
  const counts = {};
  DATA.nodes.filter(visNode).forEach(n => counts[n.category] = (counts[n.category] || 0) + 1);
  const cats = Object.keys(counts).sort();
  const total = DATA.nodes.filter(visNode).length;
  document.getElementById("catbar").innerHTML =
    `<button class="catbtn ${activeCat === null ? "on" : ""}" data-cat="">全部<span class="n">${total}</span></button>` +
    cats.map(c => `<button class="catbtn ${activeCat === c ? "on" : ""}" data-cat="${c}">${catName(c)}<span class="n">${counts[c]}</span></button>`).join("");
  document.querySelectorAll(".catbtn").forEach(b => b.onclick = () => {
    activeCat = b.dataset.cat || null; renderCatbar(); renderGroups();
  });
}

function match(n) {
  if (!visNode(n)) return false;
  if (activeCat && n.category !== activeCat) return false;
  if (!query) return true;
  const q = query.toLowerCase();
  return (n.id + " " + n.zh + " " + n.note + " " + n.description).toLowerCase().includes(q);
}

function groupKey(n) { return groupBy === "source" ? (n.source || "unknown") : n.category; }
function groupName(k) { return groupBy === "source" ? (SOURCE_LABEL[k] || k) : catName(k); }

function renderGroups() {
  const vis = DATA.nodes.filter(match);
  const groups = {};
  vis.forEach(n => { const k = groupKey(n); (groups[k] = groups[k] || []).push(n); });
  const order = Object.keys(groups).sort((a, b) => {
    if (groupBy === "source") {
      const ia = SOURCE_ORDER.indexOf(a), ib = SOURCE_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    }
    return a.localeCompare(b);
  });
  if (!order.length) {
    document.getElementById("groups").innerHTML = `<div class="empty">没有匹配的技能。</div>`;
    return;
  }
  document.getElementById("groups").innerHTML = order.map(c => {
    const items = groups[c].sort((a, b) => totalUse(b) - totalUse(a));
    return `<div class="group"><h2>${groupName(c)} · ${items.length}</h2><div class="cards">` +
      items.map(n => {
        const t = totalUse(n);
        const pct = Math.round(100 * Math.sqrt(t) / Math.sqrt(maxUses));
        const dots = (n.flags || []).filter(f => FLAG_LABEL[f]).map(f =>
          `<span class="dot ${f === "zero_use" ? "zero" : f === "no_exclusion_desc" ? "noex" : f === "unregistered" ? "unreg" : "orphan"}" title="${FLAG_LABEL[f]}"></span>`).join("");
        return `<div class="card" data-id="${n.id}">
          <div class="top"><span class="zh">${n.zh}</span><span class="id">${n.id}</span><span class="htags">${harnessTags(n)}</span></div>
          <div class="note">${n.note || n.description.slice(0, 90)}</div>
          <div class="foot">
            <span class="uses">${t}</span><span>次</span>
            ${n.reads ? `<span style="color:#6f7a8b">直读 ${n.reads}</span>` : ""}
            <div class="bar"><i style="width:${pct}%"></i></div>
            <span>${n.last_use === "-" ? "未使用" : n.last_use}</span>
            <div class="flags">${dots}</div>
          </div>
        </div>`;
      }).join("") + `</div></div>`;
  }).join("");
  document.querySelectorAll(".card").forEach(el => el.onclick = () => {
    document.querySelectorAll(".card").forEach(x => x.classList.remove("sel"));
    el.classList.add("sel");
    showDetail(el.dataset.id);
    switchView("graph");
    highlight(el.dataset.id);
  });
}

document.getElementById("q").oninput = e => { query = e.target.value.trim(); renderGroups(); };
document.getElementById("gsel").onchange = e => { groupBy = e.target.value; renderGroups(); };

/* ---------- 使用热力 ---------- */
function renderHeat() {
  const sorted = DATA.nodes.filter(visNode).sort((a, b) => totalUse(b) - totalUse(a));
  const mx = Math.max(1, ...sorted.map(totalUse));
  document.getElementById("heat").innerHTML = sorted.map(n => {
    const t = totalUse(n);
    const pct = 100 * Math.sqrt(t) / Math.sqrt(mx);
    const col = CATCOLOR[n.category] || "#6b7280";
    const dim = t === 0 ? "opacity:.35" : "";
    const bh = n.by_harness || {};
    const parts = Object.keys(bh).map(h => `${HLABEL[h] || h} ${bh[h].uses + bh[h].reads}`);
    const detail = parts.length > 1 ? parts.join(" · ") : (n.reads ? `直读 ${n.reads}` : "");
    return `<div class="hrow" style="${dim}">
      <div class="nm">${n.zh}<small>${n.id}</small></div>
      <div class="htrack"><div class="hfill" style="width:${pct}%;background:${col}"></div></div>
      <div class="meta">${t} 次${detail ? " · " + detail : ""} · ${n.last_use === "-" ? "未使用" : n.last_use}</div>
    </div>`;
  }).join("") + `<div class="axis"><span>条形按 √调用次数 缩放，否则 interview-me 会压平其他所有技能</span><span>${sorted.reduce((s, n) => s + totalUse(n), 0)} 次总计</span></div>`;
}

/* ---------- 耦合图 ---------- */
let simNodes = [], simEdges = [], selected = null;
let GW = 720, GH = 560;
let _seed = 20261213;
function rnd() { _seed = (_seed * 1664525 + 1013904223) % 4294967296; return _seed / 4294967296; }

function buildGraph() {
  _seed = 20261213;   // 固定种子：每次打开布局一样，位置记得住
  const svgEl = document.getElementById("graph");
  const box = svgEl.parentElement.getBoundingClientRect();
  GW = Math.max(420, Math.round(box.width) - 2);
  const gnodes = DATA.nodes.filter(visNode);
  GH = Math.max(560, Math.min(980, 440 + gnodes.length * 9));
  svgEl.setAttribute("viewBox", `0 0 ${GW} ${GH}`);
  svgEl.setAttribute("height", GH);
  const W = GW, H = GH;
  const cats = [...new Set(gnodes.map(n => n.category))];
  simNodes = gnodes.map((n, i) => {
    const ci = cats.indexOf(n.category);
    const ang = (ci / Math.max(1, cats.length)) * Math.PI * 2;
    return {
      ...n, x: W / 2 + Math.cos(ang) * 150 + (rnd() - .5) * 40,
      y: H / 2 + Math.sin(ang) * 150 + (rnd() - .5) * 40, vx: 0, vy: 0,
      r: 5 + 8 * Math.sqrt(totalUse(n) / Math.max(1, maxUses))
    };
  });
  const idx = {}; simNodes.forEach((n, i) => idx[n.id] = i);
  simEdges = [];
  DATA.co_edges.forEach(e => {
    if (idx[e.a] === undefined || idx[e.b] === undefined) return;
    simEdges.push({ s: idx[e.a], t: idx[e.b], kind: e.kind, count: e.count });
  });
  DATA.ref_edges.forEach(e => {
    if (idx[e.from] === undefined || idx[e.to] === undefined) return;
    if (simEdges.some(x => (x.s === idx[e.from] && x.t === idx[e.to]) || (x.s === idx[e.to] && x.t === idx[e.from]))) return;
    simEdges.push({ s: idx[e.from], t: idx[e.to], kind: "collab", count: 1 });
  });
  // 声明式工作流：台账里写明的"什么时候会去调谁"。这是真正的耦合，
  // 不能只靠统计——没跑过的声明也要画出来（画成橙色虚线，一眼看出没接通）。
  const brokenSet = new Set((DATA.broken_links || []).map(b => b.from + ">" + b.to));
  DATA.workflow_edges.forEach(e => {
    if (idx[e.from] === undefined || idx[e.to] === undefined) return;
    const isBroken = brokenSet.has(e.from + ">" + e.to);
    const hit = simEdges.find(x =>
      (x.s === idx[e.from] && x.t === idx[e.to]) || (x.s === idx[e.to] && x.t === idx[e.from]));
    if (hit) {
      if (hit.kind !== "suspicious") hit.kind = isBroken ? "broken" : "workflow";
      hit.when = e.when; hit.wkind = e.kind;
      return;
    }
    simEdges.push({ s: idx[e.from], t: idx[e.to], kind: isBroken ? "broken" : "workflow",
                    count: 1, when: e.when, wkind: e.kind });
  });

  const iters = simNodes.length > 45 ? 260 : 420;
  for (let it = 0; it < iters; it++) {
    // 斥力
    for (let i = 0; i < simNodes.length; i++) {
      for (let j = i + 1; j < simNodes.length; j++) {
        const a = simNodes[i], b = simNodes[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let d2 = dx * dx + dy * dy || 1;
        const f = 9800 / d2;
        const d = Math.sqrt(d2);
        const ux = dx / d, uy = dy / d;
        a.vx -= ux * f; a.vy -= uy * f;
        b.vx += ux * f; b.vy += uy * f;
      }
    }
    // 弹簧
    simEdges.forEach(e => {
      const a = simNodes[e.s], b = simNodes[e.t];
      const dx = b.x - a.x, dy = b.y - a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const rest = 135;
      const f = (d - rest) * 0.012;
      const ux = dx / d, uy = dy / d;
      a.vx += ux * f; a.vy += uy * f;
      b.vx -= ux * f; b.vy -= uy * f;
    });
    // 向心 + 阻尼
    simNodes.forEach(n => {
      n.vx += (W / 2 - n.x) * 0.004;
      n.vy += (H / 2 - n.y) * 0.004;
      n.vx *= 0.82; n.vy *= 0.82;
      n.x += n.vx; n.y += n.vy;
      n.x = Math.max(46, Math.min(W - 46, n.x));
      n.y = Math.max(30, Math.min(H - 30, n.y));
    });
  }
  drawGraph();
}

function ovArea(a, b) {
  const w = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
  const h = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
  return (w > 0 && h > 0) ? w * h : 0;
}

/* 标签避让：每个标签试右/左/上/下四个方位，挑与已放标签和节点重叠最小的。
   17 个节点不需要真正的碰撞求解，贪心够用。 */
function placeLabels(W, H) {
  const boxes = [], out = {};
  const order = [...simNodes].sort((a, b) => b.r - a.r);
  const LH = 13;
  order.forEach(n => {
    const w = String(n.zh).length * 11.5 + 6;
    const cands = [
      { ax: "start", x: n.x + n.r + 7, y: n.y },
      { ax: "end", x: n.x - n.r - 7, y: n.y },
      { ax: "middle", x: n.x, y: n.y - n.r - 13 },
      { ax: "middle", x: n.x, y: n.y + n.r + 14 },
    ];
    const rect = c => {
      const x0 = c.ax === "start" ? c.x : c.ax === "end" ? c.x - w : c.x - w / 2;
      return { x0, x1: x0 + w, y0: c.y - LH / 2, y1: c.y + LH / 2 };
    };
    let best = null, bestScore = Infinity;
    cands.forEach(c => {
      const r0 = rect(c);
      if (r0.x0 < 2 || r0.x1 > W - 2 || r0.y0 < 2 || r0.y1 > H - 2) return;
      let score = 0;
      boxes.forEach(b => score += ovArea(r0, b));
      simNodes.forEach(m => {
        if (m === n) return;
        score += 2 * ovArea(r0, { x0: m.x - m.r, x1: m.x + m.r, y0: m.y - m.r, y1: m.y + m.r });
      });
      if (score < bestScore) { bestScore = score; best = c; }
    });
    if (!best) best = cands[3];
    out[n.id] = best;
    boxes.push(rect(best));
  });
  return out;
}

function drawGraph() {
  const svg = document.getElementById("graph");
  const W = GW, H = GH;
  const labels = placeLabels(W, H);
  let s = "";
  simEdges.forEach(e => {
    const a = simNodes[e.s], b = simNodes[e.t];
    let stroke = "#3a4150", dash = "5 5", w = 1.2, op = .7;
    if (e.kind === "collab") { stroke = "#4f8cff"; dash = ""; w = 1.2 + Math.min(3, Math.log2(1 + e.count) * .7); op = .85; }
    if (e.kind === "workflow") { stroke = "#a78bfa"; dash = ""; w = 2; op = .9; }
    if (e.kind === "broken") { stroke = "#f5a524"; dash = "4 4"; w = 1.8; op = .95; }
    if (e.kind === "suspicious") { stroke = "#f4525f"; dash = ""; w = 2.2; op = 1; }
    const active = selected && (a.id === selected || b.id === selected);
    s += `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${stroke}"
      stroke-width="${active ? w + 1.2 : w}" stroke-dasharray="${dash}"
      opacity="${active ? 1 : (selected ? .12 : op)}"/>`;
  });
  simNodes.forEach(n => {
    const col = CATCOLOR[n.category] || "#6b7280";
    const active = selected === n.id;
    const faded = selected && !active &&
      !simEdges.some(e => (simNodes[e.s].id === selected && simNodes[e.t].id === n.id) ||
                          (simNodes[e.t].id === selected && simNodes[e.s].id === n.id));
    // 标签位置由 placeLabels 统一算好（四方位避让）
    const lb = labels[n.id];
    const lx = lb.x, ly = lb.y, anchor = lb.ax;
    s += `<g class="gnode" data-id="${n.id}" style="cursor:pointer" opacity="${faded ? .25 : 1}">
      <circle cx="${n.x}" cy="${n.y}" r="${n.r}" fill="${col}" fill-opacity=".22"
        stroke="${col}" stroke-width="${active ? 2.4 : 1.4}"/>
      <text x="${lx}" y="${ly}" text-anchor="${anchor}" dominant-baseline="middle"
        font-size="10.5" fill="${active ? "#e6e9ef" : "#98a1b2"}"
        stroke="#0e1014" stroke-width="3" paint-order="stroke">${n.zh}</text>
    </g>`;
  });
  svg.innerHTML = s;
  svg.querySelectorAll(".gnode").forEach(g => g.onclick = () => {
    selected = g.dataset.id;
    showDetail(selected); drawGraph();
  });
}

function highlight(id) { selected = id; drawGraph(); }

function showDetail(id) {
  const n = byId[id];
  if (!n) return;
  const rel = DATA.co_edges.filter(e => e.a === id || e.b === id);
  const wf = (DATA.workflow_edges || []).filter(e => e.from === id || e.to === id);
  const broken = DATA.broken_links.filter(e => e.from === id || e.to === id);
  const flags = (n.flags || []).map(f => FLAG_LABEL[f] || f);
  const KINDW = { invoke: "主动调用", reference: "参考", handoff: "交接" };
  const bh = n.by_harness || {};
  const bhHtml = Object.keys(bh).map(h =>
    `<span class="htag" style="color:${HCOLOR[h] || "#8b93a3"};border-color:${HCOLOR[h] || "#8b93a3"}66">${HLABEL[h] || h}</span> ` +
    `${bh[h].uses} 调用${bh[h].reads ? ` · ${bh[h].reads} 直读` : ""}`).join("<br>");
  const srcHtml = (n.sources || []).map(s =>
    `${HLABEL[s.harness] || s.harness} · ${s.source}${s.managed ? "" : "（内置）"}`).join("<br>");
  document.getElementById("detail").innerHTML = `
    <div class="dh">${n.zh}</div>
    <div class="di">${n.id}</div>
    <dl>
      <dt>分类</dt><dd>${catName(n.category)}</dd>
      <dt>Harness</dt><dd>${(n.harnesses || []).map(h => `<span class="htag" style="color:${HCOLOR[h] || "#8b93a3"};border-color:${HCOLOR[h] || "#8b93a3"}66">${HLABEL[h] || h}</span>`).join(" ")}</dd>
      <dt>调用</dt><dd>${totalUse(n)} 次 / ${n.sessions} 个会话${n.reads ? `（其中直读 ${n.reads} 次）` : ""}${bhHtml ? `<br><span style="color:#8b93a3;font-size:11.5px">${bhHtml}</span>` : ""}</dd>
      <dt>首次</dt><dd>${n.first_use}</dd>
      <dt>最近</dt><dd>${n.last_use}${n.days_since_use != null ? `（${n.days_since_use} 天前）` : ""}</dd>
      <dt>检查</dt><dd>${n.last_checked}</dd>
      <dt>来源</dt><dd>${srcHtml || n.source}${(n.shadowed || []).length ? "（另有副本：" + n.shadowed.map(s => s.source).join("、") + "）" : ""}</dd>
      <dt>体积</dt><dd>${(n.bytes / 1024).toFixed(1)} KB</dd>
      ${n.capability ? `<dt>能力</dt><dd class="di" style="margin:0">${n.capability}</dd>` : ""}
      ${flags.length ? `<dt>标记</dt><dd>${flags.join("、")}</dd>` : ""}
    </dl>
    ${n.not_for ? `<div class="edges" style="border-top:none;padding-top:4px"><div><b>不用于</b> ${n.not_for}</div></div>` : ""}
    <div class="edges">
      ${wf.length ? "<div style='margin-bottom:6px;color:#a78bfa'>工作流耦合（声明）</div>" + wf.map(e => {
        const out = e.from === id;
        const other = out ? e.to : e.from;
        const o = byId[other] || { zh: other };
        const isBroken = broken.some(b => b.from === e.from && b.to === e.to);
        return `<div>${out ? "→ " : "← "}<b>${o.zh}</b> · ${KINDW[e.kind] || e.kind}${isBroken ? " · <span style='color:#f5a524'>未接通</span>" : ""}<br><span style="color:#8b93a3">${e.when || ""}</span></div>`;
      }).join("") : ""}
      ${rel.length ? "<div style='margin:8px 0 6px'>同会话共现</div>" + rel.map(e => {
        const other = e.a === id ? e.b : e.a;
        const o = byId[other] || { zh: other };
        const tag = e.kind === "collab" ? "协作" : e.kind === "suspicious" ? "疑似打架" : e.kind === "composition" ? "组合" : e.kind === "workflow" ? "工作流" : "共现";
        return `<div>${tag} · <b>${o.zh}</b>（${e.count} 次）</div>`;
      }).join("") : (wf.length ? "" : "<div>没有共现记录</div>")}
    </div>`;
}

function renderCatLegend() {
  const cats = [...new Set(DATA.nodes.filter(visNode).map(n => n.category))];
  document.getElementById("catlegend").innerHTML = cats.map(c =>
    `<div class="row"><span style="width:9px;height:9px;border-radius:50%;background:${CATCOLOR[c] || "#6b7280"}"></span>${catName(c)}</div>`).join("");
}

/* ---------- 卫生清单 ---------- */
function healthCard(title, sev, tag, inner, empty) {
  const body = inner || `<div class="empty">${empty}</div>`;
  return `<div class="hcard"><h3><span class="sev ${sev}"></span>${title}<span class="tag">${tag}</span></h3><div class="body">${body}</div></div>`;
}

function renderHealth() {
  const out = [];

  out.push(healthCard("Harness 覆盖：技能目录与用量来源", "lo", `${HORDER.length} 个`,
    `<table><tr><th>Harness</th><th>技能</th><th>用户管理</th><th>历史调用</th><th>用量来源</th><th>触发测试</th></tr>` +
    HORDER.map(h => {
      const m = HMETA[h] || {};
      const avail = m.usage_available ? "可用" : "不可用";
      return `<tr><td><span class="hdot" style="background:${HCOLOR[h]};margin-right:6px"></span>${HLABEL[h]}</td>
        <td>${m.skills || 0}</td><td>${m.managed_skills || 0}</td><td>${m.invocations || 0}</td>
        <td class="mono" style="font-size:11.5px">${esc(m.usage_source || "—")}<br><span style="color:#8b93a3">${avail}${m.usage_files ? ` · ${m.usage_files} 个日志` : ""}${m.usage_error ? " · " + esc(m.usage_error) : ""}</span></td>
        <td class="mono" style="font-size:11.5px">${esc(m.trigger_runner || "—")}</td></tr>`;
    }).join("") + `</table>
    <div style="color:#8b93a3;font-size:12px;padding-top:8px">只读审计只扫描目录和本地日志，不启动 harness、不消耗额度；触发测试需要真正调用 CLI。</div>`));

  const vis = DATA.nodes.filter(visNode);
  const ghosts = DATA.ghosts.filter(g => !activeHarness || (g.harnesses || []).includes(activeHarness));
  out.push(healthCard("幽灵技能：目录已删，历史还在", "lo", `${ghosts.length} 个`,
    ghosts.length ? `<table><tr><th>技能</th><th>调用</th><th>最后使用</th><th>被谁取代</th><th>备注</th></tr>` +
      ghosts.map(g => `<tr><td class="mono">${g.id}</td><td>${g.uses}</td><td>${g.last_use}</td>
        <td class="mono">${g.replaced_by || "—"}</td><td style="color:#8b93a3">${g.note || ""}</td></tr>`).join("") + `</table>` : "",
    "没有幽灵技能。"));

  const zero = vis.filter(n => (n.flags || []).includes("zero_use")).sort((a, b) => b.age_days - a.age_days);
  out.push(healthCard("零使用：装了但一次没跑过", "md", `${zero.length} 个`,
    zero.length ? `<table><tr><th>技能</th><th>分类</th><th>建了多久</th><th>说明</th></tr>` +
      zero.map(n => `<tr><td class="mono">${n.id}</td><td>${catName(n.category)}</td>
        <td>${n.age_days.toFixed(0)} 天</td><td style="color:#8b93a3">${n.note}</td></tr>`).join("") + `</table>` : "",
    "所有技能都至少用过一次。"));

  out.push(healthCard("声明了工作流但没接通", "md", `${DATA.broken_links.length} 条`,
    DATA.broken_links.length ? `<table><tr><th>上游</th><th>下游</th><th>上游调用</th><th>含义</th></tr>` +
      DATA.broken_links.map(b => `<tr><td class="mono">${b.from}</td><td class="mono">${b.to}</td>
        <td>${b.from_uses}</td><td style="color:#8b93a3">台账声明了「主动调用」，但从未真的加载过下游</td></tr>`).join("") + `</table>` : "",
    "没有断链。"));

  const managedVis = vis.filter(n => n.managed !== false);
  const miss = managedVis.filter(n => !n.exclusion_desc).sort((a, b) => totalUse(b) - totalUse(a));
  out.push(healthCard("缺排除条款：description 里没有「不用于 / Do NOT」", "md", `${miss.length} / ${managedVis.length}`,
    miss.length ? `<div style="color:#8b93a3;font-size:12px;padding:4px 0 8px">排除条款是性价比最高的编辑：一行字消解一个边界冲突，比补一段描述管用。只统计用户管理的技能（内置/插件技能不要求）。</div>
      <table><tr><th>技能</th><th>正文有排除条款</th><th>调用</th></tr>` +
      miss.map(n => `<tr><td class="mono">${n.id}</td><td>${n.exclusion_body ? "是" : "否"}</td><td>${totalUse(n)}</td></tr>`).join("") + `</table>` : "",
    "全部覆盖。"));

  const orphans = DATA.orphans.filter(o => vis.some(n => n.id === o.id));
  out.push(healthCard("孤儿技能：没被其他技能引用，AGENTS.md 也没提", "lo", `${orphans.length} 个`,
    orphans.length ? `<div style="color:#8b93a3;font-size:12px;padding:4px 0 8px">孤儿不等于坏——高调用的孤儿说明它的 description 自己就能触发，只是没写进路由表。</div>
      <table><tr><th>技能</th><th>调用</th><th>判断</th></tr>` +
      orphans.map(o => `<tr><td class="mono">${o.id}</td><td>${o.uses}</td>
        <td style="color:#8b93a3">${o.uses > 10 ? "自触发良好，可考虑补路由" : "考虑补路由或归档"}</td></tr>`).join("") + `</table>` : "",
    "没有孤儿。"));

  const sus = DATA.co_edges.filter(e => e.kind === "suspicious" &&
    (!activeHarness || (byId[e.a] && (byId[e.a].harnesses || []).includes(activeHarness))));
  out.push(healthCard("疑似打架：同类技能互相抢触发", sus.length ? "hi" : "lo", `${sus.length} 对`,
    sus.length ? `<table><tr><th>A</th><th>B</th><th>共现</th></tr>` +
      sus.map(e => `<tr><td class="mono">${e.a}</td><td class="mono">${e.b}</td><td>${e.count}</td></tr>`).join("") + `</table>
      <div style="color:#8b93a3;font-size:12px;padding-top:8px">下一步跑鉴别探针：一句提示词应该只触发 A、不触发 B。</div>` : "",
    "当前没有同类技能互相抢触发。跨类共现是正常组合，见「耦合关系」。"));

  document.getElementById("health").innerHTML = out.join("");
}

/* ---------- 修复清单：勾选 → 生成可执行命令 ---------- */
function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function mdInline(s) {
  return esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
}
const KIND_LABEL = {
  duplicate_install: "重复安装", duplicate_capability: "同能力重复",
  sync_not_for: "补排除条款", decide_not_for: "待定排除条款",
  archive_zero_use: "零使用归档", fix_broken_link: "断链未接通",
  add_route: "补路由", probe_pair: "鉴别探针",
  register: "未登记", add_capability: "缺能力 ID",
};
const SEV_LABEL = { hi: "高", md: "中", lo: "低" };

function renderFix() {
  const plan = (DATA.fix_plan || []).filter(it =>
    !activeHarness || it.skills.some(s => byId[s] && (byId[s].harnesses || []).includes(activeHarness)));
  const box = document.getElementById("fix");
  if (!plan.length) {
    box.innerHTML = `<div class="clean"><div class="big">没有待修项</div>
      <div class="sm">重复安装、排除条款、断链、幽灵、零使用都已清零。下次装完技能再跑一次审计即可。</div></div>`;
    return;
  }
  const autoCount = plan.filter(it => it.auto).length;
  const manualCount = plan.length - autoCount;
  const mix = manualCount && autoCount
    ? `，其中 <b>${autoCount}</b> 项是机械改动（脚本能直接做），<b>${manualCount}</b> 项需要 agent 判断`
    : autoCount ? "，全部是机械改动（脚本能直接做）"
                : "，都需要 agent 判断";
  let html = `<p class="fixintro">
    审计发现 <b>${plan.length}</b> 项${mix}。
    机械项：勾选后下面会拼出命令，复制到终端执行。
    判断项：点「复制给 agent 的提示词」，粘到新会话即可——工作区、原文、验证条件都在里面，agent 不用问。
    <br>改完再跑一次审计，这一项消失才算真修好。</p>`;

  plan.forEach(it => {
    html += `<div class="fitem" data-id="${it.id}">
      <input type="checkbox" value="${it.id}" data-auto="${it.auto ? 1 : 0}">
      <div>
        <div class="ft">${mdInline(it.action)}</div>
        <div class="fm">
          <span class="badge ${it.severity}">${SEV_LABEL[it.severity] || it.severity}</span>
          <span class="k">${it.id}</span>
          <span>${KIND_LABEL[it.kind] || it.kind}</span>
          <span class="k">${it.skills.map(esc).join(" · ")}</span>
          <span class="badge ${it.auto ? "auto" : "manual"}">${it.auto ? "脚本可自动" : "需 agent"}</span>
          ${it.verify ? `<span>验证：${esc(it.verify)}</span>` : ""}
        </div>
        <div class="acts">
          <button class="btn copy" data-id="${it.id}">复制给 agent 的提示词</button>
          <span class="ws">工作区：${esc(it.workspace || "")}</span>
        </div>
      </div>
    </div>`;
  });

  html += `<div class="fixbar">
    <div class="cmd" id="fixcmd"></div>
    <div class="row">
      <button class="btn primary" id="copyfix">复制命令</button>
      <button class="btn" id="pickauto">勾选全部自动项</button>
      <button class="btn" id="clearfix">清空</button>
      <span class="hint" id="fixhint"></span>
    </div>
  </div>`;
  box.innerHTML = html;

  const cmdEl = document.getElementById("fixcmd");
  const hintEl = document.getElementById("fixhint");
  const AUDIT_CMD = __AUDIT_CMD__;
  const boxes = [...box.querySelectorAll("input[type=checkbox]")];

  function update() {
    const picked = boxes.filter(b => b.checked).map(b => b.value);
    boxes.forEach(b => b.closest(".fitem").classList.toggle("checked", b.checked));
    const autoPicked = boxes.filter(b => b.checked && b.dataset.auto === "1").map(b => b.value);
    const manualPicked = picked.filter(id => !autoPicked.includes(id));
    if (!picked.length) {
      cmdEl.textContent = "# 勾选上面的项目";
      hintEl.textContent = "";
      return;
    }
    const parts = [];
    if (autoPicked.length) {
      parts.push(`${AUDIT_CMD} --apply ${autoPicked.join(",")}`);
    }
    if (manualPicked.length) {
      parts.push(`# 需 agent 处理：${manualPicked.join(", ")}`);
    }
    cmdEl.textContent = parts.join("\n");
    hintEl.textContent = `已选 ${picked.length} 项` +
      (manualPicked.length ? `，其中 ${manualPicked.length} 项要 agent 动手` : "");
  }
  boxes.forEach(b => b.addEventListener("change", update));

  box.querySelectorAll(".copy").forEach(btn => {
    btn.onclick = async () => {
      const it = plan.find(x => x.id === btn.dataset.id);
      if (!it || !it.prompt) return;
      const item = btn.closest(".fitem");
      let pre = item.querySelector(".pblock");
      if (!pre) {
        pre = document.createElement("pre");
        pre.className = "pblock";
        pre.textContent = it.prompt;
        item.querySelector(".acts").after(pre);
      }
      // 先选中：file:// 下 clipboard API 常被拒，选中后用户按 Ctrl+C 一定能复制
      const r = document.createRange();
      r.selectNodeContents(pre);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
      try {
        await navigator.clipboard.writeText(it.prompt);
        btn.textContent = "已复制，粘到新会话";
      } catch (e) {
        btn.textContent = "已选中文本，按 Ctrl+C";
      }
      setTimeout(() => { btn.textContent = "复制给 agent 的提示词"; }, 2200);
    };
  });

  document.getElementById("pickauto").onclick = () => {
    boxes.forEach(b => b.checked = b.dataset.auto === "1");
    update();
  };
  document.getElementById("clearfix").onclick = () => {
    boxes.forEach(b => b.checked = false);
    update();
  };
  document.getElementById("copyfix").onclick = async () => {
    const txt = cmdEl.textContent.split("\n").filter(l => !l.startsWith("#")).join("\n");
    if (!txt) { hintEl.textContent = "没有可复制的命令（选中的都是需 agent 项）"; return; }
    try {
      await navigator.clipboard.writeText(txt);
      hintEl.textContent = "已复制，粘到 PowerShell 执行";
    } catch (e) {
      // file:// 下 clipboard 可能被拒，退回选中文本
      const r = document.createRange(); r.selectNodeContents(cmdEl);
      const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
      hintEl.textContent = "已选中命令文本，按 Ctrl+C 复制";
    }
  };
  update();
}

/* ---------- tabs ---------- */
function switchView(v) {
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  document.querySelectorAll(".view").forEach(s => s.classList.toggle("on", s.id === "v-" + v));
  if (v === "graph" && !simNodes.length) buildGraph();
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => switchView(b.dataset.view));

/* ---------- init ---------- */
function renderAll() {
  renderHbar();
  renderCatbar(); renderGroups(); renderHeat(); renderCatLegend(); renderHealth(); renderFix();
  simNodes = []; simEdges = [];
  if (document.getElementById("v-graph").classList.contains("on")) buildGraph();
}
renderFix();
renderAll();

// 导航上的待修数量
const _nf = document.getElementById("nav-fix");
if (_nf && DATA.fix_plan && DATA.fix_plan.length) {
  _nf.textContent = `修复清单 · ${DATA.fix_plan.length}`;
}

// 图是懒建的：初始化时 #v-graph 还是 display:none，量出来的宽度是 0，
// 直接建会把整个图画成 420px 的小图。
let rt = null;
window.addEventListener("resize", () => {
  clearTimeout(rt);
  rt = setTimeout(() => { if (simNodes.length) buildGraph(); }, 200);
});
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(GRAPH):
        print("缺少 skill-graph.json，先跑 skill-audit.py")
        return 1
    with open(GRAPH, encoding="utf-8") as fh:
        g = json.load(fh)

    payload = json.dumps(g, ensure_ascii=False).replace("</", "<\\/")
    audit_py = os.path.join(BASE, "skill-audit.py")
    audit_cmd = json.dumps('& "%s" "%s"' % (sys.executable, audit_py))
    html = TEMPLATE.replace("__DATA__", payload).replace("__AUDIT_CMD__", audit_cmd)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(html)

    size = os.path.getsize(OUT)
    print("panel: %s (%.0f KB, %d skills, %d edges)"
          % (OUT, size / 1024, len(g["nodes"]), len(g["co_edges"])))
    if args.open:
        os.startfile(OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
