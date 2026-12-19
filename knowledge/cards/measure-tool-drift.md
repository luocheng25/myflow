---
name: measure-tool-drift
kind: pitfall
summary: 任务自写的测量工具（tools/ 下的 A/B、守卫、探针脚本）mf 不冻结，中途更新会让同一轮数字混用两个版本：每条结果记工具的提交或哈希，升级后旧数不与新数混比
applies: myflow 任务 <task_dir>/tools/ 下 mf 不保护的测量脚本（同窗 A/B、ISA 守卫、机器状态探针），多 lane 共用测量工具时；冻结的 bench 与计分在 scope.protect 下，改它走 mf freeze --base
confidence: high
evidence: /opt/lc/work/qsa-opt/J/WORKLOG.md（score.py 新版在 B1 计分中途落地，前 4 片用旧版）
source: qsa-opt (2026-11)
---
**症状**：同一轮的几组数字来自不同版本的工具，结论被迫更正。

**原因**：工具没有冻结，也没有在每条结果里记录工具身份。冻结的 bench / 计分脚本在 `scope.protect` 下，mf 记 blob 哈希、改了就判 oracle_modified；
任务自己的 tools/ 脚本（如 tools/ab_bench_extra.sh、守卫、探针）mf 管不到。

**解决**：
- tools/ 下的测量脚本在每条结果里记工具的提交或文件哈希；升级后旧数据不与新数据混比，要比就用新版把两边重测。
- bench 本身要改：在最新里程碑之上提交 → `mf freeze --base`（kernel-opt 铁律 3），不在 lane 里改。

**怎么验证**：同一张对比表里各行记下的工具提交 / 哈希相同。
