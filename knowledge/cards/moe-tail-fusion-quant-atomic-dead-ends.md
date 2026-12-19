---
name: moe-tail-fusion-quant-atomic-dead-ends
kind: technique
summary: MoE 链尾融合看 cache 与搬运字节：H<5120、输出<384 MiB 时 Down 原子收尾快 5–10%；gateup 写 bf16、Down 序言按行量化快 2–4%（读 f32 只 0.8%，跨 WG 更慢）；Down 按 N 切列块（TP）时序言量化净亏
applies: gfx942 MI308X, FlyDSL, MoE A8W4（MXFP4 权重、FP8 激活）的流式 / prefill Gate/Up 与 prefill Down（gemm2，BF16 输出；TP 的 Down_tp 按 N 切 4–5 个列块）；同类“GEMM 尾部融合一个全局规约 / 量化”
confidence: high
notes: absolute-ok
evidence: task moe-a8w4-roofline 11-28（LD1 A39/A40、LD2 A42/A43；notes/M9-report.md、M9-D2-report.md）；task moe-a8w4-glue：M30 = L1 A11（V2 1.070×）；L2 A9 / L4 A13 / I31 A14（f32 读，V6 对 M30 1.008× no_gain）；L3 A12（64 通道组）；L5 c82f52dc6（16 通道组）、L6 A15 / M32 = I32 A19（bf16，V7/V8 1.023×/1.024×）；A/B 直接对比 runs/20261202-050209-_task-run-87da；notes/L1–L6-report.md；task mega-tp-a8w4-glue M3（notes/M3-draft-report.md、L4-report.md；S2 / S2b 侧分支 t3-s2-qa / t3-s2b，逐 WG 时间戳 tools/m3_wgtrace.py）
source: moe-a8w4-roofline 2026-11-28；moe-a8w4-glue 2026-12-01 / 12-02
---
**场景**：把链上的独立小 kernel（中间结果行量化、按 token 求和）并进前后 GEMM 的头尾，省一次发射与一次全局读写。

**做法**：
- 中间量化（gateup 写中间结果 → row_quant → FP8 Down）：gateup 收尾 RNE 写 bf16（每 lane 8 B），Down 序言读 bf16（装载减半）再按行量化（同 row_quant 算法）：
  Qwen prefill 整链 +1.4–2.9%（M32 同卡 ABBA），bench 外大 M +2.9–4.0%；相对 f32 真值 rms 与按行相同（2.380% 对 2.374%）。
- TP（Down 按 N 切列块）只取“gateup 写 bf16 + 行量化读 bf16”：行量化 −22–30%，Qwen prefill 8 例 +1.1%（同卡 ABBA，逐例 +0.6–2.0%，含 TP4 大 M 列块 2/1/1/1）；
  DS（H5120、I576，带 shared）同法 +0.4–0.5%（同卡 ABBA 逐例 1.000–1.006×，无回退），收益小但与 Qwen 同路径，按用户要求纳入。
- 有效但精度差：16 通道 = 一个 wave 在一行上持有的列，lane 内 max + 3 次跨 lane 读（ds_swizzle / ds_bpermute）求组 amax、
  中间结果按排序块分块存（组 amax 按 [routes, I/16] 零散写只 1.013×），Down 序言重量化到行网格：+3.2%，ATT 收尾完全遮盖；
  但两次舍入使相对真值 rms 为按行的 1.17×。
- 量化点一变，最大误差判分对按行参考就到 3–4%（贴 4.5% 容差）：先让参考按派发语义建模（quant-reference-models-dispatched-semantics）。
- prefill Down 原子收尾（BF16x2 原子按 token 行加进输出，prep 顺带清零，免 routes 缓冲与 route_sum）：H<5120 且输出 <384 MiB 时整链快 5–10%
  （Qwen 1.055–1.095×，MiMo 大 M 1.01–1.06×）；输出出 MALL 或 H5120 大 M 慢 1.5–12%。
  原因：省掉出 MALL 的 routes 写读与一次 launch；输出留 MALL 时原子 RMW 不出 cache；进 HBM 后分散写 +18%、RMW 再 +15%。
  要点：原子地址走 saddr（64 位 VGPR 地址被 LICM 提出循环会掉 wave，写法见 moe-down-token-atomic-bf16-gfx942）；原子无条件发（按行分支让汇合处 vmcnt 漏计）；
  padding 行加到有效行 r%P（全加到行 0 同址竞争 +37%）；上一块 store 段拆进下一块各 64-K 步与 MFMA 交织（+1.3%）；
  路由 <16384 不开；剩余瓶颈是原子 RMW 吞吐（约 1.24 TB/s）与每块 s_barrier。TP 版 Down（归约与 C 重叠）用原子反而慢，见 moe-down-token-atomic-bf16-gfx942。

**不要做的**：
- GU 块尾核内量化（末个 WG 原子计数后回读整块）：结构性更慢（tp2 M64 1.19×，量化免费也只 0.97–1.08×）；
  64 通道组跨 4 wave 经 LDS + barrier 交换 amax：GU 慢 3.5–10.9%（ATT：MFMA 忙 69.7→64.5%），整链 −0.5%。
- Down 序言读 f32 中间结果按行量化（逐位等价）：只 +0.8%，f32 每元素 4 B 落在每个 WG 序言的关键路径上。
- TP 下 Down 序言量化——每个列块各读 bf16 行、各量化一遍，或只列块 0 量化后发布 FP8、其余等标志：都与“gateup 写 bf16 → 行量化读 bf16 → FP8 Down”逐位相同，
  但 Down 慢 2–15%、整链 0.985–0.996×（Qwen TP2 5×512、TP4 4–5 块，每个 C WG 约 16 µs）：序言多一次装载 / 往返约占 Down 4%，大于省下的行量化（约 3%）；
  单卡是 1 个列块、摊在约 40 个排序块上才划算。

**怎么验证**：整链以 prep 的验收测量为准（官方口径）并按 M 分段；先做上限实验（只改写回 / 量化当免费），上限 >1.02 再实现；
中间量化的改法另报相对 f32 真值的 rms 与对现参考的最大误差。
