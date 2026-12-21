#!/usr/bin/env bash
# Create a small GPU example repo (torch RMSNorm) with tests laid out the current way (skill myflow-bench): one test file,
# test_rmsnorm.py, holding the basic tests (@pytest.mark.basic), the other coverage and, last, the performance test as
# its script entry. Needs torch with ROCm (or CUDA) and pytest.
# Usage: make_repo.sh <dir>     task settings for it:
#   commands.correctness = pytest test_rmsnorm.py -m basic     commands.verify_extra = pytest test_rmsnorm.py -m "not basic"
#   commands.bench = python test_rmsnorm.py     tests.golden = true     scope.protect = ["test_rmsnorm.py", "pytest.ini"]
#   tests.paths = ["test_rmsnorm.py"]     scope.allow = ["kernel.py"]
#   perf.peak_tbps = the copy bandwidth skills/myflow-kernel-opt/peak.py measures (RMSNorm reads and writes about
#   equally; MI300X: about 3.8 TB/s), not the datasheet's 5.3
set -euo pipefail
d="${1:?usage: make_repo.sh <dir>}"
mkdir -p "$d" && cd "$d" && git init -q
cat > kernel.py <<'PY'
"""RMSNorm under optimization. Baseline: several unfused elementwise / reduction kernels."""
import torch

EPS = 1e-6


def rmsnorm(x: torch.Tensor, w: torch.Tensor) -> torch.Tensor:
    xf = x.float()
    var = (xf * xf).sum(-1, keepdim=True) / xf.shape[-1]
    y = xf / torch.sqrt(var + EPS)
    return (y * w.float()).to(x.dtype)
PY
cat > pytest.ini <<'INI'
[pytest]
markers =
    basic: basic functional tests (commands.correctness = pytest test_rmsnorm.py -m basic)
INI
cat > test_rmsnorm.py <<'PY'
"""RMSNorm tests and bench in one file (skill myflow-bench):

- basic functional tests, @pytest.mark.basic: the main path, one case per tier; every mf try runs them first
  (commands.correctness = pytest test_rmsnorm.py -m basic);
- other coverage, unmarked: only what the basic tests and the bench cannot cover; prep and close run it in a clean
  worktree (commands.verify_extra = pytest test_rmsnorm.py -m "not basic");
- the performance test, last, as the script entry (commands.bench = python test_rmsnorm.py; pytest does not collect it).
With tests.golden on, mf sets MF_GOLDEN_OUT (a new directory) and every test row writes {"key", "hash", "err"} there;
without it nothing is written. The tests still assert their tolerance and that two calls give the same bits.
"""
import hashlib
import json
import os
import statistics

import pytest
import torch
import torch.nn.functional as F

import kernel

DEV = "cuda"
DTYPE = torch.bfloat16
TOL = 2e-2  # bf16 output against the fp32 reference


def reference(x, w):
    xf = x.float()
    return xf * torch.rsqrt(xf.pow(2).mean(-1, keepdim=True) + kernel.EPS) * w.float()


def make(m, n, seed):
    """Fixed inputs per row (not MF_SEED): the golden compares the same inputs across versions."""
    g = torch.Generator(device=DEV).manual_seed(seed)
    return (torch.randn(m, n, device=DEV, dtype=DTYPE, generator=g),
            torch.randn(n, device=DEV, dtype=DTYPE, generator=g))


