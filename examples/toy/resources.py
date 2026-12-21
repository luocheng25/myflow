"""Toy commands.resources (用户 12-21, B5), CPU only: one MF_RES line per kernel. A real task reads VGPR / SGPR / LDS
bytes / spills / waves per SIMD / v_pk count / vmcnt(0) inside loops from the compiled ISA; the toy kernel has none, so
its "ISA" is `# isa <field>=<n>` comment lines in kernel.py (defaults below). Runs in the worktree being checked.
"""
import re

row = {"vgpr": 96, "sgpr": 32, "lds": 0, "spill": 0, "waves": 5, "vpk": 0, "loop_vmcnt0": 0}
for field, value in re.findall(r"^# isa (\w+)=(\d+)", open("kernel.py", encoding="utf-8").read(), re.M):
    row[field] = int(value)
print("MF_RES kernel=run " + " ".join(f"{k}={v}" for k, v in row.items()))
