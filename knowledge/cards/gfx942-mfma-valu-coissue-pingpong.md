---
name: gfx942-mfma-valu-coissue-pingpong
kind: technique
summary: gfx942 compute bound MFMA kernel：关 packed-fp32（自动生成的 v_pk 不能与 MFMA 同发），收尾 / 解码 VALU 与读 1:2–3 穿插进 MFMA；乒乓须持久化；遮盖靠同 CU 多个相位不同的 WG
applies: gfx942 MI308X, FlyDSL, FP8 MFMA 的 compute bound GEMM / MoE kernel（prefill Gate/Up / Down、shared GEMM、流式大块 Down），VALU 收尾或 FP4 解码与 MFMA 抢发射
confidence: high
evidence: task mega-tp-a8w4-trim probe4 / M18（L18 A56）；task moe-a8w4-roofline M19 LHV19 A65、M20 LIF20p A73 / LIF20h A74 / LIF20s A69、M21 LPP21（放弃）、M23 LPS23 A85 / LSD23 A87、M26 LPG26 A91 / LPD26（放弃）、M27 LSG27（放弃）；notes/CB-pdn.md、CB-sdn.md、CB-stm.md、CB-pgu.md、M26-LPG26-report.md、M26-LPD26-report.md；task mega-tp-a8w4-trim M29 probe8（notes/M29-probe-report.md ③）
source: moe-a8w4-roofline，2026-11-29（用户给的 compute bound 10 条逐条落实）
---
**场景**：MFMA 忙只有 60–78%，ATT 显示 VALU 大多不落在 MFMA 忙时、VMEM 发射被卡、或每 CU 只有 1 个 WG。

**做法**（按收益 × 把握排序）：
- 关 packed-fp32：kernel 加 target feature `-packed-fp32-ops`（写法见 aiter `gfx9_fp8/gemm2_8x1.py`）。源码没写打包时编译器也会把收尾的 f32 乘法打包成 v_pk_mul_f32，
  而 v_pk 不能与 MFMA 同发（MFMA–v_pk–MFMA 间隔约为夹 3 条标量 VALU 的 1.8 倍）。逐位相同，单独 0–6% 更快。
- 交织：`sched_group_barrier` 让每条 MFMA 后跟 2–3 条 VALU（收尾、解码），并把下一块的读穿插进本块 MFMA 流——只交织、读仍成批发出几乎无收益（0.998–1.065×）。
  prefill Down K512 / 576 0.84–0.86×、K320 0.94×；shared Down 收尾 VALU 落在 MFMA 忙时 28→89%。
- 8 wave 双组乒乓（一组算一组装）：**必须持久化**（每 CU 循环多个 tile）或保证 ≥2 CTA/CU。非持久时每 CU 只有 1 个 CTA，序言 10–12% + 收尾 2–7% 露出：
  prefill GU 反慢 4.6%、shared Down 只 0.98×；持久化后 shared Down K576 0.83–0.93×、MFMA 忙 78→90%、到 PTL 持续线。
  MoE prefill GU 持久化（每 CU 1 个 512 线程 WG，两组各跑“排序块 × N tile”项流，上一项收尾摊进下一项前 12 个计算段，跨项预取 2 个 K tile，
  内存段 VALU = 0、地址走 SGPR soffset）：GU 0.88–0.95×、MFMA 忙 69–73→80–82%，13 个大 M 例整次调用几何 0.958；残块多的小 M（1.02–1.03×）不接。
- 占用：遮盖来自同 CU 多个相位不同的 WG，不是单 WG 的 wave 数——压 VGPR 让每 CU 多放 1 个 WG 0.93–0.98×；同 WG 加 wave、换成更少更大的 WG 都更慢（1.01–1.41×）。
- 每 CU VMEM 在途 ≤48：只在 VMEM 发射停顿是第一停顿时有效（流式 R4W8 在途 71→44，0.91–0.93×）；停顿不主导时压在途反而慢 0.2–2.6%。s_setprio 单独用、加深预取都没收益。
- 乒乓的前提：若 FP4 解码已占满 VALU 发射（流式块 64 GU，每 2 步约 73 条、已在解码下限），乒乓只提高重叠率（31.6→52.9%）不提速（持久化 1.03–1.11×、大 tile 1.24–1.34×）。
  写回重的 MoE Down 也不行：乒乓把一组的写回与 LDS 读集中成段内突发，任何发射停顿经 barrier 停住另一组；共享解码要 ≥128 行同 expert，
  跨 expert 单元占 9–21%；K576 VGPR 256 已满 → prefill Down 只算整单元也仅 0.89–1.03×（4 wave 多 WG 互相遮盖更好）。
- 编译器坑：LLVM 会把无副作用的 MFMA / 解码移出各自的段，要用空 asm 钉住；同一调度区里有这种 asm 时 `sched_group_barrier` 失效，钉住的 asm 须单独成区。
- 编译器坑 2：按 `sched_group_barrier` 排出的区域 VGPR 压力超过占用档上限（4 wave 时 128）时，调度器整段回退成源顺序（调试输出 `Reverting scheduling`），穿插失效、读与解码成块落在 MFMA 后；只改一个阶段还会让 RA 多溢出。把读挪到 MFMA 中段、缩短寄存器活跃期压回上限内（prefill Gate/Up 64 行 tile：129 → 121 / 122，溢出 5 → 0，kernel 0.98×）。

**怎么验证**：ISA 数 v_pk 条数；ATT 看 MFMA 忙、VALU 落在 MFMA 忙时的比例、VMEM 发射停顿、每 CU 在途；每项单独做同卡 ABBA，逐位核对，有收益再叠加。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
- 持久化乒乓里两件事的分量（mega-tp-a8w4-trim M29，同窗两轮）：去掉计算阶段 / 内存阶段的优先级（s_setprio 3 / 0）kernel ±0.4%，看不出收益；上一项收尾不摊进头几个 K128 步、改成项末一次做完，Gate/Up 慢 17%（Qwen）/ 4%（DS）。乒乓的收益主要来自收尾摊销，不是优先级。