def golden(key, out, ref):
    """One golden row when mf asks for it: the hash of the output bytes and the error against the reference."""
    d = os.environ.get("MF_GOLDEN_OUT")
    if not d:
        return
    err = (out.float() - ref).abs()
    row = {"key": key, "hash": hashlib.sha256(out.contiguous().view(torch.uint8).cpu().numpy().tobytes()).hexdigest(),
           "err": {"max_abs": err.max().item(), "mean_abs": err.mean().item()}}
    with open(os.path.join(d, f"rows-{os.getpid()}.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")


def check(key, x, w):
    out = kernel.rmsnorm(x, w)
    ref = reference(x, w)
    assert out.shape == x.shape and out.dtype == x.dtype
    torch.testing.assert_close(out.float(), ref, atol=TOL, rtol=TOL)
    assert torch.equal(kernel.rmsnorm(x, w), out)  # two calls, the same bits
    golden(key, out, ref)


# ---------------------------------------------------------------- basic functional tests: the main path, one per tier
@pytest.mark.basic
@pytest.mark.parametrize("m,n", [(1, 4096), (128, 4096), (4096, 8192)])
def test_basic(m, n):
    check(f"basic/n{n}_m{m}/card0", *make(m, n, seed=0))


# ---------------------------------------------------------------- other coverage: what the basic tests and the bench miss
@pytest.mark.parametrize("m,n", [(7, 4096), (333, 8192), (5, 4095)])  # odd row counts; a row off the vector width
def test_odd_shapes(m, n):
    check(f"odd/n{n}_m{m}/card0", *make(m, n, seed=1))


def test_zero_rows_stay_finite():
    """var = 0: eps keeps the output finite (zeros, not NaN)."""
    check("zeros/n4096_m4/card0", torch.zeros(4, 4096, device=DEV, dtype=DTYPE),
          torch.ones(4096, device=DEV, dtype=DTYPE))


# ---------------------------------------------------------------- performance test: python test_rmsnorm.py
FLUSH_BYTES = 512 << 20  # more than L2 + MALL (MI300X: 4 MB + 256 MB): every call starts cold, as in deployment
SIZES = [(n, 1 << k) for n in (4096, 8192) for k in range(15)]  # the main dimension M in powers of two, 1 … 16384


def time_us(fn, xs, w, flush, reps=30):
    """Median of reps calls in µs: GPU events around one complete call, the caches flushed before each, inputs rotated."""
    for x in xs[:2]:  # warmup: compilation, allocation
        fn(x, w)
    torch.cuda.synchronize()
    times = []
    for i in range(reps):
        flush.zero_()
        s, e = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        s.record()
        fn(xs[i % len(xs)], w)
        e.record()
        torch.cuda.synchronize()
        times.append(s.elapsed_time(e) * 1000.0)
    return statistics.median(times)


def bench():
    """One MF_METRIC line per case, with the work of one call: read x and w, write y (bf16); about 4 flops per element.
    MF_CASES (set by mf): only these cases. MF_REFS=1 (mf sets it for the freeze's runs only): also the reference,
    torch's fused rms_norm timed the same way in the same process (MF_REF), so it is measured once, at the freeze."""
    torch.manual_seed(int(os.environ.get("MF_SEED", "0")))
    want = set(filter(None, os.environ.get("MF_CASES", "").split(",")))
    refs = os.environ.get("MF_REFS") == "1"
    flush = torch.empty(FLUSH_BYTES, dtype=torch.uint8, device=DEV)
    for n, m in SIZES:
        case = f"n{n}_m{m}"
        if want and case not in want:
            continue
        xs = [torch.randn(m, n, device=DEV, dtype=DTYPE) for _ in range(4)]
        w = torch.randn(n, device=DEV, dtype=DTYPE)
        work = f"flops={4 * m * n} bytes={(2 * m * n + n) * 2}"
        if refs:
            ref = time_us(lambda x, w: F.rms_norm(x, (n,), w, kernel.EPS), xs, w, flush)
            print(f"MF_REF case={case} impl=torch_rms_norm value={ref:.3f} unit=us {work}", flush=True)
        print(f"MF_METRIC case={case} value={time_us(kernel.rmsnorm, xs, w, flush):.3f} unit=us {work}", flush=True)


if __name__ == "__main__":
    bench()
PY
printf '__pycache__/\n.pytest_cache/\n' > .gitignore
git add -A && git -c user.name=demo -c user.email=demo@localhost commit -qm "rmsnorm baseline"
echo "$d"
