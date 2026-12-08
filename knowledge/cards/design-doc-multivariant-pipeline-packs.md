---
name: design-doc-multivariant-pipeline-packs
kind: technique
summary: 多变体 kernel 的流水线只画一张主路径图，差别写成按字母叠加的改动包（折叠的 diff），由 mf doc gen 把各变体的完整流程嵌进任务划分表的行下面（标题写叠了哪些包）：好读，又不重复
applies: myflow 设计文档（kernels.md）里有多个变体（形状 / 模型 / 模式）的 kernel 流水线；与 arch / DSL 无关
confidence: medium
evidence: task mega-tp-a8w4-trim M24（notes/M24-pipeline-packs.md）、M25；myflow docgen.py、tests/test_docs.py DocGenTest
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
- 每个 kernel（只有一个变体的也一样）的任务划分表都嵌入完整流程：第一次在表格最后临时加「流程」列（`模型（路径号，M 区间）：Ⓑ Ⓒ`），
  `mf doc gen <文件>` 把表转成 HTML、去掉这一列，每行下面生成各模型的完整流程（折叠，标题「完整流程 · 模型 · 主路径 + Ⓑ 名字」，
  ◀ 标出与主路径不同的行）；此后标题就是映射。按角色或按 kernel 分行的节，在主路径图下另放「变体 | 用在哪」表嵌入。
- 「流程」列只写字母时读者看不懂（用户问过 Ⓑ Ⓒ Ⓗ 是什么），所以去掉这一列、标题里带包名（用户 12-08）。
- 人工维护的只有主路径图、改动包和完整流程的标题；展开层与听讲不显示这些折叠。

**怎么验证**：`mf doc gen <文件> --check` 通过、`mf ms review` 的设计文档检查 0 条；把生成的每张完整流程逐张对照代码核对
（这次因此找出旧图 4 处与代码不符或漏画）；`gh api markdown` 渲染时 json 用 `ensure_ascii=False`，否则中文转义后超 400 KB 上限。
