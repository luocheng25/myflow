---
name: mf-lane-merge-after-squashed-milestone
kind: pitfall
summary: 里程碑是压平的单提交，集成 lane 要从 prep 打印的候选或 M<k> 出发，否则 prep 拒绝或判 oracle_modified；冲突按文件取边，重跑 lane new 才登记
applies: myflow（mf lane new / mf ms prep），收尾与下一条集成 lane 流水并行时
confidence: high
evidence: task moe-ptpc-a8w4-r2 int9 A111 → prep M17 REFUSED；int10（6d25c00）冲突解法；task mega-tp-a8w4 M6 int6（6eaac61e7a）；/opt/myflow/myflow/cli.py cmd_lane_new；task moe-a8w4 int2（e744d31a72）/ int3（8f108e2630）同法解决，L5 从 M3 收尾中的候选出发，M4 prep 自动合并 M3 收尾（a5b3e9fd4a）无冲突；task moe-a8w4-shared L5b（从 L4b A28 而非 M4 候选 119a14b830 出发）→ M5 prep REFUSED → L5c（81c7586efd）；L6b（从 M5 候选出发，合并干净）→ M6 prep 先按候选自带的旧测试文件跑 verify_extra，M5 复核预先去耦的 4 例失败（V23–V26）→ 手动并入 M5 收尾后判 oracle_modified（V27/V28）→ L6c（--from M5 --merge L6@31，55d7dc2aef）；task moe-a8w4-roofline LINT29（1b1c1ed2f5：M28 复核为 M29 去耦用例，--from M28 --merge LDF29@94，代码取 lane、文档用例取收尾）；task mega-tp-a8w4-roofline int5 / int6 / int7（502f478800 / f87113c7c / 3c2661ab2：--merge L7@17 因压平历史 5 个文件假冲突，改为 --from M<k> 后 checkout lane 文件）；task mega-tp-a8w4-glue M2b（L3 从 M2 候选 fbc3eb90c5 出发，M2 复核在收尾提交把 test_off_table_shapes[h4608_tp2_m7] 的期望 prefill→stream（配合 M2 代码的分派修正）→ V7/V8 verify_extra 失败 REFUSED；--merge L3@6 假冲突且未登记 → I2b --from M2 + checkout moe_op.py，db42513c0c，V9/V10 通过）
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
- 两边改了同一文件（代码或 kernels.md）时：对该文件 `git merge-file -p <收尾版> <lane 起点版> <lane 版>`（基点用 lane 的真正起点，不用 git 算出的旧里程碑），
  文档里的 `file.py#L123` 链接按“写它那一边的文件第 123 行的原文”在合并后文件里找唯一匹配重算（源文件与合并结果相同就不动）；核对：合并结果对收尾的 diff = lane 的增量（逐文件同行数）。
- 预防：集成 lane 等上一里程碑收尾后再从 `--from M<k>` 建；或在收尾前就从候选建（mf 认候选）。起点若是“上一集成 lane 的第二父提交”的后代，git 自己能找到真基点，合并通常干净。
- 变体（mega-tp-a8w4 M6，2026-11-26）：lane 从收尾中的候选出发，但自己改了 README / kernels.md，复核在收尾提交上
  也改了它们 → prep 自动合并收尾时冲突、REFUSED。不要在原 lane 里手工合并：用例文件相对该 lane 的 oracle
  变了，`mf try` 判 oracle_modified。改建 `--from M<k> --merge L@N` 的集成 lane（代码取 lane、文档 / 用例取
  收尾，可 `git merge -s ours` 后 `git checkout <收尾> -- <文档/用例>`），`ms prep --lane <int>` 不需要 mf try。
  给 lane 的提示词写明“文档留给复核”可避免。
- 变体（mega-tp-a8w4-shared M3，2026-11-29）：多条 lane 都从同一个收尾前候选出发、改了同一批文件，逐文件取边会丢另一条的改动。
  改为按真实起点做三方合并：`git merge-file -p <当前> <起点版本> <lane 版本>`（任务 tools/merge_lane_3way.sh），
  合并后用“独立算一遍三方合并结果再 cmp”核对；预检冲突数时先 `rc=$?` 再打印，`echo "$(…): $?"` 永远是 0。

- 变体（mega-tp-a8w4-roofline R4，2026-12-01）：只跑 `--no-bench` 的维护型 lane 没有“最佳”，`--merge L7` 报 no passing attempt，要写 `L7@17`。
  lane 改的文件与中间各次收尾改的文件不相交时，更省事的是 `mf lane new int --from M<k>`（不合并），`git checkout <尝试提交> -- <lane 文件>` 提交成线性提交；
  核对“lane 文件对尝试、其余对收尾”两个 diff 都为空，再 `mf try --no-bench`、`ms prep --lane int --attempt N`。这样能并行多条 lane、按完成先后收尾。

- 变体（mega-tp-a8w4-trim M13b–M17，2026-12-06）：下一条 lane 从上一条 lane 的最佳尝试接力（未等收尾），第一次集成冲突：kernel 文件取 lane、文档与用例取收尾，再分别 `git diff` 核对为空；之后每条集成 lane 的合并提交都以上一条 lane 的尝试为父，接力的下一条从它的子提交出发，合并不再冲突。

**第二层（下一里程碑的代码依赖上一收尾改的用例时）**：mf 的流水线“从收尾中的候选出发、下次 prep 自动合并收尾”只在收尾提交不改下一候选
需要的用例时成立。prep 先用候选**自带**的测试文件跑 verify_extra，通过后才合并收尾；而 lane 的 oracle 是它出发时的测试文件，自己并入收尾又会判
oracle_modified。所以：上一收尾为下一里程碑去耦了用例时，下一条集成 lane 要等收尾后 `--from M<k> --merge <lane>@<尝试>` 建（集成 lane 没有
尝试，不能被再次 --merge）；冲突照上面按文件取边。下一条 lane 的起点要用 prep 打印的候选（如“候选 A28 [L4b] 119a14b830”），不要用 lane 的尝试提交。
实现 lane 同理：它的 oracle 是“它所派生的最近一个**已收尾**里程碑”的用例——从候选出发时还是更早那版，`mf try` 的基本用例可能仍钉着要删的行为（正确性失败而代码没错）。
上一复核为它去耦了用例时，新 lane 从收尾提交 `--from M<k>` 建，在其 worktree 里 `git merge <旧 lane 提交>`（用例只有收尾一边改过，不算 oracle_modified）。

**怎么验证**：`git log -1 --format=%P` 两个父提交分别是收尾提交与 int 头；对收尾提交的 diff 只剩 int 的增量文件。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
