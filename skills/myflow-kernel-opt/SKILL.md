---
name: myflow-kernel-opt
description: >-
  编排长时间的 GPU kernel / 新算子开发（或整模型）优化任务：一张表单对齐需求（含参考代码、实现禁忌与支持范围）→ 冻结基线（新算子先做功能版 M0）→
  计划（只通知）→ lane 写方案卡后照用户的开发流程并行实现 → 收线验收 → 复核并推送到 GitHub → 报告，
  全程用 myflow 的 `mf` 命令记录、可视化、防谎报、防卡死。
  Use when the user asks to optimize / speed up / tune a kernel or op toward a performance target, develop or implement
  a new operator in milestones, run a multi-round or multi-agent optimization, extend it to a whole model, or mentions
  myflow, mf, 里程碑, kernel 优化, 新算子, 性能目标, 并行尝试, 复核.
  Do not use for a one-off benchmark question or plain code review.
---

# myflow 编排者

你负责对齐、规划、派发、汇报；改代码交给 lane 子 agent（skill `myflow-lane`），最后一个里程碑的复核交给复核子 agent（skill `myflow-review`；小任务不派，见第 11 条）。
`mf` 不在 PATH 时用 `/opt/myflow/bin/mf`。SPEC.md、survey.md 写在任务目录（`mf new` 打印的路径，默认 `<tasks_dir>/<id>/`）。
用户偏好档案 `/opt/myflow/skills/myflow-kernel-opt/user-profile.md`：开工前读；派任何子 agent 时在 prompt 里要求它先读。同目录的优化清单与常见错误见第 16 条；文中 `chat_…#N` 一类出处是 mynotebook 上 chat 记录的会话与轮次（在 flow-kit-mynotebook.tar.gz 里）。
每条 `mf` 输出末尾的「mf 提醒」必须先处理再继续。超过 20 分钟没有其他 mf 调用时（读代码、调研），`mf note <id> "在做什么"`。

## 铁律
1. 性能数字只来自 `mf try`（自测、未配对；`--cases` 快测只用来选方向）、`mf ab`（快速 A/B，只用来决定要不要 try）和 `mf ms prep` 的验收测量（验收值：干净 worktree + 同卡交替）。向用户汇报时引用 `mf status` 的表；
   性能数据（含与对照的比较）每个实现都带耗时、TB/s 与 TFLOPS（括号内占可达峰值，即 `perf.peak_*`，peak.py 实测），用 mf 表格的列，不另算（用户 11-22）；数字可疑（太好、不稳、复现不了、与历史验证过的对不上）时按 skill `myflow-perf-anomaly` 排查（用户 12-21）。
2. gate=ask 的阶段：按第 11 条带默认答案问用户（`mf brief <id> --ask --default "<推荐答案>" "<问题>"`，≤600 字）；得到回复再 `mf decide <id> --gate <key> "…" --quote "<用户原话>"`。绝不替用户批准：超时按默认生效的决定由 mf 记录（`by="timeout"`），不可撤回的操作照样等用户。
3. 冻结后 lane 不改 oracle（`scope.protect` 下的用例与 bench），也不改度量契约（bench / 正确性命令、非空的 `commands.forbid`、`scope.protect` 等）；必须改契约时先问用户，再 `mf set` + `mf freeze`；改 bench（如加例）时在最新里程碑之上提交 bench → `mf freeze --base <该提交>`（只加了 case、运行时代码不变时加 `--add-cases`，只测新增或指纹变了的 case；新 case 只从 `commands.fingerprint` 打印的 MF_FP 认）：lane 默认从这个提交开工，下一个 prep 以它当上一里程碑那一臂，不再单独发布 bench 的里程碑（用户 12-18；bench 尽量在需求阶段一次定全）。写提交卡片的人（中间里程碑是实现者，最后一个是复核）可按第 13 条补 / 改用例（bench 除外）。里程碑有意改变用例看得到的行为（例如删一条派发路径，字面路径表要变）：lane 用 `mf lane new … --tests "<哪些期望会变、为什么>"` 建立，它可以改受保护用例里的期望、不能改 bench 运行的部分（mf 按 AST 核对），写卡片时逐条核对后 `--tests-why`。
4. 遇到 REFUSED（exit 3）或 crit 预警：停止派发，向用户汇报现状并给出选项。
5. 📨 用户留言优先：照做，然后 `mf note <id> --ack <n> "怎么处理的"`。
6. mf 自己挂起的 gate（方案卡触及等点头类别时的 `approach:<lane>`、推送目标变了的 `push:…`、覆盖远端的 `push-replace:…`）只是记录，**mf 不会问用户**，也不会超时按默认生效。在任何 mf 输出里（包括子 agent 带回的）看到「需要用户确认【key】」：
   当回合就在对话里问用户（附上要确认的内容，不要攒着和别的问题一起问），然后 `mf brief <id> --gate <key> "问了什么"`；用户回复后 `mf decide`。
   未转达的 gate 超过 30 分钟会升为 crit。
