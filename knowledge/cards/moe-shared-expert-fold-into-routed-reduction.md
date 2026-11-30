---
name: moe-shared-expert-fold-into-routed-reduction
kind: technique
summary: MoE 的 FP8 shared expert 别单独 split：M≤4 当作最后一路并进 decode kernel，M>4 复用 routed 的量化 x 并把结果写进 routed 最后一次规约；整层全档不慢于 split
applies: gfx942 MI308X, FlyDSL, MoE A8W4（routed MXFP4 + shared FP8 逐通道，逐 token 激活量化），BF16 进出；DeepSeek-V4.1 主干 / MTP、TP4 / TP8
confidence: high
evidence: task moe-a8w4-shared M2（V 对 split 基线 1.175×）、M3（对 M2 1.092×）、M6 V29/V30（整层 73 例 ÷融合 FP8 ≤0.975、÷split ≤0.996）；aiter 分支 luocheng/moe-a8w4-shared，入口文档 gfx9_fp8/README.md；moe-a8w4-roofline M16 LJ16 A57（join 后移，同卡 ABBA 7 例几何 1.067×，notes/M16-LJ16-report.md）
source: moe-a8w4-shared，2026-11-26
notes: absolute-ok
---
**场景**：routed 用 A8W4，shared expert 是 FP8 逐通道（官方 32×32 块 scale 在 prepare 时折成每行 2 的幂 scale）。
ATOM 式 split 每层多 7 个 kernel（量化、两次 GEMM、clamp+SiLU、中间量化、补零、down），侧流 join 还晚约 10 µs，整层比融合 FP8 慢。

**做法**：
- 接口沿用 E385/K7：shared 是最后一个 expert id（= routed 数），放在 topk 最后一列、权重 1；首列 id < 0 的整行连 shared 一起屏蔽。
- M ≤ 4（decode）：混合融合。shared 当每个 token 的最后一路，进同一对 Gate/Up、Down decode kernel，按 expert id 选 MXFP4 解包或 FP8 直读。
  shared 拆两个 WG；量化用每行倒数 + 一次 FMA 修正，FP8 字节与 IEEE 除法逐位相同。
- M > 4：折叠，shared 链复用 routed 路已量化的 x。
  - 计算：两次 FP8 GEMM（aiter FlyDSL preshuffle）+ 一个 mid kernel（clamp+SiLU+量化）。
  - 结果并进 routed 最后一次规约：decode 槽对 Down 尾部读回 out；流式 / prefill 写进 routes 的预留行，由 route_sum / sorted_sum 多加一列；TP8 原子 Down 先写 out。
  - 去掉最后的相加与 routed 列拷贝；M ≤ 1024 放侧流。
- 交界按同进程 graph 配对实测定：主干 TP4 的 M4 走折叠；prefill 从 M > 1024 折叠（M1025–2047 走 split 时比 split 参照慢 4–16%）。

**坑**：
- preshuffle GEMM 的 4 wave tile (16,64,128) 在侧流并发下 LDS 竞争、结果不确定：M ≤ 48 改用 (16,32,128)。
- 它只接受 M ≤ 65536 行，更大的 M 退回 split。
- 侧流 shared 链越过 routed 中段（流式 M≥512 时 25–67 µs）不能靠“输出先清零、shared Down 原子加、join 挪到 routed Down 之后”藏掉：
  那段 GPU 本已被 routed kernel 占满，挪后是零和（routed Down 被挤慢），原子收尾还与它抢 CU；上限原型 0.987–1.004，完整实现整层慢 0.4–14%。
  每条跨流边固定约 5 µs，只有少一条边（串行，或把 shared 并进 routed kernel）才省得下。

**怎么验证**：bench 里同一进程、CUDA graph 重放墙钟，同时测融合 FP8（E+1/K+1）与 split 参照，逐例看 ÷融合 FP8 与 ÷split。用例逐档对 FP32 参考判分（含屏蔽、graph 重放、原地输出）。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
