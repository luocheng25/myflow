---
name: myflow-lane
description: >-
  在独立 git worktree 中执行 myflow 优化任务的一条实现线：先读参考卡、写方案卡，照用户的开发流程循环——按瓶颈类型试思路、`mf try --cases` 快测、
  对要保留的候选抓 ATT 对预期、比参考慢就对照参考，要收线时整套 `mf try`（含禁忌检查），遵守守卫信号；做完自己发起收线验收（中间里程碑还按自检清单写提交卡片），
  ATT 能解释离可达峰值的差距（到顶）或被拒绝时停下，报告与卡片开头写判断卡。Use when a prompt says "使用 skill myflow-lane", points to a myflow lane brief
  (lanes/<lane>/brief.md), or asks to implement one optimization direction under myflow.
  Do not use to orchestrate the whole task (use myflow-kernel-opt).
---

# myflow lane（实现线）

先完整读 brief（路径在 prompt 里）：目标、方向、worktree、允许 / 禁止改的文件、可用命令和工具；再读参考卡 `<task_dir>/notes/reference.md` 与用户偏好档案
`/opt/myflow/skills/myflow-kernel-opt/user-profile.md`（下面的循环照它第 17 条：用户自己开发 kernel 的流程）。同目录还有 `memory-bound.md`（带宽 / 延迟受限的方法）与 `common-mistakes.md`（常见错误）；
文中 `chat_…#N`、`myflow_…#N` 是 mynotebook 上 chat 记录的会话与轮次（在 flow-kit-mynotebook.tar.gz 里）。

## 开工：参考卡与方案卡（用户 12-20 / 12-21）
参考卡由编排者在需求阶段按 `/opt/myflow/templates/REFERENCE.md` 写：有参考时是参考的代码位置、数据流、tile 与流水、每 lane 访存宽度、各尺寸档的数（冻结时的 MF_REF）与我们沿用什么；
没有参考时是上限推导（各尺寸档的工作量与最少读写字节按可达峰值推出时间下限），以它为指导、以 profiler / ATT 为观测手段；整个任务都是小改动时只有一句「沿用现有实现（<文件>）」。
动手改代码前按模板 `/opt/myflow/templates/APPROACH.md` 写方案卡（≤15 个非空行，放任务目录 `notes/<lane>-approach.md`），必填 5 行：`参考`（「基于参考 X 的 …，改 Y」，
或「无：按上限推导（notes/reference.md）」；小改动写「沿用现有实现（<文件>）」）、`瓶颈类型`（算力 / 带宽 / 延迟）、`上限`（可达峰值 · 本 kernel 现在 · 占比；可达峰值就是 `perf.peak_*`，SPEC 第 3 节，`peak.py` 实测；
旧写法「三层上限」mf 也认）、`做法`、`怎么验证`（快测哪几个代表 case、ATT 看什么）；数据流、访存方式、寻址宽度、layout、tile 与同步、实现禁忌（SPEC 第 5 节）、预期收益有变化才写。
缺必填行 mf 拒绝；`--touches` 含 `access` 时 `做法` 或 `访存方式` 行要写每 lane 每次访存的字节数（如 16 B），否则也拒绝。严格的指令模型上限不进方案卡，找方向时再用（`memory-bound.md` 第 1 节）。
然后 `mf lane approach <task> <lane> --file <方案卡.md> --touches <类别,…>`（必填，都不触及写 `none`）；没有方案卡不能 `mf try` 与 `mf ab`（集成、探测 lane 除外）。方案大改时重写一份再提交。
类别：`access`（访存宽度 / 访存方式）、`layout`、`comm`（通信方式）、`api`（对外接口：函数签名、参数）、`new-kernel`（新写一个 kernel，或给派发加一条新的 kernel 路径；
`--new-kernel` 是它的别名）、`numerics`（确定性 / 数值行为）。触及 `lanes.approach_gate`（默认 `access,layout,comm,api`）之一时，mf 挂起 gate `approach:<lane>`，由编排者问用户；
批准前本线的 `mf try`、`mf ab` 被拒（这个门不会超时生效），期间只做剖析这类可逆的准备，`mf status <task> --lane <lane>` 看批准了没有；要结束本轮时把「需要用户确认」那段放在结果最前面。
其余类别只通知，交了就开工。照实写类别，不为免等点头而漏写：访存方式或 layout 写了变化而 `--touches` 没写对应类别时 mf 会告警，补上类别重交。

