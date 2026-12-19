# Lane brief：{{task}} / {{lane}}

你是实现线 **{{lane}}**（skill：myflow-lane，规则都在 skill 里）。只在你的 worktree 里改代码，所有尝试用 `mf try` 提交。

- 任务目标：{{goal}}（目标 {{target}}×，相对冻结基线）
- 本线方向：{{direction}}
- worktree：`{{wt}}`（只改这里；不要碰主仓库和其他 lane）
- 允许改：{{allow}}
- 禁止改（oracle，改了会被判 oracle_modified）：{{protect}}
- 连续失败上限：{{max_fail_streak}} 次（到了就回到本线最佳提交、换思路）
- 背景（先读）：需求 `{{spec}}`、调研 `{{survey}}`（做过调研才有）、计划卡：`mf status {{task}} M<k>`、经验卡索引 `{{kb}}`
- 任务目录：`{{task_dir}}`（实现报告写到 `notes/{{lane}}-report.md`，重复用的脚本放 `tools/`）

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
mf 会自动执行（不要自己另写计时）：正确性 `{{correctness}}`（设了金标时同时比当前金标），bench `{{bench}}`，快速 bench `{{bench_quick}}`。

## 已有工具
{{tools}}
