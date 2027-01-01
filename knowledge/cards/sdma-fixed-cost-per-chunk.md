---
name: sdma-fixed-cost-per-chunk
kind: measurement
summary: 卡间用 SDMA 分段搬数据，每段除了字节还固定多花约 5 us；分段越大总时间越短，但第一段出发越晚：大 batch 每段放到接近 4 MB（单次拷贝上限），小 batch 保持小段，以实测为准
applies: gfx942 MI325X，主机预先写好、GPU 信号放行的 SDMA 队列（POLL → COPY → FENCE）；链路成为瓶颈的多卡层（TP MoE 的中间结果、输出）
confidence: high
evidence: 4×MI325X，DeepSeek-V4.1-Flash TP MoE，luocheng25/aiter 的 pr-10190-myflow：e3e542207、753872a55，2027-01-01
source: Flash 各档 batch 优化，2027-01-01
---
**每段 5 us 花在哪**（连续几十段，改一项量一项）：拷贝包起步 1.85、写完成标志（FENCE）1.4、等放行信号（POLL）1.4、为对齐放的 8 个 NOP 0.45。一个带计数的 NOP 包代替 8 个，反而更慢。

**实测**：
| 改动 | 每张卡行数 | 整层 |
|---|---|---:|
| 流式：每段 32 块 → 64 块 | 7168、4096 | −2.2%、−1.3% |
| 同上 | 2048 以下 | ±0.7% |
| prefill：每段 256 片（2.5 MB）→ 384 片（3.7 MB） | 3072–8192 | −1.5% ～ −2% |
| 同上 | 1152–2048 | +1% ～ +3%，第一段要等更久才能走 |

**怎么用**：先数一次调用发几段，乘 5 us，看值不值得改；每段多少做成路径表里的一个数，按行数分开定。每段字节随 hidden 变：同样的片数，hidden 大的模型不能超过 4 MB。
