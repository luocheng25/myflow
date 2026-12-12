---
name: gpu-metrics-v19-attribute-format
kind: pitfall
summary: amdgpu 6.16 起 MI300X 的 gpu_metrics 换成 v1.9 属性表（header + 属性个数 + 每项 u64 编码 + 值），按 v1.7 固定偏移读出的能量 / 功率 / 时钟全错、时间列不受影响；换机器先自检读数，按属性 id 解析
applies: gfx942 MI300X，主机驱动 amdgpu 6.16（ROCm 7.2 一代）；读 /sys/class/drm/cardN/device/gpu_metrics 的能量 / 功率 / 时钟采样工具（能量累加器差分、PPT 驻留、current_gfxclk）
confidence: high
evidence: task mega-tp-v41-tp4（12-12 迁移到新机器）：L36 写 tools/gpu_energy.py（v1.7 / v1.9 两读法）、P21 修 p7_arms.read_energy 与 p7_samp / p12_samp（run 20261212-121357-P21-run-49d4：背靠背 739–748 W、PPT 0.98–1.00、1.08–1.38 GHz）；格式见 /usr/src/amdgpu-6.16.13-*/amd/include/kgd_pp_interface.h
source: mega-tp-v41-tp4 2026-12-12
---
**场景**：任务换到驱动更新的机器上，沿用按 v1.7 偏移解析 gpu_metrics 的能量 / 时钟工具。

**症状 → 原因 → 解决**：
- 症状：能量臂的 J、W、MHz 离谱（MHz 3084、功率 ±1e9），但同一日志里的时间、比值都正常——容易只看比值而漏掉。
- 原因：新驱动的 gpu_metrics 是 v1.9（content_revision ≥ 9，约 1150 B）：头之后是属性个数，再是一串
  「u64 编码（单位 << 24 | 类型 << 20 | 属性 id << 10 | 个数）+ 值」，字段位置随属性表变，不再是固定偏移。
- 解决：按属性 id 取值——能量累加器 7（单位 15.259 µJ）、驱动时间戳 ns 8、累计次数 9、PPT 驻留 11；8 个 XCD 的时钟、
  socket 功率、busy 也按 id 取。v1.7 路径原样保留（同一工具两台机器都能用）。把解析放进一个共享模块，所有工具都调它，
  不要每个工具各写一份偏移（这次有 10 多个旧工具要逐个改）。

**怎么验证**：`python gpu_energy.py <gpu_metrics…>` 自检：空闲卡约 140–150 W、时钟约 130 MHz；
一次背靠背冒烟：功率贴近 750 W 墙、PPT 驻留约 1、时钟 1–2.1 GHz。读数不在这些范围就先修解析再测。
