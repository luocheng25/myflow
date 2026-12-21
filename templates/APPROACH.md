# «一句话：做什么，例如 Down 权重改成每 lane 16 B 读»
<!-- 方案卡模板（skill myflow-lane；用户 12-20 定方案卡，mynotebook 验证 12-21 加了瓶颈类型、上限、每 lane 字节数与 layout，用户 12-21 定按触及类别等点头、上限只写可达峰值与现在）。
     写到任务目录 notes/<lane>-approach.md，再 mf lane approach <任务> <lane> --file <它> --touches <类别,…>（必填，都不触及写 none）；首行是标题，进简报。
     类别：access（访存宽度 / 访存方式）、layout、comm（通信方式）、api（对外接口：函数签名、参数）、new-kernel、numerics（确定性 / 数值行为）；
     触及 lanes.approach_gate（默认 access,layout,comm,api）之一时等用户点头，其余只通知；访存方式或 layout 写了变化而 --touches 没写对应类别，mf 告警。
     「瓶颈类型」「上限」「访存方式」三行必填（行首这几个字不要改，旧写法「三层上限」mf 也认；«…» 没换也算缺），缺了 mf 拒绝。访存方式、layout 没变时以「不变」或「不涉及」开头
     （后面可注明现状），否则算有变化：访存方式要写每 lane 每次访存的字节数（如 16 B），--touches 要含 access / layout，不含 mf 告警。
     正文 ≤15 个非空行（注释不计，超了 mf 拒绝）：每项一行，«…» 换成具体的数和名字；没变的写「不变」，不涉及的写「不涉及」，细节放实现报告。
     上限 = 可达峰值 · 本 kernel 现在 · 占比：可达峰值就是 perf.peak_*（SPEC 第 3 节「器件可达峰值」；没有就 mf run <任务> -- python3 /opt/myflow/skills/myflow-kernel-opt/peak.py 测，
     每台机器每个 dtype 一次）；更严的指令模型上限只在找方向时用，不写在这里。瓶颈类型与上限的例子见 skills/myflow-kernel-opt/memory-bound.md 第 1 节；
     访存与 layout 的偏好见偏好档案第 11 条（每 lane 16 B）。 -->
- 做法：«改什么、为什么能更快»
- 数据流：«操作数从哪到哪，如 HBM → LDS → 寄存器 → MFMA → 写出»
- 访存方式：«各操作数的读写指令，如 buffer_load_dwordx4、ds_read_b128；每 lane 每次访存 N B»
- 寻址宽度：«32 位 buffer 偏移或 64 位；最大的张量能否撑到支持范围（SPEC 5.2）»
- layout：«权重、激活、输出的排布，是否预重排；有变化写从什么变成什么»
- tile 与同步：«WG tile、wave 分工、LDS 几个缓冲、barrier 与 waitcnt 放在哪»
- 瓶颈类型：«算力 / 带宽 / 延迟受限；依据，如 rocprof、实测 TB/s 或 TFLOPS 占峰值»
- 上限：«可达峰值 X（gemm 类用 torch.mm 实测 TFLOPS，带宽用脚本实测 TB/s）· 本 kernel 现在 Y（TFLOPS 或读写带宽 = 读写字节数 / 时延，mf 表里有），占 Z%»
- 实现禁忌：«触及 SPEC 5.1 的哪几条、怎么守住；不触及写「不涉及」»
- 预期收益与依据：«×，依据：计划卡、上限、经验卡或实测»
- 怎么验证：«看哪些 case、哪些指标（ISA、ATT）»
