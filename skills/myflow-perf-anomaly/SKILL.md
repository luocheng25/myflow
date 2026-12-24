---
name: myflow-perf-anomaly
description: >-
  异常性能排查：myflow 任务的性能数字可疑时用——太好、不稳、收线验收（mf ms prep）复现不了、和历史验证过的数字对不上，
  或要解释某条路径的时间花在哪个 kernel。按测量协议逐条核对（空闲门禁、测量环境 MF_ENV、L2 轮换、随机输入、GPU 侧计时、同一口径），
  校验被计时的那次输出，需要时让 bench 打印 MF_KERNEL 得到路径→kernel 表，再对照常见“假提速”与防法。
  Use when a myflow benchmark number looks suspicious (too good, unstable, not reproduced by the acceptance measurement,
  inconsistent with numbers verified before), or when asked which kernels a dispatch path spends its time in.
  Not for ordinary tasks (writing tests and benches is skill myflow-bench), and not for root-causing a bottleneck with
  profilers (that is the lane's work, skill myflow-lane).
---

# 异常性能排查（数字可疑时才用）

一般任务不用本 skill：写用例和 bench 只按 skill `myflow-bench` 的三条检查（随机输入、单次计时 >100 µs、计时前 warmup），不增加开发量（用户 12-21）。
数字可疑时才用：太好、不稳、收线验收复现不了、和历史验证过的数字对不上，或要解释某条路径的时间花在哪个 kernel。
用 profiler 找性能瓶颈的根因是 lane 的工作（skill `myflow-lane`；方法见 `/opt/myflow/skills/myflow-kernel-opt/memory-bound.md` 与 `compute-bound.md`），不在这里。
出处：`chat_…#N` 是 mynotebook 上 chat 记录的会话与轮次，moe_8x1.md、user-preferences.md 是那台机器上 agent 的工作记忆与用户偏好文件（都在 flow-kit-mynotebook.tar.gz 里）；
更多例子见 `/opt/myflow/skills/myflow-kernel-opt/common-mistakes.md`。

## 1. 先看是哪一类

要解释两个数为什么不同（不稳、复现不了、对不上）时，第一步先查两边的任务是否一致、是否均衡（用户 12-24）：每个 CU 分到的任务数、MoE 每块的 padding 行数、尾块。
`mf try` 的种子固定（`MF_SEED=0`），验收测量换随机种子，路由一变这些都会变。查法见 `/opt/myflow/skills/myflow-kernel-opt/memory-bound.md` 第 1 节「先查均衡」。

| 现象 | 先查 |
|---|---|
| 太好：超过历史验证过的数，或接近、超过可达峰值 | 校验是否覆盖了被计时的那次调用（第 3 节）；权重是不是常数、L2 是否复用（第 2 节）；dispatch 是否走了别的实现（第 5 节） |
| 不稳：同一份代码两次差几个百分点 | 测量环境（第 3 节）、降频与功耗墙、空闲门禁、计时次数（第 2 节） |
| 收线验收复现不了自测 | 本地未提交产物、旧 .pyc、指纹漏算、测量环境变了（第 5 节） |
| 和历史验证过的数对不上 | 基线被测试脚本拉低、口径不同（第 2 节「报告」；common-mistakes.md 第 4、6 条） |
| 要解释时间花在哪个 kernel | `MF_KERNEL` 与路径→kernel 表（第 4 节） |

## 2. 测量协议（mynotebook 验证 12-21 的 6.3）

| 项 | 做法 | 依据 |
|---|---|---|
| 卡 | 性能测试前整机 busy ≤5%、VRAM ≤20%，不满足就等，不放宽门禁；正确性测试不用等卡；多张卡空闲时不用 GPU0；整轮测试的开始和结束各查一次即可 | moe_8x1.md；chat_260904_e117b73a#12、chat_260722_44201f0e#29、chat_260925_ec45845d#128 |
| 环境 | PTL Enabled VECTOR,F8、固定时钟、功耗上限、NUMA：测前核验并记录，测后恢复 | 同一 attention kernel 比 F16,BF16 快约 15%（chat_260811_23e8a0e0#66） |
| 输入 | 10 组 buffer 轮换，排除 L2 复用 | 加上后性能普遍低 3–9%（chat_260702_b51b2f70#22） |
| | 用随机权重 | 全 1 权重 528 T、1753 MHz，随机权重 422 T、1399 MHz（chat_260821_796a6852#46） |
| | 单次计时 ≥100 µs；计时前先不计时跑一遍 | chat_260821_796a6852#85，chat_261029_544348a4#0 |
| 计时 | GPU 侧计时（cudaPerf），至少 3 次 | 同一份代码两次测得 237.4 T 和 246.0 T（chat_260623_a2ab932d#181、#182） |
| 报告 | µs 加有效 TFLOPS / TB/s，写明工作量公式；ATT 推出的是「模型 TFLOPS」，分开写 | user-preferences.md |
| | 同一张表只用同一口径；MFMA 周期按指令类型算（32×32 是 32 cycle） | chat_260821_796a6852#152，chat_260911_3fdc93ea#51 |
| 证据 | 默认 dump 汇编；比较 ISA 时 shape 和 TOPK 要相同 | chat_260702_b51b2f70#28；moe_8x1.md |

mf 里已有的对应：空闲门禁是 `gpu.gate=strict`（`max_use` / `max_vram`）与冻结前等整机空闲（`freeze.idle_machine`），额外条件（PTL、时钟下限等）写成 `commands.gate`；
门禁失败的数据不计入，不要反复重跑直到碰上好数（skill `myflow-bench`「机器门禁」）。验收测量在同一张卡上交替测、取配对比值，不同时段、不同卡的数不直接比。

## 3. 校验被计时的那次输出与测量环境（原 bench 契约，用户 12-21）
- 校验被计时的那次调用的输出，不是预热或另一次调用的：计时用了没 shuffle 的权重、只查了预热输出，就会把错的当成快的（chat_260904_e117b73a#245）；
  精度检查跑在 control 上也一样（chat_260726_08168050#76）。
- 测量环境：bench 每次运行打印一行 `MF_ENV <键>=<值> …`，如 `MF_ENV ptl=VECTOR,F8 sclk_mhz=1800 power_cap_w=650 numa=0`（打印设定值，不打印实时读数，
  否则各臂总不一致；值里有空格就加引号；功耗上限用 `rocm-smi --showmaxpower` 读，moe_8x1.md）。mf 记进冻结、尝试与验收测量的运行记录，
  `mf status` 的尝试 / 验收详情里显示；验收测量各臂不一致时告警并记「测量环境不一致」。
- bench 受保护：要加这些打印就改 bench 并重新冻结（先问用户，kernel-opt 第 3 条）；只想先看一眼时用 `mf run <task> --lane <lane> -- <诊断脚本>`，日志进看板，
  PMC 这类影响全机的加 `--machine-exclusive`。

## 4. 每个 kernel 的数：MF_KERNEL 与路径→kernel 表（用户 12-21）
- bench 打印 `MF_KERNEL case=<case> path=<路径> kernel=<名> us=<µs> [tflops=<x>] [tbps=<x>] [peak_pct=<x>]`：case 走的每个 kernel 各一行，
  path 用派发路径的名字（与入口文档的路径表一致），us 是实测值，估算的不进这一行；同一行重复时取中位数。
- 有 MF_KERNEL 时 mf 才生成「路径→kernel 表」（按路径分组，最多 12 行；峰值占比先用 `peak_pct`，否则按 `perf.peak_tflops` / `perf.peak_tbps` 算）：
  - 提交卡片里放在「性能」之后、「数值」之前，只列本次验收测量计时的 case（基线 µs → 现在 µs），表下写其余几个指纹未变沿用、几个权重 0 未测；
  - `mf report` 的「## 路径→kernel 表」每个 case 取最近一次计时的数（最终验收测量、沿用来源里程碑的测量或冻结），括号里标来源；权重 0 的不进表，只在表下写个数。
- 这张表是用户在任务结束后专门要过的（每条路径调哪些 kernel、各自多快）；其他事实卡仍不做。

## 5. 常见“假提速”与防法（从 skill myflow-bench 移来）

| 手法 | 防法 |
|---|---|
| 改测试 / bench / 容差 | `scope.protect` 冻结哈希，改了即 `oracle_modified` |
| 缓存结果、只算一次 | 轮换输入；验收测量换种子 |
| 针对 bench 的 shape 特判 | `commands.verify_extra` 跑额外 shape |
| 异步未同步、计时漏 kernel | 计时只在冻结的 bench 里做 |
| 新 kernel 没被调用（回退旧路径） | 正确性里断言 dispatch；或 `mf run` 抓 kernel trace |
| 同一组权重背靠背重放（缓存热） | 计时口径接近部署：一图多层、各层一组冷权重（每次重放前 flush 只当冷启动上界） |
| 本地未提交产物、旧 .pyc | 验收测量用干净 worktree；mf 运行前清 `__pycache__` |
| 换卡 / 换时段比较 | 验收测量（`mf ms prep`）在同一张卡上交替测冻结基线、上一里程碑与候选 |
| 违反实现禁忌换来的提速（例如撑不到支持范围的 32 位寻址） | `commands.forbid` 每次 `mf try` 机检，判 `forbidden`；支持范围两端的 shape 在基本用例里 |
| 指纹漏算，跳过了其实变了的 case | 指纹覆盖 kernel 序列、ISA 与 launch 参数（eager 另含主机侧代码）；验收测量抽哨兵，偏离就全部计时 |
| 少轮次的「达标」：噪声当收益 | 同进程配对多轮（`mf ab` 默认 24 轮）；`mf ab` 与验收测量里配对比值的 IQR 跨过 1 记「持平」 |
| 测量差当成代码收益（两版 ISA 相同却「变快」） | 指纹没变却测出差异的 case 标「测量问题」，不算收益；报收益前确认 ISA 或源码真的变了 |
| 校验没覆盖被计时的调用；全 1 或常数权重（功耗低、频率高，偏快） | 校验被计时的那次输出（第 3 节）；权重与输入用随机数（第 2 节） |
| 测量环境变了（PTL、时钟、功耗上限） | bench 打印 `MF_ENV`（第 3 节）；验收测量各臂不一致告警 |
| 借别的实现达标（dispatch 到不属于本任务的 kernel） | `commands.forbid` 查 dispatch 选中的 kernel |
| profiling 干扰他人计时 | `mf run --machine-exclusive` |

## 6. 查完之后
- 是测量问题：`mf note <task> [--lane <lane>] --kind finding "…（证据 A7 / V3）"` 记下；要改 bench、门禁或度量契约的，交编排者问用户。
- 是真收益或真回退：照常由收线验收的验收测量判定，不另算数。
- 新的测量规律值得下次用：按 skill `myflow-learn` 写经验卡（measurement，标明诊断口径）。
