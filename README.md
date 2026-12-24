# myflow — 长时间 GPU kernel / 新算子开发的轻量流程

让 agent 按**里程碑**开发或优化 kernel：每个里程碑是 GitHub 上的一个提交，性能数字由 mf 测出、可从原始日志重算，你只在少数几个点回答问题。
纯 Python 标准库（≥3.8）、零依赖；不改你的仓库（每条实现线一个 git worktree）。

你只需要看三样东西：
1. **GitHub 上的里程碑提交**：一个里程碑 = 一个提交 + tag，提交信息就是它的提交卡片：开头 ≤6 行判断卡（瓶颈类型、占可达峰值、÷参考、ATT 时间去向与能否解释、下一步），然后是做了什么、为什么、与计划的差异、覆盖、已知问题、性能、数值、尝试记录、下一步（伪代码与图默认不写，你要时再加）。中间里程碑看卡片就够了。
2. **入口文档**（`doc.entry`，如算子目录下的 README.md）：总入口，读它决定能不能用、怎么用、性能与测试到什么程度；10 分钟答得出做什么、整体怎么做、为什么、做到什么程度、风险在哪。
   每个 kernel 怎么做写在同目录的 kernel 设计说明 `kernels.md`（两者合称设计文档）。只写当前设计，正文 ≤150 行；按需写：有新 kernel、流水线或派发结构变化时，
   在最后一个里程碑由复核子 agent 写一次，其余任务只有提交卡片。
3. **测试覆盖表**（入口文档第 5 节；没写入口文档时看卡片的「覆盖」）：按三类列出测了什么——基本功能测试（少而快，每次改动先跑）、性能测试、其他覆盖测试（只测前两类覆盖不了的，写明原因）；不看代码也能判断可靠性。

过程中不用盯：每 2 小时及关键事件（lane 开 / 关、方案卡、违反禁忌、里程碑）你会收到 ≤5 行简报，想纠偏就回一句。

## 安装
```bash
ln -s /opt/myflow/bin/mf /usr/local/bin/mf   # 可选：放进 PATH（否则用 /opt/myflow/bin/mf）
mf install-skills --user                      # 6 个 skill 链接到 ~/.copilot/skills、~/.claude/skills（或 --project <repo>）
mf config tasks_dir=/data/myflow/tasks        # 可选：任务数据放到别处（mf config 查看当前值与来源）
examples/toy/demo.sh                          # 可选：约 20 秒的 CPU 演示，然后 MYFLOW_HOME=~/.myflow-demo/home mf status demo
```

## 如何使用（以一个新算子任务为例）

**1. 用一句话开始。** 说清做什么、对标什么、推到哪里：
> 用 myflow 按里程碑开发 pyhip 的 MoE A8W4（PTPC）算子，功能正确，性能对标 aiter_ptpc，推送到 github.com/luocheng25/pyhip

编排 agent 按 skill `myflow-kernel-opt` 工作：建任务（`mf new`），读代码，写 `SPEC.md`；bench 在这时一次定全（每档、eager 与 graph，按部署口径冷缓存计时）。
你的偏好（[用户偏好档案](skills/myflow-kernel-opt/user-profile.md)：改动最小、对齐上游、测试少而准、全局访存每 lane 16 B、性能给到每个 kernel……）自动带入，所有子 agent 开工前都读。

**2. 必答只有一次：需求表单。** agent 一次问齐它的理解与假设、待你回答的问题、性能目标与参照实现（要比的实现开工时列全，含提交号；只在冻结时测一次）、
参考代码（agent 预填类似的现有实现，你可改；它写成参考卡 `notes/reference.md`，所有 lane 先读；没有参考时写上限推导，整个任务都是小改动（不碰访存、layout，不加新 kernel）时只写一句「沿用现有实现（<文件>）」）、精度参考、推送目标（URL + 分支），
以及**实现禁忌与支持范围**（agent 按模型配置与部署脚本预填，你改或补；没有特别要求可以空着）：
- **实现禁忌**：实现上不许做的事，如「可能超过 2 GiB 的张量不用 32 位 buffer 寻址」「不改量化方案」「不改接口」。能机检的写成禁忌检查（只用 CPU，几秒），每次尝试都查，违反了再快也不能用。
- **支持范围**：真实部署必须支持到哪，如「上下文 1 到 1M token，TP2 / 4 / 8，BF16 与 FP8」；两端各一个 shape 放进基本用例。

