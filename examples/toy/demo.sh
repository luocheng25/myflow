#!/usr/bin/env bash
# Build a demo task the way a task runs now (skill myflow-kernel-opt, the 12-20 flow with the 12-21 additions), CPU
# only, about 20 s (measured): requirements and push target asked once; the baseline (bench once) with golden rows and
# path fingerprints; the first plan only shown: two milestones, the last one --final --docs; every lane writes its
# approach card first (templates/APPROACH.md; touching the access width, a layout, the communication or an interface
# waits for the user's nod, a new kernel is only notified); at most two lanes at a time (a bug, a broken
# implementation rule, a resource warning, a quick A/B before a full try, a timeout, a stall, an overclaim the
# acceptance measurement in prep catches, a quick test of named cases, an ATT note); digests as the reports; prep's
# forbid and static checks; every card opens with its 判断卡; M1's card by its implementer (self-check, with mf's attempt
# log and path→kernel table), M2 (the last one) by an independent review that writes the entry document too.
# Usage: examples/toy/demo.sh [workdir]     then: MYFLOW_HOME=<workdir>/home mf serve   (or open the printed html)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
W="${1:-$HOME/.myflow-demo}"  # not /tmp: some agent sandboxes forbid writing there
MF="$here/../../bin/mf"
rm -rf "$W" && mkdir -p "$W"
export MYFLOW_HOME="$W/home" MYFLOW_CONFIG="$W/config.json"  # never the user's own tasks or settings
unset MYFLOW_TASKS_DIR MYFLOW_LOCK_DIR
"$here/make_toy_repo.sh" "$W/repo" --golden >/dev/null
# the bench also prints the kernels each case's path runs, measured (MF_KERNEL; a real task adds it only when chasing a
# performance anomaly, skill myflow-perf-anomaly): mf puts the path→kernel table into the milestone cards and the report
cat >> "$W/repo/bench.py" <<'PY'
for case, base_us in (("small", 10.0), ("medium", 100.0), ("large", 1000.0)):
    path, us = ("short" if case == "small" else "vector"), base_us / kernel.SPEED
    print(f"MF_KERNEL case={case} path={path} kernel=scale_x2 us={us:.4f} tbps={0.2 * kernel.SPEED:.3f}")
PY
git -C "$W/repo" -c user.name=toy -c user.email=toy@localhost commit -qam "bench: MF_KERNEL"
git init -q --bare "$W/remote.git"
T="$W/home/tasks/demo"
q() { "$MF" "$@" >/dev/null 2>&1 || { echo "[demo] ✖ mf $*" >&2; exit 1; }; }
refused() { if "$MF" "$@" >/dev/null 2>&1; then echo "[demo] ✖ expected a refusal: mf $*" >&2; exit 1; fi; }
speed() { sed -i "s/^SPEED = .*/SPEED = $2/" "$T/wt/$1/kernel.py"; }
# a lane writes its approach card (≤15 lines, templates/APPROACH.md: 参考, 瓶颈类型, 上限, 做法, 怎么验证 required) before it
# changes code, and says what it touches: approach <lane> <access,layout,comm,api,new-kernel,numerics | none> <line>...
approach() {
  local lane=$1 touches=$2; shift 2
  mkdir -p "$W/cards" && printf '%s\n' "$@" > "$W/cards/$lane.md"
  q lane approach demo "$lane" --file "$W/cards/$lane.md" --touches "$touches"
}
# the closing review fills the «…» of the card skeleton prep wrote (milestones/<M>/card.md)
card() {
  python3 - "$T/milestones/$1/card.md" "${@:2}" <<'PY'
import re
import sys
p, fill = sys.argv[1], dict(zip(sys.argv[2::2], sys.argv[3::2]))
s = open(p, encoding="utf-8").read()
for label, text in fill.items():
    s = re.sub(rf"^(\*\*{re.escape(label)}\*\*: |- {re.escape(label)}：)«[^»]*»", lambda m: m.group(1) + text, s, count=1,
               flags=re.M)
assert "«" not in s, s
open(p, "w", encoding="utf-8").write(s)
PY
}

