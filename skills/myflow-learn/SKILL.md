---
name: myflow-learn
description: >-
  把完成的 myflow 任务中可复用的新发现沉淀成短小的经验卡（`mf config` 所示 kb 目录下的 cards/），并保持生成的索引最新；
  调研前查阅已有经验。Use at the end of a myflow task (report phase) when it found something new, when the user says 沉淀经验 / 总结教训 /
  记录这个坑 / update the knowledge base, or before a survey to look up prior lessons for a kernel class.
---

# 经验沉淀

经验卡 = kb 目录下 cards/ 里的一张 markdown，本 skill 只管它；里程碑的 card.md 叫提交卡片（即提交信息，由实现者或复核写），两者不要混称“卡片”。

## 写什么
- 只写会改变下次决策的东西：有效技巧（technique）、坑（pitfall）、死路（dead-end）、测量规律（measurement）。
- 有新发现才写（用户 12-20）：不是每个任务都要写，没有值得写的就不写；新建 ≤3 张（更新旧卡不计）。
- 规则（skills、templates）里已有的不写卡：经验卡只是副本，规则一改就过时。
- mf 或流程本身的坑，优先改 mf 或 skill；经验卡只记还没修的，修掉就删卡。
- 用户在任务里一再提出的同类要求是偏好，不写经验卡：补进用户偏好档案 `/opt/myflow/skills/myflow-kernel-opt/user-profile.md`，附出处（任务名与日期）。

## 步骤
1. 查重：`mf kb search <关键词…>`，并看 skills / templates 里是否已有。已有同主题的卡就**更新旧卡**（补证据、调整置信度），不要新建。
2. 新建：`mf kb new <name> --kind technique|pitfall|dead-end|measurement`，按模板填写，填完删掉模板里的注释。
3. 规则：
   - 用中文写；代码、标识符、命令、路径保持原文。
   - `summary` 一句话、能直接拿来做判断；正文 ≤40 行。
   - 数字用相对值（×、%、占峰值 %）；确实需要绝对值时在 frontmatter 加 `notes: absolute-ok`。
   - 结构：pitfall / dead-end 写“症状 → 原因 → 解决”；technique 写“场景 → 做法 → 怎么验证”；
     measurement 写“场景 → 结论 → 怎么验证（或怎么用）”，并标明是诊断口径还是验收口径（验收口径以 skill `myflow-bench` 为准）。
   - `evidence` ≤3 条关键出处（任务名与 A/V 编号或文件路径）；`applies` 写清 arch、DSL、kernel 类型、dtype；
     mf / 流程类的卡还要写明依赖的命令或参数（如 `mf lane new --tests`、`verify.max_noise`）。
4. `mf kb check`（检查经验卡并重建 `INDEX.md`；它是生成文件，不要手改）。

## 改 mf 或 skill 时
- 同一次改动里用 `mf kb search <命令名或参数>` 复查相关经验卡：过时的按新规则改，坑已修掉的删掉，再 `mf kb check`。

## 读
- 调研前先 `mf kb search <词>` 或读 kb 目录下的 INDEX.md，按语义挑经验卡再打开。
- 经验卡是先验，不是结论：与本机测量冲突时以测量为准，并回头更新那张卡。
