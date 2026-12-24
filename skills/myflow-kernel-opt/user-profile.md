# 用户偏好档案

**所有子 agent 开工前读**（实现者、lane、复核、调研与其他辅助）；编排者派发时在 prompt 里写明本文件路径
`/opt/myflow/skills/myflow-kernel-opt/user-profile.md`，需求阶段按它预填 SPEC。

- 来源：第 1–10 条出自 chat 与 myflow 对比分析（12-20）的附录，从用户在 chat 里反复提出的纠偏提炼，按 12-20 的决定调整；
  第 11–16 条与各条里标「12-21 补」的出自 mynotebook 验证（12-21）：那台机器上反复出现、档案里还没有的要求，以及那台机器上的偏好文件；
  第 17 条是用户 12-21 讲的自己开发 kernel 的流程；第 18 条是用户 12-24 的要求。
- 出处写法：
  - `#N`：MI308 MoE 会话（09-23 → 12-07）的第 N 轮提问；
  - `chat_<日期>_<会话>#<轮次>`、`myflow_<日期>_<会话>#<轮次>`：mynotebook 上 chat 记录的会话与轮次，在 flow-kit-mynotebook.tar.gz 里
    （`flow-kit/results/mynotebook/chat_prompts_out/<会话>.prompts.md` 的标题）；「35 / 20」= 35 条提问、20 个会话；
  - 「mynotebook 偏好第 N 行」：那台机器上的偏好文件第 N 行（同一包的 `flow-kit/results/mynotebook/user-preferences.mynotebook.md`）。
- 与 skill 的规则冲突时以 skill 为准。用户在任务里一再提出的新要求，由编排者在报告阶段补进来，附出处（任务名与日期）。

1. **改动最小**：相对 main / 上游只改必须的，能 revert 就 revert；拆分前逐个文件核对必要性（#22、#23、#31、#33、#317、#349）。
   12-21 补：不改依赖库目录（FlyDSL、sglang 等），改动挪回自己的 kernel 文件；不用工具整文件格式化，只有换行或格式差异的改动要 revert
   （chat_260731_860e8095#28，chat_260726_08168050#57，chat_260722_44201f0e#11，chat_260811_23e8a0e0#38、#40，chat_260820_8ce6ba8a#53）。
2. **对齐上游**：结构与命名对齐 FlyDSL 和 aiter 的约定，不随意改名（#2、#34、#120、#324）。
3. **不为旧格式写兼容代码**（#62、#105、#211）。
4. **不留冗余**：测试用途的开关、没人用的分支、无用函数直接删（#34–#37、#136、#219、#361）。
5. **测试**：已有用例能覆盖就不加，新增的越少越好，场景取实际会用到的（#141、#151、#343–#345、#374、#392）。
   12-21 补：测试只放一个文件，不随意新增测试文件（myflow_261122_b3295d31#30，chat_260810_9e7a1f73#10）。
6. **性能结论**（#43–#46、#144、#261、#262、#378、#439）：
   - 逐 shape 给出，标出回退并逐个核实；
   - 记录 GPU 频率和 PTL 状态，用空闲卡，计时时排除 L2 复用（测量细则见第 13 条）；
   - 报告里写 kernel 名、TFLOPS、带宽。

   12-21 补（20 / 14：myflow_261122_b3295d31#13、#14，myflow_261207_b4e38e07#5，myflow_261127_940547a7#104；mynotebook 偏好第 15 行）：
   - 主规模维度按 batch 1、2、4…32K 细粒度给；
   - 每个 kernel 给时延（µs）与有效 TFLOPS / TB/s、占峰值，写明工作量公式；由 ATT 推出的数标为「模型 TFLOPS」，不和按实测时延算的有效 TFLOPS 混用；
     myflow 里一般任务看 mf 表的逐 case 数；要看每个 kernel 时（排查异常，skill `myflow-perf-anomaly`）bench 再打印 `MF_KERNEL`，mf 生成路径→kernel 表（用户 12-21）；
   - 以逐 kernel 指标加 ATT 衡量优化；性能测完一并 dump 汇编作为证据（41 / 10：chat_260702_b51b2f70#107「以后复测性能最后都dump汇编出来」）。
7. **文本**：汇报要简洁，只列影响正确性、性能、稳定性的问题（#443）。
   以下只在专门的 PR 任务里适用（12-20：myflow 任务只推送分支，不写 PR 描述）：PR 描述简洁、用英文，含可复现的 tune 和 test 命令（#49、#143、#389）；评审回复要短（#149）。
8. **节奏**：先列计划或评估再动手；先在本地改，再推送；改 PR 前先报告影响范围（#0、#58、#179、#186）。
   在 myflow 里对应计划卡与方案卡：计划只通知，方案卡触及访存、layout、通信方式或对外接口时等用户点头（12-21）；问题都带默认答案，30 分钟不回就按默认做可撤回的部分（12-21）。
   12-21 补：用户在 kernel 优化上很 hands-on，习惯「小步改 → 重测 → 更新记录」的循环（mynotebook 偏好第 10 行）。
