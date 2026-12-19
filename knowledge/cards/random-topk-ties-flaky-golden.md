---
name: random-topk-ties-flaky-golden
kind: pitfall
summary: 用 rand(M, E).topk(k) 造 MoE 路由会出现完全相等的分数，topk 对并列值的顺序两次调用间可以不同、交换两个槽的权重，逐位对照或 mf 金标偶发单行失配；造路由时去掉并列，两次调用复用同一份 topk 张量
applies: MoE 逐位对照与 mf 金标（tests.golden）的用例（任何 arch、任何 DSL）；pyhip testing 的 make_inputs 风格随机路由；大 M（M·E 越大越容易碰到并列）
confidence: high
evidence: task moe-a8w4 M0：ds_tp4_m16384 的 token 9324 槽 4/5 并列（notes/M0-report.md），tools/parity_m17.py 改为随 golden 保存并复用路由
source: moe-a8w4，2026-11-25
---
**场景**：两套实现（或同一实现前后两版）用同一种子各自生成输入，比较输出是否逐位一致；开着 mf 金标（`tests.golden`）时，每次跑用例都会重新生成路由。

**症状 → 原因 → 解决**：
- 症状：85 例里只有一个大 M 的 case 偶发不一致，差异集中在单个 token 的一行，其余逐位相同；同一边重跑也可能复现不了。
  在 mf 金标里表现为单行“数值有变化”（像是 kernel 改了数值），或用例自己的“两次调用逐位一致”断言失败。
- 原因：float32 的 rand 在 M×E 个值里出现完全相等的分数并不罕见；topk 对并列值的顺序未定义，两次调用可能返回相反顺序，
  topk_ids 的两个槽互换，而权重按槽另行生成或按槽对应，于是两个 expert 的路由权重互换，输出这一行改变。
- 解决：
  - 用例造路由时去掉并列：每个 token 用 randperm 取前 k 个 expert，或生成后断言前 k+1 名无并列；
  - 同一用例的两次调用复用同一份 topk_ids / topk_weight 张量，不各自重造；mf 金标只存输出哈希与误差、不存输入，“随 golden 保存路由”用不上；
  - 碰到“单行、单 case、偶发”的逐位失配或金标单行“数值有变化”，先查输入路由是否并列，再查 kernel。

**怎么验证**：`s = scores.sort(dim=-1, descending=True).values[:, :k + 1]; (s[:, 1:] == s[:, :-1]).any()` 检查前 k+1 名里
相邻是否并列（槽内并列交换权重，第 k / k+1 名并列改变选中的 expert）；或比较两次调用的 topk_ids 是否逐位相同。
