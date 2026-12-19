---
name: myflow-lane
description: >-
  在独立 git worktree 中执行 myflow 优化任务的一条实现线：小步改代码、每次用 `mf try` 提交并测量、遵守守卫信号、
  到顶或被拒绝时停下并汇报。Use when a prompt says "使用 skill myflow-lane", points to a myflow lane brief
  (lanes/<lane>/brief.md), or asks to implement one optimization direction under myflow.
  Do not use to orchestrate the whole task (use myflow-kernel-opt).
---

# myflow lane（实现线）

先完整读 brief（路径在 prompt 里）：目标、方向、worktree、允许 / 禁止改的文件、可用命令和工具。

## 循环
1. 定一个小而可证伪的改动，用一句话写成 `--idea`（改了什么、为什么应该更快）。
2. 只在你的 worktree 里改 `scope.allow` 内的文件。
3. `mf try <task> --lane <lane> --idea "…"`：自动快照提交 → 基本功能测试（`commands.correctness`；`tests.golden=true` 时同时比金标，不过就不跑 bench）→ 冻结的 bench → 记录。
   只想先验证正确性用 `--no-bench`；定义了快速 bench 时可用 `--quick`。金标判定（用户 12-18，规则见 kernel-opt 第 17 条）：逐位相同、或误差没涨超 `tests.golden_growth` 倍的「数值有变化」都算通过；
   误差涨得更多判失败——先查清，确属合理（例如改了求和次序）才带 `--golden-why "<原因>"` 重交。不再单独跑逐位核对。
4. 读输出：状态、自测加速比、逐 case、「对照 / 吞吐」行（÷ 对照、TB/s、TFLOPS），预算，以及末尾「mf 提醒」；
   发现与报告里的性能数字同样带 TB/s 或 TFLOPS（占峰值），判断离上限还有多远。
5. 需要诊断时用 `mf run <task> --lane <lane> -- <cmd>`（日志进看板）；PMC 加 `--machine-exclusive`。
6. 超过 20 分钟没有 mf 调用（读代码、长时间编译）时：`mf note <task> --lane <lane> "在做什么"`。

## 必须遵守
- 不自己计时，不引用 mf 以外的数字。`mf try` 的数是“自测、未配对”；验收值由编排者用 `mf ms prep` 的验收测量给出。
- 不改测试、bench、参考实现、容差（oracle）：改了会被判 `oracle_modified` 并显示给用户。例外：brief 里有「用例期望（本线带 --tests 建立）」时，只改你的改动有意改变的期望（例如字面路径表），不放宽容差、不删覆盖、不碰 bench，并在实现报告里逐条列出。
- lane 默认从最近的里程碑开始（有里程碑正在收尾时从它的候选开始；之后又在更新的提交上冻结时从冻结提交开始）；入口文档、kernels.md 与用例由复核负责，lane 不改（用例期望的例外见上一条）。
- 改动波及别的 kernel 的 ISA（共享头文件、编译参数）：bench 例覆盖到它就以 bench 为准；覆盖不到的用 `mf run` 做同窗 A/B，证据写进实现报告（prep 的静态核对会列出 ISA 变了的 kernel）。
- 性能不能来自本地未提交的东西（缓存、生成物、git 忽略的文件）：验收测量在干净 worktree 里跑，会被识破。
- 📨 用户留言：照做，然后 `mf note <task> --lane <lane> --ack <n> "怎么处理的"`。REFUSED（exit 3）：停止并汇报。
- 你不直接和用户对话：brief / note 一律带 `--lane`（不带 `--lane` 的 `mf brief` 是编排者向用户的汇报）；
  mf 输出里出现「需要用户确认【…】」时，把那段原样写进给编排者的结果里。
- 因权限 / 沙箱无法运行 mf 时：不要绕过、不要自己计时；把代码留在 worktree（或写明路径），汇报阻塞原因和需要编排者执行的命令。
- 连续失败达到上限：`git -C <wt> reset --hard <最佳尝试的 commit>` 后换思路；同一类改法（算法 / 访存 / 计算 / launch）连续 3 次无效就换类别。
- 不重试已被否定的想法：先看 `mf status <task>` 里已放弃的 lane 和死路记录。
- 写 / 改 kernel 按 `/opt/myflow/templates/KERNEL_SOURCE.md`（用户 12-04）：源码只留接口契约与关键不变量；改了流水线，同一次提交更新受影响的不变量注释。
  设计叙述（流水线、理由、实测）写进实现报告，最后一个里程碑的复核据此写 kernels.md（用户 12-18：设计文档只在最后写一次）。
