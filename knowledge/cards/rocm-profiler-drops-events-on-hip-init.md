---
name: rocm-profiler-drops-events-on-hip-init
kind: measurement
summary: ROCm 上 torch.profiler 会丢 GPU 事件（同卡另一进程初始化 HIP 时约 0.1 s 全空）：核对 launch 的用例先同步、空结果退避重测；run_perftest 计时打印 kernel_map dropped_calls 的例次作废重跑
applies: MI308X gfx942, ROCm + torch.profiler（kineto/roctracer, ProfilerActivity.CUDA），共享 GPU 上跑的“核对实际 launch 的 kernel 名”用例，以及 aiter run_perftest 等基于 profiler 的计时（含按 launch 记录映射逐 kernel 时间、打印 INFO kernel_map 的 MoE 单卡 bench）
confidence: high
evidence: task gemm-a8w4 M7 收尾 runs/20261124-172452-_ms-close-c0b0（3 次紧挨着的重测在同一毫秒内全部为空）；M7 复核压力测试（独占 0/5228 次空；同卡反复起 HIP 125/8408 次空；加固后 46163 次调用 0 次不符）；M8 复核（加重测前 14 次整套运行 3 次各挂 1 例）；task mega-tp-a8w4-roofline notes/ub-refined.md「测量风险」与 tmp/ub_single/abba/*_q_*.log、tmp/ub_single/*_q_{a,b,c}.log（14 份 × 34 例 = 476 例次，40 次 kernel_map）、notes/single-guard-report.md、tools/single_guard/README.md 与 perf.sh、events decide #110
source: gemm-a8w4 (2026-11)；mega-tp-a8w4-roofline (2026-11-30)
---
**场景**：用例用 `torch.profiler.profile(activities=[CUDA])` 抓本次调用 launch 的 kernel 名，再与分派预测逐个比对；GPU 与其他进程（mf 的并行 lane、prep 与复核跑的用例、其他任务）共用。

**症状 → 原因 → 解决**：
- 症状：偶发 `assert [] == ['<kernel>']`，同一用例单独重跑又过；越短的 kernel（只有 2 个 CTA）越容易碰上。
- 原因：另一个进程在同一张卡上初始化 HIP 时，profiler 约 0.1 s 内一个 GPU 事件都记不到，而且是连续的。紧挨着的重测（同一毫秒内重来 3 次）会全部落空。
- 解决：进入 profiler 前先 `torch.cuda.synchronize()`；结果为空才重测，按 0.05/0.1/0.2/0.4 s 退避，最多 5 次。M=0 这类本来就不 launch 的调用仍返回 []，记到的序列仍须逐个相等，不放宽比较。
- 计时同理：aiter `run_perftest` 也用 profiler，偶尔会测出不可能的低值。正式计时（bench、ABBA）要独占 GPU，正确性用例才共享。

**run_perftest 计时的变体**（mega-tp-a8w4-roofline）：
- 症状：单卡 bench 的 MF_METRIC 就是 run_perftest 那次 profile 的时间；偶发打印 `INFO kernel_map case=… dropped_calls=N`（或 `mismatch`）=
  这次 profile 丢了 / 错位了部分调用的 kernel。此时逐 kernel INFO 整体错位，tp2 / tp4 例的 MF_METRIC 也偏 −34%…+13%：
  476 个例次里 40 次出现，全部偏离、无一例外（未出现的例次 p99 偏差约 7%）；mismatch 时 tp4_m1 测成正常值的不到 1%。
- 它随实现与形状扎堆，不是均匀的离群点：40 次里 39 次在 roofline M0 树的 tp2 / tp4 M≥4096（7 轮里 3–6 轮都有，整簇偏 +10–13%），
  M29 树只有 1 次（tp4_m2 −34%）。取中位数挡不住，会系统性地偏向一臂（本例会把 M29/M0 的收益多算约 11%），只能作废。
- CUDA graph 计时的 layer 例（ds_layer_tp4）不受影响：MF_METRIC 走 graph，profile 只供 kernel_sum / INFO；m2048–8192 几乎每次都 dropped，值仍在 ±1% 内。
- 解决：守卫 / ABBA 工具把带 dropped_calls / mismatch 的 tp2 / tp4 例次作废，同槽（同卡、同树、同对）重跑 ≤3 次，仍有则记 INVALID 并失败
  （任务 tools/single_guard/perf.sh）；layer 例只计数；逐 kernel 分析只用按 kernel 名锚定的数据。与“同卡初始化 HIP”是否同源未查明。

**怎么验证**：在一个进程里循环调用被测用例上千次，另一个进程在同卡反复 `import torch; torch.cuda.init()`，统计空结果次数；加固后应为 0 次不符。