# ---- 1 requirements: one question, the push target included
q new demo --repo "$W/repo" --title "toy kernel 提速演示" --goal "toy kernel 三个 case 的 geomean 加速 ≥1.5×，数值不变" --target 1.5
cp "$here/ab.py" "$here/resources.py" "$T/tools/"  # the task's own tools: in-process A/B, resources (用户 12-21)
# forbid: the implementation rule (no buffer_load); fingerprint: every case runs kernel.run, its path = the SPEED / HANG
# lines (a real task prints each case's kernels, their ISA hashes and launch parameters); resources: per kernel VGPR /
# spills / waves / v_pk / loop vmcnt(0) (a real task reads the ISA); all three CPU only. ab: mf ab's A/B script.
# perf.peak_tbps: the reachable bandwidth (a real task: the mf set line skills/myflow-kernel-opt/peak.py prints)
q set demo commands.correctness="python3 test_kernel.py" commands.bench="python3 bench.py" \
  commands.static_check='python3 -m py_compile kernel.py && git diff --stat {base} -- kernel.py' \
  commands.forbid='! grep -Hn buffer_load kernel.py' \
  commands.fingerprint='h=$(grep -E "^(SPEED|HANG) = " kernel.py | sha256sum | cut -c1-12); for c in small medium large; do echo "MF_FP case=$c fp=$h"; done' \
  commands.resources='python3 {task_dir}/tools/resources.py' commands.ab='python3 {task_dir}/tools/ab.py' \
  'scope.allow=["kernel.py"]' 'scope.protect=["bench.py","test_kernel.py"]' gpu.pool=none budget.max_no_improve=6 \
  freeze.idle_machine=false perf.peak_tbps=0.36 doc.entry=docs/ENTRY.md 'tests.paths=["test_kernel.py"]' \
  git.url="$W/remote.git" git.branch=mf/demo git.lang=zh --why "demo 配置（只用 CPU：冻结前不等整机 GPU 空闲）"
q brief demo --ask --default "不允许：输出逐位不变" "我理解：只改 kernel.py，用例与 bench 冻结；目标 1.5×，最多两个里程碑。问题：是否允许改数值顺序？"
q decide demo --gate spec "确认；数值必须逐位不变；推送目标同意" --quote "可以，但必须逐位一致"
q freeze demo  # bench once (its noise comes from the first acceptance measurement), golden rows, path fingerprints

# ---- 2 survey and the plan: the last milestone is marked --final (the first plan is only shown, not asked)
q note demo --kind survey "调研 3 处同类实现：A 向量化最直接；B 分块收益小；C 本地缓存技巧可疑"
q ms plan demo M1 --title "向量化：unroll x4 + 向量 load + 软件流水" --type perf --expect 1.4 --scope kernel.py \
  --basis "可达带宽（peak.py 实测）/ 当前带宽 ≈1.8×；向量化单独约 1.4×" --ceiling 1.8 --goal G1 --hours 4
q ms plan demo M2 --title "prefetch：隐藏 large case 的访存延迟" --type perf --expect 1.08 --scope kernel.py \
  --basis "向量化后 large case 受带宽限制" --goal G1 --hours 3 --final --docs  # a new kernel: the entry document too
q brief demo "计划（只通知）：M1 向量化，预期 1.4×；M2 prefetch（最后一个，新 kernel，写入口文档）；同时最多两条 lane"

# ---- 3 implementers: two lanes at a time (lanes.max_active = 2)
q lane new demo vec --direction "向量化（unroll + 向量 load）：预期三个 case 都 ≥1.3×"
q lane new demo tile --direction "分块（tile）：预期 large case +10%"
approach vec access "# 向量化：unroll x4 + 向量 load" "- 参考：无：按上限推导（notes/reference.md）" \
  "- 做法：kernel.run 一次处理 4 个元素，load 改向量 load" \
  "- 访存方式：buffer_load_dword → buffer_load_dwordx4，每 lane 每次 16 B" "- 瓶颈类型：带宽受限（逐元素访存受指令发射限制）" \
  "- 上限：可达带宽 0.36 TB/s（peak.py 实测）· 现在 0.20 TB/s，占 55%" "- 怎么验证：快测 small、large ≥1.3×，金标逐位不变" \
  "- 风险：寄存器压力"