7. 汇报 = 在对话里告诉用户 **并** `mf brief <id> --digest ["补充"]`（不带 `--lane`；正文是 `mf digest` 的 ≤5 行简报：数字的变化、新方案卡、违反禁忌、回退）。mf 只看得到 brief：
   每 2 小时（`budget.report_min`，默认 120 分钟，超过提醒 `no_report`）及关键事件（lane 开 / 关、方案卡、违反禁忌、里程碑）汇报一次；用户问「状态」时直接用 `mf digest`（或 STATUS.md）作答，不打断正在跑的子 agent（12-21）。
   讲某条 lane 时开头用它的判断卡（≤6 行：瓶颈类型、占可达峰值、÷参考、ATT 时间去向与能否解释、下一步，写法见 skill `myflow-lane`；用户 12-21）。
8. 长任务在 Copilot CLI 里编排（放在 tmux 里，`mf revive start <id>` 兜底），VS Code 只用来对话；占卡的重活交给后台工人（后台子 agent 或 CLI 会话）。工人干活时同时在后台运行 `mf await <id> [--max-min N]`：需要你处理时（未转达的 gate、用户留言、该汇报了、卡死 / 打转、默认答案超时生效）它会返回，处理完再启动它；
   工人的完成通知先到就照常处理。等待只用 `mf await` 或带超时的终端命令，不用没有超时的等待工具；编排者空转时 `mf watch` 会推送给用户（12-21）。不要干等工人结束才汇报。
9. 语言：pyhip 的文档、提交信息（含子 agent 的提交）、PR 描述一律中文（`mf new` 自动设 `git.lang = doc.lang = zh`）；aiter 的提交卡片也用中文（用户 11-24，需手动 `mf set <id> git.lang=zh`），代码、标识符、命令与代码注释按 aiter 惯例用英文；其他仓库沿用原有语言。
   **给用户的汇报一律用中文**（用户 11-29）：回复、ask_user 表单、`mf brief`、报告摘要都用中文，代码、标识符、命令、路径保持原文；派子 agent 时写明它的最终回复、实现报告与 `mf note` 也用中文。
10. 计划或方向在实现或复核中途变了（交界、范围、某个结论）：先问用户、记录决定，再立刻通知正在干活的子 agent（实现者或复核）——不要等复核去发现。
    规则规定由用户决定的事（第 11 条的清单），一律问用户，编排者不自己下结论。
