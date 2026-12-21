# SPEC：{{id}} — {{title}}

> agent 起草，用户确认（`mf decide {{id}} --gate spec "<决定>" --quote "<用户原话>"`）。确认后再改本文件会触发 `spec_changed` 预警。
> 写给人看：每节 ≤5 行。拿不准的地方写进第 7、8 节，不要自己拍板。用户偏好档案（`/opt/myflow/skills/myflow-kernel-opt/user-profile.md`）自动适用，这里只写本任务的例外。

## 1. 目标（一句话）
{{goal}}

## 2. 度量
- 指标 / 方向：（例：latency_us，越低越好；聚合 geomean / sum）
- case 集合：（与 bench 输出的 case 名一致；哪些是主要目标；主规模维度按 2 的幂细扫，如 batch 1、2、4…32768）
  bench 在这里一次定全（用户 12-18）：每档、eager 与 graph 都有，以后可能关注的点也放进去、权重 0（`metric.weights`，不进验收测量）；计时口径接近部署（冷缓存，见 skill myflow-bench）
- 目标值：（相对基线 ×，例 1.25×；达到即停）

## 3. 基线与正确性
- 代码仓库：{{repo}}，基线提交：（freeze 时自动记录）
- 对比数据的来源（用户 12-03，必须写明）：
  - 基线：冻结哪份代码（分支 / 提交 / tag）、bench 怎么调用它（= mf 表“基线”列）；
  - 参照实现（12-21）：要比的实现（竞品、兄弟实现、旧版本）开工时列全，每个写实现名、仓库与提交号、怎么调用、是否同进程同协议；
    bench 只在 `MF_REFS=1` 时测它们、打印 MF_REF（mf 只在冻结时设，用户 12-21），冻结时一起测；写明哪个进 mf 表“对照”列（mf 只认整次 bench 第一个出现的 MF_REF impl 名）。
    中途新增参照实现算目标变更：`mf set` 改目标并用 `--why` 写明新参照，改 bench 后重新冻结（kernel-opt 第 3 条）。
- 参考代码（用户 12-21，agent 预填、你可改）：（类似的现有实现：仓库、文件、提交；没有就写「无：按上限推导」；整个任务都是小改动（不碰访存、layout，不加新 kernel）时写「沿用现有实现（<文件>）」。能跑的参考同时列为上面的参照实现、放在 mf 表“对照”列，
  lane 的「÷参考」按它算；做法与各尺寸档的数写在参考卡 `notes/reference.md`（模板 templates/REFERENCE.md），所有 lane 先读）
- 测试文件：（仓库里已有的用例与 bench 直接复用，写明是哪几个文件；没有就一个文件放三类用例：`-m basic` 基本功能、`-m "not basic"` 其他覆盖，末尾 `__main__` 是 bench；见 kernel-opt 第 13 条）
- 正确性：（命令 + 容差；容差不得放宽；金标 `tests.golden=true`（`mf new` 默认），已有用例缺金标就在冻结前补写，写法见 skill myflow-bench）
- 精度参考：（参考实现与容差；最后写进入口文档第 4 节）
- 器件可达峰值：（每台机器每个 dtype 测一次：`mf run {{id}} -- python3 /opt/myflow/skills/myflow-kernel-opt/peak.py`，抄 `MF_PEAK` 行——mm_bf16 / mm_fp16 / mm_fp8 的 TFLOPS、read / copy 的 TB/s；并填进 `perf.peak_tflops` / `perf.peak_tbps`：照 peak.py 最后一行可照抄的 `mf set {{id}} perf.peak_tflops=<值> perf.peak_tbps=<值>`（经 `mf run` 运行时已是任务名），peak_tflops 取本任务 dtype 那一项（行尾注释列出各 dtype 的值），peak_tbps 默认 read，读写各半的 kernel 用 copy；mf 表的占峰值按它算，方案卡的「上限」沿用。例：MI300X（GPU7，12-21 实测，每项约 4 秒）：bf16 669、fp16 624、fp8（e4m3fnuz）约 1170 TFLOPS，读 3.9、拷贝 3.8 TB/s）
- bench：（命令；查三条：权重和输入用随机数、单次计时 >100 µs（太短就在一次计时里连调多次再除）、计时前加 warmup 代码；见 skill myflow-bench）

## 4. 范围
- 允许改：（scope.allow）
- 不许改（oracle）：（scope.protect：测试、bench、参考实现）
- 推送目标：（URL + 分支，即 `git.url` / `git.branch`；你批准本 SPEC 即批准推送到这里，按默认超时生效的不算）

## 5. 实现禁忌与支持范围
> agent 按模型配置与部署脚本（如 sglang 的上下文长度、TP、graph 批大小、dtype）预填，用户改或补；没有特别要求可以空着，空就不检查。

### 5.1 实现禁忌
实现上不许做的事，写成「不…」「禁用…」；违反了再快也不能用。能机检的写进禁忌检查 `commands.forbid`（只用 CPU、几秒），其余固定在用例里。
- （例：可能超过 2 GiB 的张量不用 32 位 buffer 寻址 → 编译产物里指定 kernel 不得出现 `buffer_load` / `buffer_store`）
- （例：compute bound kernel 禁用 `v_pk_*`，它不能与 MFMA 同发 → 编译产物里这些 kernel 不得出现 `v_pk_`）
- （例：不改量化方案、不改接口 → 量化参考与接口签名固定在用例里）

### 5.2 支持范围
真实部署必须支持到哪：各维度的最小和最大值；两端各一个 shape 放进基本用例。
- （例：上下文 1 到 1M token，TP2 / 4 / 8，BF16 与 FP8 → 1M 与最小上下文各一个 shape）
- （例：TP 的 M 1 到 16K、DP 的 M_r 1 到 4K、graph 的 M ≤ 136 → 每个维度的两端各一个 shape）

### 5.3 其他约束
- 对输出的要求（各卡逐位一致、精度）不算禁忌，写在第 3 节的正确性与金标里；数值与 ISA 按默认判定（kernel-opt 第 17 条：逐位相同，或误差不超过上一版 2 倍即通过、在报告里列出；ISA 变了而不慢即接受），这里只写例外（如某条路径必须逐位不变）
- （代码规范等）

## 6. 预算与停止条件
- 最多 N 次尝试 / H 小时 / 连续 K 次无提升 → 停下来问用户
- 里程碑按需（用户 12-20）：小任务 1 个（计划时直接 `--final`），要分阶段推送时才 2–3 个；共 ≤3 个（`milestone.max_count`，新算子的 M0 功能版也计入）：M0 …（只有新算子）、M1 …
- 最后一个带 `--final`；有新 kernel、流水线或派发结构变化再带 `--docs`（复核写入口文档与 kernels.md），否则只写提交卡片；
  只有一个里程碑、方案卡都没触及 `new-kernel`、不带 `--docs` 的小任务由实现者写卡片，不派独立复核（用户 12-21；要派加 `--independent-review`）
- 达到目标 → 集成 + 报告；上限估计低于目标 → 先问用户

## 7. 我（agent）的理解与假设 ← 请重点看
- 假设 1：…（如果不对，会影响：…）

## 8. 需要你回答的问题（每问带默认答案：`ask.default_min`（30）分钟不回就按默认生效，只做可撤回的部分）
- Q1：…（默认：…）
