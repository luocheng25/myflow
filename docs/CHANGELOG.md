# myflow 决定记录

> 一行一个决定：日期 · 决定 · 取代了什么 · 落点（规则或代码现在在哪）。只记过程，现行设计见 [DESIGN.md](DESIGN.md)，用法见 [README](../README.md)。
> 日期是用户做决定的日期（2026 年）；11-22 之前的决定原记在已删除的 DESIGN-v2（`git show 480b25f:docs/DESIGN-v2-milestones.md`）。

| 日期 | 决定 | 取代了什么 | 落点 |
|---|---|---|---|
| 11-20 | 开发切成里程碑：一个可评审的完整改动 = 一个提交 + tag，提交信息即提交卡片；层级 任务 → 里程碑 → 尝试 → 运行 | 只以尝试为中心的 v1 看板 | `myflow/ms.py`；DESIGN 第 3 节 |
| 11-20 | 入口文档放产品仓库的算子目录，随里程碑提交 | 备选：任务分支 `docs/dev/<task>/`、只放 myflow 里（未选） | `doc.entry` |
| 11-20 | GitHub 上只推分支 + tag；不开 draft PR，不用 GitHub Milestones / Issues | — | `mf ms close` / `push`；draft PR 列在 DESIGN「未做」 |
| 11-20 | 两种基线：增量（对上一里程碑）用于验收，累计（对冻结基线）防作弊；先成树后验收（运行时树哈希） | 只对冻结基线测 | DESIGN 3.2、3.3 |
| 11-20 | 第一次推送问你并固定 URL + 分支，之后自动；只快进、原子推送 | — | 推送目标 11-22 改为随需求批准；DESIGN 3.6 |
| 11-21 | 在 pyhip 开发 / 推送到 pyhip 时，文档、提交信息、PR 描述一律中文 | — | `core.LANG_RULES`；kernel-opt 第 9 条 |
| 11-21 | 收尾只派 1 个复核，只做一次、直接改、不打回（试点 M0 重做时三角色收尾花了 3.5 小时、冷读 3 轮） | 三个收尾角色：测试负责人 → 文档作者 → 冷读验证者 | skill `myflow-review`；12-20 起只用于最后一个里程碑 |
| 11-21 | 冷读以 5 道核心题判定、最多 2 轮；测试只审本里程碑的改动 | 冷读 10 题全对、逐行对得上代码 | 11-22 随三角色一起删除 |
| 11-21 | 只在方向 / 计划要变、有 case 变慢 >3%、推送目标时问你 | — | 现行清单：kernel-opt 第 11 条 |
| 11-21 | 授权按默认值决定（`mf delegate`），代决的事单列给你过目 | — | 11-22 改为 `mf decide --delegate`；kernel-opt 第 12 条 |
| 11-20～22 | mf 挂起的问题由编排者在对话里转达，30 分钟没转达升 crit（试点后补） | “已请用户批准”的误导提示 | kernel-opt 第 6 条；`guard`（gate_unasked） |
| 11-20～22 | 进展与汇报分开判：stale / spin / no_record / await_user / no_report；后台 `mf await`（试点后补） | 阶段超时就判原地打转 | `guard.work_evidence`；`mf await` |
| 11-20～22 | 已收尾的里程碑可撤销重做（`ms revoke`）；卡片的“下一步”由 mf 收尾时生成（试点后补） | 手写的 Next 停在 prep 时的计划 | `ms.cmd_revoke`、`ms.next_block` |
| 11-22 | 推送目标并入需求确认：批准 SPEC 即批准推送目标 | 第一次推送单独问 | `ms.spec_push_key` |
| 11-22 | 改动 / 删除已有用例不用你批准，复核记录时 `--tests-why` 说明并写进提交信息；违反测试原则才问 | 改受保护用例都挂 `oracle@` gate 等你批准 | `ms._oracle_change`；kernel-opt 第 13 条 |
| 11-22 | 提交信息转成纯文本并链接渲染版入口文档；`mf serve` 渲染 Markdown；数据位置可配置（`mf config`） | — | `render.md_text` / `md_html`；`mf config` |
| 11-22 | 裁剪 A–G：流水线；功能用例按哈希只跑一次、三方交替测量、集成 lane 不 `mf try`；删三角色与冷读（含 `templates/quiz.md`、`--accept-gaps`）；计划只在偏离承诺时问；阶段随动作推进 | 三角色收尾、冷读、`mf phase` | DESIGN 3.2、3.5 |
| 11-22 | 命令精简为 19 个（对照见文末）；之后加了 revive、teachback、doc、watch、notify、digest、ab，共 26 个 | 旧命令 | `cli.build_parser` |
| 11-22 | 测试分三类：基本功能 / 性能 / 其他覆盖，覆盖表按三类写 | 功能 / 性能两类用例、覆盖项清单 | kernel-opt 第 13 条 |
| 11-22 | 入口文档 = 给 tech lead 的设计文档：10 分钟读完、固定 7 节、正文 ≤150 行，只写当前设计 | 每个里程碑一节、≤250 行 | 12-04 改为“总入口” |
| 11-22 | 核心 kernel 的任务划分与流水线写在入口文档同目录的 kernels.md | history.md 一类的历史文档 | `templates/KERNELS.md` |
| 11-22 | 子 agent 一律 Claude Opus 5.5、推理 max | 默认模型 | kernel-opt 第 15 条；`cli.SUBAGENT_MODEL` |
| 11-22 | 性能数据带 TB/s 与 TFLOPS（含对照）：bench 行的 `flops=` / `bytes=`、`MF_REF` | 只有耗时 | skill `myflow-bench` |
| 11-22 | 隔离重做：`mf config home=… --fresh`，经验库目录可配置 | — | `mf config`；`kb` |
| 11-23 | 性能数据是最重要的交付物：主规模维度按 2 的幂细扫，`mf freeze` 检查 | 只取分档代表点 | kernel-opt 第 13 条；`perf.sweep` |
| 11-23 | 三类测试放一个文件（`basic` marker），bench 是它的 `__main__`；mf 按 AST 把末尾的性能区域算 bench | 分开的测试文件 | kernel-opt 第 13 条；`ms.bench_part`；12-20 起已有的用例与 bench 可复用 |
| 11-23 | 改 bench：在上一里程碑之上提交、`freeze --base`，用无 lane 的维护里程碑推送 | — | 12-18 不再单独发布 |
| 11-23 | 新增源码写法模板 KERNEL_SOURCE.md；kernels.md 每节改为分阶段写法 | 每节先给 Triton 风格函数 | 12-04 改写 |
| 11-24 | 在 aiter 开发时，mf 生成的提交信息（提交卡片）也用中文（手动 `git.lang=zh`） | — | kernel-opt 第 9 条 |
| 11-25 | `mf revive`：编排会话意外停止时由 GitHub Copilot CLI 接手 | — | `myflow/revive.py`；README「自动续跑」 |
| 11-25 | `gpu.count`：多卡作业一次租 N 张，全有或全无，一律独占 | 一个作业一张卡 | DESIGN 第 9 节 |
| 11-29 | 给你的汇报一律中文；子 agent 的回复、实现报告、`mf note` 也用中文 | — | kernel-opt 第 9 条；各 skill「语言」 |
| 11-29 | compute bound kernel 的优化方法，调研、计划、报告时逐个 kernel 核对；11-30 补第 11 条（优先大 tile） | — | `skills/myflow-kernel-opt/compute-bound.md`；lane skill 逐字副本 |
| 12-03 | 用 shape 做覆盖：先在已有用例的参数表里加 / 换 shape，不写专门用例 | 为单个分支写专门用例 | kernel-opt 第 13 条 |
| 12-03 | 对比数据的来源写进 SPEC 第 3 节：基线（必须）与额外对照（可选），需求确认时一起问 | — | kernel-opt 第 14 条；`templates/SPEC.md` |
| 12-03 | 入口文档的设计一节用路径表 + kernel 表 | — | 12-04 改为“总入口” |
| 12-04 | 入口文档 = 总入口：是什么与支持范围 → 用法 → 设计概要 → 性能与精度 → 测试覆盖 → 风险 → 索引 | 11-22 的 7 节、12-03 的路径表 + kernel 表 | skill `myflow-review`；`templates/ENTRY.md` |
| 12-04 | kernels.md 从前往后、分两层：展开层讲主线，理由 / 实测 / 试过不行的折叠在节末 | 11-23 的分阶段写法 | `templates/KERNELS.md` |
| 12-04 | 源码只留接口契约与关键不变量，设计叙述只在 kernels.md | 11-23 的 region 表写进源码 | `templates/KERNEL_SOURCE.md` |
| 12-04 | 写作规则：三层分工、理由跟着结论走、数字单一出处、删减以听讲为准；听讲测试 | — | skill `myflow-review`；`templates/TEACHBACK.md` |
| 12-04 | 入口文档按 GitHub 渲染检查；篇幅不计空行，单行字数不计表格行 | — | `ms.render_problems`、`ms.doc_problems` |
| 12-04 | 带 `--tests` 建立的 lane 可以改受保护用例里的期望 | lane 一律不改用例 | `mf lane new --tests` |
| 12-05 | 编号连续：删掉条目后重排，不写空号说明 | — | skill `myflow-review` 写作规则 9 |
| 12-05 | 报告的最终结果取最后收尾里程碑的累计验收值 | 取最快的一次验收测量 | `mf report` |
| 12-05 | 探测 lane（`--probe`）：只测量、永不合入，不计停滞 | — | `mf lane new --probe` |
| 12-05 | 验收测量的噪声上限 `verify.max_noise`（3%）与逐轮机器状态检查 `verify.max_regime`（2%） | — | DESIGN 第 4 节 |
| 12-06 | 设计文档的规定做成 mf 检查（`ms.design_problems`）与 `mf teachback` | 人工核对 | `myflow/teachback.py` |
| 12-06 | 流水线写成一张照代码推的流程图 | 逐段文字与稳态表格 | `templates/KERNELS.md` |
| 12-06 | 运行期间工作区被改判 `dirty_run`（无效） | — | `mf try` |
| 12-07 | 任务划分写清 wave 排布与 WG tile，固定格式 | — | 12-08 改成表格 |
| 12-08 | 任务划分改成表格：变体表（表头固定）→ grid 公式 → 例子表；第 4 节只留总览 | 12-07 的文字格式 | `ms.TASK_COLUMNS`、`EXAMPLE_COLUMNS`；`templates/KERNELS.md` |
| 12-08 | 多变体流水线写成主路径 + 改动包，`mf doc gen` 生成完整流程并嵌进任务划分表 | 每个变体各画一张、一张图写满变体分支 | `myflow/docgen.py` |
| 12-08 | 听讲的展开层保留折叠标题（▸ 标题） | 整块去掉 | `ms.expanded_layer` |
| 12-09 | 流程图首行「常量：」、循环写成带起止的 `for`、用词按 M / N / K 分块；主路径图下一行「记号：」；改动包标题写改了什么 | 12-06 的「序言 → 稳态 → 收尾」 | `templates/KERNELS.md`；`ms.design_problems` |
| 12-09 | 验收测量按运行时树复用：只差文档 / 用例的提交不再重测 | 每个提交重做 ABBA | `ms.same_runtime`、`ms._pick_verify` |
| 12-09 | `mf watch` / `mf notify`：告警推到 webhook | 只能到看板拉取 | `myflow/notify.py` |
| 12-09 | 维护 / 分析型里程碑只改了文档或用例时 prep 不测性能；空闲门禁给 mf 自己的作业留 30 s 收尾 | — | `ms.cmd_prep`；`runner.gate_snapshot` |
| 12-09 | 任务 done 之后再计划里程碑就重开任务 | — | `ms.cmd_plan` |
| 12-10 | WG tile = 一个 WG 从开始到结束算的全部输出，WG 内循环的写「总量（每次的块 × 次数）」 | 一次处理的块 | `templates/KERNELS.md` |
| 12-18 | 每任务至多 3 个里程碑（M0 也算，超出要用户原话），最后一个 `--final`；同时至多 2 条活跃 lane | 不限 | `milestone.max_count`、`lanes.max_active`；12-20 改为按需（小任务 1 个） |
| 12-18 | 入口文档与 kernels.md 只在最后一个里程碑写一次；听讲只测一次，没过补写一轮、不重测 | 每个里程碑更新入口文档、听讲多轮 | `ms.py` 的复核 prompt；`teachback.signal`；12-20 改为按需（`--docs`）、听讲可选 |
| 12-18 | 金标（`tests.golden`）与默认判定：数值有变化而误差没涨超上限、ISA 变了而不慢都自动通过，列进报告 | 单独的逐位核对 | `myflow/golden.py`；kernel-opt 第 17 条 |
| 12-18 | bench 在需求阶段一次定全，计时口径接近部署（冷缓存） | 同一组权重背靠背重放 | skill `myflow-bench` |
| 12-18 | 冻结前等整机空闲（`freeze.idle_machine`） | 只看租到的卡 | `mf freeze` |
| 12-18 | 重新冻结后新 lane 从冻结提交出发，prep 拿它当上一里程碑那一臂 | 11-23 的无 lane 维护里程碑 | `mf lane new`；`ms.cmd_prep` |
| 12-18 | 静态核对 `commands.static_check`（不占卡、不在契约内）；`mf try --extra`；维护型 prep 2 轮（`verify.pairs_maint`） | — | `ms._static_check`；`mf try`；12-20 起收线不再要求 `--extra` |
| 12-18 | 清理：删除 DESIGN-v2-milestones.md，`docs/DESIGN.md` 成为唯一的现行设计，决定记录移到本文件 | DESIGN-v2 的分期计划、§9.1、§10 | `docs/` |
| 12-18 | 清理：`mf ms role` 别名与隐藏参数删除 | 11-22 的“`ms role` 旧写法仍可用” | `cli.py` |
| 12-18 | 清理：术语统一——验收测量（prep 的同卡交替测量，记录 `V<n>`）、复核（只指复核子 agent）、入口文档 / kernel 设计说明 / 设计文档、提交卡片 / 经验卡 | “复核”“设计文档”一词两义 | README、skill、模板、mf 输出 |
| 12-18 | 清理：中间里程碑不再检查入口文档质量，只在 `--final` 里程碑与报告阶段查 | 每个里程碑都查骨架 | `guard.direction`（质量） |
| 12-18 | 清理：删除从未生效的 `milestone.max_hours`；`scope.ignore` 进默认值；示例的 `doc.max_lines` 改为 150 | — | `core.DEFAULTS`；`templates/task.example.json` |
| 12-18 | 清理：示例按现行流程重写；torch-rmsnorm 改成单文件 `test_rmsnorm.py`，作为测试与 bench 的参考写法 | 分开的 `test_kernel.py` + `bench.py` | `examples/` |
| 12-18 | 清理：删掉只服务 11-22 前记录的展示代码（假设台账、三角色 / 冷读列、qa.md、oracle@ gate 清理、听讲多轮比较）；影响数字与审计的旧记录兼容保留，加旧日志回放用例 | — | `core` / `render` / `ms`；`tests` |
| 12-18 | 清理：展示改正——三方交替不再写成“同卡 ABBA”、阶段条不再恒显示跳过的验收测量一步、0.5% 的门槛不再显示成 0%、集成 lane 的验收测量不再显示成 ANone | — | `render` / `ms` / `cli` / `guard` |
| 12-18 | 清理：经验卡按现行流程复查（删 4、并 1、改 16，余 47 张，evidence ≤3 条）；skill `myflow-learn` 补“mf / 流程变了要复查流程类卡、规则里已有的不写卡”等规则 | — | `knowledge/`；skill `myflow-learn` |
| 12-20 | 流程定稿为 11 步：需求 → 冻结 → 计划 → 方案卡 → lane 循环 → 简报 → 收线验收 → 复核 → 推送 → 听讲（可选）→ 报告（依据：chat 与 myflow 对比分析（12-20）的定稿） | 12-18 的 8 个阶段 | skill `myflow-kernel-opt`「流程」；README |
| 12-20 | 需求表单加「实现禁忌」与「支持范围」一栏，agent 按模型配置与部署脚本预填，可以空着；支持范围两端的 shape 进基本用例 | SPEC 第 5 节只有「约束」 | `templates/SPEC.md` 第 5 节；kernel-opt 第 13 条 |
| 12-20 | 禁忌检查 `commands.forbid`：只用 CPU，每次 `mf try` 在基本用例之后、bench 之前跑，不过判 `forbidden`，prep 也跑；非空时计入度量契约 | — | skill `myflow-bench`；DESIGN 第 8 节 |
| 12-20 | 用户偏好档案：从 chat 里反复出现的纠偏提炼 10 条，所有子 agent 开工前读；PR 描述与评审回复只在专门的 PR 任务里适用 | — | `skills/myflow-kernel-opt/user-profile.md` |
| 12-20 | 冻结：bench 写好就冻结、与确认需求并行（需求有改再重冻），bench 只跑 1 遍、噪声取第一次验收测量；已有的用例与 bench 复用，没有就写，金标必须有、缺就在冻结前补；`mf new` 默认 `tests.golden=true` | bench 跑 3 遍；金标由编排者在需求阶段打开 | `freeze.repeats`；kernel-opt 第 13 条 |
| 12-20 | 第一次计划只通知、不等批准，偏离已推送承诺的计划仍问；里程碑按需：小任务 1 个，最多 3 个 | 第一次计划等用户批准 | `mf ms plan`；kernel-opt 第 11 条 |
| 12-20 | 方案卡：lane 动手前 ≤15 行（`mf lane approach`）；新 kernel 带 `--new-kernel` 挂 gate `approach:<lane>` 等用户点头，批准前 `mf try` 被拒；没有方案卡不能 `mf try`（集成、探测 lane 与 `lanes.approach=off` 例外） | 方向只在计划门把关 | `mf lane approach`；skill `myflow-lane`；DESIGN 2.4；12-21 改为按触及类别等点头（`--touches`） |
| 12-20 | 简报：`mf digest` ≤5 行，汇报用 `mf brief --digest`，每 2 小时（`budget.report_min` 120）及关键事件一次；`mf watch --digest-h` 推到 webhook | 用户问「状态」；`report_min` 60 | `mf digest`；kernel-opt 第 7 条；DESIGN 2.4 |
| 12-20 | 路径指纹 `commands.fingerprint`（`MF_FP` 行，bench 认 `MF_CASES`）：`mf try` 不跑与 lane 起点指纹相同的 case；验收测量只测与上一里程碑不同的 case，另抽 `verify.sentinels`（2）个哨兵，偏离就全部计时 | 每次全部 case | DESIGN 3.2；skill `myflow-bench` |
| 12-20 | 验收测量先粗后细：先 2 轮（APB、BPA），只给看不清的 case（增量变化在 `verify.decide_lo` 1% 与 `decide_hi` 4% 之间，或整体离门槛不到 decide_lo）补到 `verify.pairs`；维护型不补，显式 `--pairs N` 照旧 | 全部 case 测满 4 轮 | DESIGN 3.2 |
| 12-20 | 收线验收 = `mf ms prep`：有效 lane 做完由它自己发起，没过当场修；收线不再要求 `mf try --extra` | lane 收线跑 `--extra`，编排者另做 prep | skill `myflow-lane`「结束」；DESIGN 3.4 |
| 12-20 | 中间里程碑不派复核：实现者按自检清单（每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因）写提交卡片，`mf ms review --session <本会话>`，编排者过目；独立复核只留给最后一个里程碑 | 每个里程碑一个独立复核 | skill `myflow-lane`、`myflow-review`；DESIGN 3.4 |
| 12-20 | 文档按需：只有新 kernel、流水线或派发结构变化时，最后一个里程碑带 `--docs`，复核才写入口文档与 kernels.md；听讲可选（`doc.teachback`，默认 false） | 最后一个里程碑必写设计文档、必做听讲 | `mf ms plan --docs`；`templates/TEACHBACK.md` |
| 12-20 | 报告由 mf 生成，摘要 ≤3 行；经验卡有新发现才写 | 报告阶段照例沉淀经验卡 | skill `myflow-learn` |
| 12-20 | agent 做法：问用户时每个问题带默认值、先做可逆的部分；回答先一句结论、再 file:line、需要时表或图，不用没定义过的代号 | — | kernel-opt 第 11 条；12-21 加默认答案超时生效（`ask.default_min`） |
| 12-20 | 不做：mf 机械事实卡（内容太多，看不过来）、PR 描述草稿（只在专门的 PR 任务里写）；结对模式可选 | — | DESIGN「未做」；12-21 起路径→kernel 表除外 |
| 12-21 | 长任务默认在 Copilot CLI 里编排（tmux + `mf revive`），VS Code 只用来对话；占卡的重活交给后台工人，等待只用带超时的终端命令或 `mf await --max-min`；`mf watch` 也推送编排者空转（warn 级的 `stale`）；来源：mynotebook 验证（12-21） | 在 VS Code 对话里编排，`mf watch` 只推 crit / ask | kernel-opt 第 8 条；`mf watch`；DESIGN 第 5 节 |
| 12-21 | 用户问「状态」时直接用 `mf digest`（或 STATUS.md）作答，不打断正在跑的子 agent；来源：mynotebook 验证（12-21） | 「状态」也回简报（没写不打断子 agent） | kernel-opt 第 7 条；DESIGN 2.4 |
| 12-21 | 说「到顶」前要有证据：离三层上限（架构峰值 / 指令模型上限 / 同读写量实测上限）还差多少、compute-bound.md 与 memory-bound.md 里还有哪些没试；没有直接证据就换思路继续；来源：mynotebook 验证（12-21） | 无提升就给「停止 / 换方向 / 延长预算」三选一 | kernel-opt 第 16 条；skill `myflow-lane`「结束」 |
| 12-21 | 新增 memory-bound.md：先判断瓶颈与三层上限、五个直觉、访存 / 占用与排班 / 算法与派发 13 个手段与实测、指标变好不等于变快、FlyDSL 的坑；改这类 kernel 时逐条对照，实现报告逐条写已做 / 试过无效 / 不适用 / 未验证；来源：mynotebook 验证（12-21） | 只有 compute bound 的 11 条 | `skills/myflow-kernel-opt/memory-bound.md` |
| 12-21 | 新增 common-mistakes.md：改完先看最终 ISA（wait、指令顺序、VGPR / LDS 台阶、spill、v_pk）再上 GPU，10 条常见错误与防法；lane 自检与最后一个里程碑的复核逐条查；来源：mynotebook 验证（12-21） | — | `skills/myflow-kernel-opt/common-mistakes.md`；skill `myflow-lane`、`myflow-review` |
| 12-21 | 偏好档案补 4.1 的 8 类要求与 mynotebook 偏好文件里的条目（16 B 访存、g / r / s 命名、测量细则、快速测、伪代码和图、一份追加式记录……）；注释语言按仓库：要提 PR 的上游仓库用英文，自己的仓库沿用现有风格；来源：mynotebook 验证（12-21） | 10 条；「代码注释不用中文」 | `skills/myflow-kernel-opt/user-profile.md` |
| 12-21 | 方案卡模板：做法、数据流、访存方式与每 lane 每次访存的字节数、寻址宽度、layout、tile 与同步、瓶颈类型、三层上限、触及的实现禁忌，正文 ≤15 个非空行；来源：mynotebook 验证（12-21） | 只列数据流、访存方式与寻址宽度、tile 与同步、禁忌 | `templates/APPROACH.md`；skill `myflow-lane` |
| 12-21 | SPEC 第 3 节「参照实现」：要比的实现开工时列全（含提交号），冻结时一起测；中途新增算目标变更（`mf set` + 重冻）；来源：mynotebook 验证（12-21） | 额外对照（可选） | `templates/SPEC.md`；kernel-opt 第 14 条 |
| 12-21 | bench 契约：校验被计时的那次输出、随机权重、单次计时 ≥100 µs、计时前先不计时跑一遍、每次运行打印 `MF_ENV`（冻结时没有会提示，验收测量各臂不一致告警）；来源：mynotebook 验证（12-21） | — | skill `myflow-bench`；DESIGN 3.2、第 8 节 |
| 12-21 | 资源行 `commands.resources`（`MF_RES`，只用 CPU）：`mf try` 后与 lane 起点比（起点没有的 kernel 从 0 算起，waves 只和已知值比），出现 spill、waves 变少、vpk、循环内 vmcnt(0) 告警，不判失败；超时用 `budget.forbid_timeout_s`；与 static_check 一样不在度量契约内，可共用同一个工具；来源：mynotebook 验证（12-21） | — | skill `myflow-bench`；`mf try`；DESIGN 第 8 节 |
| 12-21 | 成绩必须由目标实现本身取得：`commands.forbid` 的示例加「dispatch 选中的 kernel 必须属于本任务」；来源：mynotebook 验证（12-21） | — | skill `myflow-bench`；DESIGN 第 4 节 |
| 12-21 | 快速 A/B：`commands.ab` 与 `mf ab`（`MF_AB_A` / `MF_AB_B` / `MF_CASES` / `MF_AB_ROUNDS`，默认 24 轮，`MF_AB` 行）：小改动先只测受影响的 kernel（默认两版路径指纹不同的 case，没有指纹工具时全部，`--cases` 可指定），有收益再 `mf try`；改动碰了受保护的测试或 scope 外的文件时拒绝，交给 `mf try` 记录；不算尝试、不进验收值，不在度量契约内；来源：mynotebook 验证（12-21） | 每个小改动都跑整套 `mf try` | `mf ab`；skill `myflow-lane`、`myflow-bench`；DESIGN 第 8 节 |
| 12-21 | 权重为 0 的 case 不进验收测量；`mf freeze --add-cases` 增量冻结（运行时代码不变、只加了 case 时只测新增或指纹变了的；新 case 只从 `commands.fingerprint` 打印的 MF_FP 认）；来源：mynotebook 验证（12-21） | 验收测量计时全部 case；加 case 整体重冻 | `mf freeze`、`mf ms prep`；DESIGN 3.2 |
| 12-21 | 收益判定：配对比值的 IQR 跨过 1 记「持平」；指纹没变却测出差异标「测量问题」，哨兵偏离标「测量可疑」；来源：mynotebook 验证（12-21） | 只看中位数与门槛 | `mf ms prep`、`mf ab`；DESIGN 3.2 |
| 12-21 | 提交卡片：实际怎么改写成 ≤20 行伪代码（变量名对齐代码），流水线、layout、多卡分工变了附一张图；里程碑写 `M<k>`、批大小写 `M=<k>`；`--idea` 写成「假设：…；改动：…」，mf 生成「尝试记录」；来源：mynotebook 验证（12-21） | 卡片只有文字 | skill `myflow-lane`、`myflow-review`；DESIGN 3.4 |
| 12-21 | 默认答案：问用户用 `mf brief --ask --default "<推荐答案>" "<问题>"`（`mf ms plan --ask --default` 同）；`ask.default_min`（默认 30，0 = 不自动）分钟没答复，mf 记 `by="timeout"` 的决定并推送，只继续可撤回的工作，`mf await` 返回，`mf status`、`mf digest` 列出未确认的超时决定；有未确认的超时决定时 mf 拒绝不可撤回的操作：`mf ms push`、`mf ms close` 的推送（收尾照做，推送扣下）、冻结后再冻结（含 `--add-cases`）、`mf ms revoke`、`mf report --done`、`mf set` 改目标 / 度量契约或放宽验收（REFREEZE_KEYS、GOALPOST_KEYS 与容差 tests.golden、tests.golden_growth、verify.max_case_regress、verify.max_noise；`--by user` 不受限）；`--default` 只能跟 `--ask`，mf 自己挂的门不会超时生效；spec 按默认生效不算批准推送目标；之后的 `mf decide --gate` 即确认（同一个门的几条一次确认），与默认不同就撤回按默认做的部分；来源：用户 12-21 | 带默认值，但答复前一直等（12-20） | kernel-opt 第 2、11 条；`mf brief`、`mf ms plan`；DESIGN 2.5 |
| 12-21 | 方案卡按触及类别等点头：`mf lane approach … --touches <类别,…>` 必填（都不触及写 `none`；`access`、`layout`、`comm`、`api`、`new-kernel`、`numerics`），触及 `lanes.approach_gate`（默认 `access,layout,comm,api`）之一才等点头，其余只通知；新 kernel 本身、确定性不再单独要点头，`--new-kernel` 保留为别名；`瓶颈类型`、`三层上限`、`访存方式` 三行必填（访存方式有变要写每 lane 每次访存的字节数），缺了拒绝；访存方式或 layout 变了而没写对应类别只告警；来源：用户 12-21 | 12-20 的「新 kernel 默认要点头」 | `mf lane approach`；skill `myflow-lane`；`templates/APPROACH.md`；DESIGN 2.4 |
| 12-21 | 路径→kernel 表：bench 可打印 `MF_KERNEL case= path= kernel= us= [tflops=] [tbps=] [peak_pct=]`，mf 按路径分组生成路径→kernel 表（最多 12 行，峰值占比先用 `peak_pct`）：提交卡片里放在「性能」之后、「数值」之前，只列本次计时的 case（基线 µs → 现在 µs），表下写沿用与权重 0 的个数；`mf report` 每个 case 取最近一次计时的数并标来源，权重 0 的不进表；冻结时 bench 没打印提示一次；其他事实卡仍不做；来源：用户 12-21 | 不做事实卡（12-20） | skill `myflow-bench`、`myflow-review`；DESIGN 3.4 |
| 12-21 | 异常性能排查单列为 skill `myflow-perf-anomaly`，只在数字可疑时用（太好、不稳、收线验收复现不了、和历史验证过的对不上，或要解释某条路径的时间花在哪个 kernel）：校验被计时的那次输出、`MF_ENV` 测量环境、测量协议（6.3）、`MF_KERNEL` 与路径→kernel 表、常见“假提速”与防法都移过去；一般任务不增加开发量，冻结不再提示没打印 MF_ENV / MF_KERNEL；来源：用户 12-21（第二次） | bench 契约要求校验被计时输出并每次打印 MF_ENV，冻结时提示 MF_KERNEL（12-21 第一次） | `skills/myflow-perf-anomaly/SKILL.md`；skill `myflow-bench` |
| 12-21 | 写用例和 bench 只查三条：权重和输入用随机数、单次计时 >100 µs（太短就在一次计时里连调多次再除）、计时前加 warmup；SPEC 模板的 bench 一行同步；来源：用户 12-21（第二次） | bench 契约五条（12-21 第一次） | skill `myflow-bench`「计时协议」；`templates/SPEC.md` |
| 12-21 | 参照实现只在冻结时测：mf 只在冻结（含 `--add-cases`）的 bench 运行设 `MF_REFS=1`，bench 只在 `MF_REFS=1` 时测参照实现、打印 `MF_REF`，其他运行不花这份时间；来源：用户 12-21（第二次） | 每次运行都测参照实现 | skill `myflow-bench`；`templates/SPEC.md` 第 3 节；DESIGN 第 8 节 |
| 12-21 | 方案卡的「三层上限」简化为「上限」：可达峰值 X · 本 kernel 现在 Y · 占 Z%；可达峰值用 `peak.py` 每台机器每个 dtype 测一次（`MF_PEAK` 行），写进 SPEC 第 3 节「器件可达峰值」，lane 沿用；旧写法「三层上限」mf 仍认；指令模型上限只在找方向时用；到顶的证据改为离可达峰值还差多少、两份清单还有哪些没试；来源：用户 12-21（第二次） | 三层上限（架构峰值 / 指令模型上限 / 同读写量实测上限，12-21 第一次） | `templates/APPROACH.md`；memory-bound.md 第 1 节；`skills/myflow-kernel-opt/peak.py` |
| 12-21 | 逐条对照两份清单（compute-bound.md、memory-bound.md）保持不变，先试用；来源：用户 12-21（第二次） | — | kernel-opt 第 16 条 |
| 12-21 | 卡片的伪代码与图改为可选：默认不写，用户要求时、或最后一个里程碑写入口文档时再加；里程碑写 `M<k>`、批大小写 `M=<k>` 保留；来源：用户 12-21（第二次） | 卡片「实际怎么改」写成 ≤20 行伪代码并附图（12-21 第一次） | skill `myflow-lane`、`myflow-review`；DESIGN 3.4 |
| 12-21 | 收线验收不再用参照实现查机器状态：`verify.max_regime` 只在 bench 在验收测量里也打印 MF_REF 时才查，按默认写法（`MF_REFS=1` 只在冻结时）不查；宿主机限频这类问题交给 skill `myflow-perf-anomaly`（MF_ENV、空闲门禁）；来源：用户 12-21（第二次） | 每轮用参照实现对冻结时的几何平均查机器状态（12-05） | DESIGN 第 4 节；README 契约块 |
| 12-21 | 「占峰值」改用 peak.py 实测的可达峰值：`perf.peak_tflops` / `perf.peak_tbps` 填实测值，peak.py 最后打印一行可照抄的 `mf set <task> perf.peak_tflops=<值> perf.peak_tbps=<值>`（peak_tflops 按任务的 dtype，peak_tbps 默认 read，读写各半的 kernel 用 copy）；来源：用户 12-21（第二次） | 器件规格峰值 | `perf.peak_*`；`templates/SPEC.md` 第 3 节；skill `myflow-bench` |
| 12-21 | lane 的循环照用户自己开发 kernel 的流程走：找参考代码 → 用例与 bench（需求阶段定）→ 按瓶颈类型试思路、抓 ATT 对预期、比参考慢就读参考 → 结束；没有参考时以上限推导为指导、以 profiler / ATT 为观测手段；来源：用户 12-21（第三次） | 改 → `mf try` 整套 → 读数的循环 | 偏好档案第 17 条；skill `myflow-lane` 的循环；DESIGN 2.6 |
| 12-21 | 参考卡（K1）：编排者在需求阶段按 `templates/REFERENCE.md` 写 `notes/reference.md`（可派只读 explore），所有 lane 先读；有参考时每个 ≤8 行（代码位置、数据流、tile 与流水、每 lane 访存宽度、各尺寸档冻结时的 MF_REF、沿用什么），没有参考时写上限推导（每档工作量与最少读写字节 ÷ 可达峰值 = 时间下限）；SPEC 表单加「参考代码」，agent 预填、用户可改；来源：用户 12-21（第三次） | — | `templates/REFERENCE.md`；`templates/SPEC.md` 第 3 节；kernel-opt 流程第 1 步 |
| 12-21 | 快测（K2）：探索时 `mf try --cases a,b`（每个尺寸档 1 个代表）或 `mf ab`，只计时这几个 case，不计入最佳与停滞计数、不进验收值，照常占尝试预算，正确性或禁忌失败计入连败（与 `--quick`、`--no-bench` 互斥）；整套 bench 只在要收线时跑；来源：用户 12-21（第三次） | 每次 `mf try` 都跑整套 bench（指纹相同的沿用） | `mf try --cases`；skill `myflow-lane` 第 3 步 |
| 12-21 | ATT 对预期（K3）：每个能用的实现抓一次 ATT（`mf run --machine-exclusive`，没有 ATT 工具时先用 rocprof 计数器），记 `mf note --kind att "预期 …；实测 …；差距去向 …；结论：接受 / 继续"`；到顶 = ATT 能解释离可达峰值的差距，两份清单仍是找思路的来源，逐条对照不变；来源：用户 12-21（第三次） | 说到顶前要有证据：离可达峰值还差多少、两份清单还有哪些没试（12-21 第二次） | `mf note --kind att`；kernel-opt 第 16 条；common-mistakes.md 第 8 条 |
| 12-21 | 比参考慢就读参考（K4）：mf try 的提醒列出比参考慢的 case，下一步固定是 dump 双方 ISA，比 ds_write / VALU / waitcnt / MFMA 条数、tile、访存宽度、LDS 用量，结论记 `mf note --kind ref`；没有参考时离上限推导远的尺寸档用 profiler / ATT 定位；来源：用户 12-21（第三次） | — | `mf note --kind ref`；skill `myflow-lane` 第 7 步 |
| 12-21 | 判断卡（K5）：lane 的实现报告、给编排者的结果、提交卡片和编排者讲 lane 的简报开头都是 ≤6 行判断卡（瓶颈类型；占可达峰值 中位、最低；÷参考 中位、最慢；ATT 时间去向、能否解释；下一步 / 结论）；mf try 输出「判断：…」一行，卡片骨架最前面是「## 判断卡」，占可达峰值、÷参考与 ATT 行由 mf 填；复核的最终卡片同样；来源：用户 12-21（第三次） | — | skill `myflow-lane`、`myflow-review`、kernel-opt 第 7 条；DESIGN 2.6、3.4 |
| 12-21 | 方案卡瘦身（K6）：必填 5 行——参考、瓶颈类型、上限、做法、怎么验证；数据流、访存方式、寻址宽度、layout、tile 与同步、实现禁忌、预期收益有变化才写；`--touches` 含 `access` 时 `做法` 或 `访存方式` 行要写每 lane 每次访存的字节数；来源：用户 12-21（第三次） | 瓶颈类型、上限、访存方式三行必填，访存方式有变就写字节数（12-21 第二次） | `templates/APPROACH.md`；DESIGN 2.4 |
| 12-21 | `mf note --kind att\|ref` 只算活动：不算尝试，不清零无提升或连败计数；来源：用户 12-21（第三次） | — | DESIGN 2.6、第 5 节；README 命令表 |
| 12-21 | 小任务不派独立复核（R1）：最后一个里程碑同时是唯一的里程碑、各 lane 的方案卡都没触及 `new-kernel`、计划没带 `--docs` 时，和中间里程碑一样由实现者按自检清单写卡片并 `ms review`，编排者过目后收尾；`mf ms plan … --final --independent-review` 强制派，prep 的输出与 `mf status <任务> M<k>` 的「复核方式」写明走哪种；prep 之后条件变了（如有方案卡触及 `new-kernel`），mf 每次提醒改派，收尾要等 `mf ms review … --independent` 记录的独立复核；来源：用户 12-21（第四次） | 最后一个里程碑一律派 1 个独立复核（12-20） | kernel-opt 第 11 条与流程第 8 步；skill `myflow-review`、`myflow-lane`「结束」；DESIGN 3.4 |
| 12-21 | ATT 只对要保留的候选抓（R2）：只在本线当前最好的候选（要保留的）或要判断接受 / 到顶时抓，其他变体用 `--cases` 快测的结果判断；来源：用户 12-21（第四次） | 每个能用的实现抓一次 ATT（12-21 第三次） | skill `myflow-lane` 循环第 6 步；kernel-opt 第 16 条与流程第 5 步；DESIGN 2.6 |
| 12-21 | 小改动不写长参考卡与逐条对照（R3）：`--touches` 不含 `access`、`layout`、`new-kernel`（不碰访存、不碰 layout、不加新 kernel）的改动，参考卡、方案卡的「参考」行和实现报告里的逐条对照都只写一句「沿用现有实现（<文件>）」，不按 18 条或 11 条逐条写；编排者在需求阶段判断整个任务都是这类小改动时，参考卡就写这一句；来源：用户 12-21（第四次） | 参考卡每个参考 ≤8 行或上限推导、改 kernel 一律逐条对照两份清单（12-21 第三次 / 12-21） | `templates/REFERENCE.md`、`templates/APPROACH.md`；kernel-opt 流程第 1 步与第 16 条；skill `myflow-lane`；memory-bound.md、compute-bound.md 开头 |
| 12-24 | 子 agent 与 `mf revive` 的默认模型改为 Claude Opus 5.6，推理强度仍为 max | Claude Opus 5.5（11-22） | kernel-opt 第 15 条；`cli.SUBAGENT_MODEL`；`revive.DEFAULTS` |
| 12-24 | 先查均衡：分析性能差距（对可达峰值、对参考、两次测试之间）的第一步是查每个 CU 的活是否一样多——分到的任务数、MoE 每块的 padding 行数、尾块；不一样就按最忙的 CU 算下限，剩下的再归因；`mf note --kind att` 加「均衡 …」，缺了只提醒 | ATT 记录写预期、实测、差距去向、结论（12-21 第三次） | memory-bound.md 第 1 节「先查均衡」；skill `myflow-lane` 循环第 6、7 步、`myflow-perf-anomaly` 第 1 节；kernel-opt 第 16 条；common-mistakes.md 第 11 条；偏好档案第 18 条；`cli.ATT_PARTS` |

