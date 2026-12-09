---
name: tp-spin-sync-jobs-sharing-gpus-deadlock
kind: pitfall
summary: 两个多卡作业同时跑在同一批 GPU 上时，kernel 内跨卡自旋等待会互相占满 CU、死锁到看门狗放弃，输出出错并置错误位；用例若不先读错误位，会误报成“两次不逐位相同”。多卡池一律串行
applies: gfx942 MI308X，FlyDSL / HIP 中 kernel 内自旋等待其他卡（Lamport 标志、RS/AG 标志、SDMA 完成字）的 TP / DP kernel；测试、守卫、bench 的进程池调度
confidence: high
evidence: task mega-tp-a8w4-roofline notes/dp-determinism-report.md（dpdet：两驱动池同卡 18 池 8 池超时，独占 300 对全同；WAIT_S 10→60 s 停顿恰为 60 s）；tpguard 自检 test_dp_basic[ds_dp4_m2048]；L9 的 TP ISA 守卫 driver 池在 ds_layer_tp4 M≥8192 超时、加 --serial 通过；task mega-tp-a8w4-trim M28（notes/M28-report.md：同卡另起 matmul 约 2.6 万次调用 1 次干净超时）、M29（外部租户负载下 DS AR M32768 的普通 bench 3 次 Down_tp 超时）
notes: absolute-ok（WAIT_S 秒数、守卫用时是配置常量或操作耗时，不是性能数字）
source: mega-tp-a8w4-roofline，2026-12-01
---
**场景**：在同一组 4 张卡上同时起两个 4-rank 进程池，例如两棵树的 pytest、守卫的 A/B driver 池，或 tp_guard 和用例并发。

**症状 → 原因 → 解决**：
- **症状**：
  - DP / TP 用例偶发 repeatable=False（4 个 rank 一起出现），但精度合格；
  - 或者大 M 用例在 `WAIT_S` 处停住整整 `WAIT_S` 秒，然后精度失败；
  - 独占 GPU 时复现不了，只加 GEMM 压力进程也复现不了。
- **原因**：
  - 作业 A 的 workgroup 在卡 0 上自旋等 A 在卡 1 的同伴，卡 1 却被 B 的自旋 workgroup 占满，形成环。
  - 等到看门狗放弃后，错误位置位，这次输出出错；错误位是粘性的，到 reset 前后续调用都错。
  - 放弃之后，本卡内部的等待（如 Down_tp 的 ctr）也短路，损失面随 kernel 写法变化（本例 M2 起几乎每对都错，基线约 1.4%）。
  - 用例第一次调用的等待上限是 300 s，不会超时；第二次只有 10 s，超时后输出出错，于是被比成“不可复现”。
- **解决**：
  - 同一组 GPU 上永远只跑一个多卡进程池：`mf run` 一次只起一个池，守卫默认 `--serial`。
  - 多卡用例在判 repeatable / identical / 精度之前，先读 `poll_errors()`，超时就单独报“等待超时（err=…）”，不放宽逐位要求。
  - 不要靠调大 `WAIT_S` 解决：死锁会一直持续到 `WAIT_S`。

**怎么验证**：把 `WAIT_S` 改成 60 s，停顿也恰好变成 60 s，说明是死锁而不是变慢；同样的 case 在独占 GPU 时 ≥20 次全部逐位相同，且没有错误位。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
- 不只两个自旋作业互等：同一组 GPU 上另有进程持续跑普通 kernel（matmul 循环、外部租户）时，跨卡自旋也会偶发等满上限（约 2.6 万次 1 次；外部负载下 bench 也出过 3 次），有界等待让它干净报错、`reset()` 后恢复，不挂住。CU 掩码本身没问题（每 XCD 1 个 CU 也全对）。结论不变：多卡作业独占 GPU。