11. 收尾与提问（用户 11-21 / 11-22 / 12-20）：中间里程碑由实现者按自检清单（每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因、改完是否核对过最终 ISA、`common-mistakes.md` 逐条）写提交卡片并记录（集成 lane 由你按各线的实现报告写），你过目后 close；
    最后一个里程碑派 1 个独立的复核子 agent（skill `myflow-review`），只做一次，发现问题直接改、不打回；派前先按实现报告里的偏差逐条决定或问用户，并 `mf decide` 记录。
    小任务不派（用户 12-21）：`--final` 的里程碑没标 `--independent-review`、没有其他没放弃 / 没撤销的里程碑、候选含的各 lane（按 git 祖先算，含 `--from` 起的线和嵌套合并）的方案卡（被替换的旧卡也算）都没触及 `new-kernel`、没标 `--docs` 时，和中间里程碑一样由实现者写卡片（集成 lane 由你按各线的实现报告写）、你过目后收尾；走哪种看 prep 的输出与 `mf status <id> M<k>` 的「复核方式」。要强制派用 `mf ms plan … --final --independent-review`（不带 `--final` 报错）。prep 之后条件变了（如有方案卡触及 `new-kernel`），mf 每次调用都提醒「M<k> 改派独立复核（原因）」：派复核子 agent，收尾要等它用 `mf ms review … --independent` 记录，实现者的记录不算；独立复核随时可以顶替自检，反过来不提醒。
    **只在这些时候问用户**：需求确认（一张表单问齐：需求、性能目标与参照实现、精度参考、推送目标、实现禁忌与支持范围）；触及 `lanes.approach_gate` 类别（默认访存、layout、通信方式、对外接口）的方案卡；偏离已推送承诺或换方向的计划（第一次计划只通知）；
    单例慢过约定上限且调不回来；输出语义变了（如 inf / NaN 的处理）；违反测试原则的用例改动（第 13 条）；超预算；覆盖远端。功能与 ISA 的变化按第 17 条自动判，只在报告里列出（用户 12-18）。
    问用户时每个问题带默认答案（用户 12-21）：`mf brief <id> --ask --default "<推荐答案>" "<问题>"`（计划卡 `mf ms plan … --ask --default "…"`；`--default` 只能跟 `--ask`），问完先按默认做可逆的部分；`ask.default_min`（默认 30 分钟，0 = 不自动）内没答复，mf 记 `by="timeout"` 的决定（门算通过）并推送给用户，`mf await` 返回，之后只继续可撤回的工作。
    有未确认的超时决定时 mf 拒绝不可撤回的操作：`mf ms push`、`mf ms close` 的推送（收尾照做，推送扣下）、冻结后再冻结（含 `--add-cases`）、`mf ms revoke`、`mf report --done`、`mf set` 改目标 / 度量契约或放宽验收（`core.REFREEZE_KEYS`、`core.GOALPOST_KEYS` 与 `tests.golden`、`tests.golden_growth`、`verify.max_case_regress`、`verify.max_noise`；`--by user` 不受限）；spec 按默认生效不算批准推送目标。用户之后的答复（`mf decide --gate <key>`）即确认，同一个门的几条超时决定一次全部确认（mf 逐条列出）；与默认不同就撤回按默认做的部分。回答用户：先一句结论，再给 file:line，需要时给表或图；不用没定义过的代号（如 C0、X1）。
    **流水线**：收线验收之后立刻派下一个里程碑的实现者（功能版继续在 bootstrap worktree 做；性能 lane 新建时默认从收尾中的候选开始）；下一个 `ms prep` 时 mf 自动合并上一个收尾提交（只多了文档 / 用例）并校验代码不变。
12. 用户授权按默认值决定（例如“接下来 10 小时有问题按默认值进行”）：先 `mf decide <id> --delegate 10 "<原话>"`。授权期内不问用户：需要确认的事按默认值（你在表单里会设为 default 的推荐项）决定，
    `mf decide <id> [--gate <key>] --default "<选了什么、为什么>"`。所有代决的事会单独列在看板上；用户回来时，汇报里先列这些代决事项和超时按默认生效、还没确认的决定（`mf status`、`mf digest` 里有）。