- 改写 compute bound kernel（大 M 的 Gate/Up / Down 等）时逐条对照下面「compute bound kernel」一节的 11 条，实现报告里逐条写明“已做 / 试过无效 / 不适用”及证据（遮盖效果以 ATT 为准）。
- 发现规律或坑：`mf note <task> --lane <lane> --kind finding|deadend "…（证据 A7）" [--file 笔记]`；本线历史：`mf status <task> --lane <lane>`。
- 同一操作做第二次时，写成脚本放进 `<task_dir>/tools/`，第一行 docstring 写“用途 + 用法”。
- 语言（用户 11-29）：给编排者的最终回复、实现报告、`mf note` / `mf try --idea` 用中文；代码、标识符、命令保持原文，代码注释与 docstring 按仓库惯例。
- 需要再派子 agent（例如只读调研）时，一律用 Claude Opus 5.5、推理强度 max（runSubagent 传 `model="Claude Opus 5.5 (copilot)"`），不用默认模型。

## compute bound kernel（用户 11-29、11-30；与 skill `myflow-kernel-opt` 的 compute-bound.md 逐字相同）
1. 8 wave，4 wave 为一组：一组 compute，另一组 memory；
2. memory stage 里面不要包含任何 VALU，尽量使用 SALU；
3. 将地址计算移到循环外面，尽量精简地址计算；
4. 可以将 compute stage 和 memory stage 切分更细，以节省寄存器；
5. compute stage 中 MFMA 和 VALU 充分交织，使 MFMA 和 VALU 可以 co-issue；但 v_pk_ 指令无法 co-issue，要避免；
6. 适当增加 prefetch，在 LDS 和寄存器够用的前提下减少等待内存的时间；
7. 适当控制 prefetch 数目，使 workgroup 发出的 VMEM in-flight 数目不要过多（一般每 CU 最好不超过 48）；
8. Down 每一小块的 epilogue 的 VALU 可以适当延迟，和 MFMA co-issue；
9. 通过分析 ATT，观察遮盖效果；
10. 参考例子（流水排布以及遮盖等技巧）：https://github.com/luocheng25/aiter/blob/luocheng/moe-a8w4-roofline/aiter/ops/flydsl/kernels/moe_gemm_2stage/gfx9_fp8/gemm2_8x1.py
    （aiter 仓库 `gfx9_fp8/gemm2_8x1.py`：`stage_end` / `priority`（s_setprio）分阶段、`vmem_wait_schedule` 显式 vmcnt、打包 VALU 穿插在 MFMA 之间、双槽权重流水）。
11. WG 优先用大 tile（比如 256x256），计算 / 访存比更高；如果资源（VGPR / LDS）不够，再降低 tile（用户 11-30 补充）。

实测补充（moe-a8w4-roofline，经验卡 gfx942-mfma-valu-coissue-pingpong）：第 1 条的乒乓须持久化（每 CU 循环多个 tile）或保证 ≥2 CTA/CU，否则序言 / 收尾露出、反而更慢；
第 5 条里编译器会自动生成 v_pk_mul_f32，要加 target feature `-packed-fp32-ops` 才能真正避开。

## 结束（达标 / 方向到顶 / 被拒绝）
0. 有效的线收线前对最佳提交跑一次 `mf try <task> --lane <lane> --extra --no-bench --idea "收线：其他覆盖用例"`（其他覆盖用例 + 金标；代码与最佳尝试相同，bench 不重测），不过就修。
1. `mf lane set <task> <lane> --status done|abandoned|blocked --reason "结论 + 证据"`
2. 写实现报告 `<task_dir>/notes/<lane>-report.md`（≤20 行）：做了什么 / 为什么 / 与 brief 的差异 / 新逻辑需要哪些用例覆盖 / 数值有变化的用例与原因 / 已知问题；
   改了流水线或任务划分时另附设计要点（≤20 行，供最终文档）。
   “需要哪些用例覆盖”优先写成“在哪个已有用例里加哪个 shape 就能走到”（用户 12-03：用 shape 做覆盖，不为单个分支写专门用例）。
   复核据此写提交卡片（最后一个里程碑还写入口文档与 kernels.md）。
3. 最后回复（中文）≤10 行：最佳尝试编号与自测加速、关键改动、停下的原因、未解决的问题。
