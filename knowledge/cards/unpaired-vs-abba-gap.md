---
name: unpaired-vs-abba-gap
kind: measurement
summary: 未配对自测（不同时间 / 不同卡对比冻结基线）与 prep 的验收测量（同卡三方交替）可差约 4%：自测只看方向；性能型判 improved 要增量 ≥ max(min_improve, 2×噪声)，加轮数压不低门槛
applies: myflow（mf try 自测；mf ms prep 验收测量的 metric.min_improve、噪声门槛与 --pairs），AMD Instinct 多卡机器上的 GPU kernel 计时；性能余量 <1% 的里程碑规划
confidence: medium
evidence: myflow examples/torch-rmsnorm 任务 rms：A3 自测 4.295× vs V3 验收 4.463×（GPU0，ABBA 4 对）；task mega-tp-a8w4-roofline M2（预计 +0.64%，对 M1a 1.007× 判 no_gain，按维护型收尾，累计对基线 1.020×）
source: myflow 搭建 (2026-11)；mega-tp-a8w4-roofline，2026-11-30
---
**场景**：lane 用 `mf try` 看到小幅提升（或回退），想据此做决定；或规划预计只快 1% 左右的性能型里程碑。

**结论**（验收口径，以 myflow-bench 与 prep 为准）：
- 自测只用于判断方向；收益 <5% 或接近目标线时，以 `mf ms prep` 的验收测量（干净 worktree、同卡三方交替：冻结基线 / 上一里程碑 / 候选）为准。
- 性能型判 improved 要求增量 ≥ max(min_improve, 2×噪声)；噪声 = 基线臂逐例相对半极差的中位数，轮数加多不会让它变小（样本越多极差越大）。
  4 对 ABBA 噪声约 ±0.43% 时门槛约 0.9%，把 min_improve 降到 0.5% 也没用。
- 低于门槛的单个改动并进别的改动一起收尾（L2 的 +0.27% 并进 M2），或按维护型收尾（只要求不变慢）；不靠加 `--pairs`、不重测碰运气。

**怎么用**：规划时按真实门槛估收益；判 no_gain 的验收输出会打印 `|Δ| < max(min_improve …, 2×noise …)`，就是这次的门槛。