refused try demo --lane vec --idea "too early"  # it changes the access width: waits for the user's nod (approach:vec)
q brief demo --gate approach:vec "vec 要把 load 改成每 lane 16 B 的向量 load，同意吗？"
q decide demo --gate approach:vec "同意改成每 lane 16 B" --quote "可以"
approach tile none "# 分块（tile 64–256）" "- 参考：无：按上限推导（notes/reference.md）" "- 做法：按 tile 处理，复用局部数据" \
  "- 瓶颈类型：带宽受限" "- 上限：同 vec（可达带宽 0.36 TB/s，现在占 55%）" "- 怎么验证：快测 large" \
  "- 风险：toy kernel 没有数据复用，收益可能很小"
speed vec 1.18; q try demo --lane vec --idea "unroll x2"
speed tile 1.04; q try demo --lane tile --idea "tile 64"
speed vec 1.33; q try demo --lane vec --idea "unroll x4 + 向量 load"
printf '# isa spill=24\n# isa waves=3\n' >> "$T/wt/vec/kernel.py"  # the toy's "ISA": more registers than there are
speed vec 1.36; q try demo --lane vec --idea "unroll x8"  # passes, with a resource warning (spills, fewer waves)
sed -i '/^# isa /d' "$T/wt/vec/kernel.py"
echo "# buffer_load 快路径" >> "$T/wt/vec/kernel.py"
q try demo --lane vec --idea "buffer_load 快路径"  # breaks the implementation rule: forbidden, no bench
sed -i '/buffer_load/d' "$T/wt/vec/kernel.py"
sed -i 's/2 \* x for/2 * x + 1 for/' "$T/wt/vec/kernel.py"
q try demo --lane vec --idea "激进重排（引入 bug）"  # the basic tests fail
sed -i 's/2 \* x + 1 for/2 * x for/' "$T/wt/vec/kernel.py"
speed tile 1.05; q try demo --lane tile --idea "tile 128"
sed -i 's/^HANG = .*/HANG = 30/' "$T/wt/tile/kernel.py"
q try demo --lane tile --idea "tile 256 + 双缓冲（卡住）" --timeout 3
sed -i 's/^HANG = .*/HANG = 0/' "$T/wt/tile/kernel.py"
speed tile 1.06; q try demo --lane tile --idea "tile 96"
speed vec 1.44  # a quick A/B first (the cases whose path changed, same process, 8 rounds), a quick test of one case
q ab demo --lane vec --idea "软件流水：假设 load 与计算能重叠" --rounds 8  # per size tier (mf try --cases), then the full try
q try demo --lane vec --cases large --idea "软件流水（快测 large）"
q try demo --lane vec --idea "修复重排 + 软件流水"
q note demo --lane vec --kind att "预期 large 受带宽限制、读写占满；实测 VMEM 等待占 70%；均衡 每个 CU 任务数相同；差距去向 load 发射；结论：接受"
speed tile 1.05; q try demo --lane tile --idea "tile 80"
q note demo --lane vec --kind finding "unroll x4 后 large case 受带宽限制，继续 unroll 无益（A4：unroll x8 溢出寄存器）"
q steer demo --lane tile "tile 方向收益太小，停掉，名额给本地缓存的探索"
q note demo --lane tile --ack 1 "停掉 tile"
q lane set demo tile --status abandoned --reason "到顶：四次只到 1.04–1.06×"
q lane new demo boost --direction "本地缓存技巧：预期再快 30%"
approach boost none "# 本地缓存预热" "- 参考：无：按上限推导（notes/reference.md）" "- 做法：第一次调用前预热缓存" \
  "- 瓶颈类型：延迟受限" "- 上限：可达带宽 0.36 TB/s，现在占 55%" "- 怎么验证：快测 small" "- 风险：可能只是本地环境的效果"
