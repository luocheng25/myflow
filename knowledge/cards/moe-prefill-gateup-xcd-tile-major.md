---
name: moe-prefill-gateup-xcd-tile-major
kind: technique
summary: MI308X 大 M MoE prefill Gate/Up：XCD chunk 内先按 N tile 再按 block 派 WG，同一 W tile 留在一个 XCD 的 L2，GU 快 8–13%；一个 WG 链式算多个 N tile 反而更慢
applies: gfx942 MI308X（4 XCD，WG 按序号轮流落 XCD）, FlyDSL, MoE A8W4 prefill Gate/Up（ds TP4 N1152 K5120），每 expert 行数多的大 M
confidence: medium
evidence: task mega-tp-a8w4-shared L10 A40（d96dbd888），kernel 配对 pair3；层级配对：ds AR m16384 0.964 / m32768 0.946、DP m4096 0.964 / m8192 0.947；int7 run 54a0 复测一致
source: mega-tp-a8w4-shared，2026-11-29
---
**场景**：prefill GU 主循环 MFMA 已到 75–81%（接近上限），但整体只有约 67%；原块序下同一 expert 的相邻 block 落在不同 XCD，
读同一 W tile 的 WG 分散在 4 个 L2 上，W 没有 XCD 内复用。

**做法**：
- 编译期开关（`XCD_TILE_MAJOR`）：一个 XCD chunk 取 4 个相邻 block，chunk 内先按 N tile、再按 block 排 WG 序号。
- 只在路由数足够多时开（ds TP4 routes≥61440，约 AR M≥10240、DP M_r≥2560）：kernel 配对 M16384 0.918×、M24576 0.874×、M32768 0.878×；
  chunk 2 / 8 或纯块序都不如 4；M4096–8192 原块序（chunk 1）最好。

**不要做的**：一个 WG 依次算同一 block 的 3 / 9 个 N tile 并跨 tile 预取 W：kernel 慢 3.5–28%。PMC 显示 TCC 命中 55%→18%、
读请求约 2×：常驻 WG 持有 block 的时间 ×T，同一 XCD 并发的 block 数 ×T，L2 工作集放不下。

**怎么验证**：开关前后输出逐位一致；PMC 看 TCC 命中率与 EA_RDREQ；kernel 级 ABBA（rocprofv3 trace 取同名 kernel 中位）。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
