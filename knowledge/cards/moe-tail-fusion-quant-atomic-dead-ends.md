---
name: moe-tail-fusion-quant-atomic-dead-ends
kind: dead-end
summary: MI308X 上 MoE 链尾融合未必省：流式 GU 块尾核内 mid 量化（末个 WG 原子计数后回读）结构性更慢；prefill Down 原子收尾只在输出留在 cache 时快，进 HBM 后 routes+route_sum 更快
applies: gfx942 MI308X, FlyDSL, MoE A8W4（MXFP4 权重、FP8 激活）的流式 Gate/Up（排序块 16/32/64）与 prefill Down（gemm2，BF16 输出）；同类“GEMM 尾部融合一个全局规约 / 量化”
confidence: high
evidence: task moe-a8w4-roofline 11-28：LD1 A39（agent 范围 fence，自测 0.918×）/ A40（SC1 一致性存取、无 fence：改路径 70 例 geomean 1.049×，25 例 >1.05）、握手上限实验（量化算免费 0.97–1.08×）、ATT 块尾分解；LD2 A42（全量原子收尾 H5120 大 M 1.015–1.122×）、A43 混合（输出 <256 MiB 0.935–0.998）、ds_tp4 M16384 诊断（routes 写 / 按 token 行普通写 / 原子 = 1 : 1.18 : 1.36）；notes/M9-report.md、M9-D2-report.md
source: moe-a8w4-roofline，2026-11-28
---
**场景**：想把链上的独立小 kernel（行量化、按 token 求和）并进前一个 GEMM 的尾部，省一次发射与一次全局读写。

**症状 → 原因 → 解决**：
- 核内 mid 量化（每个排序块最后完成的 WG 经块级原子计数后回读 f32 mid、做行 amax 与量化，逐位等于行量化 kernel）：
  - 症状：逐位正确但更慢，小 M 尤甚（tp2 M64 1.19×）；就算把量化本身当作免费，只留握手，上限也只有 0.97–1.08×。
  - 原因（ATT）：块尾串行——等写回完成、原子加 + 屏障、再由**单个 WG** 回读并量化整块；而独立行量化 kernel 铺满全卡，耗时与这条串行链相当甚至更短。
    agent 范围 fence 每个 WG 都触发整 L2 写回，更糟。
  - 解决：保留独立行量化 kernel（或已有的“块内一次量化”尾部 tile）；要省发射只能走能在 WG 内完成的量化（行完全在一个 WG 内时）。
- prefill Down 原子收尾（BF16x2 原子按 token 行直接加进输出，去掉 routes 缓冲与 route_sum）：
  - 症状：输出小（<256 MiB，H5120 还要 M·topk ≤ 24576）时整链快 2–6.5%；输出大时慢 1.5–12%（H5120 大 M 最差）。
  - 原因：输出超出 MALL 后，按 token 行的分散写本身就比连续写 routes 慢约 18%，原子的读改写再加约 15%；routes + route_sum 是两次顺序流。
  - 解决：只在输出留在 cache 时用（会多出一条分派与序列，对“减少路径”的目标不划算）；流式 Down 不受此结论约束（它的非原子收尾反而更慢）。

**怎么验证**：同卡 ABBA 比“融合版 / 原链”的整链时间（官方计时口径），并按 M 分段看；先做只留握手（或只留写回方式）的上限实验，上限 >0.98 就不必实现。
