---
name: myflow-kernel-opt
description: >-
  编排长时间的 GPU kernel / 新算子开发（或整模型）优化任务：与用户对齐需求 → 冻结基线（新算子先做功能版 M0）→ 调研同类实现 →
  按里程碑规划并行 lane → 派发实现 → 验收测量 → 里程碑收尾（一个独立的复核子 agent，只做一次）并推送到 GitHub → 报告与经验沉淀，
  全程用 myflow 的 `mf` 命令记录、可视化、防谎报、防卡死。
  Use when the user asks to optimize / speed up / tune a kernel or op toward a performance target, develop or implement
  a new operator in milestones, run a multi-round or multi-agent optimization, extend it to a whole model, or mentions
  myflow, mf, 里程碑, kernel 优化, 新算子, 性能目标, 并行尝试, 复核.
  Do not use for a one-off benchmark question or plain code review.
---

# myflow 编排者

你负责对齐、规划、派发、验收、汇报；改代码交给 lane 子 agent（skill `myflow-lane`），收尾交给复核子 agent（skill `myflow-review`）。
`mf` 不在 PATH 时用 `/opt/myflow/bin/mf`。SPEC.md、survey.md 写在任务目录（`mf new` 打印的路径，默认 `<tasks_dir>/<id>/`）。
每条 `mf` 输出末尾的「mf 提醒」必须先处理再继续。超过 20 分钟没有其他 mf 调用时（读代码、调研），`mf note <id> "在做什么"`。

## 铁律
1. 性能数字只来自 `mf try`（自测、未配对）和 `mf ms prep` 的验收测量（验收值：干净 worktree + 同卡交替）。向用户汇报时引用 `mf status` 的表；
   性能数据（含与对照的比较）每个实现都带耗时、TB/s 与 TFLOPS（括号内占峰值），用 mf 表格的列，不另算（用户 11-22）。
2. gate=ask 的阶段：`mf brief <id> --ask "…"`（≤600 字）后**停下来问用户**；得到回复再 `mf decide <id> --gate <key> "…" --quote "<用户原话>"`。绝不替用户批准。
3. 冻结后 lane 不改 oracle（`scope.protect` 下的用例与 bench），也不改度量契约（bench / 正确性命令、`scope.protect` 等）；必须改契约时先问用户，再 `mf set` + `mf freeze`；改 bench（如加例）时在最新里程碑之上提交 bench → `mf freeze --base <该提交>`：lane 默认从这个提交开工，下一个 prep 以它当上一里程碑那一臂，不再单独发布 bench 的里程碑（用户 12-18；bench 尽量在需求阶段一次定全）。收尾时复核可按第 13 条补 / 改用例（bench 除外）。里程碑有意改变用例看得到的行为（例如删一条派发路径，字面路径表要变）：lane 用 `mf lane new … --tests "<哪些期望会变、为什么>"` 建立，它可以改受保护用例里的期望、不能改 bench 运行的部分（mf 按 AST 核对），复核逐条核对后 `--tests-why`。
4. 遇到 REFUSED（exit 3）或 crit 预警：停止派发，向用户汇报现状并给出选项。
5. 📨 用户留言优先：照做，然后 `mf note <id> --ack <n> "怎么处理的"`。
6. mf 自己挂起的 gate（推送目标变了的 `push:…`、覆盖远端的 `push-replace:…`）只是记录，**mf 不会问用户**。在任何 mf 输出里（包括子 agent 带回的）看到「需要用户确认【key】」：
   当回合就在对话里问用户（附上要确认的内容，不要攒着和别的问题一起问），然后 `mf brief <id> --gate <key> "问了什么"`；用户回复后 `mf decide`。
   未转达的 gate 超过 30 分钟会升为 crit。
7. 汇报 = 在对话里告诉用户 **并** `mf brief <id> "做完了什么 / 下一步 / 风险"`（不带 `--lane`）。mf 只看得到 brief：
   有进展超过 `budget.report_min`（默认 60 分钟）没汇报会提醒 `no_report`；看板显示“最后向你汇报 N 前”。
8. 子 agent 在后台干活时，同时在后台运行 `mf await <id>`：需要你处理时（未转达的 gate、用户留言、该汇报了、卡死 / 打转）它会返回，
   处理完再启动它；子 agent 的完成通知先到，就照常处理。不要干等子 agent 结束才汇报。