你回答（或说“按建议”），它用 `mf decide <任务> --gate spec "<决定>" --quote "<你的原话>"` 记下。批准需求就同时批准了推送目标，之后推送不再单独问；
计划卡只通知你、不等批准，想改就说。

其余只在例外时问你：触及访存、layout、通信方式或对外接口的方案卡（见下）、偏离已推送承诺或换方向的计划、单例慢过约定上限且调不回来、输出语义变了、用例改动违反测试原则、超预算、覆盖远端。
每个问题都带默认答案：agent 问完先按默认做可逆的部分；30 分钟（`ask.default_min`）没答复，mf 按默认记下决定并推送给你，之后只继续可撤回的工作。
在你确认之前，mf 拒绝不可撤回的操作：推送（`ms close` 照常收尾，只扣下推送）、冻结后再冻结、撤回里程碑、结束任务、改目标或度量契约、放宽验收与容差（你自己 `mf set --by user` 不受限）；
mf 自己挂的门（方案卡等点头、推送确认）不会超时生效，推送目标也只认你亲自批准的需求。你之后的答复就是确认，与默认不同时 agent 撤回按默认做的部分。

**3. 里程碑按需：小任务 1 个，至多 3 个（超出要你同意）。** 例如一个新算子：
- **M0 功能版**：实现者在 bootstrap worktree 做出功能正确的版本，带用例和 bench，须过支持范围两端的用例。收尾后 `mf freeze` 等整机空闲（含别的容器的作业），
  以 M0 为基线跑一遍 bench 得逐 case 数字（噪声取第一次验收测量），并录下金标；性能目标由对照（如 aiter_ptpc）换算。已有算子不需要 M0：bench 写好就冻结，与确认需求同时进行。
- **M1 性能**：`mf ms plan` 写计划卡；每个方向一条 lane（独立 worktree，同时至多 2 条）。lane 先读[参考卡](templates/REFERENCE.md)，动手前按[模板](templates/APPROACH.md)写 ≤15 行**方案卡**
  （参考、瓶颈类型、上限、做法、怎么验证五行必填，其余有变化才写；上限 = 这台机器的可达峰值 · 本 kernel 现在 · 占比，
  可达峰值用 `peak.py` 每台机器每个 dtype 测一次、写进 SPEC），并用 `--touches` 写明触及哪些类别：
  触及访存方式、layout、通信方式或对外接口（`lanes.approach_gate`）的等你点头，其余（含新 kernel 本身、确定性）进简报就开工。
  之后照你自己开发 kernel 的流程循环：按瓶颈类型从优化清单挑思路，`mf try --cases` 只计时每个尺寸档的代表 case 快测（小的调度改动也可 `mf ab` 同进程交替 24 轮；都不算最佳），
  对要保留的候选抓一次 ATT 对预期（先查每个 CU 的活是否一样多；ATT 能解释离可达峰值的差距就接受，否则继续改；其他变体看快测），比参考慢就对照参考的 ISA 找思路；
  要收线时 `mf try` 跑整套：基本用例（比金标）、禁忌检查和冻结的 bench（路径指纹没变的 case 不跑），得到自测数字。
- **M2 性能，计划时标 `--final`**（有新 kernel、流水线或派发结构变化再加 `--docs`）：同 M1；由独立复核收尾，带 `--docs` 时再写入口文档、kernels.md 与测试覆盖表。

每个里程碑这样收尾：
1. **收线验收**（`mf ms prep`）：有效的 lane 做完就自己发起，在干净 worktree 里一次做完——功能用例（基本 + 其他覆盖，与当前金标比）、禁忌检查与不占卡的静态核对，
   以及**验收测量**：换随机种子，在同一张卡上交替测冻结基线、上一里程碑（第一个里程碑时就是冻结基线）和候选，只测路径指纹变了的 case（另抽 2 个没变的当哨兵，权重为 0 的不测），
   先 2 轮，看不清的补到 4 轮，得到验收值；配对比值的 IQR 跨过 1 记持平，指纹没变却测出差异的标「测量问题」。性能型必须比上一个里程碑快；没过当场修。自测数字复现不了的（例如靠未提交的文件变快）会被识破。
