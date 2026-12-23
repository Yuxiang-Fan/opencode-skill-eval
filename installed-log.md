# 已装技能日志

由 `AGENTS.md` 的「🧭 能力缺口」流程维护：**自主安装**的技能在这里记一行，方便回溯"这东西怎么来的、为什么装"。

手动安装的可以不记。装完发现不合适、删掉的，也在这里补一行说明原因。

| 日期 | 技能 | 安装量 | 为什么装 | 后来怎样 |
|---|---|---|---|---|
| 2026-12-10 | `addyosmani/agent-skills@interview-me` | 84.2K | 替代手写的 `interrogate`，盘问流程更完整 | 保留，已做三处本机适配 |
| 2026-12-12 | `obra/superpowers@dispatching-parallel-agents` | 263K | 并行派活纪律的底子 | **2026-12-16 退役**：决策树、prompt ❌/✅ 对照表、6 个测试失败的真实案例已并入 `parallel-api`，目录移到 `skill-eval/archive/`。零调用（4 天 0 次），且与 `parallel-api` 同域重复。`npx skills update` 可能重装，看到忽略 |
| 2026-12-13 | `anthropics/skills@docx` | 238.2K | 探针验证时自主发现：要做带图表的 Word 报告，本地无对应技能 | 保留，官方源，含 OOXML 校验脚本 |
| 2026-12-13 | `anthropics/knowledge-work-plugins@data-visualization` | 16.6K | 探针验证时自主发现：要做交互式图表；第一次搜 `chart` 撞上 Helm/组织架构图，改用 `data-visualization` 才命中 | 保留，官方源 |