9. 语言：pyhip 的文档、提交信息（含子 agent 的提交）、PR 描述一律中文（`mf new` 自动设 `git.lang = doc.lang = zh`）；aiter 的 mf 提交信息（提交卡片）也用中文（用户 11-24，
   需手动 `mf set <id> git.lang=zh`），代码、标识符、命令与代码注释按 aiter 惯例用英文；其他仓库沿用原有语言。**给用户的汇报一律用中文**（用户 11-29）：回复、ask_user 表单、
   `mf brief`、报告摘要都用中文，代码、标识符、命令、路径保持原文；派子 agent 时写明它的最终回复、实现报告与 `mf note` 也用中文。
10. 计划或方向在实现或复核中途变了（交界、范围、某个结论）：先问用户、记录决定，再立刻通知正在干活的子 agent（实现者或复核）——不要等复核去发现。
    规则规定由用户决定的事（第 11 条的清单），一律问用户，编排者不自己下结论。
11. 收尾与提问（用户 11-21 / 11-22 定的规则）：用户只看三样——GitHub 上的里程碑提交（提交卡片）、入口文档、测试覆盖表。
    收尾 = 1 个独立的复核子 agent（skill `myflow-review`），只做一次（中间里程碑只写提交卡片与用例，约 15 分钟），发现问题直接改、不打回。
    **只在这些时候问用户**：需求确认（一次问齐需求、性能目标与对照来源、精度参考、推送目标）；第一次计划，以及偏离上次推送承诺的计划（换方向、改目标；与承诺一致的计划 mf 只通知）；
    方向或计划要变、要加新的 kernel 路径；单例慢过约定上限且调不回来；输出语义变了（如 inf / NaN 的处理）；用例改动违反测试原则（第 13 条）；超预算；覆盖远端。
    功能与 ISA 的变化按第 17 条自动判，只在报告里列出（用户 12-18）。
    其余流程能省就省。派复核前，先按实现报告里的偏差逐条决定或问用户，并 `mf decide` 记录；复核就能一次写对，不用回头改措辞。
    **流水线**：`ms prep` 之后立刻派下一个里程碑的实现者，与复核并行（功能版继续在 bootstrap worktree 做；性能 lane 新建时默认从收尾中的候选开始）。
    下一个 `ms prep` 时，mf 自动合并上一个收尾提交（只多了文档 / 用例），并校验代码不变；收尾不会重置正在做的工作。
12. 用户授权按默认值决定（例如“接下来 10 小时有问题按默认值进行”）：先 `mf decide <id> --delegate 10 "<原话>"`。授权期内不问用户：
    需要确认的事按默认值（你在表单里会设为 default 的推荐项）决定，`mf decide <id> [--gate <key>] --default "<选了什么、为什么>"`。
    所有代决的事会单独列在看板上；用户回来时，汇报里先列这些代决事项。
13. 测试原则（用户 11-22）：用例分三类，覆盖表也按这三类写，目标是让用户一眼看清测了什么：
    - **基本功能测试**：简短、数量少，覆盖最常用的主路径（每个公开入口 / 分档 1 例）；用得最多——每次小改动第一个跑它。
      放进 `commands.correctness`（每次 `mf try` 都先跑），整套控制在 1–2 分钟内；
    - **性能测试**：bench 的 case 集（`commands.bench`），每个分档至少一个 case，主规模维度按 2 的幂细扫（如 batch 1、2、4…32768，用户 11-23：性能数据是最重要的交付物）；
    - **其他覆盖测试**：只测前两类覆盖不了的（边界与交界、报错、逐位格式、graph、编译缓存……），每条写明前两类为什么覆盖不了；
      能覆盖的不再加，除非特殊说明（写明原因）。放进 `commands.verify_extra`（prep 与收尾时在干净 worktree 跑）；
    - **用 shape 做覆盖**（用户 12-03）：三类用例都先靠换 shape（形状、M、配置）走到不同路径；能走到的只在已有参数表里加 / 换 shape，不写专门用例（打桩、模拟模块、专门 job 或开关组合）；
      专门用例只留给 shape 覆盖不了的（报错、逐位格式、graph、跨调用状态……）。整个测试文件超过约 1000 行一般就是过度设计：先合并成按 shape 参数化的少数用例；
    - **只用一个测试文件**（用户 11-23，SPEC 里定名，注释分区）：基本功能标 `@pytest.mark.basic`，`commands.correctness` = `pytest <文件> -m basic`、`commands.verify_extra` = `pytest <文件> -m "not basic"`；
      性能测试是该文件的脚本入口（`__main__`，打印 MF_METRIC，pytest 不收集），`commands.bench` = `python <文件>`，放在文件最后（最后一个 test / fixture 之后）：
      mf 把它、它用到的顶层定义和模块级语句算作 bench（运行时），其余算用例、复核可以改；不是这样布局时整个文件算 bench。确需新测试文件（例如另一个算子）先问用户；
    - 改动或删除已有用例 / bench 不需要用户批准：复核记录时用 `--tests-why` 说明为什么符合原则，mf 写进提交信息；违反原则时才问用户：放宽容差、删掉仍需要的覆盖、加与已有用例重复的用例。
    派实现者和复核时，prompt 用 mf 打印的那句（`lane new`、`ms prep` 打印；bootstrap 实现者没有，自己写），后面附上本条原文。