2. **复核**：中间里程碑由实现者按自检清单（每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因、最终 ISA 与常见错误查过没有）写提交卡片，编排者过目；
   最后一个里程碑派 1 个独立的复核子 agent（skill `myflow-review`）写卡片、补缺的用例，带 `--docs` 时再写设计文档与覆盖表。
   小任务不派（用户 12-21）：只有一个里程碑、各 lane 的方案卡都没触及 `new-kernel`、计划没带 `--docs` 时，和中间里程碑一样由实现者写卡片；想强制派就在计划时加 `--independent-review`。
   prep 的输出与 `mf status <任务> M<k>` 的「复核方式」写明走哪种；prep 之后条件变了（如有方案卡触及 `new-kernel`），mf 每次都提醒改派独立复核，收尾要等 `mf ms review … --independent` 的记录。
3. `mf ms close`：提交 + tag + 推送，提交信息写明下一步。

收线验收之后，下一个里程碑已经开工（流水线）。听讲测试（没看过代码的 agent 只读设计文档答固定题）可选，默认不做（`doc.teachback`）。
试点 moe-ptpc-a8w4（12-18 改流程之前，用了 M0–M6 七个里程碑）：M3（T=1024 prefill）提速 1.238×；M4（TP2 T=16 decode）再提速 1.074×，16 个 case 都在 aiter_ptpc 的 1.053× 以内。

**4. 过程中你看什么。**

| 想知道 | 看哪里 |
|---|---|
| 完成了哪些里程碑，各改了什么、为什么 | GitHub 分支上的里程碑提交（tag `<任务>-M<k>`）：提交信息就是提交卡片 |
| 最近有什么变化、要不要我看 | 简报（≤5 行：数字的变化、新方案卡、违反禁忌、回退）：每 2 小时与关键事件推给你；随时 `mf digest <任务>` |
| 整体设计、关键取舍、覆盖了哪些情况、基线从哪来 | 入口文档（有新 kernel、流水线或派发结构变化时，最后一个里程碑写；试点：`src/pyhip/ops/moe/flydsl/a8w4_ptpc/README.md`） |
| 某个 kernel 的任务划分与流水线 | 入口文档同目录的 `kernels.md`（入口文档顶部「读法」和第 7 节有链接） |
| 现在在做什么、有没有跑偏 | `mf status <任务>`：路线图（✅ 已推送 · 🔄 收尾中 · ⏳ 承诺）、方向检查（承诺兑现、预测偏差、规模、收益曲线…）、提醒、超时按默认生效待你确认的决定 |
| 某个里程碑 / 某次尝试的细节 | `mf status <任务> M3` · `mf status <任务> A7` |
| 网页 | `mf serve`：看板、渲染 Markdown、直接批准问题、给 agent 留言（VS Code Remote 需在 Ports 面板转发端口） |

`mf status <任务>` 不是只读的：它会重写该任务的 STATUS.md、dashboard.html 和总览看板；只读用 `--json`。

agent 是否在推进，由证据判断，不看它的自述：

| 信号 | 含义 |
|---|---|
| `stale` | 什么活动都没有（可能卡死或退出） |
| `spin` | 还在调用 mf，但没有进展记录，文件也没动（原地打转） |
| `no_record` | 文件在改但没记录（在干活） |
| `await_user` | 在等你答复 |
| `no_report` | 有进展，但超过 2 小时（`budget.report_min`）没向你汇报 |

mf 挂起的问题，agent 30 分钟内没有转达给你，会升为严重预警。

**5. 过程中你做什么（只在需要时）。**

| 情况 | 你说 / 做 | mf 里的记录 |
|---|---|---|
| agent 问你问题（每问带默认答案） | 回答；30 分钟不回就按默认生效、只做可撤回的部分，之后再答即确认或改 | `mf decide <任务> --gate <key> "<决定>" --quote "<你的原话>"` |
| 触及访存、layout、通信或对外接口的方案卡（≤15 行） | 点头，或说改哪里 | `mf decide <任务> --gate approach:<lane> "<决定>" --quote "<你的原话>"`；批准前这条 lane 不能 `mf try`、`mf ab` |
| 想知道现在怎样 | 问「状态」 | agent 直接用最新的简报（`mf digest`）作答，不打断正在干活的子 agent |
| 补充要求或纠正方向 | 直接告诉 agent，或 `mf steer <任务> "…"` | agent 处理后回执 `mf note <任务> --ack N "…"` |
| 已推送的里程碑做错了（试点：“M0 移植方式错误，按 … 重做”） | 告诉 agent | `mf ms revoke` 撤回最近一个里程碑，同一编号重做；覆盖远端前问你 |
| 要离开一段时间（“接下来 10 小时有问题按默认值进行”） | 告诉 agent | `mf decide <任务> --delegate 10 "<你的原话>"`；代决的事单独列出，你回来先看 |
| 停止 | `mf steer <任务> --stop "…"` | 不再开始新尝试，编排者收尾并出报告 |

