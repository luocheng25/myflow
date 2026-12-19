---
name: mf-bench-fingerprint-ast-docstrings
kind: pitfall
summary: 测试文件兼作 bench 时，mf 对 bench 段及其传递用到的顶层定义、非纯定义的模块级语句做 AST 指纹：# 注释、排版与模块 docstring 不算，函数 docstring 与任何语句都算；复核或 --tests lane 改受保护用例时闭包里只动 # 注释
applies: myflow（ms.bench_part / runtime_hash），用例与 bench 同一文件（性能区在最后）的任务；复核、带 --tests 的 lane（mf lane new --tests）或不带 lane 的维护里程碑改受保护用例时
confidence: medium
evidence: /opt/myflow/myflow/ms.py bench_part；task mega-tp-a8w4-glue：T/tmp/m1a_run/bench_fp.py（M1a/M1/M2/M2b/M3a 五次改受保护用例，含清理旧模块名与新增用例，指纹始终 069e97164131704e）
source: mega-tp-a8w4-glue，2026-12-02
---
**场景**：搬移 / 改名后要清理受保护测试文件里的旧名字，或为新逻辑加用例，而 bench 已冻结。

**症状 → 原因 → 解决**：
- 症状：只改了“说明文字”，收尾时 mf 却认为 bench 变了（运行时树 / bench 指纹不同，需要重冻）。
- 原因：bench_part = 最后一个 pytest 用例之后的区域 + 它传递用到的顶层定义 + 不是纯绑定的模块级语句（调用、属性 / 下标赋值、if / try …），
  取 `ast.dump`。闭包里函数 / 类的 docstring 是 AST 里的常量，算在内；文件开头的模块 docstring、`#` 注释和换行不算。带 `--tests` 的 lane 也按它判：bench_part 变了就是 oracle_modified。
- 解决：
  - 先算闭包：哪些顶层 def 被 bench 用到（任务里放一个打印指纹的小脚本）；闭包里的函数只改 `#` 注释，docstring 留到 bench 允许重冻时再改。
  - 新增内容只加 `def`，不加模块级调用或 if 语句（它们无条件进闭包），新名字不与闭包用到的名字重名（会被拉进闭包），
    新用例放在最后一个用例之前、性能区之外。
  - 改名残留在闭包 docstring 里的旧路径，写进提交卡片的“已知问题”，不要为它重冻。

**怎么验证**：`python -c "import sys; sys.path.insert(0,'/opt/myflow'); from myflow.ms import bench_part; from myflow.core import sha16; print(sha16(bench_part(open(sys.argv[1]).read())))" <测试文件>`，改前改后相同；再跑任务的 bench 区域逐字比对脚本。