speed boost 1.01; touch "$T/wt/boost/.boost"  # git-ignored, never committed
q try demo --lane boost --idea "本地缓存预热"

# ---- 4 M1 prep: the acceptance measurement (clean worktree, fresh seed, ABBA on one GPU), basic tests against the
#      golden, the static check (no GPU), the integration worktree and the card skeleton
refused ms prep demo M1 --lane boost  # self-test ≈1.31×, clean worktree ≈1.01×: the gain came from a local file
q lane set demo boost --status abandoned --reason "收益来自 git 忽略的本地文件，干净 worktree 不复现"
q ms prep demo M1 --lane vec
q lane set demo vec --status done --reason "并入 M1"

# ---- 5 M1's card, simulated: not the last milestone, so no independent review: the implementer (lane vec) writes it by
#      the self-check list (each change needed? the rules kept? why tests changed? why numbers changed?), the
#      orchestrator looks it over; mf commits it as the message, tags and pushes (the target came with the requirements)
card M1 "瓶颈类型" "带宽受限（逐元素访存受指令发射限制）" "下一步 / 结论" "接受；large case 的访存延迟留给 M2" \
  "做了什么" "kernel.run 每次处理 4 个元素（unroll x4 + 向量 load），load 与上一组的写回重叠。" \
  "为什么" "逐元素访存受指令发射限制 → 向量 load 把访存指令减为 1/4，软件流水让 load 与计算重叠；输出逐位不变（同样的 2·x）。" \
  "与计划的差异" "无。另两条线：分块四次只到 1.04–1.06×，停掉；本地缓存的收益来自 git 忽略的本地文件，验收测量不复现，放弃。" \
  "覆盖" "主路径由基本用例 test_kernel.py 覆盖（small、large 两行金标逐位不变），性能由 bench 三个 case 覆盖；全表在最后一个里程碑写。" \
  "已知问题" "large case 受带宽限制，离目标约差 4%：M2 用 prefetch。"
q ms review demo M1 --session demo-lane-vec --card "$T/milestones/M1/card.md" -m "自检：改动都必要，没碰禁忌，用例无改动"
q ms close demo M1 --next M2
q digest demo  # at most 5 lines since the last report: self-tests, approach cards, rules broken, regressions, milestones
q brief demo --digest "下一步 M2 prefetch"  # the digest is the report

# ---- 6 M2, the last milestone: its plan follows what M1 promised, so mf only notes it (no second question)
q ms plan demo M2 --hours 2
q lane new demo pf --direction "prefetch：隐藏 large case 的访存延迟"
approach pf new-kernel "# prefetch：新 kernel，提前发出下一组的 load" "- 参考：基于 M1 的向量 load，提前一组发出" \
  "- 瓶颈类型：延迟受限（large case）" "- 上限：可达带宽 0.36 TB/s · 现在 0.29 TB/s，占 80%" \
  "- 做法：下一组的 load 提前发出，与本组计算重叠（访存宽度不变，仍是每 lane 16 B）" \
  "- 怎么验证：快测 large ≥1.08×，金标逐位不变"  # a new kernel alone is only notified (用户 12-21)
speed pf 1.58; q try demo --lane pf --idea "prefetch 下一组 + 向量 load"
q lane set demo pf --status done --reason "达标：自测 1.58×"
q ms prep demo M2 --lane pf  # one three-arm run (frozen base / M1 / candidate) gives both numbers