**6. 结束。** agent 写 ≤3 行摘要，然后：
1. 运行 `mf report` 生成 REPORT.md：最终数字、里程碑、数值有变化的形状、ISA 变了的 kernel、死路与经验、决策与代决事项。报告附审计：所有数字从原始日志重算，并检查哈希链完整。
2. 有新发现才用 skill `myflow-learn` 沉淀经验卡（≤3 张）。
3. 你同意后，`mf report <任务> --done`。

## 命令（26 个；`mf <cmd> -h` 看参数）

| 谁用 | 命令 | 用途 |
|---|---|---|
| 你 | `status [任务] [M3\|A7] [--lane L]` | 总览 / 任务 / 里程碑 / 尝试 / lane |
| | `serve` | 网页看板：渲染 Markdown、批准问题、留言 |
| | `steer <任务> "…" [--stop]` | 给 agent 留言；`--stop` 结束工作 |
| | `revive start\|stop\|status\|check <任务>` | 编排会话意外停止时，由 GitHub Copilot CLI 自动接手（见下） |
| | `digest <任务> [--since-h H]` | ≤5 行简报：数字的变化、新方案卡、违反禁忌、回退，以及超时按默认生效、待你确认的决定；默认从上次汇报（不带 `--lane` 的 brief 或 `mf watch` 推送的简报）算起，`--since-h` 改为只看最近 H 小时 |
| | `watch [--interval-s 60] [--repeat-h 2] [--digest-h 2] [--once]` · `notify "…"` | 把需要人处理的告警（含编排者空转）推到 webhook（飞书、企业微信、Slack、ntfy……），`--digest-h` 每 H 小时推一次简报；`notify` 试发一条（见下） |
| 编排者 | `new` · `set key=value [--why]` | 建任务；改 task.json（目标、预算、范围、推送目标……，改动显示在看板） |
| | `brief ["…"] [--digest] [--ask --default "…"] [--gate KEY]` | 向你汇报；`--digest` 用 `mf digest` 作正文（引号里的是补充）；`--ask` 提问，`--default` 给默认答案（只能跟 `--ask`；`ask.default_min` 分钟没答复就按它生效）；`--gate`：已把 mf 挂起的问题转达给你 |
| | `decide "…" [--gate KEY\|auto] [--quote] [--default] [--delegate H]` | 记录你的答复；授权期内按默认值代决；记录授权 |
| | `freeze [--base C] [--add-cases]` | 冻结基线：等整机空闲，跑基本用例并录金标，bench 跑 `freeze.repeats`（1）遍，有指纹工具时录路径指纹；改 bench 后在新提交上重冻，lane 从它开工、不单独发布里程碑；运行时代码不变、只加了 case 时 `--add-cases` 只测新增或指纹变了的 case（新 case 要有 `commands.fingerprint` 打印的 MF_FP） |
| | `ms plan\|bootstrap\|prep\|review\|close\|push\|drop\|revoke` | 里程碑：计划（`--final` 标最后一个，`--docs` 表示要写入口文档与 kernels.md，`--independent-review` 强制派独立复核（只能跟 `--final`；小任务默认不派）；`--ask --default "…"` 带默认答案问你；超过 `milestone.max_count` 要 `--over-limit`）→ 收线验收（`prep`，lane 自己发起）→ 卡片记录（`review`；复核子 agent 记录独立复核时加 `--independent`，改派之后必须带）→ 提交推送；放弃 / 撤回 |
| | `await [--max-min N]` | 后台等到需要编排者处理（问题待转达、留言、该汇报、卡住、默认答案超时生效），最多等 N 分钟（默认 180） |
| | `teachback prep\|check <任务> [--tag T] [--rev R] [--questions F]` | 设计文档的听讲测试（可选，`doc.teachback`）：`prep` 生成全文版、展开层版与三级派发 prompt，`check` 判定并留档（状态信号「听讲」） |
| | `doc gen <文件>… [--check]` | kernels.md 的完整流程：按主路径图与改动包生成每个变体的流程，折叠嵌进任务划分表（写法见 `templates/KERNELS.md`）；`--check` 只查是否最新、改动包能否叠上、是否都嵌进了表格 |
| | `report [--done]` | 报告 + 审计；`--done` 结束任务 |
| 实现者 | `lane new\|set\|approach` | 开 / 关一条实现线（独立 worktree；同时活跃的超过 `lanes.max_active` 要 `--over-limit`）；`approach <任务> <lane> --file F --touches <类别,…>` 交方案卡（≤15 行；参考、瓶颈类型、上限、做法、怎么验证五行必填，`--touches` 含 `access` 时写每 lane 每次访存的字节数；`--touches` 必填，都不触及写 `none`，触及 `lanes.approach_gate` 的类别等你批准；`--new-kernel` 是 `--touches new-kernel` 的别名） |
| | `try --lane L --idea "…" [--cases a,b] [--extra] [--golden-why "…"]` | 提交一次尝试：基本用例（比金标）+ 禁忌检查（不过判 `forbidden`）+ 资源告警（设了 `commands.resources`）+ bench（路径指纹没变的 case 不跑）；输出「判断」行（占可达峰值；`÷参考` = 参照耗时 ÷ 本次耗时，小于 1 即比参考慢，与对照列的 `×对照` = 本次耗时 ÷ 参照耗时方向相反）；`--cases` 快测：bench 只计时这几个 case（每个尺寸档 1 个代表），不计入最佳与停滞计数、不进验收值，照常占尝试预算，正确性或禁忌失败计入连败，与 `--quick`、`--no-bench` 互斥，整套留到要收线时；`--idea` 写成「假设：…；改动：…」，进卡片的尝试记录；`--extra` 再跑其他覆盖用例（可选）；`--golden-why` 认可误差涨幅超限但合理的数值变化 |
| | `ab --lane L [--ref C] [--cases a,b] [--rounds N] --idea "…"` | 快速 A/B（设了 `commands.ab`）：参照（默认 lane 起点）与候选各一个干净 worktree，脚本在同一进程里交替跑 N（24）轮，按配对比值中位数与 IQR 判快 / 持平 / 慢；默认只测路径指纹变了的 case（没有指纹工具时测全部）；改动碰了受保护的测试或 scope 外的文件时拒绝；不算尝试、不进验收值 |
| | `run -- <cmd>` | 在任务里记录任意命令（profiling），带 GPU 租约；ATT、PMC 等影响全机的加 `--machine-exclusive` |
| | `note "…" [--kind K] [--ack N]` | 不带 `--kind`：在做什么（证明活着）；`--kind finding\|deadend\|survey\|plan\|summary\|lesson`：进展；`--kind att\|ref` 只算活动（不算尝试，不清零无提升或连败计数）：`att` 抓 ATT 后写预期、实测、均衡（每个 CU 的活是否一样多）、差距去向、结论：接受 / 继续，`ref` 比参考慢时写与参考的差别，`status --lane` 显示最新的两条；`--ack N`：处理了留言 #N |
| 设置 | `kb search\|new\|check` · `config` · `install-skills` · `selftest` | 经验卡；数据位置；安装 skill；自测 |

