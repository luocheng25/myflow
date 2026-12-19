---
name: eager-pacing-skews-cross-impl-timing
kind: measurement
summary: eager run_perftest 的差会被 host 下发节奏放大（同 ISA 同路径也能差 2–18%），逐 case 验收用 CUDA graph 重放（冷权重）；decode 小 M 例还会按进程落在快 / 慢两档（约 6%），先分档再比两臂
applies: MI308X gfx942，PTL Enabled VECTOR,F8；aiter run_perftest（eager / testGraph）；kernel 时延约 10–500 µs 的 MoE / GEMM（decode、流式小 M 最明显）；移植 / 换封装后与原实现逐 case 对比
confidence: high
evidence: task moe-a8w4：notes/L1-report.md（eager 4 例 >1.02，用户定以 graph 验收）；tools/cmp_m17.py 文档串；M3 graph 全量 run 20261125-114852-_task-run-a3a6（85 例 geomean 0.998、84/85 ≤1.02）对 eager run 20261125-123234-_task-run-2c71（geomean 1.017、17 例 >1.02、最大 1.18×），L3 报告 ISA 逐行相同；task moe-a8w4-roofline M29：prep run 20261130-115430-LINT29-verify3-4af9 标出 8 个 decode 小 M 例“变慢”，scratch_m29_ab3 8 轮 ABBA tp4_m1 两档 9.73–9.87 / 10.37–10.52 µs，同档两臂相同，慢档 A 8/16、B 11/16
source: moe-a8w4（pyhip M17 → aiter 移植），2026-11-25；moe-a8w4-roofline，2026-11-30
notes: absolute-ok
---
**场景**：移植或换 host 封装后，要按“逐 case ≤ 原实现 ×1.02”验收，两边 kernel 与 ISA 相同、只有 host 代码不同。

**结论 / 做法**（验收口径：graph 行，本例由用户定，冷缓存按 myflow-bench；eager 行只作诊断）：
- eager 计时下，host 下发更快的一方（本例每次调用约少 35% host 时间）让 kernel 背靠背更密，持续负载触发更多 PTL 降频（见 ptl-caps-sustained-mfma），
  同 ISA 同路径也会测出慢 2–18%，集中在 decode / 流式小 M（host 受限）；大 M prefill 两种口径一致。
- CUDA graph 重放去掉下发节奏差异，同一批 case 回到 ±1–2%。graph 按 myflow-bench 的冷缓存口径（一张图串多层冷权重，或每次重放前 flush），不要同一组权重背靠背重放；
  捕获期间 GPU 空闲，第一次计时重放的时钟状态不同：在同一 profiler 窗口里先做 ≥18 ms 预热重放（只为稳定时钟），再计时重放。
- 预先登记验收口径：graph、4 轮 ABBA、分进程、取中位数之比；先测 A–A 噪声底（小 case ±1–2.5%）；失败照实记录，不重测到通过。
  eager 数字一并报告并写明差异来源，不拿它判验收。
- 要判断差异是不是 host 节奏造成的：两边 ISA diff 为空、路径相同，且 graph 下差异消失。
- 按进程两档：decode 小 M（约 10–50 µs）在 run_perftest 下每个进程落在快档或慢档（M1 约差 6%，M 越大越小），同一份代码也如此；
  整段 bench 每臂只有 4–6 个进程时，中位差（2–6%）可能只是两臂落档比例不同，prep 会标“变慢超阈值”。
  判断：把逐次值分成两簇，比同档内两臂（相同即环境），再数各臂落在慢档的次数（Fisher 检验）；慢档还可能与进程在 ABBA 轮里的位置相关（第 3 个进程 7/8 慢），与臂无关。

**怎么验证**：同一 case 分别跑 eager 与 graph 两种口径（如 cmp_m17 drive 与 drive --graph），eager 超限而 graph ≤1.02 且 ISA 相同，即为下发节奏效应。