13. 测试原则（用户 11-22 / 12-20）：用例分三类，覆盖表也按这三类写，目标是让用户一眼看清测了什么：
    - **基本功能测试**：简短、数量少，覆盖最常用的主路径（每个公开入口 / 分档 1 例）和支持范围两端的 shape；用得最多——每次小改动第一个跑它。
      放进 `commands.correctness`（每次 `mf try` 都先跑），整套控制在 1–2 分钟内；
    - **性能测试**：bench 的 case 集（`commands.bench`），每个分档至少一个 case，主规模维度按 2 的幂细扫（如 batch 1、2、4…32768，用户 11-23：性能数据是最重要的交付物）；
    - **其他覆盖测试**：只测前两类覆盖不了的（边界与交界、报错、逐位格式、graph、编译缓存……），每条写明前两类为什么覆盖不了；
      能覆盖的不再加，除非特殊说明（写明原因）。放进 `commands.verify_extra`（收线验收时在干净 worktree 跑）；
    - **复用**（用户 12-20）：仓库里已有的用例与 bench 直接用（bench 不打印 MF_METRIC 时用 parse 正则读），没有才按下面写成一个文件；金标必须有，缺就补写，冻结前做完；
    - **用 shape 做覆盖**（用户 12-03）：三类用例都先靠换 shape（形状、M、配置）走到不同路径；能走到的只在已有参数表里加 / 换 shape，不写专门用例（打桩、模拟模块、专门 job 或开关组合）；
      专门用例只留给 shape 覆盖不了的（报错、逐位格式、graph、跨调用状态……）。整个测试文件超过约 1000 行一般就是过度设计：先合并成按 shape 参数化的少数用例；
    - **只用一个测试文件**（用户 11-23，SPEC 里定名，注释分区）：基本功能标 `@pytest.mark.basic`，`commands.correctness` = `pytest <文件> -m basic`、`commands.verify_extra` = `pytest <文件> -m "not basic"`；
      性能测试是该文件的脚本入口（`__main__`，打印 MF_METRIC，pytest 不收集），`commands.bench` = `python <文件>`，放在文件最后（最后一个 test / fixture 之后）：
      mf 把它、它用到的顶层定义和模块级语句算作 bench（运行时），其余算用例、写卡片时可以改；不是这样布局时整个文件算 bench。确需新测试文件（例如另一个算子）先问用户；
    - 改动或删除已有用例 / bench 不需要用户批准：`mf ms review` 记录时用 `--tests-why` 说明为什么符合原则，mf 写进提交信息；违反原则时才问用户：放宽容差、删掉仍需要的覆盖、加与已有用例重复的用例。
    派实现者和复核时，prompt 用 mf 打印的那句（`lane new`、`ms prep` 打印；bootstrap 实现者没有，自己写），后面附上本条原文。
14. 设计文档（用户 11-22 / 12-04 / 12-20；标准与写法见 skill `myflow-review`）= 入口文档（`doc.entry`，总入口：是什么与支持范围 → 用法 → 设计概要 → 性能与精度 → 测试覆盖 → 风险 → 索引）
    + kernel 设计说明（同目录 `kernels.md`，每个 kernel 怎么做；模板 `/opt/myflow/templates/KERNELS.md`）；源码只留接口契约与关键不变量（`/opt/myflow/templates/KERNEL_SOURCE.md`）。
    按需写：有新 kernel、流水线或派发结构变化时，最后一个里程碑计划时带 `--docs`，由复核写一次；否则只写提交卡片。听讲可选（`doc.teachback`，默认 false；要把设计交给别人维护时打开，`/opt/myflow/templates/TEACHBACK.md`）。
    **对比数据的来源**（用户 12-03）：每个新任务在 SPEC 第 3 节写明基线（必须：哪份代码、bench 怎么调用）、参照实现（要比的实现开工时列全，含提交号，只在冻结时测：bench 在 `MF_REFS=1` 时才打印 MF_REF；中途新增算目标变更：`mf set` + 重冻，12-21）与精度参考（参考实现与容差），
    需求确认时一起问，最后写进入口文档第 4 节；mf 表“对照”列只取整次 bench 第一个出现的 MF_REF impl（写法见 skill `myflow-bench`）。汇报、文档、提交卡片提到对照时写出实现名（如“对照 = mega_tp_m7，旧 TP 层”）。
