---
name: {name}
kind: {kind}
summary: 一句话结论（≤140 字，写成可以直接用的判断）
applies: 适用范围，例 gfx942 MI308X, FlyDSL, attention prefill, fp8（mf / 流程类再写依赖的命令或参数）
confidence: medium
evidence: ≤3 条关键出处（任务名与尝试 / 验收编号或文件路径），例 task qsa-opt A17/V5
source: 来源任务与日期
---
**场景**：什么时候会遇到。

**做法**（technique）、**结论**（measurement，标明诊断口径还是验收口径）或 **症状 → 原因 → 解决**（pitfall / dead-end）：
- …

**怎么验证**（measurement 也可写“怎么用”）：一条命令或一个判据。

<!-- 填完删掉本注释。规则：用中文；数字用相对值（×、%、占峰值%）；正文 ≤40 行；evidence ≤3 条；同主题先 mf kb search，更新旧卡而不是新建。 -->
