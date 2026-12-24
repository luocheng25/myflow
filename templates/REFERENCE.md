# 参考卡：«任务名»
<!-- 参考卡模板（用户 12-21 第三次，K1）。编排者在第 1 步（需求）写到任务目录 notes/reference.md，可以派只读 explore 去找；所有 lane 开工前先读，
     方案卡的「参考」一行指向这里。SPEC 第 3 节「参考代码」一栏与这里一致（agent 预填，用户可改）。
     有参考代码时写「参考」一节：每个参考 ≤8 行；冻结后把各尺寸档的数换成冻结时测的 MF_REF（同一协议），删掉「上限推导」一节。
     没有参考时删掉「参考」一节，写「上限推导」：以推出的时间下限为指导，以 profiler / ATT 测量为观测手段。«…» 都换成实际内容。
     整个任务都是小改动（不碰访存、不碰 layout、不加新 kernel，即各 lane 的 --touches 都不含 access、layout、new-kernel；用户 12-21）时，
     编排者在需求阶段判断后，整张卡只写一句「沿用现有实现（<文件>）」，删掉下面两节。
     可达峰值的例子，MI300X（GPU7，12-21 实测，每项约 4 秒）：bf16 669、fp16 624、fp8（e4m3fnuz）约 1170 TFLOPS，读 3.9、拷贝 3.8 TB/s。 -->

## 参考 1：«名字，例如 aiter fp8 ptpc 的 Down»
- 代码：«仓库、文件、提交»
- 数据流：«操作数从哪到哪，如 HBM → LDS → 寄存器 → MFMA → 写出»
- tile 与流水：«WG tile、wave 分工、几级流水 / 双缓冲»
- 每 lane 访存宽度：«读 / 写每 lane 每次几 B»
- 各尺寸档：«每档一个数：TFLOPS 或 TB/s（冻结时的 MF_REF）»
- 我们沿用：«沿用什么、不沿用什么、为什么»

## 上限推导（没有参考时）
可达峰值：`perf.peak_tflops` «X» TFLOPS（dtype «…»）、`perf.peak_tbps` «Y» TB/s（peak.py 实测，SPEC 第 3 节）。

| 尺寸档 | 工作量 FLOPs | 最少读写字节 | 时间下限 = max(FLOPs ÷ peak_tflops, 字节 ÷ peak_tbps) | 受限于 | 目标 |
|---|---|---|---|---|---|
| «…» | «…» | «…» | «… µs» | «算力 / 带宽» | «… µs，占可达峰值 …%» |

时间下限默认每个 CU 的活一样多；不一样时（MoE 每块的 padding 行数、尾块）注明最忙的 CU 多出多少（用户 12-24；查法见 `/opt/myflow/skills/myflow-kernel-opt/memory-bound.md` 第 1 节「先查均衡」）。
观测手段：profiler / ATT（`mf run <任务> --lane <lane> --machine-exclusive -- <ATT 命令>`；没有 ATT 工具时先用 rocprof 计数器），离时间下限远的尺寸档先定位。