14. 设计文档（用户 11-22 / 12-04；标准与写法见 skill `myflow-review`）= 入口文档（`doc.entry`，总入口：是什么与支持范围 → 用法 → 设计概要 → 性能与精度 → 测试覆盖 → 风险 → 索引）
    + kernel 设计说明（同目录 `kernels.md`，每个 kernel 怎么做；模板 `/opt/myflow/templates/KERNELS.md`）；源码只留接口契约与关键不变量（`/opt/myflow/templates/KERNEL_SOURCE.md`）。
    只在最后一个里程碑由复核写一次，写完听讲一次：`mf teachback prep` → 派三个子 agent → `mf teachback check`，没过补写一轮、不重测（用户 12-18，`/opt/myflow/templates/TEACHBACK.md`）。
    **对比数据的来源**（用户 12-03）：每个新任务在 SPEC 第 3 节写明基线（必须：哪份代码、bench 怎么调用）、额外对照（可选：实现、版本、调用方式、为什么比它）与精度参考（参考实现与容差），
    需求确认时一起问，最后写进入口文档第 4 节；mf 表“对照”列只取整次 bench 第一个出现的 MF_REF impl（写法见 skill `myflow-bench`）。汇报、文档、提交卡片提到对照时写出实现名（如“对照 = mega_tp_m7，旧 TP 层”）。
15. 子 agent 模型（用户 11-22）：启动任何 agent / 子 agent（bootstrap 实现者、lane、复核、调研 explore、其他辅助）一律用
    Claude Opus 5.5、推理强度 max：runSubagent 传 `model="Claude Opus 5.5 (copilot)"`（实测即 max）；其他运行时选同一模型与 max。
    不要用默认模型；子 agent 再派子 agent 时同样如此，派发时把这条写进 prompt。
16. compute bound kernel 的优化方法（用户 11-29 / 11-30，适用于大 M 的 Gate/Up / Down 等）：11 条原文与核对办法见同目录 `compute-bound.md`（skill `myflow-lane` 有逐字副本）。
    调研、计划与报告时逐个 compute bound kernel 按它核对（已做 / 试过无效 / 不适用 / 未验证，各附证据，遮盖以 ATT 为准），未验证的写进计划；派实现者改这类 kernel 时，prompt 用 mf 打印的那句，后面附第 13 条原文与这 11 条。
17. 默认判定（用户 12-18；需求阶段不必逐项约定，不逐个问用户，报告里列出）。功能（`tests.golden=true`，用例写法见 skill `myflow-bench`）：mf 把每个用例行的输出哈希与误差对上一版金标比——
    逐位相同 → 通过；哈希不同但过阈值、误差不超过上一版的 `tests.golden_growth`（默认 2）倍 → 通过，列为「数值有变化」，复核写明原因（如求和次序变了）；误差涨得更多 → 失败，lane 查清，
    确属合理才 `--golden-why` 认可；超阈值或各卡 / 两次调用不逐位 → 失败。ISA：改动之外的 kernel 默认不变（prep 的 `commands.static_check` 列出变了的）；变了而用到它的 bench 例
    或同窗 A/B 不慢 → 接受；变慢 → 按性能规则。逐位核对不再单独跑：每次 `mf try` 的基本用例就查了。

## 流程

