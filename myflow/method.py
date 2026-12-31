"""The analysis method as plain functions: the least time a case can take, how close the code comes to it, what the gap is made of, and when a comparison
is decided. Times are us; bytes and FLOPs are those of one GPU; machine = {"tbps", "tflops"}: what peak.py measures on this machine."""
import statistics as st

SHARP = 2.35  # how sharply the two limits meet: fits a measured MI325X roofline (16-2048 FLOP/B, on 304 and on 64 CUs) to 2 % on average, 5.5 % at most
ENOUGH = {"带宽": 0.78, "两者": 0.65, "算力": 0.75}  # share of the reference good code reaches (V4-Pro's MoE layer on a MI325X, EP and TP)
PARTS = {"extra": "多做的功", "slow": "GEMM 慢", "outside": "GEMM 外", "others": "等别人"}
T95 = {2: 12.7, 3: 4.30, 4: 3.18, 5: 2.78, 6: 2.57, 7: 2.45, 8: 2.36, 9: 2.31, 10: 2.26}  # two-sided 95 % of Student's t, by the number of blocks


def attainable(ratio, machine):
    """TFLOPS of a perfect kernel that computes `ratio` FLOP per byte it reads."""
    return ((machine["tbps"] * ratio) ** -SHARP + machine["tflops"] ** -SHARP) ** (-1 / SHARP)


def full_speed(read, flops, machine):
    """us to read and compute this much, both at full speed and overlapped."""
    if not flops:
        return read / machine["tbps"] / 1e6
    return flops / (attainable(flops / read, machine) if read else machine["tflops"]) / 1e6


def reference(need, machine):
    """(us, what limits it) for the least work a case needs: {"bytes", "flops", "link_us"}. Between 0.43 and 2.3 times the corner of the roofline neither
    limit alone is a fair measure: both share one power budget."""
    read, flops, link = need.get("bytes", 0), need.get("flops", 0), need.get("link_us", 0)
    us, corner = full_speed(read, flops, machine), machine["tflops"] / machine["tbps"]
    if link > us:
        return link, "带宽"
    return us, "算力" if not read or flops / read > 2.3 * corner else "带宽" if flops / read < 0.43 * corner else "两者"


def gap(call, own, need, work, times, machine):
    """What a call takes beyond its reference, in parts that add up.
    call   us of the slowest GPU; own: of a GPU on average
    work   [(launch, bytes read, FLOPs)] of a call, averaged over the GPUs
    times  for each GPU [(on a side stream?, start, end)] of the same launches
      extra    the bytes really read and the FLOPs really run by the GEMMs, at full speed, - the reference: repeated reads, padding
      slow     the main GEMMs (all on the main stream, on a side stream those with a quarter of the work) take longer than the work done meanwhile at
               full speed
      outside  launches without FLOPs - the GEMM work a side stream does meanwhile
      others   waiting: for the slowest GPU, and what a launch without FLOPs takes longer than on the fastest GPU"""
    ref, limit = reference(need, machine)
    full = [full_speed(b, f, machine) if f else 0.0 for _, b, f in work]
    side, n, gpus = [t[0] for t in times[0]], range(len(work)), range(len(times))
    took = lambda g, k: times[g][k][2] - times[g][k][1]
    main = [k for k in n if full[k] and (not side[k] or full[k] > sum(full) / 4)]
    at = [_union([times[g][k][1:] for k in main]) for g in gpus]  # when a main GEMM runs; they may overlap
    busy = st.mean(sum(z - a for a, z in x) for x in at)

    def meanwhile(g, k):  # the share of side launch k that runs beside the main GEMMs
        (_, a, z) = times[g][k]
        return min(1, sum(max(0, min(z, y) - max(a, x)) for x, y in at[g]) / max(z - a, 1e-9))
    beside = sum(full[k] * st.mean(meanwhile(g, k) for g in gpus) for k in n if full[k] and k not in main)
    rest = sum(full) - sum(full[k] for k in main) - beside
    late = sum(st.mean(took(g, k) for g in gpus) - min(took(g, k) for g in gpus) for k in n if not full[k] and not side[k])
    parts = {"extra": sum(full) - ref, "slow": busy - sum(full[k] for k in main) - beside, "outside": own - busy - rest - late, "others": call - own + late}
    if not any(full):  # no GEMM: the reads are the work
        real = full_speed(sum(b for _, b, _ in work), 0, machine)
        parts = {"extra": real - ref, "slow": own - real - late, "outside": 0.0, "others": call - own + late}
    read = sum(b for _, b, f in work if f or not any(full))
    return {"call": call, "ref": ref, "limit": limit, "reached": ref / call, "parts": parts,
            "bytes": read / need["bytes"] if need.get("bytes") else 0.0, "flops": sum(f for *_, f in work) / need["flops"] if need.get("flops") else 0.0}


def _union(spans):
    out = []
    for a, z in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], z)
        else:
            out.append([a, z])
    return out


def verdict(diffs, base, ship=False, last=False, line=0.01):
    """Whether a comparison is decided. diffs: us of the new version - the old one, block by block; base: us of the old one.
    "快": at least the line, and surely more than half of it. "慢": more than half the line, surely. "平": surely less than the line - exploring, only a gain has to be
    ruled out; before a commit (ship) a loss as well. None: not decided yet; blocks that scatter by more than 1 % (a GPU between two clock states) are not
    before the last one.
    Replayed on 700 comparisons of one long session this takes 55 % of their blocks; 9 verdicts change, none of 166 losses is missed."""
    if len(diffs) < 3:
        return None
    mean, sd = st.mean(diffs), st.stdev(diffs)
    if sd > 0.01 * base and not last:
        return None
    half = T95.get(len(diffs), 2.2) * sd / len(diffs) ** 0.5
    if mean < -line * base and mean + half < -line * base / 2:
        return "快"
    if mean > line * base / 2 and mean - half > 0:
        return "慢"
    return "平" if mean - half > -line * base and (not ship or mean + half < line * base) else None
