# compute bound kernel 的优化方法（用户 11-29；第 11 条 11-30 补充）

适用于大 M 的 Gate/Up / Down 等 compute bound kernel。编排者在调研、计划与报告时**逐个 compute bound kernel**核对下面 11 条是否都验证过（已做 / 试过无效 / 不适用 / 未验证，各附证据，遮盖效果以 ATT 为准），结果写进报告；未验证的写进计划。
派实现者改这类 kernel 时，prompt 用 mf 打印的那句，后面附上 kernel-opt 第 13 条原文与这 11 条，要求实现报告逐条写明（skill `myflow-lane` 的「compute bound kernel」一节有逐字副本，自测比对）。
小改动（`--touches` 不含 `access`、`layout`、`new-kernel`：不碰访存、不碰 layout、不加新 kernel）不逐条写，只写一句「沿用现有实现（<文件>）」（用户 12-21）。
带宽 / 延迟受限的 kernel 见同目录 [memory-bound.md](memory-bound.md)（判断瓶颈、上限与先查均衡在它的第 1 节）；常见错误见 [common-mistakes.md](common-mistakes.md)。

1. 8 wave，4 wave 为一组：一组 compute，另一组 memory；
2. memory stage 里面不要包含任何 VALU，尽量使用 SALU；
3. 将地址计算移到循环外面，尽量精简地址计算；
4. 可以将 compute stage 和 memory stage 切分更细，以节省寄存器；
5. compute stage 中 MFMA 和 VALU 充分交织，使 MFMA 和 VALU 可以 co-issue；但 v_pk_ 指令无法 co-issue，要避免；
6. 适当增加 prefetch，在 LDS 和寄存器够用的前提下减少等待内存的时间；
7. 适当控制 prefetch 数目，使 workgroup 发出的 VMEM in-flight 数目不要过多（一般每 CU 最好不超过 48）；
8. Down 每一小块的 epilogue 的 VALU 可以适当延迟，和 MFMA co-issue；
9. 通过分析 ATT，观察遮盖效果；
10. 参考例子（流水排布以及遮盖等技巧）：https://github.com/luocheng25/aiter/blob/luocheng/moe-a8w4-roofline/aiter/ops/flydsl/kernels/moe_gemm_2stage/gfx9_fp8/gemm2_8x1.py
    （aiter 仓库 `gfx9_fp8/gemm2_8x1.py`：`stage_end` / `priority`（s_setprio）分阶段、`vmem_wait_schedule` 显式 vmcnt、打包 VALU 穿插在 MFMA 之间、双槽权重流水）。
11. WG 优先用大 tile（比如 256x256），计算 / 访存比更高；如果资源（VGPR / LDS）不够，再降低 tile（用户 11-30 补充）。

实测补充（moe-a8w4-roofline，经验卡 gfx942-mfma-valu-coissue-pingpong）：第 1 条的乒乓须持久化（每 CU 循环多个 tile）或保证 ≥2 CTA/CU，否则序言 / 收尾露出、反而更慢；
第 5 条里编译器会自动生成 v_pk_mul_f32，要加 target feature `-packed-fp32-ops` 才能真正避开。
