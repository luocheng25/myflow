---
name: mxfp4-fp8-vperm-decode-lower-bound
kind: dead-end
summary: gfx942 上 MXFP4(E2M1)→FP8 的 v_perm 查表解码每 16 值至少 14 条 VALU（掩码、v_perm、符号合并各 4，对齐移位 2）；只改 4 位存储的排布省不下，唯一逐位等价的成对 LUT 只省约 3%，别再试
applies: gfx942 MI308X（无 FP4 转换指令）, FlyDSL / HIP, MXFP4 权重 × FP8 激活的 GEMM 与 MoE（decode、流式、prefill），E2M1 解到 E4M3FNUZ、按 32 组 scale 换表
confidence: high
evidence: task moe-a8w4-roofline M17（notes/M17-fp4-proto.md：ISA 计数、numpy 逐位验证约 3146 万个半字 0 错、VALU 微基准、成对 LUT 代理实测整调用 −0.2…−1.1%）；M16 LB16（块 16 GU 每 64-K 步 31 条 VALU，去掉 delta 装载只快 3–4%）
source: moe-a8w4-roofline，2026-11-29
---
**场景**：FP4 解码的 VALU 是 decode / 流式小块 GEMM 到可达上限差距的最大项（这里占 29–60%），想靠 prepare 时换一种私有排布把解码变便宜。

**症状 → 原因 → 解决**：
- 症状：设计了旋转排布等多种 q 字节排列，逐位等价但条数不变；微基准反而慢约 2%。
- 原因（下限）：v_perm_b32 把整个字节当选择子，选择子字节必须干净（0–7），所以每个输出 dword（4 个 FP8）至少 1 条掩码 + 1 条 v_perm + 1 条符号合并（v_and_or_b32）；
  16 个值占满 64 位，两个原始 dword 只能直接给两个输出 dword 提供选择子与符号，另两个必须靠移位对齐，而一条 64 位移位恰好少一位，至少 2 条 → 每 16 值 14 条，现写法已在下限。
- 其他排布：每 32 值一张表会破坏逐位等价；每值一字节使权重字节翻倍（访存受限的 kernel 得不偿失）；成对 LUT 索引每行只省 0.5 条（约 −3% 解码 VALU），bench 约 −0.2…−0.4%，
  却要改 prepare、全部解码点与共享的 fd2 布局，已落盘的权重会静默算错——不值得。
- 解决：解码成本只能靠少解码（复用已解码的权重、多 token 分摊、每 WG 多块）或换有 FP4 转换 / 带 scale MFMA 的架构（gfx950）解决，不在排布上找。

**怎么验证**：用 ISA 统计（每 64-K 步的 v_perm / v_and_or / 移位条数）对照“每 16 值 14 条”；新排布先在 numpy 上对全部字节值 × 全部 delta 做逐位等价，再看条数是否低于 14。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
