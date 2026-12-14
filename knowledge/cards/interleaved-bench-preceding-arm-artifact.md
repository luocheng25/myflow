---
name: interleaved-bench-preceding-arm-artifact
kind: measurement
summary: 同进程逐次交替计时多个实现时，ours 受紧挨在前那一臂影响：前一臂刚跑过同一串 kernel，tp2_m32 的 ours 慢约 5%，隔 512 MiB flush + 空转仍在；对照臂随被测树变化就会造出假回退，用三种排列排查
applies: MI308X gfx942 多卡；aiter TP bench 的逐次交替协议（每次计时前 flush + 空转 + 跨卡对齐，ours → M7 → 树内单卡 op 依次）；MoE TP A8W4 流式档（tp2 M32，Qwen H2560）；任何对照臂调用被测树内算子的交替 bench
confidence: medium
evidence: task mega-tp-a8w4-roofline notes/int1-report.md 第 12 条；runs 20261130-170823-int1-run-efeb（对照臂换 M7）、20261130-184928-int1-run-cb41（第二个同权重实例）、20261130-185440-int1-run-bf2c（ours 连发）；M1 prep runs/20261130-190156-int1-verify-96c9（两树对照臂的 path）；events decide #253；task mega-tp-v41-tp4 notes/P28-report.md 第 3 节（hp 的 K 0.990）与 notes/L65-report.md（同树复测 K 1.015：P28 各轮比值按轮次奇偶两峰）
source: mega-tp-a8w4-roofline，2026-11-30
---
**场景**：冻结的 bench 在一个进程里按 ours → M7 → 对照臂（树内单卡 op + all-reduce）逐次交替计时，
每次计时前清 512 MiB、空转（长于各臂的 host 下发时间）、跨卡对齐，所以 ours 紧跟在上一轮的对照臂之后。
集成新单卡 kernel 后，对照臂的单卡 op 在 tp2 M16/M32、tp4 M32 从 decode 链改走与 ours 逐个同名的 stream 链
（stream_prep → gateup_stream → row_quant → down_stream → all-reduce）；B 树的对照臂在这几例仍是 decode 链。

**症状**：同卡 ABBA 只有 tp2_m32 名义回退约 5%（约 0.95×，4 对 0.94–0.96）；rocprof 单测 ours 各 kernel 的时长两树相同。
对照臂同样换了链的 tp2_m16、tp4_m32 没有回退（同一次验收都是 1.005×）。

**原因（现象层面，机制未查明）**：tp2_m32 上前一臂刚跑过同一串 kernel 时，ours 多花约 5%；B 树、新树都如此，flush + 空转挡不住。
两树的 ours 处在不同的“前一臂”条件下，比值就把这笔代价算成了本线回退。同样排列下 tp2_m16 / m64 不变（±1%），与形状有关。

**排查**（bench 副本，只诊断，不改冻结 bench）：换掉 ours 的前一臂，三种排列都不慢（≤1.01×）即判为对照臂假象：
1. 对照臂换成两树相同的实现（M7 层，decode 链）：tp2_m32 新 / B 0.983（m16 / m64 0.986 / 0.987）；
2. 对照臂 = 第二个同权重的本实现实例（自带权重与 workspace，去掉 M7 臂）：tp2 m16–m64 0.990–0.995；
3. ours 两次连发（去掉 M7 臂）：0.991–0.995。
排列 2 / 3 下两树 tp2_m32 的 ours 都比排列 1 慢约 5%：代价在“同链连发”本身，两树都有，不属于本线。

**处理**：prep 时用 `--regress-why` 引三种排列的 run 接受，写进里程碑卡片的已知问题；
之后对冻结基线比，这一例照旧约 0.95×（mf 每次提醒“变慢超阈值”），不要去“修”。

**预防（未实测）**：设计交替 bench 时让紧挨 ours 之前的一臂在两树间相同——对照臂从固定树加载（像 M7 臂那样），
或每轮轮换臂的顺序；对照臂调用树内算子时，它既是对照又是 ours 的前置负载，集成类改动会同时改变两者。

**同类现象（mega-tp-v41-tp4，MI300X）**：graph K 口径同进程 ABBA 交替两臂时，逐轮比值按轮次奇偶分成两峰（前一臂不同），取全部轮的中位落在两峰之间，给出 0.990 的假达标（复测 1.015）。报比值前按奇偶分开看两峰；两峰分开时以每轮轮换顺序的多进程复测为准。

**未解**：真实部署里连续 MoE 层（同一串 kernel 背靠背）是否也付这约 5% 未查明；为什么只在 M32 出现也未查明。若付，它是两树共有、可优化的真实开销。

**怎么验证**：比两树 bench 打印的 `path_<对照臂>=…` 与 ours 的 path 是否逐个相同（只在换了链的例上怀疑）；再做上面三种排列的同卡 ABBA。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
