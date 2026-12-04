---
name: moe-down-token-atomic-bf16-gfx942
kind: dead-end
summary: TP 版 MoE prefill Down（归约与 C 重叠）改成收尾按 token 原子累加更慢：bf16 原子每 lane 仅 4 B、指令 ×4，慢 9–66% 且结果不确定；单卡链里归约是独立 kernel、输出留 MALL 时相反
applies: gfx942 MI308X, FlyDSL, MoE 两阶段 prefill Down 的 TP 版（C 写 bf16 路由行、X 归约后 RS），A8W4（fp8 激活 × mxfp4 权重），bf16 输出；不适用于单卡链（route_sum 独立 kernel）
confidence: medium
evidence: task mega-tp-a8w4-shared lane L12（notes/L12-report.md，kernel 配对 run 20261130-045222-L12-run-aa6e，精度仿真 run 20261130-045932-L12-run-fd4d，代码 notes/L12-atom.diff）；对照 task moe-a8w4-glue M30（单卡 H<5120 原子收尾，V2 同卡 ABBA 整链 1.070×）
source: mega-tp-a8w4-shared（DeepSeek-V4.1 H5120 TP4，DP 与 AR 两种布局），2026-11-30；适用边界 2026-12-01 补
---
**场景**：TP 版 Down（C/X/Y 三类 WG，见 tp-comm-hidden-in-down-wg-specialization）里 C 把每个路由
行写成 bf16，X 再按 token 读 topk 行求和后 RS。想省掉路由行和 X 的求和：C 收尾直接原子加到
out[token]，X 只拷贝一行。

**症状 → 原因 → 解决**：
- 症状：DeepSeek TP4 的 DP / AR 各 3 个 M，kernel 级全慢：正确值版（按 MFMA 输出布局，每条原子跨
  8 行）+ X 拷贝慢 32–66%；只量指令代价的理想整行版（无转置、不清零、值错）仍慢 9–23%。
- 原因 1：没有 128-bit 的 bf16 原子（`global_atomic_pk_add_bf16` 每 lane 4 B），同样字节要 4 倍
  指令；只留 C 时 MFMA 布局的原子版慢 78–85%，同模式普通写只慢 7–10%，agent / workgroup 范围同价。
- 原因 2：整行原子要先经 LDS 转置，每条还要一次 token 的 ds_bpermute 加分支；理想整行版只留 C 仍
  慢 30–35%。
- 原因 3：X 本来与 C 重叠，X 改成只拷贝一行只省 1–6%：X 的代价主要在 RS 写出和占槽，不在求和读。
- 精度（仿真，高斯数据，TP4 M2048 形状，对 f64）：bf16 原子 rms 误差 1.44×，同输入两次 63% 元素
  不同；f32 原子误差更小、几乎可复现，但原子指令再 ×2（未计时）。
- 解决：保留路由行 + X 槽序 f32 求和（确定、各卡一致）；要减 Down 收尾改走
  moe-down-epilogue-rta-rowscale-to-reducer。
- 适用边界（12-01）：单卡 prefill 链里 route_sum 是独立 kernel、routes 出 MALL 时，同样的 bf16x2
  原子收尾整链快 5–10%（moe-a8w4-glue M30）——省的是 routes 的 HBM 写读和一次 launch；TP 版的 X
  求和本来与 C 重叠，原子只增不省（原因 3）。先看被省掉的归约在不在关键路径上，再决定试不试。
- 若再试的实现坑：首版 VGPR 262>256 掉到 1 wave/SIMD、慢 2×，因 LICM 把各行组的 bpermute 地址和
  64 位地址提出循环；bpermute 地址加 `block << 8`（硬件只用 bits 7:2）挡住提升，原子用 saddr +
  `arith.extui`（typed Int64 是符号扩展，出不了 saddr）。

**怎么验证**：DRY 只留 C，同布局比普通写与原子，看原子的增量；再做 kernel 级 rocprofv3 ABBA 配对。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