退出码：0 成功 · 1 检查未通过（审计）· 2 错误 · 3 被守卫拒绝（预算、问题未答、已停止、停滞、收尾条件未满足）。
11-22 之前的旧命令与现在的对应关系见 [docs/CHANGELOG.md](docs/CHANGELOG.md) 末尾。

**在哪编排**：长任务默认在 GitHub Copilot CLI 里编排（放在 tmux 里，`mf revive` 兜底），VS Code 只用来和 agent 对话；占卡的重活交给后台工人，
编排者等待一律带超时（`mf await --max-min`、带超时的终端命令）。依据：mynotebook 的 4 个 myflow 会话里，扩展宿主内存耗尽断了 6.5 小时，等待工具卡死空转 8.2 小时。

**自动续跑**：编排会话可能在没完成、也没在等你的时候停掉（实例：VS Code 扩展宿主内存耗尽，聊天请求连同子 agent 一起消失）。
`mf revive start <任务>` 起一个后台看门狗，每 5 分钟检查一次：任务未完成、未停止、没有待你回答的问题、没有进行中的 `mf run`，
并且 60 分钟没有任何活动（mf 事件、worktree 改动、提到该任务的 VS Code 聊天记录、CLI 会话；VS Code 扩展宿主崩溃后只等 10 分钟）时，
用 `copilot -p` 接手编排（每个任务固定一个 CLI 会话，工具自动放行、禁止直接 `git push`），并用 `mf brief` 告诉你。每天最多续跑 6 次，
连续 2 次续跑没有进展就停下并报告。没装 Copilot CLI 时按 VS Code `copilot` 垫片的方式自动安装（npm → brew → 官方安装脚本）。
要回到 VS Code 里继续，先 `mf revive stop --kill`；`mf revive status` 看看门狗、CLI 进程与日志，`copilot --resume <会话>` 可进入 CLI 会话查看。

