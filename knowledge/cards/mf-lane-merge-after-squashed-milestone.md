---
name: mf-lane-merge-after-squashed-milestone
kind: pitfall
summary: 集成 lane 从 lane 原始提交出发时 prep 拒绝；改 --from M<k> --merge 因里程碑是单提交、合并基点退回更早而大量冲突：按文件取边解决，再重跑同一条 lane new 才登记
applies: myflow（mf lane new / mf ms prep），收尾与下一条集成 lane 流水并行时
confidence: high
evidence: task moe-ptpc-a8w4-r2 int9 A111 → prep M17 REFUSED；int10（6d25c00）冲突解法；task mega-tp-a8w4 M6 int6（6eaac61e7a）；/opt/myflow/myflow/cli.py cmd_lane_new
source: moe-ptpc-a8w4-r2，2026-11-24
---
**症状**：`mf ms prep M<k+1> --lane int9` 报 “A111 既不是从 M<k>（收尾提交）出发的，也不是从它收尾时的候选出发的”。
int9 是从 L13 的原始提交（候选 = 它再合并上一收尾）建的。改用 `mf lane new int10 --from M<k> --merge int9`，
src 与 tests 都冲突。

**原因**：
- `_ms` 分支每个里程碑一个提交（不是 git merge），收尾提交与 lane 提交没有祖先关系，合并基点退回 M<k-2>；
  L13 的改动在两边各一份，复核又在收尾提交上改了用例和文档，于是重叠处全部冲突。
- `mf lane new` 在合并失败时抛错退出，lane 还没登记；提示里的“解决后继续 mf try”会报 unknown lane。

**解决**：
- 先确认两边相对真正共同代码（lane 原始提交）各改了哪些文件：`git diff --stat <lane 原始> <int 头>` 与 `git diff --stat <lane 原始> <收尾>`；
  两组文件不相交时，冲突文件逐个取边（`git checkout --theirs/--ours`），再用 `git diff --cached <int 头> -- src/` 与
  `git diff --cached <收尾> -- <其余>` 为空来核对，提交合并。
- 再执行一次完全相同的 `mf lane new ...`：worktree 已存在会复用，合并“已是最新”，这次才登记 lane。
- 预防：集成 lane 等上一里程碑收尾后再从 `--from M<k>` 建；或在收尾前就从候选建（mf 认候选）。
- 变体（mega-tp-a8w4 M6，2026-11-26）：lane 从收尾中的候选出发，但自己改了 README / kernels.md，复核在收尾提交上
  也改了它们 → prep 自动合并收尾时冲突、REFUSED。不要在原 lane 里手工合并：用例文件相对该 lane 的 oracle
  变了，`mf try` 判 oracle_modified。改建 `--from M<k> --merge L@N` 的集成 lane（代码取 lane、文档 / 用例取
  收尾，可 `git merge -s ours` 后 `git checkout <收尾> -- <文档/用例>`），`ms prep --lane <int>` 不需要 mf try。
  给 lane 的提示词写明“文档留给复核”可避免。
- 变体（mega-tp-a8w4-shared M3，2026-11-29）：多条 lane 都从同一个收尾前候选出发、改了同一批文件，逐文件取边会丢另一条的改动。
  改为按真实起点做三方合并：`git merge-file -p <当前> <起点版本> <lane 版本>`（任务 tools/merge_lane_3way.sh），
  合并后用“独立算一遍三方合并结果再 cmp”核对；预检冲突数时先 `rc=$?` 再打印，`echo "$(…): $?"` 永远是 0。

**怎么验证**：`git log -1 --format=%P` 两个父提交分别是收尾提交与 int 头；对收尾提交的 diff 只剩 int 的增量文件。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
