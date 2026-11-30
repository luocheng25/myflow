---
name: random-topk-ties-flaky-golden
kind: pitfall
summary: 用 rand(M, E).topk(k) 造 MoE 路由时会出现完全相等的分数，topk 对并列值的返回顺序在两次调用间可以不同，交换两个槽的权重，逐位 golden 偶发失配；golden 要存 topk_ids / topk_weight 本身并复用，不要靠种子重造
applies: MoE 逐位对照 / golden 工具（任何 arch、任何 DSL）；pyhip testing 的 make_inputs 风格随机路由；大 M（M·E 越大越容易碰到并列）
confidence: high
evidence: task moe-a8w4 M0：ds_tp4_m16384 的 token 9324 槽 4/5 并列（notes/M0-report.md），tools/parity_m17.py 改为随 golden 保存并复用路由
source: moe-a8w4，2026-11-25
---
**场景**：两套实现（或同一实现前后两版）用同一种子各自生成输入，比较输出是否逐位一致。

**症状 → 原因 → 解决**：
- 症状：85 例里只有一个大 M 的 case 偶发不一致，差异集中在单个 token 的一行，其余逐位相同；同一边重跑也可能复现不了。
- 原因：float32 的 rand 在 M×E 个值里出现完全相等的分数并不罕见；topk 对并列值的顺序未定义，两次调用可能返回相反顺序，
  topk_ids 的两个槽互换，而权重按槽另行生成或按槽对应，于是两个 expert 的路由权重互换，输出这一行改变。
- 解决：
  - golden 同时保存 topk_ids / topk_weight，check 时直接载入，不再用种子重造；
  - 或构造无并列的路由（如每个 token 用 randperm 取前 k 个 expert），或生成后断言无并列；
  - 碰到“单行、单 case、偶发”的逐位失配，先查输入路由是否一致，再查 kernel。

**怎么验证**：`s = scores.sort(dim=-1, descending=True).values[:, :k + 1]; (s[:, 1:] == s[:, :-1]).any()` 检查前 k+1 名里
相邻是否并列（槽内并列交换权重，第 k / k+1 名并列改变选中的 expert）；或比较两次调用的 topk_ids 是否逐位相同。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