**告警推送**：告警平时要有人去看（`mf status`、`mf await`、看板），编排者自己卡住时没人知道。`mf watch` 常驻，每分钟检查所有未完成的任务，
把严重（如「agent N 小时无任何活动」）和需要你（如「等待你确认」）的告警推到一个 webhook，每条是 `mf <任务>：<告警>` 加状态 / 看板命令；
编排者空转（`stale`：`budget.heartbeat_min` 30 分钟没有任何活动，又没有进行中的 mf 作业、也不在等你）虽然只是 warn，也推；问题超时按默认生效时也推；
同一条告警 `--repeat-h`（默认 2）小时内只推一次，消失后再出现会重新推（去重记录在 `~/.myflow/notify_state.json`）；另外每 `--digest-h`（默认 2）小时把简报（`mf digest`）推到同一个 webhook。
```bash
export MF_NOTIFY_URL=<webhook 地址> MF_NOTIFY_FORMAT=feishu  # 或写 ~/.myflow/notify.json：{"url": "…", "format": "feishu"}；环境变量优先
mf notify 测试                                             # 试发一条。格式：json（默认，{"text": …}）、slack、feishu、wecom、ntfy（纯文本）
nohup mf watch > ~/.myflow/watch.log 2>&1 &                # 常驻；--once 只扫一遍就退出（可放进 cron）
```

## 为什么数字可信、不会跑偏
- **数字只由 mf 产生**：`mf try` 给自测数字（`--cases` 快测的只用来选方向）；`mf ab` 给快速 A/B 的配对比值（只用来决定要不要 try）；`mf ms prep` 的验收测量（干净 worktree、换种子、同卡交替）给验收值。
  正确性测试和 bench 在冻结时记下哈希，改了就判 `oracle_modified`。事件日志是哈希链，`mf report` 从原始日志重算全部数字。
- **推送的就是验收过的**：推送提交的运行时代码与验收的候选逐 blob 相同，并在最终提交上重跑功能用例。收线验收之后写卡片的人（实现者或复核）只能改文档和用例。
  只差文档 / 用例的新提交（例如把上一个里程碑收尾的文档合进实现线）沿用运行时代码相同的提交的验收测量，只在它上面补跑功能用例；
  同一份运行时代码的验收结论不一致仍拒绝（挑结果）。
- **少测但不漏测**：路径指纹（每个 case 走哪些 kernel、各自的 ISA 与 launch 参数，`commands.fingerprint` 只用 CPU 算）没变的 case 不重测——`mf try` 沿用本线起点的数，
  验收测量沿用上一里程碑的数（增量记 1.000），并另抽 `verify.sentinels`（2）个没变的 case 当哨兵照测，哨兵偏离就全部计时。验收测量先测 2 轮，只给看不清的 case 补轮。
- **实现禁忌每次机检**：禁忌检查（`commands.forbid`，只用 CPU）在每次 `mf try` 与收线验收里跑，脚本放在受保护路径，lane 改不了；违反判 `forbidden`，再快也不能用。
  成绩必须由目标实现本身取得：dispatch 选中别的实现的 kernel（如 4-wave 冒充 8-wave）也写成禁忌检查。
- **收益站得住**：配对比值的 IQR 跨过 1 记持平；路径指纹没变却测出差异的 case 标「测量问题」，不算收益或回退；哨兵偏离标「测量可疑」。
  bench 只查三条：随机输入、单次计时 >100 µs、计时前 warmup。数字可疑（太好、不稳、复现不了、与历史对不上）时按 skill `myflow-perf-anomaly` 排查：
  校验被计时的那次输出、测量环境（`MF_ENV`，验收测量各臂不一致告警）、每个 kernel 的数（`MF_KERNEL`，mf 生成路径→kernel 表进卡片与报告）。
  权重为 0 的 case 不进验收测量（只靠功能用例与指纹）；只加了 case 时 `mf freeze --add-cases` 增量冻结。
