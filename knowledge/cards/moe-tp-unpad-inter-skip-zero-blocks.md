---
name: moe-tp-unpad-inter-skip-zero-blocks
kind: technique
summary: TP 切片后 I 非 64 倍数（Qwen TP4 I160→192）时，带宽受限的 decode / stream 档跳过补零的 16 行块与 32-K 尾段即快 3–10%；融合量化 GU 与 prefill 档去补零无益
applies: gfx942 MI308X, FlyDSL, MoE A8W4（FP8 × MXFP4）Gate/Up 与 Down，TP 切片的 per-rank inter_dim
confidence: high
evidence: task mega-tp-a8w4-shared L9 A38/A39（3d6dedc27），同进程配对 run f119 / L9-stream-pair；集成后 int7 run 54a0；M3 复核 V7
source: mega-tp-a8w4-shared，2026-11-29
---
**场景**：权重准备按 64-K 块把 I 补零（`inter_padded`），kernel 照补零后的形状读、算。I=576 / 320 不受影响，I=160 浪费 1/6。
前一任务 cpk 报告已看到“补零使 tp4 GateUp 慢 9–11%”，但一直没人处理。

**做法**（只在 I%64≠0 时经 TP 钩子打开，其他形状 MLIR 不变）：
- GU 的 N 方向：只发真实的 16 行块（stream 轻量 GU 由 W4×3 组改 W5×2 组；decode GU 的 grid 只覆盖真实通道块），补零通道由末块写零。
- DN 的 K 方向：末 64-K 步只读、只算真实的 32-K（K_REAL 尾步，原子 Down、TP Down、decode_tp 共用）。
- 结果（对补零版，同进程配对）：decode m1–8 0.90–0.97×，stream m16–512 0.94–0.97×，m1024 0.976×；Qwen TP4 组几何均值 0.962×。

**不要做的**：
- 融合量化的 GU tile（bm32 / bm64）去补零：1.04–1.13× 更慢（5 wave 中两波落同一 SIMD）；bm32 档改为“轻量 GU + 单独行量化”才赚 1–3%。
- prefill GU（CTA 寿命不变，估计 ≤+0.24%）与 prefill DN 尾步（同类 stream bm64 只兑现约 0.8%）。

**怎么验证**：开关前后 decode 档逐位一致（GU 补零通道写零）；stream 档比容差；tp4 输出不再与补零版逐位相同但各卡之间逐位一致。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
