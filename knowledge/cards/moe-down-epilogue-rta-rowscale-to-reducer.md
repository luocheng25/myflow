---
name: moe-down-epilogue-rta-rowscale-to-reducer
kind: technique
summary: MoE TP Down 收尾减 VALU：bf16 用 RTA（(bits+0x8000)>>16）、行 scale 挪到归约 WG 按槽 fma；Down 快 2–3%、层级 ≤1.4%，确定但与 RNE 版不逐位相同；VGPR 临界时挪 scale 会涨 VGPR 掉占用
applies: gfx942 MI308X, FlyDSL, MoE 两阶段 prefill Down 的 TP 版（C 写 bf16 路由行、X 归约），A8W4（fp8 激活 × mxfp4 权重），bf16 输出
confidence: medium
evidence: task mega-tp-a8w4-shared lane L11 A44（notes/L11-report.md，tools/l11_isa.sh，tools/l8_dnpair.sh），里程碑 M5（V9）
source: mega-tp-a8w4-shared（DeepSeek-V4.1 H5120 TP4、Qwen3.8 H2560 TP2/TP4），2026-11-30
---
**场景**：Down 主循环收尾的 VALU 很重（DeepSeek I576 每 wave 每 2 个 64 列块 511 条 VALU 对 144 条
MFMA），bf16 RNE 打包与逐元素乘行 scale 占一大块；只算 C 就占 Down 的 78%，C 是瓶颈。

**做法**：
- RTA：路由行 f32→bf16 用 `(bits + 0x8000) >> 16`（aiter 68f7f67 gfx9_fp8/common.py 的写法），每值
  1 条加法、每对 1 条 v_perm 取高半，替代 RNE 的多条判断。
- XS：C 只乘通道因子，不再读行 scale；X 按槽 `acc = fma(x_scale·w_route, row, acc)` 槽序累加、只
  舍入一次；shared 折叠列 scale 取 1、缺失路由取 0。它改结果位，不能放进“清空后要求逐位相同”的调优
  表，单独一张只在 DP 路径合并的 spec 表。
- 效果：主循环 VALU DeepSeek DP 511→447、Qwen TP4 241→190，VGPR 248→235 / 128→117；kernel 级
  （ABBA）RTA+XS DeepSeek DP M2048–8192 −2.1–2.9%、Qwen −1.9–2.8%，M512 只 −0.3–1.4%；层级 −0.2–1.4%。
- 坑：DeepSeek AR 版（另一套 spec，VGPR 已 248）开 XS 反升到 276 → 每 SIMD 2→1 wave，慢 27–48%；
  waves_per_eu=2 压回后 RTA+XS 也不比只 RTA 好 → AR 只开 RTA（−0.6–2.1%）。改完先看 ISA 的 vgpr_count。
- 精度：max err / max|ref| 变化 ≤0.16 个百分点；与旧版 41–53% 元素位不同，但同输入两次逐位相同、
  各卡一致。

**怎么验证**：ISA 数主循环 VALU 与 VGPR；Down kernel 级配对 + 层级同进程配对；按卡核对 DP 求和的
用例要把参照换成本卡收件箱里的 partial（换舍入后单卡 op 的 partial 不再相同，需维护里程碑改用例）。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
