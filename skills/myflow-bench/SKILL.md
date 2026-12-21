---
name: myflow-bench
description: >-
  编写或审查 myflow 冻结的正确性测试和 bench（MF_METRIC 输出、计时协议与接近部署的冷缓存口径、金标、防作弊检查、机器门禁），
  以及只用 CPU 的禁忌检查（commands.forbid）与路径指纹（commands.fingerprint、MF_CASES）。
  Use when setting up commands.correctness / commands.verify_extra / commands.bench / commands.forbid / commands.fingerprint (or golden output hashes) for a myflow task, when benchmark numbers look
  suspicious (too good, unstable, not reproduced by the acceptance measurement in mf ms prep), or when asked how to benchmark a GPU kernel
  reliably on AMD (HIP, FlyDSL, Triton, torch). Not for root-causing performance with profilers.
---

# 冻结的正确性测试与 bench

## 输出约定
- bench：每个 case 打印一行 `MF_METRIC case=<名字> value=<数字> [unit=us] [flops=<F>] [bytes=<B>]`；同一 case 多行取中位数。
  也可用 `parse.mode=regex`（命名组 case/value）或 `json`（`{run}/metrics.json`），见 `/opt/myflow/templates/task.example.json`。
- bench 认环境变量 `MF_CASES`（用户 12-20）：逗号分隔的 case 名，只跑这些；没设就全跑。mf 据此只测路径指纹变了的 case（见下）。
  已有 bench 用别的参数选 case 时在命令里转一下，例如 `python bench.py ${MF_CASES:+--cases $MF_CASES}`（命令经 bash 执行）。
- 对照实现（同进程、同协议计时）：每个 case 打印 `MF_REF case=<名字> impl=<名字> value=<数字> [unit=us] [flops=] [bytes=]`，
  只进表格不进指标。mf 在**整次运行**里只认第一个出现的 impl 名（不是每个 case 各自的第一个）：其余 impl 的行全部丢弃，
  没有这个 impl 的 case 对照列显示“—”。所以要进表的对照，每个 case 都第一个打印、全程同名；多个对照时其余的只留在日志里。
- 对比数据的来源写进 SPEC（用户 12-03，见 kernel-opt 第 14 条）：基线必须写明是哪份冻结代码；额外对照可选，写明实现、版本或提交、
  调用方式，以及它是否就是进 mf 表的那个 MF_REF impl。
- 吞吐（用户 11-22：性能数据含对照一律带 TFLOPS 与带宽）：F = 每次调用的运算量（GEMM 计 2·M·N·K），
  B = 每次调用最少必须搬运的字节（用到的权重 / 输入各读一次、输出写一次，按各实现自己的数据格式算）。
  mf 据此在 STATUS.md 逐 case、REPORT.md、入口文档生成块和 try / prep 输出里给出每个实现的 TB/s、TFLOPS；
  在 task 里设器件峰值 `perf.peak_tbps`、`perf.peak_tflops` 显示占峰值。已冻结、只在别处打印吞吐的 bench
  不改，用 `perf.extract`（字段 tbps / tflops / ref_tbps / ref_tflops，正则命名组 case / value）读出。
- 正确性：exit 0 = 通过。两者都放进 `scope.protect`，`mf freeze` 后就不能再改。
- 参考写法：`/opt/myflow/examples/torch-rmsnorm/make_repo.sh` 生成的 `test_rmsnorm.py`（一个文件：`-m basic` 基本功能、`-m "not basic"` 其他覆盖，
  用例写金标行；末尾 `__main__` 是性能测试：冷缓存计时，打印 MF_METRIC / MF_REF）。

## 计时协议（默认）
- 计一次完整调用（含 prologue / epilogue / 尾部），不是稳态片段；JIT、准备、校验不计入。
- warmup ≥2 次（JIT / autotune 在这里发生）；采样 ≥20 次取中位数；用 GPU event 计时并 synchronize；轮换 ≥4 组输入。
- 计时口径接近部署（用户 12-18）：部署时轮到某层，它的权重早被别的层挤出缓存，按冷的计——eager 每次调用前写一个大于 L2+MALL 的 flush buffer；
  CUDA graph 一张图串多层（各层一组冷权重，层间放替身或真实算子），小批 decode 的 graph 计时优先用它；每次重放前 flush 只当冷启动上界，会高估
  （经验卡 tp-decode-isolated-graph-modes-vs-layer-context）。不要同一组权重背靠背重放（缓存热，访存型 kernel 偏快、比较会变：
  mega-tp-w2h-v3 同层一图重放测得 4 例 graph 对基线 ×0.91–0.95，8 层冷权重口径都在 ×0.96 以上，为此开的 M7 取消）。
- 输入用 `MF_SEED` 播种（验收测量会换种子）；case 集合与 `SPEC.md` 一致。
- 打印全部 case，不在 bench 里挑结果（不丢长尾、不按频率筛样本）。

## 正确性：三类用例（测试原则见 skill myflow-kernel-opt 第 13 条）
- 已有的用例与 bench 直接复用（用户 12-20）：bench 不打印 MF_METRIC 时用 `parse.mode=regex` 读它的输出，用例可以不在一个文件里（SPEC 写明是哪几个文件）；
  但金标必须有——缺就在用例里补写 `MF_GOLDEN_OUT` 行（见「金标」），冻结前做完（冻结后用例受保护）。没有现成的才按下面写成一个文件。
- `commands.correctness` = **基本功能测试**：简短、数量少，覆盖最常用的主路径（每个公开入口 / 分档 1 例）和支持范围两端的 shape
  （SPEC 第 5 节，如最小与最大上下文、TP 两端，用户 12-20）；每次 `mf try` 都先跑，整套控制在 1–2 分钟内。