## 旧命令对照（11-22 命令精简）

| 旧 | 新 |
|---|---|
| `phase <p>` | 阶段随动作自动推进；结束用 `report --done` |
| `asked <id> <key>` | `brief <id> --gate <key> "问了什么"` |
| `delegate --hours H --quote "…"` / `--off` | `decide <id> --delegate H "<原话>"` / `--delegate 0 "…"` |
| `ping "…"` · `ack <id> N "…"` | `note "…"` · `note <id> --ack N "…"` |
| `stop "…"` | `steer <id> --stop "…"` |
| `budget --attempts +N` | `set <id> budget.max_attempts=<N> --why "…"` |
| `verify` · `verify --against M<k>` | `ms prep` 自己做验收测量 |
| `ceiling X "依据"` | `ms plan … --ceiling X --basis "…"` |
| `hyp add/set` | `note --kind plan\|finding\|deadend`（写明证据 A7 / V3） |
| `show` · `ms show` · `tail` · `watch`（旧的查看命令；现在的 `watch` 是告警推送） · `render` · `guard` · `gpu` | `status`（`status <id> M3`、`status <id> A7`、`--lane`） |
| `audit` | `report`（每次都审计） |
| `ms role` | `ms review`（12-18 起旧写法删除） |
| `doc render` | prep / close 自动渲染 |
| `kb index` · `kb lint` | `kb check` |
| `tools` | lane brief 自动列出任务的 `tools/` 脚本 |