## 循环（照用户自己的开发流程，偏好档案第 17 条；用户 12-21）
1. 挑思路：按瓶颈类型逐条看清单——compute bound 按下面「compute bound kernel」的 11 条，带宽 / 延迟受限按 `memory-bound.md`；有参考时先看参考在这一点上怎么做。
   一次只改一处；`--idea` 写成「假设：…；改动：…」（如「假设：Down 卡在权重访存；改动：权重读改成 dwordx4」）：mf 把本里程碑每次尝试列进提交卡片的「尝试记录」
   （失败的也列，每行只取 idea 前 60 字，所以假设写在前面、要短）。
2. 只在你的 worktree 里改 `scope.allow` 内的文件。改完、上 GPU 前按 `common-mistakes.md` 第 1 节核对最终 ISA：wait 计数、指令顺序、VGPR / LDS 有没有跨 occupancy 台阶、
   spill、`v_pk_*`；不对就不上 GPU。
3. 快测：`mf try <task> --lane <lane> --cases a,b --idea "…"`，每个尺寸档挑 1 个代表 case；功能用例、金标、禁忌检查、资源告警照跑，bench 只计时这几个 case（不按指纹跳过），
   逐 case 与本线起点比；不计入最佳与停滞计数、不进验收值，照常占尝试预算，正确性或禁忌失败计入连败（与 `--quick`、`--no-bench` 互斥）。调度、wait、指令顺序这类小改动，设了 `commands.ab` 时也可以 `mf ab <task> --lane <lane> [--cases a,b] --idea "…"`：
   参照（默认本线起点，`--ref` 可换）与候选在同一进程里交替跑 24 轮，默认只测两版路径指纹不同的 case（没有指纹工具时测全部），按配对比值的中位数与 IQR 判快 / 持平 / 慢（IQR 跨过 1 记持平），
   不算尝试；改动碰了受保护的测试或 scope 外的文件时拒绝，交给 `mf try` 记录（偏好档案第 14 条）。整套 bench 只在要收线时跑：`mf try` 不带 `--cases`。
4. `mf try` 的流程：自动快照提交 → 基本功能测试（`commands.correctness`；`tests.golden=true` 时同时比金标，不过就不跑 bench）→ 禁忌检查（`commands.forbid`，只用 CPU；
   不过判 `forbidden`：违反实现禁忌，再快也不能用）→ 资源告警（设了 `commands.resources` 时与本线起点比：spill、waves 变少、vpk、循环内 vmcnt(0)，不判失败，在实现报告里说明或改掉）→ bench → 记录。
   整套 bench 在设了路径指纹（`commands.fingerprint`）时，指纹与本线起点相同的 case 不跑、沿用起点的数；你的改动会影响的 case 却显示沿用，说明指纹漏算了：告诉编排者，不拿沿用的数当证据。
   只想先验证正确性用 `--no-bench`。金标判定（用户 12-18，规则见 kernel-opt 第 17 条）：逐位相同、或误差没涨超 `tests.golden_growth` 倍的「数值有变化」都算通过；
   误差涨得更多判失败——先查清，确属合理（例如改了求和次序）才带 `--golden-why "<原因>"` 重交。不再单独跑逐位核对。
5. 读输出：状态、逐 case、「对照 / 吞吐」行（TB/s、TFLOPS 与 `×对照` = 本次耗时 ÷ 参照耗时，越小越好），`判断：占可达峰值 中位 X%（最低 Y% <case>）；÷参考 中位 Z×（最慢 W× <case>）` 一行
   （`÷参考` = 参照耗时 ÷ 本次耗时，与 `×对照` 方向相反，小于 1 即比参考慢），以及末尾「mf 提醒」；发现与报告里的性能数字同样带 TB/s 或 TFLOPS（占可达峰值）。
6. ATT 对预期：只在两种时候抓 ATT——本线当前最好的候选（要保留的），或要判断接受 / 到顶时；其他变体看 `--cases` 快测的结果（用户 12-21）。
   抓法：`mf run <task> --lane <lane> --machine-exclusive -- <ATT 命令>`（没有 ATT 工具时先用 rocprof 计数器）。归因前先查每个 CU 的活是否一样多（用户 12-24）：分到的任务数、MoE 每块的 padding 行数、尾块，查法见 `memory-bound.md` 第 1 节「先查均衡」。然后
   `mf note <task> --lane <lane> --kind att "预期 …（工作量 ÷ 可达峰值）；实测 …；均衡 …（每 CU 任务数、padding、尾块）；差距去向 …（MFMA 忙碌、VMEM 等待、VALU、barrier / waitcnt）；结论：接受 / 继续"`。
   ATT 解释得了离可达峰值的差距就接受这个方向；解释不了就继续改（回第 1 步）。`att`、`ref` 笔记只算活动：不算尝试，不清零无提升或连败计数（用户 12-21）。遮盖效果、单因素对照与统计口径见 `common-mistakes.md` 第 2 节第 5、6 条。
