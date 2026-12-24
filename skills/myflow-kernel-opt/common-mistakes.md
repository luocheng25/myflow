# kernel 优化的常见错误与防法（mynotebook 验证 12-21，从 chat 归纳）

agent 在 kernel 优化里反复犯、被用户纠正过的错，每条附例子与出处。
- **实现者**（skill `myflow-lane`）：改完、上 GPU 前按第 1 节核对；报收益、下结论、说「到顶」前按第 2 节自查。实现者写卡片时（中间里程碑、小任务的唯一里程碑）自检清单包括这两节。
- **复核**（skill `myflow-review`，派了独立复核的最后一个里程碑）：按两节逐条查实现报告、提交卡片与收线验收的结果；查到的写进卡片「已知问题」，并放在结果最前面交编排者。
- **编排者**：汇报、计划卡与报告里的结论同样按第 2 节查。

出处：`chat_<日期>_<会话>#<轮次>`、`myflow_<日期>_<会话>#<轮次>` 是 mynotebook 上 chat 记录的会话与轮次，在 flow-kit-mynotebook.tar.gz 里
（`flow-kit/results/mynotebook/chat_prompts_out/<会话>.prompts.md` 的标题）；moe_8x1.md 是那台机器上 agent 的工作记忆，在同一包的 `flow-kit/results/mynotebook/` 下。

## 1. 改完、上 GPU 前：一次只改一处，先看最终 ISA

- 一次只改一处；改完先看最终 ISA（编译产物），核对：
  - wait 计数：`s_waitcnt` 的 vmcnt / lgkmcnt 是否是设计的值，循环里有没有多出 vmcnt(0)；
  - 指令顺序：访存是否按设计提前发出（如在 s_barrier 之前）、MFMA 与 VALU 是否交织；
  - VGPR / LDS 有没有跨过 occupancy 台阶（每 SIMD 的 wave 数变少）；
  - 有没有 spill；compute bound kernel 里有没有 `v_pk_*`。
- 不对就不上 GPU。例：ping / pong 放在同一数组里，编译器插了 vmcnt(0)（chat_260901_85ab61d5#66、#69、#70）。
- 比较两版 ISA 时 shape 和 TOPK 要相同：TOPK4 的正确性产物与 TOPK8 的性能产物，地址指令本来就不同（moe_8x1.md）。
- 设了 `commands.resources` 时，`mf try` 会在出现 spill、waves 变少、vpk、循环内 vmcnt(0) 时告警（skill `myflow-bench`）；告警不判失败，但要在实现报告里说明。

## 2. 常见错误

| # | 错 | 例子 | 防法 |
|---|---|---|---|
| 1 | 把测量差当成代码收益 | 「gateup 提升 14–25%」，两版 ISA 的 SHA 完全相同；实际是测试入口从 BN128 改成 BN256，加上跨进程的频率双峰（chat_260811_0ec7d963#72） | 同进程配对；报收益前先确认 ISA 或源码真的变了。mf 把路径指纹没变却测出差异的 case 标「测量问题」，不算收益 |
| 2 | 少轮次的「达标」 | 宣称 +10.12%，复现只剩 +0.05% 和 +3.76%（chat_260911_3fdc93ea#28、#33、#43） | 约 24 轮配对，报 IQR；配对比值的 IQR 跨过 1 记「持平」（`mf ab` 与验收测量都这样判） |
| 3 | 校验没覆盖被计时的调用 | 计时用了没 shuffle 的权重，只查了预热输出（chat_260904_e117b73a#245）；精度检查跑在 control 上（chat_260726_08168050#76） | 校验被计时的那次输出（数字可疑时查，skill `myflow-perf-anomaly`） |
| 4 | 基线被测试脚本拉低 | guard 让 Y 偏移 128 B，234 → 217 T（chat_260914_b462f5e9#124） | 与历史验证过的数字核对；性能测试和正确性检查分开 |
| 5 | 没对照就归因 | 归给编译器、LDS 翻倍、AGPR，对照后都不成立（chat_260702_b51b2f70#57，chat_260623_a2ab932d#183，chat_260726_08168050#59） | 先做单因素对照：屏蔽读写指令、只跑访存、只用 XCD0、固定 LDS 大小（chat_260914_b462f5e9#99，chat_260623_a2ab932d#183）；或对照更快的实现，逐项比 ISA 里 ds_write、VALU、waitcnt 的条数（chat_260623_a2ab932d#161、chat_260702_b51b2f70#57）；再下结论 |
| 6 | 统计口径错 | 把原始 stall 当损失（40 cycle，实际 4）；把逻辑字节当 HBM 字节；拿单点带宽比稳态斜率（chat_260904_e117b73a#54，chat_260914_b462f5e9#105，chat_261008_e9e80dba#23） | 物理 SIMD 账本：ATT 按物理 SIMD 合并 16-cycle 槽，只算常驻 wave 的空洞，不把各 wave 的原始 stall 相加，把模型与实测的差逐项闭合（chat_260811_0ec7d963#100、#104，chat_260726_08168050#28）；PMC 拿微基准对证（chat_260717_66826fab#35、chat_260811_0ec7d963#69）；按 K 或行数线性拟合，分开稳态斜率和固定开销（chat_260724_e3ea10bf#19）；先排除降频（chat_260809_3aa3c293#15） |
| 7 | 把指标变好当成变快 | VGPR 160 → 148、占用高了，242 → 227 T（chat_260702_b51b2f70#51）；Down 从 1.95 ms 降到 1.58 ms，下游 sorted_sum 却从 0.57 ms 涨到 1.25 ms（chat_260811_0ec7d963#41） | 以时延和端到端为准，kernel 快了、下游慢了不算（chat_260811_0ec7d963#41、#66）；对照 [memory-bound.md](memory-bound.md) 第 4 节 |
| 8 | 过早说到顶 | 「183 基本是天花板」，后来做到 235 T、266 T（chat_260717_66826fab#23–#53） | 没有直接证据就不放弃（用户原话：「不要直接放弃，分析原因，予以改进……除非有直接证据表明没有可能」，chat_260726_08168050#51）；到顶 = ATT 能解释离可达峰值的差距（用户 12-21：`mf note --kind att` 写预期、实测、差距去向，结论「接受」），解释不了就继续，从 compute-bound.md 与 memory-bound.md 两份清单里找思路 |
| 9 | 借别的实现达标 | 8-wave 接口实际调 4-wave kernel；实例化 OPUS 模板（chat_260901_85ab61d5#75–#77、#117–#118） | 成绩必须由目标实现本身取得：禁忌检查（`commands.forbid`）查 dispatch 选中的 kernel 都属于本任务（skill `myflow-bench`） |
| 10 | 踩 FlyDSL 的坑 | fx.copy 的 soffset 按元素算、RawPtrBufferLoad 的按字节算，弄错就 NaN；copy32 不会合并成 dwordx4（moe_8x1.md） | 改访存时对照 memory-bound.md 第 5 节 |
| 11 | 没查均衡就归因 | 单个 CU 的 ATT 两版持平，计时却慢 4.6%：1633 个块对分给 80 个 CU 是 20.4 轮，最后一轮不满就占约 2.9%（任务 moe-a8w4-roofline，notes/M21-LPP21-detail.md） | 分析差距先查每个 CU 的活是否一样多（用户 12-24）：两次测试比任务数、padding、尾块，算理论值按最忙的 CU；查法见 [memory-bound.md](memory-bound.md) 第 1 节「先查均衡」 |
