---
name: design-doc-multivariant-pipeline-packs
kind: technique
summary: 一个 kernel 有多个变体时，流水线只画一张主路径图（不写选变体的条件），差别写成按字母叠加的改动包（折叠里的 diff），任务划分表加「流程」列，由 mf doc gen 生成每个变体的完整流程折叠进表格；比「一张图写满 [变体] 分支」好读，又不像每个变体各画一张那样大半重复
applies: myflow 设计文档（kernels.md）里有多个变体（形状 / 模型 / 模式）的 kernel 流水线；与 arch / DSL 无关
confidence: medium
evidence: task mega-tp-a8w4-trim M24（notes/M24-pipeline-packs.md）；myflow f20f6eb（docgen.py、tests/test_docs.py DocGenTest）
source: mega-tp-a8w4-trim 12-08
---
**场景**：kernels.md 的流程图要覆盖十几种编译出来的 kernel（例 stream Down 6 行变体 × 模型 = 13 种），
一张 21 行的图里 11 行是选变体的条件，用户读不懂；试过的另外三种写法都被否：变体差异表（11 行 × 7 列，太密）、
按步骤的说明（还要自己拼）、每个变体一张完整图（3.4 C 要 194 行，大半重复，改代码要同步改多处）。

**做法**：
- 主路径：挑和其他变体差别最少的那个画成一张图；`[条件]` 只留循环位置与运行时数据。
- 改动包：一件事一个包（激活常驻、原子加、补零尾块、提前几对……），折叠 `<details><summary>Ⓐ 名字 · 谁用</summary>` + diff；
  `-` / `+` 照图原样（含缩进），`  …` 隔段，`~ 「a」→「b」` 改行内一段（多个包都要改同一行时用它，叠加不冲突）；
  字母顺序 = 叠加顺序，要改别的包加的行就排在它后面。数值参数（每个 wave 几对）也做成一行 `~` 的小包。
- 任务划分表加「流程」列（`模型（路径号，M 区间）：Ⓑ Ⓒ`，多个模型用「；」分开）；按角色分行的节，在主路径图下另放「变体 | 用在哪 | 流程」表。
- `mf doc gen <文件>`：表转 HTML，每行下面生成各模型的完整流程（折叠，◀ 标出与主路径不同的行）；展开层与听讲不显示这些折叠。
- 结果：6 节 29 个包生成 34 张完整流程；人工维护的只有主路径图、包与「流程」列。

**怎么验证**：`mf doc gen <文件> --check` 通过、`mf ms review` 的设计文档检查 0 条；把生成的每张完整流程逐张对照代码核对
（这次因此找出旧图 4 处与代码不符或漏画）；`gh api markdown` 渲染时 json 用 `ensure_ascii=False`，否则中文转义后超 400 KB 上限。