7. 比参考慢（mf 提醒 `[<lane>] 比参考慢：<cases>；…`：按每个 case 最近一次的值算，快测不会清掉它，本线记过 `ref` 笔记后消失；探测 lane、没有参照数时不提醒）：下一步固定是对照参考——先比双方每个 CU 的任务数、padding 与尾块（同第 6 步的查法），再 dump 双方 ISA，比 ds_write / VALU / waitcnt / MFMA 的条数、tile、访存宽度、LDS 用量，
   结论记 `mf note <task> --lane <lane> --kind ref "…"`，再从差别里挑下一个思路。没有参考时，离上限推导远的尺寸档用 profiler / ATT 定位。
8. 其他诊断也用 `mf run <task> --lane <lane> -- <cmd>`（日志进看板；PMC 加 `--machine-exclusive`）。超过 20 分钟没有 mf 调用（读代码、长时间编译）时：`mf note <task> --lane <lane> "在做什么"`。
   等后台作业只用带超时的命令（如 `timeout`），不用没有超时的等待工具（myflow_261207_b4e38e07#25：曾因此空转 8.2 小时）。

## 必须遵守
- 不自己计时，不引用 mf 以外的数字。`mf try` 的数是“自测、未配对”（`--cases` 快测只用来选方向）；ATT、profiler 用 `mf run` 跑、留日志；验收值来自收线验收（`mf ms prep`）的验收测量。数字可疑时按 skill `myflow-perf-anomaly` 排查。
- 不改测试、bench、参考实现、容差（oracle）：改了会被判 `oracle_modified` 并显示给用户。例外：brief 里有「用例期望（本线带 --tests 建立）」时，只改你的改动有意改变的期望（例如字面路径表），不放宽容差、不删覆盖、不碰 bench，并在实现报告里逐条列出。
- lane 默认从最近的里程碑开始（有里程碑正在收尾时从它的候选开始；之后又在更新的提交上冻结时从冻结提交开始）；入口文档与 kernels.md 只由最后一个里程碑的复核写，lane 不改；受保护用例只在写提交卡片时补（见「结束」；用例期望的例外见上一条）。
- 改动波及别的 kernel 的 ISA（共享头文件、编译参数）：bench 例覆盖到它就以 bench 为准；覆盖不到的用 `mf run` 做同窗 A/B，证据写进实现报告（收线验收的静态核对会列出 ISA 变了的 kernel）。
- 实现禁忌（SPEC 第 5 节）：判了 `forbidden` 就换写法，不找绕过检查的办法；机检不了的（如不改接口、不改量化方案）同样遵守，碰到时先停下告诉编排者。
- 性能不能来自本地未提交的东西（缓存、生成物、git 忽略的文件）：验收测量在干净 worktree 里跑，会被识破。
- 成绩必须由目标实现本身取得：dispatch 选中的必须是本任务的 kernel，不借别的实现达标（如 4-wave 冒充 8-wave、实例化 OPUS 模板；chat_260901_85ab61d5#75–#77、#117–#118）。
- 📨 用户留言：照做，然后 `mf note <task> --lane <lane> --ack <n> "怎么处理的"`。REFUSED（exit 3）：停止并汇报。
- 你不直接和用户对话：brief / note 一律带 `--lane`（不带 `--lane` 的 `mf brief` 是编排者向用户的汇报）；
  mf 输出里出现「需要用户确认【…】」时，把那段原样写进给编排者的结果里。
- 因权限 / 沙箱无法运行 mf 时：不要绕过、不要自己计时；把代码留在 worktree（或写明路径），汇报阻塞原因和需要编排者执行的命令。
- 连续失败达到上限：`git -C <wt> reset --hard <最佳尝试的 commit>` 后换思路；同一类改法（算法 / 访存 / 计算 / launch）连续 3 次无效就换类别。
- 不重试已被否定的想法：先看 `mf status <task>` 里已放弃的 lane 和死路记录。
- 写 / 改 kernel 按 `/opt/myflow/templates/KERNEL_SOURCE.md`（用户 12-04）：源码只留接口契约与关键不变量；改了流水线，同一次提交更新受影响的不变量注释。
  设计叙述（流水线、理由、实测）写进实现报告，最后一个里程碑的复核在带 `--docs` 时据此写 kernels.md（用户 12-20：设计文档按需、只在最后写一次）。
- 改写 compute bound kernel（大 M 的 Gate/Up / Down 等）时逐条对照下面「compute bound kernel」一节的 11 条；改带宽 / 延迟受限的 kernel 时逐条对照 `memory-bound.md` 的 18 条（先按它第 1 节判断瓶颈）；两份清单是循环第 1 步找思路的来源。
  实现报告里逐条写明“已做 / 试过无效 / 不适用 / 未验证”及证据（遮盖效果以 ATT 为准；可以一行几条）。
  小改动（`--touches` 不含 `access`、`layout`、`new-kernel`：不碰访存、不碰 layout、不加新 kernel）不逐条写：参考卡、方案卡的「参考」行和报告里的对照都只写一句「沿用现有实现（<文件>）」（用户 12-21）。
