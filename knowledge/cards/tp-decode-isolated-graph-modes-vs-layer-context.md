---
name: tp-decode-isolated-graph-modes-vs-layer-context
kind: measurement
summary: 小批 TP decode 的档界与代价按多层冷权重的夹心图（attention 替身 + AR + MoE）定；孤立 graph 口径里 K（一图多次背靠背、缓存偏热）只看跨卡同步那一跳露没露，B（主机 barrier 对齐）会藏掉它，F（冲缓存单次调用）只当冷启动上界
applies: MI300X gfx942 多卡 TP（4 卡实测）；aiter / FlyDSL MoE decode 与 stream 档（bs 1–16）在 CUDA graph 里；层内有跨卡同步（H 切 Down 等各卡 mid、出口 all-reduce）的 kernel；decode 档界、两种权重排法的代价判定
confidence: medium
evidence: task mega-tp-v41-tp4 notes/P28-report.md 第 0、1、2、4 节（runs/20261213-202845-P28-run-8742、20261213-210302-P28-run-1f62、20261213-214502-P28-run-9140）、notes/L65-report.md；工具 tools/p28_ctx.py（夹心图）、tools/p23_graph.py（A / K / B / F）
source: mega-tp-v41-tp4，2026-12-13
notes: absolute-ok
---
**场景**：判 decode 小批（bs 1–16）的档界或两种实现的代价，其中一方层内多一次跨卡同步（例：H 切的 Down 要等各卡推来的 mid），孤立口径之间结论相反（B 说 bs 1 持平，K 说慢 3–4%）。

**测法**（同进程各臂 ABBA 交替，多个进程）：
- 上下文 C：一张 graph 捕获 8 层，每层 = attention 替身（bf16 投影 GEMM，每层一份权重、层间冲掉 MALL）+ 与部署相同的 custom all-reduce + MoE；MoE 份额 = 该臂 − 无 MoE 臂的同轮差。
- 孤立：K = 一图 4 次调用背靠背重放（÷ 4）；B = 每次重放前主机发 barrier 对齐各卡；F = 每次重放前冲 512 MiB、单次调用。

**结论**（C 与 myflow-bench 的验收口径一致：一张图串多层冷权重；K / B / F 只作诊断）：
- 多一跳同步（w2h_only ÷ 默认，bs 1，只算 MoE）：C 1.05–1.09；K 1.025–1.044（最接近，每层少估 0.2–0.6 µs）；B 1.005–1.032（不可信）；F 1.018–1.025。
- B 不准的原因：主机发的 barrier 让各卡起点错开约 10 µs，多出的一跳藏进「等晚到的卡」里；上下文里 attention 的 AR、K 里上一次调用的出口都在 GPU 上把各卡对齐，这一跳就露出来。
- 冷缓存：decode 改走 stream 档时 bs 12 在 F 下慢 1.1%，但每层各一组权重的全冷上下文里仍快 11.5%——F（卡空闲 + 单次调用）高估冷启动，不能单独否决档界。
- 图边界：bs 2 在 K 下比对照慢约 1%（相邻两次重放的空隙多约 3 µs，摊到每次约 0.75 µs），上下文里反快 8–14%；真实 decode 一步一张图，K 的这部分开销不存在。
- 做法：以 C 为准（graph 档界 12 → 9、两种排法的 bs 1 代价都按 C 定）；K 是同一组权重背靠背重放、缓存偏热，只用来看跨卡同步那一跳有没有露出；F 只当冷启动上界。

**怎么验证**：同一对臂在同进程里交替测 C / K / B / F，比较比值的方向与大小；C 的替身规模写明依据（真实 attention 时长决定 MoE 代价在一步里的占比，替身越短占比越高）。
