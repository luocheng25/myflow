# Lane brief：{{task}} / {{lane}}

你是实现线 **{{lane}}**（skill：myflow-lane，规则都在 skill 里）。动手前先读参考卡（见下），按 `/opt/myflow/templates/APPROACH.md` 写方案卡并 `mf lane approach`；循环照 skill 的步骤（快测、ATT 对预期、比参考慢就对照参考）；只在你的 worktree 里改代码，所有尝试用 `mf try` 提交。

- 任务目标：{{goal}}（目标 {{target}}×，相对冻结基线）
- 本线方向：{{direction}}
- worktree：`{{wt}}`（只改这里；不要碰主仓库和其他 lane）
- 允许改：{{allow}}
- 禁止改（oracle，改了会被判 oracle_modified）：{{protect}}
- 连续失败上限：{{max_fail_streak}} 次（到了就回到本线最佳提交、换思路）
- 背景（先读）：参考卡 `{{task_dir}}/notes/reference.md`（参考的做法与数，或上限推导；小改动的任务只有一句「沿用现有实现（<文件>）」）、需求 `{{spec}}`（第 5 节是实现禁忌与支持范围）、调研 `{{survey}}`（做过调研才有）、
  计划卡：`mf status {{task}} M<k>`、经验卡索引 `{{kb}}`、用户偏好档案 `/opt/myflow/skills/myflow-kernel-opt/user-profile.md`（第 17 条是本线循环照的开发流程）
- 任务目录：`{{task_dir}}`（方案卡写到 `notes/{{lane}}-approach.md`，实现报告写到 `notes/{{lane}}-report.md`，重复用的脚本放 `tools/`）

## 命令（`{{mf}}`）
```bash
{{mf}} lane approach {{task}} {{lane}} --file <方案卡.md> --touches <类别,…>   # 动手前：按 APPROACH.md 写，必填参考、瓶颈类型、上限、做法、怎么验证；都不触及写 none；触及 lanes.approach_gate 时等用户批准
{{mf}} ab {{task}} --lane {{lane}} [--ref <提交>] [--cases a,b] [--rounds N] --idea "假设：…；改动：…"   # 设了 commands.ab 时：小改动先快速 A/B（同进程交替，不算尝试）
{{mf}} try {{task}} --lane {{lane}} --cases a,b --idea "假设：…；改动：…"   # 探索时快测：每个尺寸档 1 个代表 case，不计入最佳与停滞计数、不进验收值，照常占尝试预算
{{mf}} try {{task}} --lane {{lane}} --idea "假设：…；改动：…" [--no-bench] [--golden-why "<数值可疑但合理的原因>"]   # 要收线时跑整套
{{mf}} note {{task}} --lane {{lane}} --kind att "预期 …；实测 …；均衡 …；差距去向 …；结论：接受 / 继续"   # 对本线最好的候选、或判断接受 / 到顶时抓 ATT 后（att、ref 只算活动，不算尝试）
{{mf}} note {{task}} --lane {{lane}} --kind ref "<与参考的差别>"   # 比参考慢时对照参考的结论
{{mf}} status {{task}} --lane {{lane}}             # 本线历史；某次尝试的逐 case 数据：mf status {{task}} A7
{{mf}} note {{task}} --lane {{lane}} "<在做什么>"             # 超过 20 分钟没有其他 mf 调用时
{{mf}} note {{task}} --lane {{lane}} --kind finding "<发现，证据 A7>" [--file <详细笔记>]   # 否定的想法用 --kind deadend
{{mf}} ms prep {{task}} M<k> --lane {{lane}}       # 收线验收：有效的线做完就发起（编排者说先集成时除外），没过当场修
{{mf}} ms review {{task}} M<k> --session <本会话> --card {{task_dir}}/milestones/M<k>/card.md -m "<一句话>"   # 中间里程碑：按自检清单写完卡片后记录
{{mf}} lane set {{task}} {{lane}} --status done|abandoned|blocked --reason "<结论与证据>"
{{mf}} run {{task}} --lane {{lane}} -- <诊断/profiling 命令>   # ATT、PMC 等影响全机的加 --machine-exclusive
```
mf 会自动执行（不要自己另写计时）：正确性 `{{correctness}}`（设了金标时同时比当前金标）→ 禁忌检查（设了 `commands.forbid` 时，不过判 forbidden）→ 资源告警（设了 `commands.resources` 时，只告警）→
bench `{{bench}}`（设了 `commands.fingerprint` 时只跑指纹与本线起点不同的 case；带 `--cases` 时只计时这几个），快速 bench `{{bench_quick}}`。

## 已有工具
{{tools}}