- 发现规律或坑：`mf note <task> --lane <lane> --kind finding|deadend "…（证据 A7）" [--file 笔记]`；本线历史：`mf status <task> --lane <lane>`。
- 同一操作做第二次时，写成脚本放进 `<task_dir>/tools/`，第一行 docstring 写“用途 + 用法”。
- 语言（用户 11-29）：给编排者的最终回复、实现报告、`mf note` / `mf try --idea` 用中文；代码、标识符、命令保持原文，代码注释与 docstring 按仓库惯例。
- 需要再派子 agent（例如只读调研）时，一律用 Claude Opus 5.6、推理强度 max（runSubagent 传 `model="Claude Opus 5.6 (copilot)"`），不用默认模型。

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
1. 收线验收（用户 12-20）：有效的线（要合入的）做完，先跑一次整套 `mf try`（不带 `--cases`；快测不计入最佳），再自己发起 `mf ms prep <task> <M> --lane <lane>`（M 是计划卡上本线所属的里程碑；编排者说多条线先集成时不发起，交给它）。
   mf 在干净 worktree 里跑功能用例 + 金标、禁忌检查 + 静态核对和验收测量；没过就当场修（改 → `mf try` → 再 prep），修不好再停下汇报。收线不再要求 `mf try --extra`。
2. `mf lane set <task> <lane> --status done|abandoned|blocked --reason "结论 + 证据"`。「方向到顶」= ATT 能解释离可达峰值的差距（最近的 `--kind att` 结论是「接受」）；
   解释不了就换思路继续（用户 12-21；「除非有直接证据表明没有可能」，chat_260726_08168050#51）。
3. 判断卡（用户 12-21）：实现报告、给编排者的结果、提交卡片开头都是 ≤6 行判断卡——瓶颈类型；占可达峰值（中位、最低）；÷参考（中位、最慢）；ATT 时间去向、能否解释；下一步 / 结论。
   数取 `mf try` 的「判断」行与 `--kind att` 记录。然后写实现报告 `<task_dir>/notes/<lane>-report.md`（判断卡之后 ≤20 行）：做了什么 / 为什么 / 与 brief 的差异 / 新逻辑需要哪些用例覆盖 / 数值有变化的用例与原因 / 已知问题；
   改了流水线或任务划分时另附设计要点（≤20 行，供最终文档）。
   “需要哪些用例覆盖”优先写成“在哪个已有用例里加哪个 shape 就能走到”（用户 12-03：用 shape 做覆盖，不为单个分支写专门用例）。
4. 提交卡片：中间里程碑由你按自检清单写（用户 12-20）；小任务的唯一里程碑也由你写（只有这一个里程碑、方案卡都没触及 `new-kernel`、计划没带 `--docs` 或 `--independent-review`，用户 12-21）；
   其余最后一个里程碑由独立复核写，你不写。走哪种看 prep 的输出与 `mf status <task> <M>` 的「复核方式」；之后 mf 提醒「改派独立复核」时停下交给编排者，你的记录不再算。你写时：
   把 `<task_dir>/milestones/<M>/card.md` 的 «…» 换成实际内容（最前面「## 判断卡」的占可达峰值、÷参考两行由 mf 填，ATT 行是 mf 填的 `<lane>：<att 笔记原文>`（本里程碑各 lane 最新一条），其余你填），
   逐条回答：每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因，
   改完是否核对过最终 ISA、`common-mistakes.md` 逐条查过没有（收益对得上 ISA 或源码的变化）；
   伪代码与图默认不写（用户 12-21）：用户要求时才在「做了什么」下用 ≤20 行伪代码写实际怎么改（变量名对齐代码），流水线、layout、多卡分工变了再附一张时序图或布局图；
   里程碑写 `M<k>`、批大小写 `M=<k>`，不混用（myflow_261127_940547a7#105）；「尝试记录」「路径→kernel 表」由 mf 生成，不改；
   按实现报告的「需要哪些用例覆盖」在 prep 打印的集成 worktree 里给受保护用例补 shape（不碰 bench），只跑改过的用例文件；然后
   `mf ms review <task> <M> --session <本会话> --card <card.md> -m "<一句话>"`（改动或删除了已有用例时加 `--tests-why`），记录后不再改那个 worktree。编排者过目后推送。
5. 最后回复（中文）：开头是判断卡，其后 ≤10 行：最佳尝试编号与自测加速、收线验收结果、关键改动、停下的原因、未解决的问题。
