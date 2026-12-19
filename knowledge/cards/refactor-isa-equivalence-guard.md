---
name: refactor-isa-equivalence-guard
kind: technique
summary: 纯重构（改名、删死分支、抽公共模块、拆文件、配置表收成具名配置）用“生产配置下每个 kernel 去掉注释和符号名后最终 ISA 不变”验收，比 bench 计时更快更严；ISA 不含源码行号，注释和搬移不影响它
applies: FlyDSL（gfx942）kernel 库的维护型重构；单卡、多卡（TP）都适用；不适用于有意改变指令的改动；myflow 里接 commands.static_check 与 mf lane new --tests
confidence: high
evidence: task mega-tp-a8w4-roofline R4 M4–M7（tools/tp_guard，542 个 kernel 实例：M4 改名 394 全同 + 148 只差符号名，M5/M5b/M6/M7/M8 全部逐字相同，各步 bench 增量 0.999–1.001×）；task mega-tp-a8w4-slim M2–M5（删死代码净 −2958 行，CPU 派发模拟漏掉 down_tp 仍在传已删的 LOC_TOPK，GPU 守卫抓到，之后加 tools/factory_check.py）；task mega-tp-a8w4-trim M1–M2（tools/ast_same.py 去掉 docstring 后 AST 全同 + 710 个 kernel ISA 全同）
source: mega-tp-a8w4-roofline，2026-12-01
---
**场景**：纯重构类的维护改动，要证明“行为和性能都没变”。bench 只能说明不慢（维护型 prep 默认只测 2 轮），逐 kernel ISA 不变更严，也不用占卡计时。

**流程里怎么用**（kernel-opt 第 17 条）：
- 守卫做成 `commands.static_check`：prep 在候选上跑、不占卡（同一运行时树复用），列出 ISA 变了的 kernel，按第 17 条判（变了而用到它的 bench 例或同窗 A/B 不慢就接受）。
  要 GPU 才能编译 / 跑的版本只在 lane 里自查（`mf run`）。
- 改名、拆模块要连带改用例（bench 区不动）时，一个 `mf lane new … --tests` 的 lane 同时改代码与用例，不再拆成“先改用例、再改代码、最后删旧分支”几个里程碑。

**做法**：
- 两棵树各用全新的 `FLYDSL_RUNTIME_CACHE_DIR` 和 `FLYDSL_DUMP_IR=1`，跑 basic 用例，再对 bench 的每个 case 调一次 forward（不计时）。给每次编译分配独立的转储目录，因为 FlyDSL 只按 kernel 名起目录名。
- 规范化后逐 kernel 比较：
  - 去掉 `;` 注释；
  - 去掉 FlyDSL 自动加的 `_<序号>` 后缀：不传 `name=` 时符号是 `函数名_序号`，传了就是原名；
  - 按 map 改名，支持一拆多、按变体条件，例如 `{"spec.OS": 1}`。
- 两棵树之间的配对键要和编译顺序无关：（部分、rank、首个用到它的 case、规范名），同名的再按闭包参数配对。
- 判据：
  - 只允许“完全相同”或“只差符号名”；
  - 只出现在一侧的 kernel 必须在 map 里说明；
  - ISA 不同但 LLVM IR 逐字节相同的，按 LLVM 非确定性处理，见 llvm-isa-nondeterminism。
- **配套约束**（拆模块和配置表时）：
  - 用例会 monkeypatch 的模块全局名，以及在运行时读它们的代码，都必须留在原模块；否则补丁会悄悄失效。
  - 配置表要每次用到时现查，不能在 `__init__` 里缓存。
- **删死代码时**（mega-tp-a8w4-slim）：守卫只编译 bench 与 basic 走到的 kernel，证明不了“删掉的分支真的没人走”。
  先用 CPU 派发模拟（打桩 kernel 工厂、按白名单形状 × 全部 M 跑真实 forward）比对删前删后的路径与工厂实参；
  再在 CPU 上把生产用到的每个工厂调用真构造一遍（不打桩），抓住“删了参数、调用方还在传”这类签名错误，省一轮 GPU 守卫；
  用例先改成只依赖生产接口（bench 区不动时用 `--tests` lane，不必重冻），再删它曾依赖的钩子。
- **只删 docstring / 注释时**（mega-tp-a8w4-trim）：先在 CPU 上比较“去掉 docstring 后的 AST”（注释和排版不进 AST），0 差异再跑 ISA 守卫；
  AST 相同而 ISA 不同只可能是 docstring 被代码读到（`__doc__`），先 grep 排除。

**怎么验证**：
- 守卫的三项自检：同一份代码对比自己时全部相同；只改 `name=` 时，带 map 判相同、不带 map 报“只差符号名”；改一个影响指令的常量（如 `GATHER_ITEMS` 4→2）时必须报不同。
- 两棵树各跑一遍约 10 分钟。
