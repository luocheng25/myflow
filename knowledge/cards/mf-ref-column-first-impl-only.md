---
name: mf-ref-column-first-impl-only
kind: pitfall
summary: mf 表“对照”列只取整次 bench 第一个出现的 MF_REF impl 名，其余 impl 的行丢弃、缺该 impl 的 case 显示“—”；每个 case 只打一个同名 MF_REF，SPEC 写明基线与对照
applies: myflow（runner.parse_perf、REPORT / STATUS / 入口文档生成块的对照列）；bench 打印多个 MF_REF 实现，或 AR / DP 等不同 case 用不同 impl 名时
confidence: high
evidence: /opt/myflow/myflow/runner.py parse_perf（first = first or impl）；task mega-tp-a8w4-glue REPORT 图例“对照 = mega_tp_m7”，DS / DP 行对照为“—”，PTPC 的 a8w4_shared_ar / agrs 被丢弃，汇报时误写成“对照 = PTPC”；task mega-tp-a8w4-slim M1 改为唯一的 a8w4_ptpc
source: mega-tp-a8w4-glue / mega-tp-a8w4-slim，2026-12-03
---
**症状 → 原因 → 解决**：
- **症状**：
  - 报告里“对照”列的数值对不上你以为的参考实现；
  - 某些 case（例如 DS、DP）对照列全是“—”；
  - 用户问“对照是不是 X”，你答不准。
- **原因**：
  - `parse_perf` 在整次运行里把第一个出现的 MF_REF 的 impl 名当作唯一对照，其后其他 impl 名的行一律跳过；
  - 判断依据不是每个 case 各自的第一个。
  - 例如 bench 为了让旧版本进表，每例先打 mega_tp_m7 再打 PTPC：结果全表只认 mega_tp_m7，只有 tp2 / tp4 的那些 case 有对照。
- **解决**：
  - 每个 case 只打印一个 MF_REF，全程同一个 impl 名。AR 与 DP 的参考实现也用同一个名字，如 `a8w4_ptpc`。
  - 需要多个对照时，只让一个进 mf 表，其余在日志或文档里单独汇报。
  - SPEC 里写明：基线是哪份冻结代码；额外对照是什么实现、哪个版本、怎么调用、是否就是进表的那个 impl。汇报时写出对照的实现名。

**怎么验证**：看 REPORT / 入口文档生成块的图例“对照 = <impl>（MF_REF…）”，并抽查一个非首形状的 case，对照列不是“—”。