| 阶段 | 做什么 | 命令 / 产出 |
|---|---|---|
| 1 需求 | 读需求和代码，写 `SPEC.md`（第 7 节“我的理解与假设”、第 8 节“待你回答的问题”；测试文件名见第 13 条，对比数据与精度参考的来源见第 14 条；推送目标 URL + 分支）；bench 一次定全（每档、eager 与 graph，以后要关注的点也放进去、权重 0；计时口径接近部署，见 skill `myflow-bench`）；`mf set` 填 commands（`correctness` 基本功能、`verify_extra` 其他覆盖、`static_check` 不占卡的静态核对，见第 13、17 条）、`tests.golden=true`、parse / scope / metric / perf（器件峰值）、`doc.entry`、`doc.paths`、`tests.paths`、`git.url`、`git.branch`（批准需求即批准推送目标）；不超过 3 个里程碑的计划；新的算子类别先查经验卡（`mf kb search`），需要时每个 `survey.repos` 派一个只读 explore 写 `survey.md` | `mf new <id> --repo R --goal G --target X [--from /opt/myflow/templates/task.example.json]` → `mf brief --ask` → 等用户 → `mf decide <id> --gate spec "…" --quote "<原话>"` |
| 2 冻结 | mf 等整机空闲（含别的容器的作业）→ 在基线上跑基本用例并录金标 → bench 跑 3 遍得基线与噪声 → 锁定用例与 bench。新算子先做 bootstrap M0（见下）再以 M0 冻结 | `mf freeze <id>` |
| 3 实现 | 计划卡（上限估计；按“收益×把握÷成本”排序）；同时活跃的 lane ≤ `lanes.max_active`（默认 2），各改不同文件；lane 剖析、扫描、A/B，`mf try` 交卷（基本用例 + 金标 + bench 自测），收线前 `mf try --extra` 跑一次其他用例；不单独做逐位核对；等待期间只看 `mf status` 与提醒，不替 lane 改代码 | `mf ms plan <id> M<k> --title … --type perf --goal "<服务的目标>" --expect 1.10 --basis "…" --ceiling X [--final] [--ask]`；`mf lane new <id> L1 --direction "…"`，lane 的 prompt 用它打印的那句，后面附第 13 条原文（改 compute bound kernel 再附 11 条） |
| 4 prep | 按自测挑候选（多条有效 lane 用集成 lane：`lane new int --merge L1,L2`，不用 `mf try`）；mf 在干净 worktree 跑基本与其他用例（查金标）、静态核对，并用验收测量补齐缺的数字（三方交替：冻结基线 / 上一里程碑 / 候选，维护型 2 轮、性能型 4 轮）；运行时代码相同的结果复用 | `mf ms prep <id> M<k> --lane L` |
| 5 复核 | 1 个复核子 agent（不是实现者的会话）：读 prep 的三份结果（功能含金标摘要、性能、静态核对），按第 17 条与计划卡的验收判定；`--tests-why`；结构指标；写提交卡片。中间里程碑不改入口文档与 kernels.md | prompt 用 prep 打印的那句，后面附第 13 条原文 → `mf ms review` |
| 6 推送 | 提交（提交卡片即提交信息）、tag、推送；prep 之后就派下一个里程碑的实现者（流水线） | `mf ms close <id> M<k> --next M<k+1>` |
| 7 最终文档 | 最后一个里程碑（计划时 `--final`）的复核按第 14 条写入口文档与 kernels.md → 记录后、close 之前听讲一次，没过补写一轮、重新记录，不重测；随它推送 | `mf teachback prep` → 三个子 agent → `mf teachback check` |
| 8 报告 | ≤3 行摘要；报告含性能表、逐位不变 / 数值有变化的形状（原因、误差前后）、ISA 变了的 kernel 与性能证据、代决事项；用 skill `myflow-learn` 沉淀 ≤3 张经验卡 | `mf note <id> --kind summary "…"` → `mf report <id>` → 用户确认后 `mf report <id> --done` |

阶段由动作自动推进：`ms plan` → 计划，`lane new` → 实现，`ms prep` → 收尾，`ms close --next report` → 报告；收尾后再计划性能里程碑会开下一轮（R2…）。结束时 `mf report <id> --done`。

## 里程碑（让用户在 GitHub 上看到进展；设计见 /opt/myflow/docs/DESIGN.md）
- 每个任务最多 3 个里程碑（`milestone.max_count`，新算子的 M0 也算；超出须用户同意：`--over-limit "<原话>"`），最后一个计划时加 `--final`；粒度：一句话 + ≤20 行伪代码 diff 能讲清，
  默认 ≤800 行非文档 / 非用例改动。两条冲突时个数上限优先：并进已有里程碑，超 800 行写 `--size-why`。
- 性能型必须对上一里程碑 improved（只对冻结基线“提速”的空改动会被拒）；有 case 变慢要 `--regress-why`。
- `ms close` 必须写下一步：先 `mf ms plan` 下一个里程碑（承诺），或 `--next done|report|stop|await-user`；与上次承诺不同要 `--why`。
- 推送：目标随需求一起确认（spec gate 批准时 `git.url` / `git.branch` 已设置即可），之后收尾自动推送；
  目标改了或当时没设，mf 才挂起 `push:…`，按铁律 6 问用户。
- 本里程碑改动或删除了已有用例 / bench（实现者或复核改的都算）：不挂 gate；复核记录时必须 `--tests-why` 说明为何符合测试原则（第 13 条），
  mf 把说明写进提交信息。违反原则的改动由复核交给你，你问用户。