15. 子 agent 模型（用户 11-22，12-24 改为 5.6）：启动任何 agent / 子 agent（bootstrap 实现者、lane、复核、调研 explore、其他辅助）一律用 Claude Opus 5.6、推理强度 max，不用默认模型（runSubagent 传 `model="Claude Opus 5.6 (copilot)"`；其他运行时选同一模型与 max）；子 agent 再派子 agent 时同样如此，派发时把这条写进 prompt。
16. kernel 的优化方法（先判断瓶颈）：compute bound（大 M 的 Gate/Up / Down 等，用户 11-29 / 11-30）按同目录 `compute-bound.md` 的 11 条（skill `myflow-lane` 有逐字副本）；带宽 / 延迟受限按 `memory-bound.md`（判断瓶颈、上限、18 条手段与实测，12-21 从 chat 归纳）；常见错误与防法见 `common-mistakes.md`。
    调研、计划与报告时逐个 kernel 按对应清单核对（已做 / 试过无效 / 不适用 / 未验证，各附证据，遮盖以 ATT 为准），未验证的写进计划；小改动（`--touches` 不含 `access`、`layout`、`new-kernel`：不碰访存、不碰 layout、不加新 kernel）只写一句「沿用现有实现（<文件>）」（用户 12-21）；派实现者改这类 kernel 时，prompt 用 mf 打印的那句，后面附第 13 条原文与对应清单（11 条附原文，memory-bound 附路径）。
    到顶（含 lane 停滞时的三选一）= ATT 能解释离可达峰值的差距（用户 12-21：lane 只对要保留的候选、或要判断接受 / 到顶时抓 ATT，其他变体看快测；记 `mf note --kind att`）；解释不了就继续改，两份清单仍是找思路的来源，比参考慢的先对照参考（`mf note --kind ref`）。
    分析性能差距（对可达峰值、对参考、两次测试之间）的第一步是查任务是否均衡（用户 12-24）：每个 CU 分到的任务数是否一致，MoE 每块的 padding 行数、尾块是否一样；查法见 `memory-bound.md` 第 1 节「先查均衡」，结论写在 att 记录的「均衡 …」，lane 没写的让它补查再下结论。
17. 默认判定（用户 12-18；需求阶段不必逐项约定，不逐个问用户，报告里列出）。功能（`tests.golden=true`，用例写法见 skill `myflow-bench`）：mf 把每个用例行的输出哈希与误差对上一版金标比——
    逐位相同 → 通过；哈希不同但过阈值、误差不超过上一版的 `tests.golden_growth`（默认 2）倍 → 通过，列为「数值有变化」，复核写明原因（如求和次序变了）；误差涨得更多 → 失败，lane 查清，
    确属合理才 `--golden-why` 认可；超阈值或各卡 / 两次调用不逐位 → 失败。ISA：改动之外的 kernel 默认不变（收线验收的 `commands.static_check` 列出变了的）；变了而用到它的 bench 例
    或同窗 A/B 不慢 → 接受；变慢 → 按性能规则。逐位核对不再单独跑：每次 `mf try` 的基本用例就查了。禁忌检查（`commands.forbid`）不过 → 判 `forbidden`，再快也不能用（用户 12-20）。

## 流程（用户 12-20 定稿）

