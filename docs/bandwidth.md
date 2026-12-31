# 带宽 / 延迟受限的 kernel：优化清单

适用于带宽受限（小 batch、逐元素算子）和延迟受限（很多小的、相互依赖的步骤）的 kernel；算力受限的见 [compute.md](compute.md)。
数字是以前任务里的实测，换了 kernel 不能照搬，只说明这条值得一试。括号里的 `chat_…`、`myflow_…` 是出处。

## 1. 先判断瓶颈

| 瓶颈 | 典型场景 | 怎么判断 | 对策 |
|---|---|---|---|
| 算力受限 | 大矩阵乘、prefill、大 batch | MFMA 忙碌率、占架构峰值多少 | 喂饱矩阵单元（[compute.md](compute.md)） |
| 带宽受限 | 小 batch decode、逐元素算子 | 实测 TB/s 对 MI308X 单 kernel 读带宽约 4.27 TB/s | 少搬、搬得连续 |
| 延迟受限 | 很多小的、相互依赖的步骤 | 例：一个 decode 层按带宽只需约 21 µs，实测是其 6–7 倍 | 并行、重叠、少等待、少 launch |


### 先查均衡：分析差距的第一步
对可达峰值、对参考、两次测试之间的差距，都先确认每个 CU 的活是否一样多，再往 stall、带宽、co-issue 上归因：「工作量 ÷ 可达峰值」和只跟踪一个 CU 的 ATT 都默认每个 CU 一样。

| 场景 | 查什么 |
|---|---|
| 两次测试比（两版、对参考、ATT 与 bench） | 每个 CU 分到的任务数是否一致：任务总数、每 CU 同时几个、最后一轮满不满；数据是否一致：种子与路由、MoE 排序后的块数、每块的 padding 行数、尾块 |
| 对理论值 | 每个任务的活是否完全一样：MoE 每块的 padding 行数、尾块（每个专家最后没填满的块，M / N / K 除不尽的尾 tile）、整块跳过的空块；不一样就按最忙的 CU 算时间下限 |

- 尾部：轮数 = 任务数 ÷（CU 数 × 每 CU 同时的任务数），任务是 WG，或 persistent kernel 里领的 tile；除不尽时约慢 ⌈轮数⌉ ÷ 轮数 − 1。
  例：1633 个块对 ÷ 80 CU = 20.4 轮，约 2.9%，是那次计时慢 4.6% 的主要部分，而单个 CU 的 ATT 两版持平；36.8 轮时只有约 0.6%。
- padding 照样占 MFMA：块高 64、每个专家约 20 行时，约 2/3 的 MFMA 算在 padding 上（经验卡 moe-sorted-block-half-m）。
- 怎么查：静态按主机侧的 dispatch 参数和排序结果，数每个任务的真实行与 padding 行；动态看 ATT 的 `occupancy.json`（被跟踪 SE 的全部 CU，默认只有 SE0），
  数每个 CU 的 wave 数与最后结束的时刻。任务数一样不等于活一样多。
- ATT 跟踪的那个 CU 要有代表性：有一次它只分到 3 个 WG（平均 3.6，最忙的 4 个），窗口只有实际耗时的 0.79。
- 结论写清：一致，或不均衡占差距的多少，剩下的再归因。查过是均衡的就排除它：Down 的计时比 ATT 推算长 18.1% 那次，6 个 CU 的周期数一致，差在时钟。

例子出自任务 moe-a8w4-roofline 的 notes：M21-LPP21-detail.md、M15-decode.md、M1-prefill.md。

## 2. 五个直觉

