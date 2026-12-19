# SPEC：{{id}} — {{title}}

> agent 起草，用户确认（`mf decide {{id}} --gate spec "<决定>" --quote "<用户原话>"`）。确认后再改本文件会触发 `spec_changed` 预警。
> 写给人看：每节 ≤5 行。拿不准的地方写进第 7、8 节，不要自己拍板。

## 1. 目标（一句话）
{{goal}}

## 2. 度量
- 指标 / 方向：（例：latency_us，越低越好；聚合 geomean / sum）
- case 集合：（与 bench 输出的 case 名一致；哪些是主要目标；主规模维度按 2 的幂细扫，如 batch 1、2、4…32768）
  bench 在这里一次定全（用户 12-18）：每档、eager 与 graph 都有，以后可能关注的点也放进去、权重 0（`metric.weights`）；计时口径接近部署（冷缓存，见 skill myflow-bench）
- 目标值：（相对基线 ×，例 1.25×；达到即停）

## 3. 基线与正确性
- 代码仓库：{{repo}}，基线提交：（freeze 时自动记录）
- 对比数据的来源（用户 12-03，必须写明）：
  - 基线：冻结哪份代码（分支 / 提交 / tag）、bench 怎么调用它（= mf 表“基线”列）；
  - 额外对照（可选）：哪个实现、哪个版本或提交、怎么调用、是否同进程同协议；是否就是进 mf 表“对照”列的那个
    MF_REF impl（mf 只认整次 bench 第一个出现的 impl 名）。
- 测试文件：（一个文件放三类用例：`-m basic` 基本功能、`-m "not basic"` 其他覆盖，末尾 `__main__` 是 bench；见 kernel-opt 第 13 条）
- 正确性：（命令 + 容差；容差不得放宽；金标 `tests.golden=true`，用例写法见 skill myflow-bench）
- 精度参考：（参考实现与容差；最后写进入口文档第 4 节）
- bench：（命令 + 协议：warmup/重复/轮换 buffer；见 skill myflow-bench）

## 4. 范围
- 允许改：（scope.allow）
- 不许改（oracle）：（scope.protect：测试、bench、参考实现）
- 推送目标：（URL + 分支，即 `git.url` / `git.branch`；批准本 SPEC 即批准推送到这里）

## 5. 约束
- 数值与 ISA 按默认判定（kernel-opt 第 17 条：逐位相同，或误差不超过上一版 2 倍即通过、在报告里列出；ISA 变了而不慢即接受），这里只写例外（如某条路径必须逐位不变）
- （API / 代码规范 / 不引入 inline asm 等）

## 6. 预算与停止条件
- 最多 N 次尝试 / H 小时 / 连续 K 次无提升 → 停下来问用户
- 里程碑共 ≤3 个（`milestone.max_count`，新算子的 M0 功能版也计入）：M0 …（只有新算子）、M1 …、M2 …；最后一个带 `--final`，写入口文档与 kernels.md
- 达到目标 → 集成 + 报告；上限估计低于目标 → 先问用户

## 7. 我（agent）的理解与假设 ← 请重点看
- 假设 1：…（如果不对，会影响：…）

## 8. 需要你回答的问题
- Q1：…