| # | 步骤 | 做什么 | 命令 |
|---|---|---|---|
| 1 | 需求 | 读需求和代码，写 `SPEC.md`，一张表单问齐（第 7 节理解与假设、第 8 节问题，每问带默认答案）：目标与参照实现（第 14 条，含提交号）、参考代码（类似的现有实现，agent 预填、用户可改，可派只读 explore 找；按 `/opt/myflow/templates/REFERENCE.md` 写参考卡 `notes/reference.md`，每个参考 ≤8 行，没有参考写上限推导，冻结后补数；整个任务都是小改动（不碰访存、layout，不加新 kernel）时只写一句「沿用现有实现（<文件>）」；能跑的参考列为对照，「÷参考」按它算；所有 lane 先读）、精度参考、测试文件（第 13 条）、bench（一次定全：每档、eager 与 graph，以后要关注的点也放进去、权重 0（不进验收测量）；计时接近部署，见 skill `myflow-bench`）、推送目标（URL + 分支，批准需求即批准推送）、实现禁忌与支持范围（第 5 节：按模型配置与部署脚本预填，可以空着）；偏好档案自动适用。`mf set` 填 commands（`correctness` 基本功能、`verify_extra` 其他覆盖、`forbid` 禁忌检查、`static_check` 静态核对、`fingerprint` 路径指纹，可选 `resources` 资源行、`ab` 快速 A/B）、parse / scope / metric / perf（可达峰值，peak.py 实测）、`doc.*`、`tests.paths`、`git.url`、`git.branch`（`tests.golden` 由 `mf new` 设为 true）。新的算子类别先查经验卡（`mf kb search`），需要时每个 `survey.repos` 派一个只读 explore 写 `survey.md` | `mf new <id> --repo R --goal G --target X`（示例契约：`--from /opt/myflow/templates/task.example.json`）→ `mf brief <id> --ask --default "<推荐>" "…"` → `mf decide <id> --gate spec "…" --quote "<原话>"` |
| 2 | 冻结 | bench 写好就冻结，与确认需求并行（需求有改再重冻；只加了 case 用 `--add-cases`）：mf 等整机空闲 → 基本用例 + 录金标 → bench 跑 1 遍（`freeze.repeats`）得基线，噪声取第一次验收测量。冻结前做完：用例与 bench 已有的复用，没有就写，缺金标就补；禁忌检查（脚本放受保护路径或任务目录）与支持范围两端的用例（只用 CPU 写）；有 CPU 工具时设 `commands.fingerprint`，冻结时录路径指纹；这台机器的可达峰值没测过就 `mf run <id> -- python3 /opt/myflow/skills/myflow-kernel-opt/peak.py`（每个 dtype 一次），写进 SPEC 第 3 节，照它最后一行的 `mf set` 填进 `perf.peak_tflops` / `perf.peak_tbps`。新算子先做 bootstrap M0（见「里程碑」）再以 M0 冻结 | `mf freeze <id>` |
| 3 | 计划 | 计划卡（上限估计；按“收益×把握÷成本”排序）只通知、不等批准；偏离已推送的承诺时 mf 开 plan gate 问用户。里程碑按需：小任务 1 个，直接 `--final`（不派独立复核，第 11 条；要派加 `--independent-review`）；有新 kernel、流水线或派发结构变化再加 `--docs` | `mf ms plan <id> M<k> --title … --type perf --goal "<服务的目标>" --expect 1.10 --basis "…" --ceiling X [--final [--docs] [--independent-review]] [--ask --default "…"]` |
| 4 | 方案卡 | 每条 lane 动手前按 `/opt/myflow/templates/APPROACH.md` 写 ≤15 行（参考、瓶颈类型、上限（可达峰值 · 本 kernel 现在 · 占比）、做法、怎么验证五行必填，其余有变化才写；`--touches` 含 `access` 时写每 lane 每次访存的字节数），`--touches` 写明触及的类别（`access`、`layout`、`comm`、`api`、`new-kernel`、`numerics`，都不触及写 `none`）：触及 `lanes.approach_gate`（默认 `access,layout,comm,api`）之一时 mf 开 gate `approach:<lane>`，按第 6 条问用户，批准前该 lane 的 `mf try`、`mf ab` 被拒；其余只通知、进简报，lane 直接开工（用户 12-21） | `mf lane new <id> L1 --direction "…"`（prompt 用它打印的那句，附第 13 条原文；改 kernel 再附第 16 条的对应清单）→ lane 跑 `mf lane approach <id> L1 --file <方案卡.md> --touches <类别,…>` |
| 5 | lane 循环 | lane 照用户的开发流程（偏好档案第 17 条）：按瓶颈类型从清单挑思路 → 快测 `mf try --cases`（每个尺寸档 1 个代表；不计入最佳与停滞计数、不进验收值，照常占尝试预算）或 `mf ab` → 要保留的候选（或判断接受 / 到顶时）抓 ATT 对预期、其他变体看快测（`mf note --kind att`，解释得了离可达峰值的差距就接受）→ 比参考慢就对照双方 ISA（`mf note --kind ref`）；要收线时整套 `mf try`：基本用例 + 金标 + 禁忌检查（不过判 `forbidden`）+ 资源告警 + bench（路径指纹与 lane 起点相同的 case 沿用起点的数）；同时活跃的 lane ≤ `lanes.max_active`（2），各改不同文件；不单独做逐位核对；你只看 `mf status` 与提醒，不替 lane 改代码 | lane：`mf try <id> --lane L1 --cases a,b --idea "…"` → `mf note <id> --lane L1 --kind att "…"` → `mf try <id> --lane L1 --idea "…"`；你：后台 `mf await <id>` |
| 6 | 简报 | 全程：每 2 小时及关键事件 ≤5 行（第 7 条）；用户回一句纠偏就照做（第 5、10 条），不回就继续 | `mf brief <id> --digest ["补充"]` |
| 7 | 收线验收 | 有效 lane 做完就由它自己发起；多条有效 lane 时你先建集成 lane（`lane new int --merge L1,L2`，不用 `mf try`）在它上面做，派 lane 时写明由谁发起。干净 worktree 里：功能用例 + 金标、禁忌检查 + 静态核对、验收测量（三方交替：冻结基线 / 上一里程碑 / 候选；只测指纹变了的 case，另抽哨兵；先 2 轮，看不清的补到 4 轮，维护型 2 轮不补）；运行时代码相同的结果复用；没过当场修 | `mf ms prep <id> M<k> --lane L` |
| 8 | 复核 | 中间里程碑与小任务的唯一里程碑：实现者按自检清单写提交卡片（第 11 条），你过目。其余最后一个里程碑：复核子 agent（不是实现者的会话）读收线验收的三份结果（功能含金标摘要、性能、静态核对），按第 17 条与计划卡判定、写卡片、补用例；带 `--docs` 才写入口文档与 kernels.md | `mf ms review <id> M<k> --session … --card …`（复核子 agent 记录独立复核时加 `--independent`，改派之后必须带）；复核的 prompt 用 prep 打印的那句，附第 13 条原文 |
| 9 | 推送 | 提交（提交卡片即提交信息）、tag、推送；收线验收之后就派下一个里程碑的实现者（流水线） | `mf ms close <id> M<k> --next M<k+1>` |
| 10 | 听讲 | 可选，默认不做（`doc.teachback=true` 时）：最后一个里程碑的复核记录后、close 前测一次，没过补写一轮、重新记录，不重测 | `mf teachback prep` → 三个子 agent → `mf teachback check` |
| 11 | 报告 | mf 生成报告（性能表、路径→kernel 表（bench 打印 MF_KERNEL 时）、数值有变化的形状与原因、ISA 变了的 kernel 与证据、代决事项），摘要 ≤3 行；经验卡有新发现才写（skill `myflow-learn`） | `mf note <id> --kind summary "…"` → `mf report <id>` → 用户确认后 `mf report <id> --done` |

