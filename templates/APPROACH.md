# «一句话：做什么，例如 Down 权重改成每 lane 16 B 读»
<!-- 方案卡模板（skill myflow-lane；用户 12-20 定方案卡，12-21 定按触及类别等点头，12-21 第三次瘦身为 5 行必填）。
     写到任务目录 notes/<lane>-approach.md，再 mf lane approach <任务> <lane> --file <它> --touches <类别,…>（必填，都不触及写 none）；首行是标题，进简报。
     类别：access（访存宽度 / 访存方式）、layout、comm（通信方式）、api（对外接口：函数签名、参数）、new-kernel、numerics（确定性 / 数值行为）；
     触及 lanes.approach_gate（默认 access,layout,comm,api）之一时等用户点头，其余只通知。
     必填 5 行（行首的字不要改，«…» 没换也算缺，缺了 mf 拒绝）：参考、瓶颈类型、上限、做法、怎么验证；旧写法「三层上限」也算「上限」。
     参考：先读参考卡 notes/reference.md，写「基于参考 X 的 …，改 Y」；没有参考写「无：按上限推导（notes/reference.md）」；
     小改动（--touches 不含 access、layout、new-kernel）只写「沿用现有实现（<文件>）」，实现报告也不逐条对照两份清单（用户 12-21）。
     上限 = 可达峰值 · 本 kernel 现在 · 占比，可达峰值就是 perf.peak_*（SPEC 第 3 节，peak.py 实测）；更严的指令模型上限只在找方向时用，不写在这里。
     --touches 含 access 时，「做法」或「访存方式」行要写每 lane 每次访存的字节数（如 16 B），mf 检查。
     下面「有变化才写」的行，没变化就整行删掉；访存方式、layout 写了变化而 --touches 没写对应类别，mf 告警。正文 ≤15 个非空行（注释不计），细节放实现报告。
     瓶颈类型与上限的例子见 skills/myflow-kernel-opt/memory-bound.md 第 1 节；访存与 layout 的偏好见偏好档案第 11 条（每 lane 16 B）。 -->
- 参考：«基于参考 X 的 …，改 Y；或「无：按上限推导（notes/reference.md）」；小改动写「沿用现有实现（<文件>）」»
- 瓶颈类型：«算力 / 带宽 / 延迟受限；依据，如 rocprof、实测 TB/s 或 TFLOPS 占可达峰值»
- 上限：«可达峰值 X（perf.peak_*：gemm 类 torch.mm 实测 TFLOPS，带宽 peak.py 实测 TB/s）· 本 kernel 现在 Y（TFLOPS 或读写带宽 = 读写字节数 / 时延，mf 表里有），占 Z%»
- 做法：«改什么、为什么能更快；--touches 含 access 时写每 lane 每次访存 N B»
- 怎么验证：«快测哪几个代表 case（mf try --cases，每个尺寸档 1 个）；ATT 看什么»
- 数据流：«有变化才写：操作数从哪到哪»
- 访存方式：«有变化才写：读写指令，每 lane 每次访存 N B»
- 寻址宽度：«有变化才写：32 位 buffer 偏移或 64 位，最大的张量能否撑到支持范围（SPEC 5.2）»
- layout：«有变化才写：从什么变成什么»
- tile 与同步：«有变化才写：WG tile、wave 分工、LDS 几个缓冲、barrier 与 waitcnt 放在哪»
- 实现禁忌：«触及 SPEC 5.1 才写：哪几条、怎么守住»
- 预期收益：«有依据时写：×，依据»