| # | 直觉 | 要点 | 例子 |
|---|---|---|---|
| 1 | 整车、连续地搬 | 每线程 16 B、64 线程连续读；权重在加载时预重排一次 | 连续 4.27 TB/s，零散 0.41–2.28 TB/s；按计算单元的特殊顺序直接读只有 1.1 TB/s |
| 2 | 离计算更近，别撞车 | 用 LDS；避开 bank 冲突；读同一份数据的任务放同一个 XCD | HBM 500–800 cycle，LDS 约 64；swizzle 选对 168.6 T、选错 94.5 T；同 XCD 后重复读 260 → 65 MiB |
| 3 | 搬运与计算重叠 | 预取、双缓冲、8 wave 分两组轮流搬和算 | 融合 attention 约 8 步，从 40 T 量级到 230–266 T |
| 4 | 所有 CU 都有活干 | 任务数按 CU 排班；padding 是真实计算量；persistent kernel 用原子计数器领任务 | 1024 个任务慢 1.9%，调到 1280 快 2.1%；512 行多 1 行就多算 50% |
| 5 | 警惕看不见的开销 | 原子累加、首次 JIT、launch | 原子累加的带宽只有普通写的 1/4；合并 launch 本身只贡献约 1% |

## 3. 手段与实测收益

流水与指令类（8 wave 乒乓、MFMA 与 VALU co-issue、prefetch 与 in-flight 数、s_setprio 分阶段）见 [compute.md](compute.md)。

### 3.1 访存

| # | 手段 | 实测 | 出处 |
|---|---|---|---|
| 6 | 直接连续寻址，代替间接寻址（TensorWithIndex） | 161 → 229 T（+42%） | chat_260702_b51b2f70#47 |
| 7 | 写出凑成 16 B：CShuffle 后 128-bit store，或 permlane16_swap + dwordx4 | 240 → 273 T；+2.25% | chat_260702_b51b2f70#57、#66；chat_260724_e3ea10bf#20 |
| 8 | 消 LDS bank 冲突：lane 步长 64 B → 16 B、读写用各自的 padded view、XOR swizzle | 9162 → 6196 µs（−32%）；1262 → 1363 T | chat_260925_ec45845d#61；chat_260724_e3ea10bf#18 |
| 9 | 操作数预先排成 MFMA 的顺序（KV 预排、权重 pre-shuffle） | 3040 → 2502 µs（−18%） | chat_260925_ec45845d#43 |
| 10 | 同一专家的任务放同一个 XCC，共享 L2 | 去掉后 Down 慢 18–30% | chat_260820_8ce6ba8a#145 |
| 11 | 预取距离从 1 拍加到 2 拍 | 1321 → 642 µs | chat_260911_3fdc93ea#25 |

### 3.2 占用与排班

| # | 手段 | 实测 | 出处 |
|---|---|---|---|
| 12 | 跨过 occupancy 台阶：LDS 降到 20.5 KiB 后每 SIMD 3 个 wave；LDS 太大只能 1 WG/CU 时改 8 wave | +4.2%；时延 −11% | chat_260811_0ec7d963#94；chat_260820_8ce6ba8a#84 |
| 13 | 小 batch 增加 CTA 数 | 时延 −37% ～ −39% | chat_260914_b462f5e9#189、#193 |
| 14 | CTA 数正好填满 304 CU 的整数波 | −12% | chat_261030_db10a1fe#40 |
| 15 | 长任务先算，按蛇形分配 | MFMA 忙碌 89.9% → 97.6%，−13% | chat_261029_544348a4#5 |

### 3.3 算法与派发

| # | 手段 | 实测 | 出处 |
|---|---|---|---|
| 16 | 只给真正有活的行发 CTA | 整次调用 −24% ～ −38% | chat_261001_108be290#115 |
| 17 | 按含 padding 的 MFMA 工作量在 GPU 上逐 tile 选路径 | −13% ～ −37% | chat_260925_ec45845d#44 |
| 18 | 按 shape 实测后选 kernel 路径 | 端到端 1.03–1.13× | chat_260820_8ce6ba8a#151 |

### 3.4 功率到顶的 MoE 层：少读、少等
DeepSeek-V4-Pro 的 TP MoE 层，8×MI325X，每卡 M 行；ROCm/aiter#10190 之上的实验分支，出处是提交号。每条只测了一次启动，误差约 ±2%。

