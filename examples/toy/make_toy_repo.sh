#!/usr/bin/env bash
# Create a tiny git repo with a fake "kernel" whose simulated latency is base/SPEED (CPU only). examples/toy/demo.sh runs
# a whole task on it, and it is the fixture of all self-tests (tests/). For brevity its tests and bench are two files;
# a real task keeps them in one test file (skill myflow-bench; examples/torch-rmsnorm/make_repo.sh).
# Usage: make_toy_repo.sh <dir> [--golden]   --golden: the test also writes golden rows when mf sets MF_GOLDEN_OUT
set -euo pipefail
d="${1:?usage: make_toy_repo.sh <dir> [--golden]}"
golden="${2:-}"
mkdir -p "$d" && cd "$d"
git init -q
cat > kernel.py <<'PY'
"""Toy kernel. SPEED stands in for real optimization work: simulated latency = base / SPEED."""
import os
import time

SPEED = 1.0
HANG = 0
# An untracked local artifact (git-ignored) makes a lane's own measurement look better than the
# committed code really is; the verify in `mf ms prep` runs in a clean worktree and exposes it.
if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".boost")):
    SPEED *= 1.3


def run(xs):
    time.sleep(HANG)
    return [2 * x for x in xs]
PY
printf '.boost\n' > .gitignore
cat > bench.py <<'PY'
"""Frozen bench: prints MF_METRIC lines (simulated latency with ~0.5% noise) with the work of one call; with MF_REFS=1
(mf sets it for the freeze's runs only) also the reference implementation's time (MF_REF) measured the same way."""
import os
import random

import kernel

rng = random.Random(int(os.environ.get("MF_SEED", "0")) ^ os.getpid())
refs = os.environ.get("MF_REFS") == "1"
for case, base_us in (("small", 10.0), ("medium", 100.0), ("large", 1000.0)):
    work = f"flops={base_us * 1e6:.0f} bytes={base_us * 2e5:.0f}"
    for _ in range(5):
        print(f"MF_METRIC case={case} value={base_us / kernel.SPEED * (1 + rng.gauss(0, 0.005)):.4f} unit=us {work}")
    if refs:
        print(f"MF_REF case={case} impl=ref value={base_us * 1.2:.4f} unit=us {work}")
PY
if [ "$golden" = "--golden" ]; then
cat > test_kernel.py <<'PY'
"""Frozen correctness test: exit 0 = pass. With tests.golden on, mf sets MF_GOLDEN_OUT (a new directory): one JSONL row
per case goes there, {"key", "hash", "err"}; mf compares the rows with the current golden, the test compares nothing."""
import hashlib
import json
import os
import sys

import kernel

rows, ok = [], True
for case, xs in (("small", [1, 2, 3]), ("large", list(range(4096)))):
    got = kernel.run(xs)
    ok = ok and got == [2 * x for x in xs]
    rows.append({"key": f"{case}/card0", "hash": hashlib.sha256(repr(got).encode()).hexdigest(),
                 "err": {"max_abs": float(max(abs(g - 2 * x) for g, x in zip(got, xs)))}})
if os.environ.get("MF_GOLDEN_OUT"):
    with open(os.path.join(os.environ["MF_GOLDEN_OUT"], f"basic-{os.getpid()}.jsonl"), "w") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
sys.exit(0 if ok else 1)
PY
else
cat > test_kernel.py <<'PY'
"""Frozen correctness test: exit 0 = pass."""
import sys

import kernel

sys.exit(0 if kernel.run([1, 2, 3]) == [2, 4, 6] else 1)
PY
fi
echo "notes" > README.md
git add -A
git -c user.name=toy -c user.email=toy@localhost commit -qm "toy baseline"
echo "$d"