# ---- 7 M2 review, simulated (in real use one independent sub-agent, skill myflow-review): the last milestone with
#      --docs, so the entry document too (written as the current design; mf's generated blocks are kept), then the card
python3 - "$T/wt/_ms/docs/ENTRY.md" <<'PY'
import re
import sys
p = sys.argv[1]
blocks = {m.group(1): m.group(0) for m in re.finditer(r"<!-- mf:(\w+) -->.*?<!-- /mf:\1 -->", open(p).read(), re.S)}
doc = f"""# toy kernel 提速

{blocks["summary"]}

toy kernel `kernel.run(xs)`：逐元素算 2·x；本文讲用法、设计、性能与测试。

## 1. 是什么与支持范围
- 输入整数列表，输出逐元素 2·x；任意长度。
- 输出与原实现逐位相同（金标对比：small、large 两行逐位不变）。不做：改接口、改数值顺序。

## 2. 用法
```python
import kernel
ys = kernel.run([1, 2, 3])  # [2, 4, 6]
```

## 3. 设计概要
每 4 个元素一组：向量 load → 2·x → 写回；下一组的 load 提前发出（prefetch），与本组计算重叠。

| 决策 | 备选 | 为什么 | 代价 / 限制 |
|---|---|---|---|
| 向量化（unroll x4） | 分块（tile） | 分块只到 1.04–1.06× | large case 受带宽限制 |
| prefetch 下一组 | 继续 unroll | unroll x4 之后再展开无益 | 多占一组寄存器 |

## 4. 性能与精度
- 三个 case 约 1.58×（目标 1.5×）；对照 ref（bench 同进程计时）。精度参考：逐元素 2·x，要求逐位相同。
- 逐 case 数据见下面 mf 生成的表。

{blocks["perf"]}

## 5. 测试覆盖
**基本功能测试**（`commands.correctness`，1 个脚本、2 行金标，<1 秒）

| 覆盖什么 | 用例 | 结果 |
|---|---|---|
| 主路径：短输入与 4096 个元素 | test_kernel.py（small、large） | ✓ 逐位不变 |

**性能测试**（`commands.bench`，3 个 case）

| 覆盖什么（分档 / 形状） | case | 结果 |
|---|---|---|
| 三个规模 | small / medium / large | ✓ ≈1.58× |

**其他覆盖测试**：没有（前两类已覆盖全部路径）。

## 6. 风险与待定
- 无已知风险。

## 7. 代码与文档索引
| 层 | 代码 | 职责 |
|---|---|---|
| kernel | [kernel.py](../kernel.py) | 向量化 + prefetch |

- 里程碑（每个提交写了改了什么、为什么）：

{blocks["roadmap"]}
"""
open(p, "w", encoding="utf-8").write(doc)
PY
card M2 "瓶颈类型" "延迟受限（large case）" "ATT" "pf：预期 load 与计算重叠；实测 VMEM 等待降到 30%；均衡 每个 CU 任务数相同；差距去向 写回；结论：接受" \
  "下一步 / 结论" "达标，写报告" \
  "做了什么" "向量 load 之外，提前发出下一组的 load（prefetch），隐藏 large case 的访存延迟。" \
  "为什么" "M1 之后 large case 受带宽限制 → 让下一组的访存与本组计算重叠；输出逐位不变。" \
  "与计划的差异" "无。" \
  "覆盖" "沿用基本用例与 bench；全表见入口文档的测试覆盖一节。" \
  "已知问题" "无。"
q ms review demo M2 --session demo-review-M2 --card "$T/milestones/M2/card.md" -m "入口文档按现在的设计写全；卡片"
# the teach-back is optional (doc.teachback=false): only when the design is handed over to someone else to maintain
q ms close demo M2 --next report
q note demo --kind summary "toy kernel ≈1.58×（目标 1.5×）：M1 向量化 ≈1.44×，M2 prefetch 再 ≈1.10×；输出逐位不变"
q report demo
echo "demo ready:"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF status            # 所有任务 + GPU"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF status demo --json  # 只读；不带 --json 会重写 STATUS.md 与看板"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF status demo M2    # 里程碑：计划、验收数字、复核、提交信息"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF digest demo --since-h 1  # 简报：最近 1 小时的变化（≤5 行）"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF status demo --lane vec    # lane 的方案卡、尝试与快速 A/B"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF status demo A4    # 资源告警（spill、waves）"
echo "  git -C $W/remote.git log --format=%B mf/demo    # 推送的提交：卡片即提交信息"
echo "  MYFLOW_HOME=$MYFLOW_HOME $MF serve             # http://127.0.0.1:8765/"
echo "  static: $T/dashboard.html · report: $T/REPORT.md"
