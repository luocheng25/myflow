---
name: fork-join-cost-measure-in-layer
kind: measurement
summary: 用 rocprofv3 trace 的主队列空档或孤立探针估“旁路流 fork/join”的代价（12–15 µs）比真实层内开关配对（4–5 µs）大约 3 倍；按它立的收益预期要先在真实层里做开关配对校准
applies: gfx942 MI308X, torch 多 stream（event record / wait_stream）, MoE shared expert 旁路流；任何按 trace 空隙估收益的调研
confidence: medium
evidence: task mega-tp-a8w4-shared notes/DP3-survey.md（trace 12–15 µs、单卡探针 +14.1 µs、预计 DP +2.1–3.2%）；L6 配对与 finding（层内 4–5 µs，DP 实得约 +0.55%）
source: mega-tp-a8w4-shared，2026-11-29
notes: absolute-ok
---
**症状**：调研按 trace 估 shared 旁路流 fork+join 每次 12–15 µs，预计“shared 并进 routed kernel”让 DP 快 2–3%；
实现后层内配对只省 4–5 µs，DP 只快约 0.55%，只取到预期的四分之一。

**原因**：
- trace 里 fork 处的 event record 与 join 处的等待显示为主队列空档，但真实层里旁路流的 shared 计算与主流重叠，空档大多被盖住；
- profiler 自身让 e2e 慢 1–6%，主队列间隙也被放大；孤立探针（空的旁路工作）测的是最坏情况。

**解决**：
- 估收益前，在真实层里做“开 / 关该机制”的同进程配对（不挂 profiler），按实测差值立预期；
- 把 shared 并进 routed kernel 的代价（每多一个 shared 行块重读一遍 shared 权重）一起算进去：本任务只在每 token 1 个 shared 行块时净赚。

**怎么验证**：同进程交替多轮、取比值中位；与 trace 估计相差 >2× 时以配对为准，并回头改调研结论。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
