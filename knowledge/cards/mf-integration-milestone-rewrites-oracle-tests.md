---
name: mf-integration-milestone-rewrites-oracle-tests
kind: pitfall
summary: 集成类里程碑要改 oracle 测试本身（新测试在冻结基线上跑不过）时，先开维护里程碑换测试走不通：首次冻结 protect 留空、测试列 allow，集成 lane 在 prep 前定稿，收尾后恢复 protect、同基线重冻，之后 lane 一律 --from M<k>
applies: myflow（mf freeze / set / lane new / ms prep / ms close），把另一分支的大改动集成进来、受保护的正确性测试也必须随之换掉的任务；性能余量 <1% 的里程碑规划
confidence: high
evidence: task mega-tp-a8w4-roofline SPEC.md 第 8 节 Q6；events decide #17/#138/#286/#447、contract.change #11–15/#325–326、freeze #24/#346、run.start #324；notes/int1-report.md「用例改动」、notes/M2-L1-brief.md「开工方式」；tools/bench_region_check.sh；/opt/myflow/myflow/cli.py（_resolve_commit/_scope_base/_oracle_map/_judge）、ms.py is_test、runner.py spread
source: mega-tp-a8w4-roofline，2026-11-30
---
**症状**：集成 roofline 单卡优化时，新的单卡测试在冻结基线（M5）代码上跑不过，TP 测试引用了 9 个已删的内部符号。
“先开 M5a 式维护里程碑、由复核换测试”走不通：收尾要在最终提交上跑冻结用例，而那个提交还是旧代码。

**原因**：mf 只让收尾复核改受保护用例（tests.paths 与 scope.protect 同时匹配才算测试），复核的改动还不能改变候选的运行时树；
protect 为空时测试算运行时，收尾复核同样不能改。

**解决**（SPEC Q6-a；另一选项“冻结前先做 bootstrap M0”只冻结一次，但集成的逐例回退要自己做 ABBA，mf 不查）：
- 首次冻结时 scope.protect 留空、两份测试列进 scope.allow；mf 照常对集成做同卡 ABBA 与逐例回退检查。
- 集成 lane 在 prep 前把测试定稿（含新逻辑缺的用例与逐条理由）；编排者审 diff：只换推导、断言强度不变、放宽逐条获准。
- 测试文件里的 bench 区此时不受 mf 保护：用脚本逐字节核对与基线相同（tools/bench_region_check.sh），每个候选都核。
- 收尾后 `mf set` 恢复 protect、移出 allow，**等它返回**再以同一基线 `mf freeze`：freeze 开头就读 task.json，
  两条并行发出时会记下旧的空 protect（本任务 freeze 的 run.start 在同一秒内先于 contract.change，那次恰因门禁失败作废重来）。
- 重冻记下的 protect 是基线的旧测试 blob。mf 的 oracle = lane 起点所派生的最新已收尾里程碑的测试，找不到就用冻结的 protect：
  之后的 lane 必须在收尾后 `--from M<k>`（收尾提交）建。从收尾前候选出发的 lane（收尾中 `--from M<k>` 也解析成候选）
  重冻后以基线旧测试为 oracle，判 oracle_modified 或正确性失败。收尾前的预开工放 `git worktree add --detach` 的 scratch 树，lane 建好后 cherry-pick。

**附带的门槛坑**：性能型判 improved 要求增量 ≥ max(min_improve, 2×噪声)。mf 的噪声 = 基线各次的相对半极差取逐例中位数，
配对加多不会让它变小（样本越多极差越大）；4 对 ABBA 噪声约 ±0.43% 时门槛约 0.9%，把 min_improve 降到 0.5% 也没用（拒绝提示把 0.5% 按整数显示成“0%”）。
规划时按真实门槛算：M2 预计 +0.64%（过了 min_improve），实测对 M1a 1.007× 仍判 no_gain。单个 <0.9% 的改动只能并进别的改动一起收尾
（L2 的 +0.27% 并进 M2），或按维护型收尾（M2 即如此，累计对基线 1.020× 达标）；不要重测碰运气。

**怎么验证**：重冻后 `freeze` 事件的 protect 非空；新 lane 的 lane.new 事件 `start` 等于收尾提交；
`git rev-parse <start>:<测试路径>` 与收尾提交相同、与冻结基线不同。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
