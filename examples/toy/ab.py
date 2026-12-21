"""Toy in-process A/B script for commands.ab (用户 12-21, A4): mf ab gives MF_AB_A / MF_AB_B (the reference and
candidate worktrees), MF_CASES and MF_AB_ROUNDS; both versions of the kernel are loaded into this one process and
timed alternately (here: their simulated latency, base / SPEED, with ~0.3% noise), one line per case per round:
MF_AB case=<name> a=<reference value> b=<candidate value>. A real task times only the affected kernel(s) the same way.
"""
import importlib.util
import os
import random


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(path, "kernel.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


a, b = load(os.environ["MF_AB_A"], "kernel_a"), load(os.environ["MF_AB_B"], "kernel_b")
print(f"# A={os.environ['MF_AB_A']} B={os.environ['MF_AB_B']} cases={os.environ['MF_CASES']}")
base = {"small": 10.0, "medium": 100.0, "large": 1000.0}
rng = random.Random(int(os.environ.get("MF_SEED", "0")) ^ os.getpid())
for r in range(int(os.environ["MF_AB_ROUNDS"])):
    for case in os.environ["MF_CASES"].split(","):
        t = {}
        for m in ((a, b) if r % 2 == 0 else (b, a)):  # alternate which one runs first
            t[m.__name__] = base[case] / m.SPEED * (1 + rng.gauss(0, 0.003))
        print(f"MF_AB case={case} a={t['kernel_a']:.4f} b={t['kernel_b']:.4f}")
