---
name: removing-fused-variant-shifts-tier-crossover
kind: pitfall
summary: 删掉一个融合 / 特化 kernel 变体时，它可能顺带抬高过分档边界（只对该变体成立的上限）；删后边界悄悄退回，bench 网格之外的一段 M 换了档、变慢 4–5%；删前列出它参与的所有阈值，删后用表外 M 做同窗 A/B
applies: 按 M 分档（decode / stream / prefill 等）的 MoE / GEMM 层；删变体、换默认 kernel 的维护改动；FlyDSL gfx942
confidence: high
evidence: task mega-tp-a8w4-trim M4→M4a：删 stream Gate/Up 收尾量化版后 Qwen TP4 流式上限 R56→R44，M2053–2611 改走 prefill；bench 100 例全不慢（对 M2 0.999×），复核读交叉点表才发现；表外同窗 A/B tp4_m2112 1.049×、m2304 1.036×（耗时比）；普通版在 R45–56 仍不慢于 prefill，TP4 单独保持 R56 后对 M2 0.983–1.002
source: mega-tp-a8w4-trim，2026-12-05
---
**场景**：删一个“边际”变体（如收尾量化版 Gate/Up），bench 上受影响的例反而更快，验收全过。

**症状 → 原因 → 解决**：
- 症状：bench 网格（2 的幂 M）全不慢；但某段非 2 的幂的 M 换了档，慢 3–5%，没有任何 case 测到。
- 原因：分档上限写成“该变体可用时取 R56，否则 R44”，上限是按变体测的交叉点；删变体等于把这段 M 推回下一档，而下一档在这段并不更快。
- 解决：
  - 删之前在分档 / 门槛代码里搜被删变体的所有引用（`if fused: rows = …` 之类），逐个判断删后该阈值该取什么；
  - 删之后对每个移动过的边界，用表外 M（边界两侧与中段）做同窗 A/B，对比上一里程碑；
  - 若剩下的变体在原区间仍更快，按层单独保留原上限（本例 TP4 保持 R56，TP2 不变）；
  - 在用例路径表加一行钉住边界（本例 tp4 2611 走 stream、2612 走 prefill）。

**怎么验证**：表外 M 的同窗 ABBA，例如 `tools/ab_bench_extra.sh <上一里程碑树> <候选树> <out> 2 tp4_m2048 tp4_m2112 tp4_m2304 tp4_m2560 tp4_m2611 tp4_m4096`（包装 bench 的 `bench_main`，允许表外 case；spawn 的 worker 会重新导入包装脚本，入口要放在 `if __name__ == "__main__":` 下）。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