9. **kernel 习惯**：f32 → bf16 用 RTA；避免 `v_pk_*`（不能与 MFMA 同发）；VALU 与 MFMA 交织（#63、#431、#432；[compute-bound.md](compute-bound.md) 里已有）。
10. **语言**（12-21 改）：
    - 回复与汇报用中文，agent 常漂回英文（48 / 27：chat_260702_b51b2f70#180、chat_260717_aae034a6#14；mynotebook 偏好第 4 行）；代码、标识符、命令、路径保持原文。
    - 代码注释与 docstring 按仓库：要提 PR 的上游仓库（aiter、FlyDSL、sglang……）用英文，自己的仓库沿用现有风格。
      几处来源说法不一：12-20 附录是「代码注释不用中文」（#0、#156、#199），mynotebook 偏好写的是「代码注释也优先用中文」（第 5 行），
      myflow 任务里用户写过「代码注释和 docstring 用英文」（myflow_261125_4debbd11#0）；以仓库为准。
11. **全局访存每 lane 16 B**（35 / 20）：读用 dwordx4 / BufferCopy128b，写也凑成 16 B（permlane16_swap + dwordx4）；layout 要为 16 B 读取服务；
    方案卡写明每 lane 每次访存的字节数（chat_260623_a2ab932d#107、#114，chat_260722_44201f0e#13，chat_260724_e3ea10bf#20、#47，myflow_261122_b3295d31#93，myflow_261207_b4e38e07#5）。
12. **命名**：GPU 流水的变量 / 函数按数据和搬运方向命名，不用 commit / issue / pending / retire 这类模糊词；g = VMEM、r = 寄存器、s = LDS，
    如 `read_b_g2r`、`store_b_r2s`、`b_r2s_kb`、`c_bf16`（mynotebook 偏好第 6 行；写法见 `/opt/myflow/templates/KERNEL_SOURCE.md` 第 3 节）。
13. **测量**（chat_260727_f86a0c04#8，chat_260722_44201f0e#29，chat_260629_4eac8033#24，chat_260810_293afac4#1；mynotebook 偏好第 11–14 行）：
    - 只有性能测试要等空闲卡，正确性测试不用等；多张卡空闲时不用 GPU0；
    - 改完 kernel 先验证功能（rel_l2），再测性能；性能用 GPU 侧计时（cudaPerf）、多 buffer 轮换取中位数，至少跑 3 次；
    - PTL 以 `Enabled / VECTOR,F8` 为稳定的参考环境：测前核验并记下（数字可疑时让 bench 打印 `MF_ENV`，见 skill `myflow-perf-anomaly`），测完恢复机器原状态；留意功耗墙降频。
14. **快速测**：微小的 kernel 调度改动先做两个版本的快速测试，只测受影响的 kernel（MoE 里如只测 Down），优先复用经源码 / ISA 哈希核验的已编译产物；
    确认有收益再扩到全部 case，不自动扩大矩阵，避免反复冷 JIT（mynotebook 偏好第 16、18 行）。myflow 里对应 `mf try --cases`（每个尺寸档 1 个代表）或 `mf ab`，
    有收益再跑整套 `mf try`。
15. **讲解用伪代码和图**（伪代码 90 / 26，画图 31 / 14）：伪代码的变量名对齐代码；时序、数据布局、M×K 示意画成图
    （chat_260914_b462f5e9 里要了 13 次伪代码；myflow_261122_b3295d31#98、#99「绘制M*K或者N*K的示意图，不明白」）。
    里程碑写 `M<k>`、批大小写 `M=<k>`，不混用（myflow_261127_940547a7#105「M3是指batch3还是milestone3？」）。
    myflow 的提交卡片默认不写伪代码和图，用户要求时、或最后一个里程碑写入口文档时再加（用户 12-21）。
16. **一份追加式记录**（27 / 20：myflow_261122_b3295d31#30，chat_260810_9e7a1f73#10；mynotebook 偏好第 18 行）：不随意新建文档；
    优化过程统一记在一份追加式记录里，只往末尾追加、保持精简，不修改已有文档。myflow 里这份记录就是任务目录的 notes/ 与 mf 事件；入口文档与 kernels.md 按 skill 的规则写。
17. **用户自己的开发流程**（用户 12-21；skill `myflow-lane` 的循环照它走）：
    1. 找类似的参考代码；
    2. 写用例：torch 参考查正确性，参考实现比性能，多尺寸覆盖，输出 TFLOPS 和带宽；
    3. 按瓶颈类型（compute bound / memory bound 清单）尝试多种思路；实现后抓 ATT，看是否和预期（可达峰值）一致，ATT 能解释就接受，否则修改；比参考慢就分析参考的做法找思路；
    4. 结束。

    没有参考时，以合理的上限推导为指导，以 profiler / ATT 测量为观测手段。
    myflow 里的对应：第 1 步是参考卡 `notes/reference.md`（编排者在需求阶段写，模板 `/opt/myflow/templates/REFERENCE.md`，SPEC 第 3 节「参考代码」）；
    第 2 步是需求阶段定的用例与 bench（参照实现冻结时测）；第 3 步是 lane 的循环（`mf try --cases` 快测、`mf note --kind att`、`mf note --kind ref`；ATT 只对要保留的候选或下结论时抓，其他变体看快测，用户 12-21）；
    第 4 步是收线验收与报告，报告和卡片开头是判断卡（瓶颈类型、占可达峰值、÷参考、ATT、下一步）。
18. **分析性能差距先查均衡**（用户 12-24）：先看任务是否均衡，再找别的原因。两次测试比：每个 CU 分到的任务数是否一致；算理论值：每个 CU 的活是否完全一样，如 MoE 每块的 padding 数、尾块。
    查法与例子见 [memory-bound.md](memory-bound.md) 第 1 节「先查均衡」。
