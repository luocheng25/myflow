# 算力受限的 kernel：优化清单

适用于大矩阵乘、大 batch。带宽受限的见 [bandwidth.md](bandwidth.md)，判断方法和「先查均衡」也在那里。

1. 8 wave，4 wave 为一组：一组 compute，另一组 memory；
2. memory stage 里面不要包含任何 VALU，尽量使用 SALU；
3. 将地址计算移到循环外面，尽量精简地址计算；
4. 可以将 compute stage 和 memory stage 切分更细，以节省寄存器；
5. compute stage 中 MFMA 和 VALU 充分交织，使 MFMA 和 VALU 可以 co-issue；但 v_pk_ 指令无法 co-issue，要避免；
6. 适当增加 prefetch，在 LDS 和寄存器够用的前提下减少等待内存的时间；
7. 适当控制 prefetch 数目，使 workgroup 发出的 VMEM in-flight 数目不要过多（一般每 CU 最好不超过 48）；
8. Down 每一小块的 epilogue 的 VALU 可以适当延迟，和 MFMA co-issue；
9. 通过分析 ATT，观察遮盖效果（`mf look --cases 尺寸 --kernel 编译后的名字`）；
10. 参考例子（流水排布以及遮盖等技巧）：https://github.com/luocheng25/aiter/blob/luocheng/moe-a8w4-roofline/aiter/ops/flydsl/kernels/moe_gemm_2stage/gfx9_fp8/gemm2_8x1.py
    （aiter 仓库 `gfx9_fp8/gemm2_8x1.py`：`stage_end` / `priority`（s_setprio）分阶段、`vmem_wait_schedule` 显式 vmcnt、打包 VALU 穿插在 MFMA 之间、双槽权重流水）。
11. WG 优先用大 tile（比如 256x256），计算 / 访存比更高；如果资源（VGPR / LDS）不够，再降低 tile。

实测补充（moe-a8w4-roofline，经验卡 gfx942-mfma-valu-coissue-pingpong）：第 1 条的乒乓须持久化（每 CU 循环多个 tile）或保证 ≥2 CTA/CU，否则序言 / 收尾露出、反而更慢；
第 5 条里编译器会自动生成 v_pk_mul_f32，要加 target feature `-packed-fp32-ops` 才能真正避开。

## 改完、上 GPU 前先看最终 ISA
- wait 计数：`s_waitcnt` 的 vmcnt / lgkmcnt 是不是设计的值，循环里有没有多出 vmcnt(0)；
- 指令顺序：访存是否按设计提前发出（如在 s_barrier 之前）、MFMA 与 VALU 是否交织；
- VGPR / LDS 有没有跨过 occupancy 台阶（每 SIMD 的 wave 数变少）；
- 有没有 spill；有没有 `v_pk_*`。

不对就不上 GPU。例：ping / pong 放在同一数组里，编译器插了 vmcnt(0)。

## 反复犯过的错
| 错 | 例子 | 防法 |
|---|---|---|
| 把测量差当成收益 | 「提升 14–25%」，两版 ISA 完全相同，是测试入口换了参数加上时钟双峰 | 报收益前先确认 ISA 或源码真的变了 |
| 没对照就归因 | 归给编译器、LDS 翻倍、AGPR，对照后都不成立 | 先做单因素对照：去掉读写、只跑访存、固定 LDS 大小 |
| 统计口径错 | 把原始 stall 当损失（40 cycle，实际 4）；拿计数器读到的字节当必需的 | 看去掉之后的时间，不看 stall 之和 |
| 把指标变好当成变快 | VGPR 160 → 148、占用高了，反而 242 → 227 T | 以时间为准，对照 [bandwidth.md](bandwidth.md) 第 4 节 |
| 过早说到顶 | 「183 基本是天花板」，后来做到 266 T | 差距没有解释清楚就不说到顶 |
| 借别的实现达标 | 8-wave 接口实际调 4-wave kernel | 成绩必须由目标实现本身取得 |