- **用例按测试原则管**：已有的用例与 bench 复用（金标必须有），新写的三类用例放一个测试文件；改已有用例要写 `--tests-why`，违反原则（如放宽容差）才问你——原文见 [skill myflow-kernel-opt](skills/myflow-kernel-opt/SKILL.md) 第 13 条。
- **数值与 ISA 的变化看得见**：设了 `tests.golden` 时，用例给每个形状写输出哈希与误差，mf 与当前金标比——
  逐位相同、数值有变化（误差不超过上一版的 `tests.golden_growth` 倍）都通过并列进卡片与报告，涨得更多时 `mf try` 判失败、`mf ms prep` 拒绝（确属合理要 `--golden-why`）；
  收线验收的静态核对（`commands.static_check`，不占 GPU）列出 ISA 变了的 kernel，以 bench 或同窗 A/B 不慢为准。逐位核对因此不单独跑。
  设了资源行（`commands.resources`，只用 CPU）时，`mf try` 与 lane 起点比，出现 spill、waves 变少、vpk 或循环内 vmcnt(0) 就告警（不判失败）。
- **不会无限跑下去**：尝试 / 时间预算；每条 lane 的“连续无提升”上限；超时杀掉整个进程组；上限估计低于目标时先问你是否调整目标；
  方向检查（承诺兑现、预测偏差、收益曲线等）。

## task.json 契约（关键字段）
数字是新任务（`mf new`）的默认值（`myflow/core.py` 的 `DEFAULTS`），`<…>` 是要填的，`env` 是示例：
```jsonc
"metric":   {"direction": "min", "aggregate": "geomean", "target": 1.2, "min_improve": 0.02, "weights": {}}   // 权重 0 的 case：照测照显示，不进总指标与验收测量
"commands": {"correctness": "pytest <测试文件> -m basic", "verify_extra": "pytest <测试文件> -m \"not basic\"", "bench": "python <测试文件>",
             "bench_quick": "", "static_check": "", "forbid": "", "fingerprint": "", "resources": "", "ab": "", "gate": "", "setup": ""}
             // bench 每个 case 打印一行 MF_METRIC case=<c> value=<v>，认 MF_CASES（只跑这些 case）；MF_REFS=1 时（mf 只在冻结时设）才测参照实现、打印 MF_REF；
             // 排查异常时（skill myflow-perf-anomaly）再打印 MF_ENV <键>=<值> …（ptl、sclk_mhz、power_cap_w、numa……）与 MF_KERNEL case=<c> path=<p> kernel=<k> us=<µs> [tflops=] [tbps=] [peak_pct=]；
             // forbid 禁忌检查，exit 0 = 过；fingerprint 每个 case 打印 MF_FP case=<c> fp=<h>；
             // resources（只用 CPU）每个 kernel 打印 MF_RES kernel=<k> vgpr= sgpr= lds= spill= waves= vpk= loop_vmcnt0=；
             // ab 读 MF_AB_A / MF_AB_B（参照 / 候选 worktree）、MF_CASES、MF_AB_ROUNDS（24），同进程交替，每轮每 case 打印 MF_AB case=<c> a=<v> b=<v>
             // static_check、resources、ab 不在度量契约内（改了不用重冻；resources 可与 static_check 共用工具）；forbid、fingerprint 非空时在契约内
"scope":    {"allow": ["<可改的 glob>"], "protect": ["<测试文件>"], "ignore": []}
"env":      {"FLYDSL_RUNTIME_CACHE_DIR": "{lane_dir}/cache/flydsl", "TMPDIR": "{lane_dir}/tmp", "PYTHONPATH": "{wt}"}
"gpu":      {"pool": "auto", "count": 1, "gate": "strict", "max_use": 5, "max_vram": 20, "wait_s": 3600}   // count>1：多卡作业一次租 count 张（全有或全无、一律独占），env 为升序列表如 0,1,2,3
"budget":   {"max_attempts": 40, "max_hours": 24, "max_no_improve": 10, "max_fail_streak": 4, "heartbeat_min": 30, "report_min": 120, "spin_min": 120, "timeout_s": 1800, "forbid_timeout_s": 300}
"verify":   {"pairs": 4, "pairs_maint": 2, "sentinels": 2, "decide_lo": 0.01, "decide_hi": 0.04, "max_case_regress": 0.02, "max_noise": 0.03, "max_regime": 0.02}
             // 先 2 轮，增量 |Δ| 在 decide_lo 与 decide_hi 之间（或整体离门槛不到 decide_lo）的才补到 pairs 轮；维护型 pairs_maint 轮不补
             // max_regime：只有 bench 在验收测量里也打印 MF_REF 时才用参照实现查机器状态；按默认写法（MF_REFS=1 只在冻结时）不查，宿主机限频交给 skill myflow-perf-anomaly（MF_ENV、空闲门禁）
"gates":    {"spec": "ask", "plan": "ask"}   "survey": {"repos": []}   // plan：只在偏离已推送的承诺时问，第一次计划只通知
"ask":      {"default_min": 30}   // 带默认答案的问题多少分钟没答复就按默认生效（只做可撤回的部分）；0 = 不自动生效
"git":      {"url": "https://github.com/<you>/<repo>.git", "branch": "<you>/<task>", "push": "first-ask", "lang": "en"}   // 仓库是 pyhip 时 mf new 自动设为 zh
"doc":      {"entry": "<算子目录>/README.md", "paths": ["<算子目录>/**/*.md"], "lang": "zh", "max_lines": 150, "max_line_chars": 120, "teachback": false}
"tests":    {"paths": ["<测试文件>"], "golden": true, "golden_growth": 2.0}   // golden：mf new 设为 true，用例写金标行（见 skill myflow-bench）
"milestone": {"max_lines": 800, "max_count": 3}   "lanes": {"max_active": 2, "approach": "on", "approach_gate": "access,layout,comm,api"}   "freeze": {"repeats": 1, "idle_machine": true}
             // lanes.approach="off"：lane 不用交方案卡；approach_gate：方案卡 --touches 触及这些类别时等你点头（另有 new-kernel、numerics 两类，默认只通知）
"perf":     {"peak_tbps": null, "peak_tflops": null}   // 可达峰值（peak.py 实测，照它最后一行的 mf set 填；MI300X 12-21：bf16 669 TFLOPS、读 3.9 TB/s）：性能表显示占可达峰值
```
完整示例（aiter + FlyDSL）：`templates/task.example.json`。命令中的模板变量：`{wt} {lane} {task} {lane_dir} {run} {gpu} {seed} {task_dir} {repo} {base}`。

