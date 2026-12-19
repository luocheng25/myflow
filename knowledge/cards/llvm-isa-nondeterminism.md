---
name: llvm-isa-nondeterminism
kind: pitfall
summary: 同一份 LLVM IR 两次编译可能得到不同 ISA（实测有可交换指令操作数顺序翻转），性能差异未必来自源码改动；ISA 全等守卫要放过“IR 逐字节相同 + 参照树自己也复现”的差异
applies: FlyDSL/Triton/HIP 经 LLVM AMDGPU 后端编译的 kernel, gfx942；“集成后单卡 kernel ISA 不变”这类 ISA 全等守卫
confidence: high
evidence: /opt/lc/work/qsa-opt/COORD_NOTES.md §4.9（2 个 BF16 变体，J2/VERIFY_R4_B4）；task mega-tp-a8w4-roofline notes/L2-report.md 第 6 条、notes/L1-report.md 第 7 条、events decide #406；runs 20261130-202739-_task-run-842e 与 20261130-211840-L2-run-2655（参照树两次：tmp/pre_L2_isa_k1b/A 与 tmp/L2_isa_A5/A 的 16_llvm_ir.ll 相同、17_final_isa.s 两处 v_add3_u32 不同）；int2 守卫 155/155（tmp/single_guard_isa_20261130-225716）
source: qsa-opt (2026-11)；mega-tp-a8w4-roofline (2026-11-30)
---
**症状**：源码只改了无关处，或根本没改，性能却变了；或验收值与自测不一致。

**原因**：后端编译存在不确定性（调度/寄存器分配可能变化）。

**解决**：比较性能前先核对 ISA/ELF 身份（指令数、VGPR/SGPR、spill、关键循环的指令序列）；把“ISA 是否相同”写进尝试的 note；结论只基于同一份已核对的产物。prep 的 `commands.static_check` 列出 ISA 变了的 kernel 时，先按下面的判据排除这种假阳性。

**实例：ISA 全等守卫的误报**（mega-tp-a8w4-roofline，FlyDSL 0.5.3）：
- 单卡守卫 155 个 kernel 里 154 个全等，唯一差异是 test_mimo[tp4_m1600] 非持久 a8w4_gateup_prefill_0 的一条 v_add3_u32 操作数顺序（三数相加，可交换），行数 / VGPR / SGPR 都相同。
- 两树 155 个 kernel 的 LLVM IR（16_llvm_ir.ll）逐字节相同、MLIR 去掉 loc 后相同；参照树自己两次守卫的 IR 也逐字节相同，ISA 却有两处 v_add3_u32 顺序不同。
- 翻转的位置每次不同，也可能不出现（同一 kernel 在 pre_L1 两次、int2 一次守卫里 155/155 全等）；源码一字不改也会翻，改源码“修”不掉。
- 判据（编排者裁定）：去注释后 ISA 全等仍是主判据；只有差异仅为可交换指令的操作数顺序，且 ① 两树该 kernel 的 LLVM IR 逐字节相同、
  ② 参照树自己重复编译也出现同样的翻转时，判为 LLVM 不确定、不算违反，写进提交卡片的已知问题。

**怎么验证**：守卫保留 IR（`--keep-ir`）以便直接 cmp 16_llvm_ir.ll；用只跑一个单卡测试的逐 kernel ISA 指纹脚本（任务 tools/isa_one.sh）在参照树上连跑 2–3 次复现。