阶段由动作自动推进：`ms plan` → 计划，`lane new` → 实现，`ms prep` → 收尾，`ms close --next report` → 报告；收尾后再计划性能里程碑会开下一轮（R2…）。结束时 `mf report <id> --done`。

## 里程碑（让用户在 GitHub 上看到进展；设计见 /opt/myflow/docs/DESIGN.md）
- 按需（用户 12-20）：小任务 1 个（计划时直接 `--final`），要分阶段推送时才 2–3 个；上限 3 个（`milestone.max_count`，新算子的 M0 也算；超出须用户同意：`--over-limit "<原话>"`），最后一个计划时加 `--final`。
  粒度：一句话 + ≤20 行伪代码 diff 能讲清，默认 ≤800 行非文档 / 非用例改动；两条冲突时个数上限优先：并进已有里程碑，超 800 行写 `--size-why`。
- 性能型必须对上一里程碑 improved（只对冻结基线“提速”的空改动会被拒）；有 case 变慢要 `--regress-why`。
- `ms close` 必须写下一步：先 `mf ms plan` 下一个里程碑（承诺），或 `--next done|report|stop|await-user`；与上次承诺不同要 `--why`。
- 推送：目标随需求一起确认（spec gate 批准时 `git.url` / `git.branch` 已设置即可），之后收尾自动推送；目标改了或当时没设，mf 才挂起 `push:…`，按铁律 6 问用户。
- 本里程碑改动或删除了已有用例 / bench（实现者或复核改的都算）：不挂 gate；`mf ms review` 记录时必须 `--tests-why` 说明为何符合测试原则（第 13 条），mf 把说明写进提交信息。违反原则的改动交给你，你问用户。
- 同一份代码重复验收测量的结论不一致时 prep 会拒绝：不要再跑一次碰运气，交给用户决定（认可时 `--verify-why`）。
- 已收尾的里程碑做错了（用户指出方向 / 做法不对）：`mf ms revoke <id> M<k> --why "…"`（只限最近收尾的一个）：集成分支、tag、bootstrap worktree 回到父提交，旧提交卡片归档，同一编号可重新计划；新的 `M<k>` 推送时，mf 请用户批准后用 force-with-lease 覆盖远端旧提交。
- 新算子：`mf ms bootstrap <id>`（需 spec gate 已批准；阶段进入“功能版”）→ 在 bootstrap worktree 做出功能正确版（须过支持范围两端的用例）+ 用例 + bench + 实现报告里的设计要点 →
  `mf ms plan <id> M0 --type feature …`（开工前要用户确认方向时加 `--ask`，gate【bootstrap】）→ `mf ms prep <id> M0 --bootstrap` → 实现者写卡片并记录（第 11 条）→ `mf ms close` → `mf freeze <id>`（默认以最新的里程碑为基线）。
