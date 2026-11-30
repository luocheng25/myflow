---
name: shared-gpu-tenant-load-crashes-runtime
kind: pitfall
summary: 共享机上某张卡（本机是 GPU0）会段错误或 page fault，像代码 bug；换卡复现确认后移出 gpu.pool；它还会引发 8 卡 hive 一起 reset，可疑卡上什么都别跑
applies: MI308X gfx942 多容器共享机（看不到对方进程名）；ROCm HSA runtime 1.18；aiter / FlyDSL 进程的首次 kernel launch；mf 的 GPU 租约
confidence: high
evidence: task moe-a8w4 2026-11-25：13:19:43 L5 A12 bench 在 GPU0 SQC page fault（dmesg：Faulty UTCL2 client SQC (inst)、PERMISSION_FAULTS 0xb，只 reset 本进程队列）；13:55 libtorch_cpu GPF、13:58 libhsa-runtime64 segfault at e0（run 20261125-135849-_task-run-a480，上一里程碑的代码同样崩）；同一命令在 GPU1 正常（run 同日 13:59）；task moe-a8w4-shared 2026-11-26：15:25:38 我在空闲的 GPU0 上做健康检查，bench 在 GPU0 SQC 取指 fault → 15:25:50 queue preemption 失败、GPU reset begin → 15:26:16 8 个 BDF 全部 'GPU reset(43) succeeded'，他人 GPU2–7 上的作业被清空；16:21:12 别人的进程在 GPU0 TCP fault → reset(44)，打断本任务 GPU1 上第 11/12 轮的 prep（日志 tmp/gpu0_check.log、runs/20261126-152638-L5c-verify3-b9f7/11P）；task moe-a8w4-roofline 2026-11-28：05:34 GPU4（他租户 busy 100%、VRAM 81–98%）LSH A30 bench 的 TCP 权限 fault（地址 0x4000，随后 libhsa GPF），同代码 A34 在 GPU3 通过、离线核对读写上界无越界；同时段 GPU4/5 三次 rc -11；09:2x GPU1 外部间歇负载使 M10 prep 门禁失败（1A 后 use 24%），改 --gpu 3 重跑通过；2026-11-30：09:08–09:14 本任务 GPU2 上 bench 的 torch profiler 连续录空（'no valida data'，M28 prep 两次被拒，09:15 后探测正常），09:25:35（dmesg）GPU0 上他人 pid 568252 SQC 取指 no-retry fault → queue preemption 失败 → reset(46)，打断第三次 prep 的 02P（GPU2 'GPU Hang'，rc -6），池内 PTL 全变 Disabled（runs/20261130-091812-LNT28-verify3-ce42）
source: moe-a8w4，2026-11-25；moe-a8w4-shared，2026-11-26；moe-a8w4-roofline，2026-11-28 / 11-30
notes: absolute-ok
---
**场景**：机器与其他租户共享，任务进行中对方作业突然占满几张卡（GFX 100%、VRAM 约 75–85%）。

**症状 → 原因 → 解决**：
- 症状：rc -11，或 dmesg 出现本进程的 GPU page fault（地址 0、SQC 取指）并 reset 本进程队列；发生在首次 launch（如 MF_REF 的 aiter FlyDSL kernel）附近；
  时间点与对方作业启动重合；连已验收的旧代码也会崩，换卡正常。
  前兆：reset 前约 10–20 分钟，别的卡上 bench 的 torch profiler 可能间歇录空（run_perftest 'no valida data'），已验收的旧代码同样如此。
- 原因：未彻底定位。11-25 只在对方满负荷的卡上出现；11-26 GPU0 空闲时也出现，别人的进程在它上面也出错，更像这张卡本身有问题。
- 升级：queue preemption 失败时驱动 reset 整个 XGMI hive（8 卡），所有租户的作业都会被杀，PTL 变 Disabled。
  dmesg 的 'device wedged' 一行每次都落在第一块卡（0000:0a:00.0）上，不说明起因；要看 'GPU reset begin' 之前的 page fault 行（PCI 地址、pid）。
- 解决：
  - 先别查代码：用 `mf run --gpu N` 在另一张卡复现，查 `dmesg -T` 里出错的 pid 与 PCI 地址；
  - 没有空闲卡时 mf 租约按 pool 顺序选，常常落在最忙的 GPU0：用 `mf set gpu.pool=<只含无计算负载的卡>` 把满载卡移出，
    正确性、复核、收尾的用例放在这些卡上跑；
  - 计时仍按门禁（use ≤5%、VRAM ≤20%）等卡空，不放宽；可用后台脚本轮询 amd-smi monitor，连续两次空闲再跑；
  - 先前因这类崩溃失败的尝试，在报告里注明是环境问题，并在正常的卡上重跑同一份代码佐证；
  - 可疑卡不要再跑任何负载（包括“验证它好了没有”），告知用户与管理员；reset 后按用户授权恢复池内卡的 PTL；
  - `mf ms prep` 默认优先冻结时那张卡（别人占着也选，门禁失败），用 `--gpu <空闲且无 mf 租约的卡>` 指定。

**定位手段**（不碰可疑卡）：
- dmesg -T 的时间与墙钟有偏差（本机约慢 19 s）：用一次已知结束时间的 rc -11 与它的 segfault 行对齐后，再按 run 目录里 out.log 的 mtime 找 fault 对应的进程；
- PCI 地址 → GPU 号：`/sys/class/kfd/kfd/topology/nodes/*/properties` 的 domain 与 location_id>>8（总线）按节点顺序排（gpu_id 0 的是 CPU 节点），即 HIP 顺序；
- 负载：只读 `/sys/bus/pci/devices/<BDF>/gpu_busy_percent` 与 `mem_info_vram_used/total`，不用会查询所有卡的 amd-smi monitor；
- 除 SQC 取指外，TCP（向量访存）权限 fault、小地址也会出现在满载卡上；另有“间歇轻负载”（busy 30–75%、约 1.5 GB，忽有忽无）不崩但让 prep 门禁中途失败——计时改 `--gpu <空闲卡>`。

**怎么验证**：同一命令、同一 worktree，在满载卡上 rc -11 / page fault，在无计算负载的卡上 rc 0，即为环境问题。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