## 目录
```
bin/mf                 CLI 入口                    myflow/            实现（标准库 Python）
skills/                6 个 skill（含数字可疑时用的 myflow-perf-anomaly）；myflow-kernel-opt/ 里另有偏好档案、优化清单（compute-bound.md、memory-bound.md）、常见错误（common-mistakes.md）与可达峰值脚本 peak.py
knowledge/             经验卡 cards/ + 生成的 INDEX.md
templates/             SPEC、参考卡、lane brief、方案卡、入口文档、kernel 设计说明、源码写法、听讲、经验卡、task 示例
examples/toy           CPU 演示（demo.sh）         examples/torch-rmsnorm   GPU 示例：单文件测试 + bench 的参考写法（test_rmsnorm.py）
docs/                  DESIGN.md 现行设计、CHANGELOG.md 决定记录                 tests/   自测（mf selftest）
~/.myflow/             registry.json · STATUS.md · index.html · locks/ · notify.json · notify_state.json · revive/ · tasks/<id>/
任务目录               task.json · SPEC.md · survey.md · events.jsonl · STATUS.md · dashboard.html · REPORT.md · runs/ · lanes/ · wt/ · milestones/ · golden/ · notes/ · teachback/ · tools/
```
数据位置用 `mf config` 持久设置（`~/.config/myflow/config.json`，`MYFLOW_CONFIG` 可换位置），同名环境变量优先：`home` / `MYFLOW_HOME`（任务登记、总览，默认 `~/.myflow`；不要放 /tmp——部分 agent 沙箱禁止写 /tmp）、`tasks_dir` / `MYFLOW_TASKS_DIR`（新任务的数据目录，默认 `<home>/tasks`；单个任务也可 `mf new --dir`）、`lock_dir` / `MYFLOW_LOCK_DIR`（多用户共享 GPU 锁时设为所有人可写的公共目录）、`kb` / `MYFLOW_KB`（经验卡目录，默认 myflow 自带的 knowledge/）。`mf config home=<新目录> --fresh` 开一个空的新环境（不登记原有任务），例如从零重做一个任务。其他环境变量：`MYFLOW_PYTHON`。
