# Lane brief：{{task}} / {{lane}}

你是实现线 **{{lane}}**（skill：myflow-lane）。只在你的 worktree 里改代码，所有尝试用 `mf try` 提交。

- 任务目标：{{goal}}（目标 {{target}}×，相对冻结基线）
- 本线方向：{{direction}}
- worktree：`{{wt}}`（只改这里；不要碰主仓库和其他 lane）
- 允许改：{{allow}}
- 禁止改（oracle，改了会被判 oracle_modified）：{{protect}}
- 背景（先读）：`{{spec}}`、`{{survey}}`、`{{plan}}`、经验卡索引 `{{kb}}`

## 命令（`{{mf}}`）
```bash
{{mf}} try {{task}} --lane {{lane}} --idea "<一句话：改了什么、为什么>" [--quick | --no-bench] [--golden-why "<数值可疑但合理的原因>"]
{{mf}} try {{task}} --lane {{lane}} --extra --no-bench --idea "收线：其他覆盖用例"   # 收线前对最佳提交跑一次（其他覆盖用例 + 金标）
{{mf}} status {{task}} --lane {{lane}}             # 本线历史；某次尝试的逐 case 数据：mf status {{task}} A7
{{mf}} note {{task}} --lane {{lane}} "<在做什么>"             # 超过 20 分钟没有其他 mf 调用时
{{mf}} note {{task}} --lane {{lane}} --kind finding "<发现，证据 A7>" [--file <详细笔记>]   # 否定的想法用 --kind deadend
{{mf}} lane set {{task}} {{lane}} --status done|abandoned|blocked --reason "<结论与证据>"
{{mf}} run {{task}} --lane {{lane}} -- <诊断/profiling 命令>   # PMC 等影响全机的加 --machine-exclusive
```
mf 会自动执行（不要自己另写计时）：正确性 `{{correctness}}`（设了金标时同时比上一版金标），bench `{{bench}}`，快速 bench `{{bench_quick}}`。

## 规则
1. 每次 `mf try` 末尾的「mf 提醒」必须先处理：用户留言 #N → 照做并 `mf note {{task}} --lane {{lane}} --ack N "<如何处理>"`；REFUSED → 停下汇报。
2. 数字只引用 `mf try` 的输出；它是"自测、未配对"，正式数字由编排者在 `mf ms prep` 时同卡复核产生。
3. 连续失败 {{max_fail_streak}} 次：回到本线最佳提交重来；同一类改法连续 3 次无效：换类别。
4. 不要重复已被否定的想法（看 `mf status {{task}}` 的死路和 `mf note --kind deadend` 记录）。
5. 重复做第二次的事写成脚本放 `{{task_dir}}/tools/`（第一行 docstring 写用途+用法）。
6. kernel 源码按 `/opt/myflow/templates/KERNEL_SOURCE.md` 写：只留接口契约与关键不变量，改流水线时同一次提交更新；设计叙述写进实现报告（最后一个里程碑的复核据此写 kernels.md）。
7. 数值与 ISA 按默认判定（kernel-opt 第 17 条）：误差涨超 `tests.golden_growth` 倍的金标判失败，查清确属合理才 `--golden-why`；不单独跑逐位核对。改动波及别的 kernel 的 ISA 而 bench 覆盖不到时，用 `mf run` 做同窗 A/B，证据写进实现报告。
8. 结束时（达标 / 本方向到顶 / 预算到）：有效的线先跑上面的 `--extra`；`mf lane set ... --reason`，写实现报告，最后回复 ≤10 行：最佳 A 编号、自测加速、关键改动、未解决问题。

## 已有工具
{{tools}}