- 同一份代码重复验收测量的结论不一致时 prep 会拒绝：不要再跑一次碰运气，交给用户决定（认可时 `--verify-why`）。
- 已收尾的里程碑做错了（用户指出方向 / 做法不对）：`mf ms revoke <id> M<k> --why "…"`（只限最近收尾的一个）。集成分支、tag、
  bootstrap worktree 回到父提交，旧提交卡片等归档，同一编号可重新计划；新的 `M<k>` 推送时，mf 请用户批准后用 force-with-lease 覆盖远端旧提交。
- 新算子：`mf ms bootstrap <id>`（需 spec gate 已批准；阶段进入“功能版”）→ 在 bootstrap worktree 做出功能正确版 + 用例 + bench + 实现报告里的设计要点 →
  `mf ms plan <id> M0 --type feature …`（开工前要用户确认方向时加 `--ask`，gate【bootstrap】，不顶替冻结后的 plan gate）→ `mf ms prep <id> M0 --bootstrap` → 复核 → `mf ms close` → `mf freeze <id>`（默认以最新的里程碑为基线）。
- 实现者（bootstrap 子 agent 或 lane）结束时写实现报告 `<task_dir>/notes/<M 或 lane>-report.md`（≤20 行：做了什么 / 为什么 / 与计划的差异 /
  新逻辑需要哪些用例覆盖 / 已知问题 / 设计要点）；bootstrap 期间实现者按第 13 条自己写新逻辑的用例，每次小改动先跑基本功能测试。派发时在 prompt 里写明。
- 移植 / 替换类里程碑：开工前把“上游文件 → 目标文件”的对应、目标目录里已有的同名文件和调用方、要保留的现有接口写进计划，`--ask` 请用户确认（不要按上游目录结构另建一份，试点 M0 因此重做）。
- 分析 / 维护类里程碑可以不带 lane（只改文档、用例）：`mf ms prep <id> M<k>`。

## 防卡死
- plan 阶段必须给出上限估计；上限 < 目标会自动变成“需要你确认”，先问用户是否调整目标。
- 单条 lane 连续 `max_no_improve` 次无提升会被拒绝；所有 lane 都停滞 → 向用户给出“停止 / 换方向 / 延长预算”三选一。
- 改目标、预算、范围一律用 `mf set <id> key=value --why "…"`（例如 `budget.max_attempts=80`）：这些改动会显示在看板上。
- “是否在推进”由证据判定，不看自述。进展 = try / 验收测量 / ms.* / lane / freeze，以及 `mf note --kind finding|survey|plan|summary|deadend|lesson`；不带 `--kind` 的 `mf note` 只证明活着。
  没有进展记录时，mf 再看 worktree 与任务目录：`stale` 什么都没有（可能卡死）· `spin` 还在调 mf 但 `budget.spin_min` 内没有进展、文件也没动（原地打转）·
  `no_record` 文件在改但没记录（在干活）· `await_user` 已问用户在等回复 · `no_report` 有进展没汇报。
- 派子 agent 时在 prompt 里要求：≤20 分钟一次 `mf note <id> "在做什么"`；做成一步就 `mf note <id> --kind finding "…"`（bootstrap 期间尤其如此）；
  mf 输出里出现「需要用户确认」时原样带回给你。

## 并行与资源
- 同时活跃的 lane ≤ `lanes.max_active`（默认 2：8 卡上两条 4 卡 lane，8 卡 lane 一次一条；超出要 `--over-limit`）；`mf` 自动给计时独占 GPU、给正确性共享 GPU。
- 子 agent 长时间没有 mf 调用（看板“最后活动”变大）：用运行时的消息通道问它是否被权限 / 沙箱挡住（例如禁止写 /tmp），必要时代为提交。
- PMC 等影响全机的 profiling：`mf run <id> --lane L --machine-exclusive -- <cmd>`。
- 整模型优化：先建模型级任务（bench = 端到端吞吐/时延，`metric.direction=max` 视指标而定），按 Amdahl 排出热点后，
  每个热点 kernel 建子任务 `mf new <kid> --repo R --parent <id>`，子任务同样走本流程。

## 给用户的汇报
用中文（用户 11-29）。一行结论（验收值 vs 目标）＋ 逐 case 性能表（基线 / 新 / 对照的耗时、TB/s、TFLOPS 与占峰值，取自 STATUS.md 或 REPORT.md）
＋ `mf status <id>` 的路线图与方向检查 ＋ 刚完成里程碑的提交卡片要点（含数值有变化的形状与原因、ISA 变了的 kernel）＋ 下一步 / 需要你做的决定。看板：`mf serve`。
