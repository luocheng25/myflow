---
name: mf-lane-merge-after-squashed-milestone
kind: pitfall
summary: 里程碑是压平的单提交：集成 lane 从 M<k> 或收尾中的候选出发，冲突按文件取边或三方合并；下一里程碑依赖上一收尾改过的用例时收尾后 --from M<k> 建或带 --tests，会移动分派交界的 lane 也带 --tests
applies: myflow（mf lane new --from / --merge / --tests，mf ms prep 自动合并上一收尾）；集成 lane、与收尾流水并行的 lane、带字面路径表的分派用例
confidence: high
evidence: task moe-ptpc-a8w4-r2 int9 A111（prep M17 REFUSED）→ int10（6d25c00）按文件取边；task moe-a8w4-shared L6b → L6c（V23–V28：候选自带的旧用例挂、手工并入收尾判 oracle_modified → --from M5 --merge L6@31，55d7dc2aef）；task gemm-a8w4 M3（复核钉死旧分派交界，int3 改用例判 oracle_modified，当时只能插维护里程碑 M8 去耦）
source: moe-ptpc-a8w4-r2，2026-11-24；gemm-a8w4（2026-11）；moe-a8w4-shared（2026-11）
---
**症状**：`mf ms prep M<k+1> --lane <int>` 报“既不是从 M<k> 出发的，也不是从它收尾时的候选出发的”；`mf lane new … --merge` 在代码与用例上大片冲突；
prep 自动合并上一收尾时冲突、REFUSED；或候选自带的旧用例在 verify_extra 挂住（上一复核已为它改过用例）。

**原因**：
- `_ms` 分支每个里程碑一个压平提交，与 lane 提交没有祖先关系：git 算出的合并基点退回更早的里程碑，lane 的改动在两边各一份，复核又在收尾提交上改了用例与文档，重叠处全冲突。
- prep 先在 lane 提交上用它自带的测试文件跑用例，通过后才合并上一收尾（只多文档 / 用例）；lane 的 oracle 是它起点那一版的用例，不带 `--tests` 的 lane 自己并入收尾改过的用例会判 oracle_modified。

**解决**：
1. 集成 lane 从 `--from M<k>`（收尾提交）或收尾中的候选出发（不写 `--from` 时默认如此）；起点不是这两者的后代，prep 拒绝。`--merge L` 要 L 有通过的尝试，只跑过 `--no-bench` 的写 `L@N`；集成 lane 不跑 `mf try` 就没有尝试，不能再被 `--merge`。
2. 冲突：先用 `git diff --stat <lane 真起点> <lane 头>` 与 `git diff --stat <lane 真起点> <收尾>` 看两边各改了哪些文件。不相交就逐文件取边（通常代码取 lane、文档与用例取收尾）；
   同一文件两边都改时 `git merge-file -p <收尾版> <lane 真起点版> <lane 版>`（基点用 lane 的真起点，不用 git 算的旧里程碑）。逐文件核对：合并结果对收尾的 diff 只剩 lane 的增量。
3. 下一里程碑依赖上一收尾改过的用例时，收尾后 `mf lane new <int> --from M<k> --merge <lane>@<尝试>` 建，或该 lane 一开始就带 `--tests`；
   prep 自动合并收尾冲突时同样改建这样的集成 lane，不带 `--tests` 的 lane 不要在原 lane 里手工合并。
4. 会移动分派交界的 lane 用 `mf lane new … --tests "<路径表哪几行会变>"` 建，自己改字面路径表；复核按当时代码钉交界，不为下一候选预留。

**怎么验证**：合并提交的两个父提交是收尾提交与 lane 头（`git log -1 --format=%P`）；`git diff --stat <收尾> HEAD` 只剩 lane 改的文件。
