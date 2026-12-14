---
name: graph-captured-workspace-regrow-frees-pointer-table
kind: pitfall
summary: 工作区按大者重建、为已捕获的 CUDA graph 保留旧缓冲时，kernel 按地址读的派生小张量（各卡指针表、描述符）也要一起留到 close；否则旧表回到缓存分配器被复用，graph 重放读到垃圾指针、GPU 访存错
applies: 多卡 kernel 在 CUDA graph 里按地址读指针表 / 描述符（P2P / IPC 堆、SDMA 队列描述）；工作区多层共用、首个需要的批次才建、请求更大时重建；PyTorch 缓存分配器；ROCm 与 CUDA 通用
confidence: high
evidence: task mega-tp-v41-tp4 M22 复核（读代码发现，卡片已知问题）、notes/L64-report.md 第 3 条（A113 bba7030871 修复）、用例 test_cuda_graph[ds_dp4_m256_t1120_grow1120]；aiter/ops/flydsl/kernels/mega_moe_tp_gfx942/host.py Workspace.add_hland
source: mega-tp-v41-tp4，2026-12-13
---
**场景**：多层共用一个工作区，落地槽在第一个需要它的批次才建；之后另一层要更大的槽时按大者重建，旧槽为已捕获的 graph 留到 close。

**症状 → 原因 → 解决**：
- 症状：先用小的层捕获 graph，再让大层跑一批触发重建，之后重放先前的 graph → GPU 访存错或挂起（随分配器何时复用那块内存而定）；常规用例全过，因为没有「先捕获、后重建、再重放」的顺序。
- 原因：旧的大缓冲留住了，但 kernel 实际按地址读的是由它派生的一张小张量（各卡地址拼成的指针表，`torch.stack(...)` 生成）。重建时只把属性指向新表，旧表最后一个引用消失 → 回到缓存分配器 → 被后续小分配复用；graph 里录的是旧表地址，重放就读到垃圾指针。
- 解决：重建时把（旧缓冲，旧指针表 / 描述符）成组放进保留列表，close 时一起释放。逐个检查工作区里「请求更大就重建」的分配：凡是 kernel 按地址拿、可能被 graph 录下的派生张量都同样处理；不打算重建的分配用断言守住尺寸。

**怎么验证**：
- 回归用例：同一工作区，小层捕获 graph → 大层跑一批触发重建 → 分配一批小张量写成 −1（让释放的块被复用）→ 重放先前的 graph，按原判据核对。临时回退修复应稳定失败（本例 4/4 访存错，在超时内结束），有修复全过（3/3）。
- 读代码时查：重建路径里被重新赋值的属性，旧值是否仍被已捕获的 graph 引用（graph 只录地址，不持有张量）。

<!-- 规则：数字用相对值（×、%、占峰值%）；≤40 行；同主题先 mf kb search，更新旧卡而不是新建。 -->
