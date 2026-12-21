#!/usr/bin/env python3
"""测这台机器的可达峰值（用户 12-21）：一张卡、用 torch 实测，给方案卡「- 上限：」与 SPEC 第 3 节用。

用法（每台机器每个 dtype 测一次，结果写进 SPEC 第 3 节，lane 沿用，不用每条 lane 重测）：
    mf run <task> -- python3 /opt/myflow/skills/myflow-kernel-opt/peak.py
    mf run <task> -- python3 /opt/myflow/skills/myflow-kernel-opt/peak.py --dtypes fp8 --mnk 4096,8192,8192
mf run 按任务的 GPU 配置租一张卡（HIP_VISIBLE_DEVICES）；直接运行时用可见的第一张卡，只占这一张。

测什么：
- GEMM：torch.mm 测 bf16、fp16；fp8 用 torch._scaled_mm（MI300 系列 gfx94x 用 e4m3fnuz，其余 e4m3fn），不可用时打印跳过原因。
  形状默认 8192³（--mnk M,N,K，或一个数表示立方）。TFLOPS = 2·M·N·K ÷ 耗时。
- 带宽：读（大张量求和）与拷贝（读 + 写，按 2 倍字节算），默认 4 GiB（--gib，0 = 不测带宽）。
测法：随机输入、warmup、GPU event 计时；一次计时不足 100 µs 就在一次计时里连续调用多次再平均；取 --iters 次计时的中位数。

输出：每项一行
    MF_PEAK name=<mm_bf16|mm_fp16|mm_fp8|read|copy> value=<数> unit=<TFLOPS|TB/s> [shape=…]
然后一行中文摘要；最后一行是可以照抄的设置（「占峰值」按它算，用户 12-21）：
    mf set <task> perf.peak_tflops=<值> perf.peak_tbps=<值>   # 说明
peak_tflops 按任务的 dtype 取对应的 mm_<dtype>（填的是 --dtypes 里第一个测出来的）；peak_tbps 默认取 read，读写各半的 kernel
用 copy。经 mf run 运行时 <task> 换成任务名（MF_TASK）。torch 只在真正测量时才导入：--help 不需要 GPU。
"""

from __future__ import annotations

import argparse
import math
import os
import statistics
import sys
import time

GEMM = ("bf16", "fp16", "fp8")
MIN_US = 100.0  # one timing covers at least this long (repeated calls inside it when one call is shorter)


def parse_mnk(text: str) -> tuple:
    parts = [int(x) for x in text.replace("x", ",").replace("×", ",").split(",") if x.strip()]
    if len(parts) == 1:
        parts *= 3
    if len(parts) != 3 or min(parts) <= 0:
        raise argparse.ArgumentTypeError(f"--mnk 写 M,N,K 或一个数（立方），不是 {text!r}")
    return tuple(parts)