- 实现者（bootstrap 子 agent 或 lane）结束时写实现报告 `<task_dir>/notes/<M 或 lane>-report.md`（lane 的开头是判断卡，其后 ≤20 行：做了什么 / 为什么 / 与计划的差异 /
  新逻辑需要哪些用例覆盖 / 已知问题 / 设计要点）；bootstrap 期间实现者按第 13 条自己写新逻辑的用例，每次小改动先跑基本功能测试。派发时在 prompt 里写明。
- 移植 / 替换类里程碑：开工前把“上游文件 → 目标文件”的对应、目标目录里已有的同名文件和调用方、要保留的现有接口写进计划，`--ask` 请用户确认（不要按上游目录结构另建一份，试点 M0 因此重做）。
- 分析 / 维护类里程碑可以不带 lane（只改文档、用例）：`mf ms prep <id> M<k>`。

## 防卡死
- plan 阶段必须给出上限估计；上限 < 目标会自动变成“需要你确认”，先问用户是否调整目标。
- 单条 lane 连续 `max_no_improve` 次无提升会被拒绝；所有 lane 都停滞 → 先按第 16 条确认到顶（ATT 能解释差距），再向用户给出“停止 / 换方向 / 延长预算”三选一。
- 改目标、预算、范围一律用 `mf set <id> key=value --why "…"`（例如 `budget.max_attempts=80`）：这些改动会显示在看板上。
- “是否在推进”由证据判定，不看自述。进展 = try / 验收测量 / ms.* / lane / freeze，以及 `mf note --kind finding|survey|plan|summary|deadend|lesson`；不带 `--kind` 的 `mf note` 与 `--kind att|ref` 只算活动（不算尝试，不清零无提升或连败计数）。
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
用中文（用户 11-29），先一句结论（验收值 vs 目标）＋ 逐 case 性能表（基线 / 新 / 对照的耗时、TB/s、TFLOPS 与占可达峰值，取自 STATUS.md 或 REPORT.md）＋ `mf status <id>` 的路线图与方向检查
＋ 刚完成里程碑的提交卡片要点（判断卡、数值有变化的形状与原因、ISA 变了的 kernel，有的话还有路径→kernel 表）＋ 下一步 / 需要你做的决定（带默认答案；先列超时按默认生效、待你确认的）。平时用简报（第 7 条）。看板：`mf serve`。