| # | 手段 | 实测 | 出处 |
|---|---|---|---|
| 19 | 每次大改后重扫路径切换点（只改数字） | 640 行 −18%，3 行 −20% | a69636ad3、3b6749b10 |
| 20 | 一个 tile 装下一个专家的全部行（到寄存器上限为止），残行并进前一块，不为几行再读一遍权重 | 641 行 −9%，768 行 −7%，512 行约 −2% | 62ad44bec、01243f654 |
| 21 | 几行共用的权重不加 NT 提示，留在 L2 | 1–3 行 −9% ～ −13% | 7440159e5 |
| 22 | 每个 wave 只解码自己要用的列，不经 LDS 转手 | 1024 行 −7% | 100712fb4 |
| 23 | 卡间按最小粒度（16 行）打包，不传 padding 行 | 641 行 −7% | a13d1d58a |
| 24 | 读同一份数据的 workgroup 同步推进，在 L2 里命中 | 4096 行 −5%，2048 行 −3% | fd43a2556 |
| 25 | 上一个 kernel 的 workgroup 都已上 CU、开始有空 CU 时，就放下一个 kernel 进来 | 256–512 行 −4% ～ −5%；块小、显存一直忙时反而慢 5–30% | 9e3d53ae6 |

## 4. 指标变好不等于变快

下面每条都有实测。收益以时延为准（kernel 快了、下游慢了不算），报收益前对照：
- **VGPR 少了、占用高了，反而变慢**：A-first 布局 VGPR 160 → 148，242 → 227 T（chat_260702_b51b2f70#51）。
- **流量少了没变快（不是带宽瓶颈时）**：HBM 读少 45.7%，反而慢 0.55%（chat_260914_b462f5e9#106）；L2→DRAM 请求从 29.3M 降到 5.8M，反而慢 3.3%（chat_260820_8ce6ba8a#139）。
- **kernel 快了、端到端慢了**：顺序写出让 Down 从 1.95 ms 降到 1.58 ms，下游 sorted_sum 却从 0.57 ms 涨到 1.25 ms（chat_260811_0ec7d963#41）。
- **一次性数据加 NT 不一定快**：X 加 NT 慢 17%（chat_260914_b462f5e9#82）。
- **寄存器不够时加流水**：K 双缓冲后掉到每 SIMD 1 个 wave，183 → 115 T（chat_260717_66826fab#23）。
- **单个 wave 内硬塞**：softmax 塞进 MFMA 空隙慢 7.4%；gfx942 上用 DPP 替代 ds_swizzle 慢 40%（chat_260726_08168050#9、#35）。
- **`v_pk_*`**：v_pk_fma_f32 让每条 MFMA 的 co-exec 周期从 16.9 降到 2.5，510 → 583 µs（chat_260722_44201f0e#48–#51）。
- **把等待集中起来**：分块预读，每块边界 vmcnt(0) 加 barrier，慢 10.9%（chat_260722_44201f0e#7）。

## 5. FlyDSL 的坑

改访存或地址计算时对照：
- `fx.copy(BufferCopy*, soffset=…)` 的 soffset 按**元素**算（FlyDSL 的 lowering 在 `lib/Dialect/FlyROCDL/CDNA3/CopyAtom.cpp` 的 computeSoffset 里乘 sizeof(dtype)），
  `RawPtrBufferLoadOp` / `RawPtrBufferStoreOp` 的 soffset 按**字节**算。弄错就 NaN：初版 scale 传 n*128*4、BF16 传 n*128*2，GPU 上出 NaN，改成都传 n*128 才对。
- copy32 不会合并成 dwordx4：scale buffer 用 copy32 时 VMEM 条数是 4 倍（16 条对 4 条 dwordx4），打乱了按 4 条请求排好的 wait 账本；要用 copy128。
- 条件分支里的 FP8 staging 可能被物化成 byte 移位加 vmcnt(0)（K320 的尾段因此改用全组每线程 8 B 的 Uint32 预取）。
- recast 动态偏移之后的 byte pointer 会丢对齐：先 recast 对齐的基址，再加 byte_offset / 4。
- compiletime 的新分支不要和旧的 dynamic elif 共用局部变量名，否则 AST 合流时可能得到 None（遇到过 loaded、destination 两例）。