def parse_dtypes(text: str) -> list:
    out = [x.strip().lower() for x in text.split(",") if x.strip() and x.strip().lower() != "none"]
    bad = [x for x in out if x not in GEMM]
    if bad:
        raise argparse.ArgumentTypeError(f"--dtypes 只认 {','.join(GEMM)}（none = 不测 GEMM），不认 {','.join(bad)}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="peak.py", description="测可达峰值：GEMM（torch.mm bf16 / fp16，torch._scaled_mm fp8）与读、拷贝带宽；"
        "每项一行 MF_PEAK name= value= unit= [shape=]，然后一行中文摘要，最后一行是可以照抄的 mf set <task> "
        "perf.peak_tflops=… perf.peak_tbps=…（「占峰值」按它算）。用法：mf run <task> -- python3 "
        "/opt/myflow/skills/myflow-kernel-opt/peak.py（每台机器每个 dtype 测一次，结果写进 SPEC 第 3 节）")
    ap.add_argument("--dtypes", type=parse_dtypes, default=list(GEMM),
                    help="GEMM 的 dtype，逗号分隔：bf16,fp16,fp8（默认全测；none = 不测 GEMM）")
    ap.add_argument("--mnk", type=parse_mnk, default=(8192, 8192, 8192), help="GEMM 形状 M,N,K（默认 8192,8192,8192）")
    ap.add_argument("--gib", type=float, default=4.0, help="带宽测试的张量大小，GiB（默认 4；0 = 不测带宽）")
    ap.add_argument("--iters", type=int, default=30, help="每项计时次数，取中位数（默认 30）")
    a = ap.parse_args(argv)
    if a.iters < 1 or a.gib < 0:
        ap.error("--iters ≥ 1，--gib ≥ 0")
    if not a.dtypes and not a.gib:
        ap.error("没有要测的项（--dtypes none 且 --gib 0）")
    try:
        import torch
    except ImportError as e:
        print(f"[peak] 需要 torch：{e}", file=sys.stderr)
        return 2
    if not torch.cuda.is_available():
        print("[peak] 没有可用的 GPU（torch.cuda.is_available() 为 False）：用 mf run 租一张卡再测", file=sys.stderr)
        return 2
    dev = torch.device("cuda", 0)
    torch.cuda.set_device(dev)
    props = torch.cuda.get_device_properties(dev)
    arch = getattr(props, "gcnArchName", "") or ""
    torch.manual_seed(0)
    start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)

    def timed(fn) -> float:
        """Median µs of one call: warmup, then --iters GPU-event timings of `reps` back-to-back calls each."""
        for _ in range(5):
            fn()
        torch.cuda.synchronize()
        start.record()
        fn()
        end.record()
        end.synchronize()
        reps = max(1, math.ceil(MIN_US / max(start.elapsed_time(end) * 1e3, 1e-3)))
        ts = []
        for _ in range(a.iters):
            start.record()
            for _ in range(reps):
                fn()
            end.record()
            end.synchronize()
            ts.append(start.elapsed_time(end) * 1e3 / reps)
        return statistics.median(ts)

    got, kinds, skipped, t0 = {}, {}, [], time.time()
    m, n, k = a.mnk
    shape = f"{m}x{n}x{k}"
    for dt in a.dtypes:
        name = f"mm_{dt}"
        try:
            if dt == "fp8":
                if not hasattr(torch, "_scaled_mm"):
                    raise RuntimeError("这个 torch 没有 torch._scaled_mm")
                f8 = torch.float8_e4m3fnuz if "gfx94" in arch else torch.float8_e4m3fn
                x = torch.randn(m, k, device=dev).to(f8)
                w = torch.randn(n, k, device=dev).to(f8).t()  # column-major K×N, as _scaled_mm wants
                one = torch.ones((), device=dev, dtype=torch.float32)

                def fn(x=x, w=w, one=one):
                    torch._scaled_mm(x, w, scale_a=one, scale_b=one, out_dtype=torch.bfloat16)
                fn()  # fails here when this GPU / build has no fp8 GEMM
                kinds["mm_fp8"] = str(f8).replace("torch.float8_", "")
            else:
                td = torch.bfloat16 if dt == "bf16" else torch.float16
                x, w = torch.randn(m, k, device=dev, dtype=td), torch.randn(k, n, device=dev, dtype=td)
                out = torch.empty(m, n, device=dev, dtype=td)

                def fn(x=x, w=w, out=out):
                    torch.mm(x, w, out=out)
            us = timed(fn)
        except Exception as e:  # report and go on with the other items
            skipped.append(f"{name}（{type(e).__name__}: {str(e).splitlines()[0][:120] if str(e) else ''}）")
            print(f"[peak] 跳过 {name}：{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}",
                  file=sys.stderr, flush=True)
            continue
        finally:
            x = w = out = one = fn = None
            torch.cuda.empty_cache()
        got[name] = 2.0 * m * n * k / (us * 1e-6) / 1e12
        print(f"MF_PEAK name={name} value={got[name]:.1f} unit=TFLOPS shape={shape}", flush=True)
    if a.gib > 0:
        numel = int(a.gib * (1 << 30)) // 4
        nbytes = numel * 4
        try:
            src = torch.randn(numel, device=dev, dtype=torch.float32)
            dst = torch.empty_like(src)
            for name, fn, moved in (("read", lambda: src.sum(), nbytes), ("copy", lambda: dst.copy_(src), 2 * nbytes)):
                us = timed(fn)
                got[name] = moved / (us * 1e-6) / 1e12
                print(f"MF_PEAK name={name} value={got[name]:.2f} unit=TB/s shape={a.gib:g}GiB", flush=True)
        except Exception as e:
            skipped.append(f"带宽（{type(e).__name__}: {str(e).splitlines()[0][:120] if str(e) else ''}）")
            print(f"[peak] 跳过带宽：{type(e).__name__}: {e}", file=sys.stderr, flush=True)
        finally:
            src = dst = None
            torch.cuda.empty_cache()
    gemm = "、".join(f"{x[3:]}{'（' + kinds[x] + '）' if x in kinds else ''} {got[x]:.0f} TFLOPS"
                    for x in ("mm_bf16", "mm_fp16", "mm_fp8") if x in got)
    bw = "、".join(f"{label} {got[x]:.2f} TB/s" for x, label in (("read", "读"), ("copy", "拷贝")) if x in got)
    parts = [f"GEMM {shape}：{gemm}" if gemm else "", f"带宽 {a.gib:g} GiB：{bw}" if bw else "",
             f"跳过：{'；'.join(skipped)}" if skipped else ""]
    print(f"可达峰值（{props.name}{'，' + arch if arch else ''}，torch {torch.__version__}，{time.time() - t0:.0f} 秒）："
          + "；".join(x for x in parts if x) + ("。写进 SPEC 第 3 节，lane 沿用" if got else "。没有测出任何一项"), flush=True)
    line = set_line(got, a.dtypes, os.environ.get("MF_TASK") or "<task>")
    if line:
        print(line, flush=True)
    return 0 if got else 1


def set_line(got: dict, dtypes: list, task: str) -> str:
    """The mf set line to copy (用户 12-21: the share of peak in mf's tables is of these measured, reachable peaks):
    peak_tflops from the first GEMM of `dtypes` measured, peak_tbps from read (copy when read failed), with a comment
    on which item to take for the task's dtype and for a kernel that reads and writes about equally. "" without any."""
    tf = next((x for x in (f"mm_{d}" for d in dtypes) if x in got), None)
    tb = next((x for x in ("read", "copy") if x in got), None)
    if not (tf or tb):
        return ""
    notes = (["peak_tflops 按任务的 dtype 取："
              + "、".join(f"{x[3:]} 任务用 {x} {got[x]:.1f}" for x in ("mm_bf16", "mm_fp16", "mm_fp8") if x in got)
              + f"（这里填的是 {tf}）"] if tf else []) \
        + (["peak_tbps 默认取 read" + (f"，读写各半的 kernel 用 copy {got['copy']:.2f}" if "copy" in got else "")
            + ("（read 没测出，这里填的是 copy）" if tb == "copy" else "")] if tb else [])
    sets = ([f"perf.peak_tflops={got[tf]:.1f}"] if tf else []) + ([f"perf.peak_tbps={got[tb]:.2f}"] if tb else [])
    return f"mf set {task} {' '.join(sets)}   # {'；'.join(notes)}"


if __name__ == "__main__":
    sys.exit(main())