- `commands.verify_extra` = **其他覆盖测试**：边界 shape（非对齐、交界两侧）、报错、graph 等前两类覆盖不了的；
  收线验收与收尾时在干净 worktree 跑。前两类能覆盖的不再加。
- **用 shape 做覆盖**（用户 12-03，kernel-opt 第 13 条）：shape 能走到的路径只在参数表里加 shape，不写专门用例；整个测试文件超过约 1000 行一般就是过度设计。
- 三类测试放同一个文件（注释分区）：基本功能标 `@pytest.mark.basic`，`correctness` 用 `-m basic`、`verify_extra` 用 `-m "not basic"`；
  bench 写成该文件的 `__main__` 脚本入口（`commands.bench` = `python <文件>`，函数名不以 `test` 开头，pytest 不收集），
  性能测试区域放在最后一个 test / fixture 之后（mf 据此把它及其用到的顶层定义算作 bench，其余算用例）；
  不新建测试文件（用户 11-23，见 kernel-opt 第 13 条；写法见上面的 `test_rmsnorm.py`）。
- `commands.bench` = **性能测试**：每个分档至少一个 case。性能数据是最重要的交付物（用户 11-23）：每个配置把主规模维度
  按 2 的幂细扫，覆盖使用范围两端（如 batch 1、2、4…32768），不只取分档代表点；每个 case 都打印 MF_REF 与 flops / bytes。
  `mf freeze` 对按 2 的幂不连续的档位报警（确实不需要时 `perf.sweep=false`）。
- bench 在需求阶段一次定全（用户 12-18）：每档、eager 与 graph 都有，以后可能关注的点也放进去、`metric.weights` 设 0（照测照显示，不进总指标）；
  冻结后再加例要重新冻结（见 kernel-opt 第 3 条）。
- 对独立参考（高精度或原实现）逐元素比较；容差写死。校验的必须是被计时的那条路径与那个输出。
- 能断言时，断言新路径确实被执行（例如检查 dispatch 选中的 kernel 名），防止静默回退。

## 金标（`tests.golden=true`，用户 12-18；判定规则见 kernel-opt 第 17 条）
- mf 跑基本 / 其他用例时给一个新的空目录 `MF_GOLDEN_OUT`：用例往里写 JSONL 文件（文件名、子目录自定，多进程各写各的；没设变量就不写），每个用例行一行：
  `{"key": "<用例 + 形状 / 模式 + 卡号，跨版本不变、全局唯一>", "hash": "<被校验输出的原始字节哈希>", "err": {"<误差名>": <对参考的误差>}}`。
- 用例不自己比金标（`MF_GOLDEN_IN` 只是当前金标的路径）：mf 按 key 比——逐位相同 / 数值有变化 / 可疑（某个误差涨超上一版的 `tests.golden_growth` 倍，或成了 inf / NaN）/ 新增 / 缺失；
  误差按名逐项比，原来为 0 的变大只标注。当前金标 = 最近录下的一份（冻结时录，每次收尾更新，之后又重冻就以冻结的为准）；key 重复或格式不对，mf 直接报错。
- 阈值、各卡逐位一致、同一输入两次调用逐位一致仍由用例自己断言，不满足就失败；多卡时每卡一行（key 带卡号），或断言各卡相同后只写一行。

## 禁忌检查与路径指纹（只用 CPU，用户 12-20）
- `commands.forbid` = 实现禁忌（SPEC 第 5 节）的机检：只用 CPU、几秒跑完，exit 0 = 过；不过时打印违反了哪条、在哪（kernel 名、指令）。
  例：可能超过 2 GiB 的张量不用 32 位 buffer 寻址 → 编译产物（ISA）里指定 kernel 不得出现 `buffer_load` / `buffer_store`；compute bound kernel 不得出现 `v_pk_`。
  每次 `mf try` 在基本用例之后、bench 之前跑（不过判 `forbidden`），收线验收也跑；非空时计入度量契约，改了要重冻。
  脚本放受保护路径（`scope.protect`）或任务目录，lane 改不了；机检不了的禁忌（不改量化方案、不改接口）固定在用例里（量化参考、接口签名）。
- `commands.fingerprint` = 路径指纹：每个 case 一行 `MF_FP case=<名> fp=<哈希>`，通常由静态核对的工具（ISA 重放、dryrun）顺带算出。
  哈希要覆盖影响计时的一切：走哪些 kernel（序列）、各自的 ISA 哈希与 launch 参数；eager 计时还受主机侧代码影响，eager case 要把主机侧派发代码算进去，
  算不进去就别给它打印 MF_FP（每次都计时）。冻结时录基线指纹；`mf try` 跳过与 lane 起点指纹相同的 case（沿用起点的数），验收测量跳过与上一里程碑相同的 case
  （增量记 1.000、累计沿用），并抽 `verify.sentinels`（默认 2）个没变的 case 当哨兵照测，哨兵偏离就全部计时。

## 常见“假提速”与防法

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
| profiling 干扰他人计时 | `mf run --machine-exclusive` |

## 机器门禁
- `gpu.gate=strict`：计时前后各查一次，GPU use ≤ `max_use`% 且 VRAM ≤ `max_vram`%；遥测未知不算空闲。
- 额外条件（PTL 状态、时钟下限等）写成 `commands.gate` 脚本，exit 0 才计时。
- 门禁失败的数据保留但不计入；不要反复重跑直到“碰上”一个好数。
