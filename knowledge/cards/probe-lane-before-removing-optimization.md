---
name: probe-lane-before-removing-optimization
kind: technique
summary: 删一个优化换代码量之前，先在不合入的探测 lane 里只改派发 / 门槛把它关掉，跑整套 bench 拿逐例代价；与真删代码后的同窗 ABBA 相差 ≤0.5%，可以先把变慢 >3% 的项一次交用户定，再动手删
applies: myflow 代码缩减 / 维护任务里“去掉边际优化”的决定（mf lane new --probe --tests）；FlyDSL gfx942 TP MoE 上验证过，做法与 kernel 种类无关
confidence: high
evidence: task mega-tp-a8w4-trim：探测 lane A6/A8–A18（只改派发）对真删的 L5/L7/L8 同窗 ABBA——自写 shared Down mtp_dp4_m8192 0.968 / 0.969×，持久化 Gate/Up ds_layer_tp4_m32768 0.932 / 0.930×，分段 + SDMA tp2_m32768 0.898 / 0.898×；用户据此批准 2 项、否决 2 项（省下两条 lane 的集成与复核）
source: mega-tp-a8w4-trim，2026-12-05
---
**场景**：计划逐项删掉若干“边际优化”，规则是逐例变慢 ≤3% 直接删、>3% 要用户批准；真删每项要一条 lane、ISA 守卫、prep 与复核，被否决就白做。

**做法**：
- 建一条只测量、永不合入的探测 lane：`mf lane new … --probe --tests "<路径表哪些行会变>"`（`--probe` 不计停滞、不计入最佳自测；`--tests` 让它能改受保护用例里的路径表，不能改 bench）。
  它占 `lanes.max_active`（默认 2，探测 lane 也算）的一个名额，测完 `mf lane set … --status done`。
- 每项一次：回到基线，只改让它“不被选中”的最小条件（门槛改成永不满足、开关改 False），使派发等于“删掉之后”的样子；更新路径表；完整 `mf try`。最后再全关一次看叠加。
- 替代路径不唯一时（如 tp_reduce 可改走融合 Down 或 sum_tp），每种替代各测一次，按 >3% 的例数挑，把推荐写进报告。
- 汇总成一张表：项、约删行数、整体几何平均、受影响例的几何平均、逐例 >3% 的 case；一次交用户批准 / 否决。
- 只把批准的项派给实现 lane；探测数字只作决策用，正式数字仍来自各里程碑 prep 的验收测量（三方交替）。

**怎么验证**：
- 探测是自测、未配对；机器漂移可达 ±2%（同一 tp2_m32 在不相干的几次里都是 0.967–0.974×），贴近 3% 的项经 `mf run` 做同窗 A/B（基线树与探测树交替）确认。
- 真删之后对同一批 case 做同窗 ABBA，与探测的比值应在 0.5% 内；差得多说明“关掉”没等价于“删掉”（例如删变体会挪动分档交叉点，见 removing-fused-variant-shifts-tier-crossover）。
