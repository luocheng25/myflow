"""mf look, the inside of one case: every launch on every GPU, the calls that are slower than the others and where they lose their time, the registers of the kernels;
and of one kernel, every instruction of the waves on one CU."""
import collections, glob, json, os, re, statistics as st, subprocess, tempfile, zlib
from pathlib import Path

from .report import cells

LLVM, ROCPROF = "/opt/rocm/llvm/bin/llvm-readelf", "/opt/rocm/bin/rocprofv3"
KINDS = (("乘加", ("v_mfma",)), ("LDS", ("ds_",)), ("显存", ("buffer_", "global_", "flat_")), ("等数据", ("s_waitcnt",)), ("barrier", ("s_barrier",)), ("其他向量", ("v_",)))


def launches(got):
    """got: for every GPU {"names", "ends"}: of every call, when each launch ends, and the call."""
    names, gpus, calls = [*got[0]["names"], "（整次）"], range(len(got)), range(len(got[0]["ends"]))
    end = lambda g, i, k: got[g]["ends"][i][k]
    rows = [["每个 kernel 结束于 us", *(f"GPU {g}" for g in gpus)]] + [[n, *(f"{st.median(end(g, i, k) for i in calls):.0f}" for g in gpus)] for k, n in enumerate(names)]
    whole = [max(end(g, i, -1) for g in gpus) for i in calls]; low = sorted(whole)[len(whole) // 20]
    kinds = [("不到 5%", lambda x: x < 1.05), ("5%–15%", lambda x: 1.05 <= x < 1.15), ("15% 以上", lambda x: x >= 1.15)]
    groups = [(n, [i for i in calls if f(whole[i] / low)]) for n, f in kinds]
    took = lambda i, k: st.mean(end(g, i, k) - (end(g, i, k - 1) if k else 0) for g in gpus)
    table = [["比最快的慢", *(n for n, _ in groups)], ["占全部调用的", *(f"{len(x) / len(whole):.0%}" for _, x in groups)]]
    table += [[f"{n} 用时", *(f"{st.mean(took(i, k) for i in x):.0f}" if x else "-" for _, x in groups)] for k, n in enumerate(names[:-1])]
    out = [cells(rows), "", cells(table)]
    if slow := [i for _, x in groups[1:] for i in x] if len(got) > 1 else []:
        usual = [[st.median(end(g, i, k) for i in calls) for k in range(len(names))] for g in gpus]
        late = lambda i, k: sorted((end(g, i, k) - usual[g][k], g) for g in gpus)[-2:]  # the two GPUs that are furthest behind their own median
        k = max(range(len(names) - 1), key=lambda k: st.median(late(i, k)[1][0] - late(i, k)[0][0] for i in slow)); two = [late(i, k) for i in slow]
        out += ["", f"慢的调用里，{names[k]} 结束时最晚的卡比第二晚的多 {st.median(b[0] - a[0] for a, b in two):.0f} us；各卡当最晚的次数 {[sum(b[1] == g for _, b in two) for g in gpus]}。"
                "多几十 us、哪张卡都有：是硬件切时钟时停了一下；总是同一张：看那张卡。"]
    return "\n".join(out)


def _unescape(s):
    return re.sub(rb"\\([0-9A-Fa-f]{2}|[nt\"\\])", lambda m: {b"n": b"\n", b"t": b"\t", b'"': b'"', b"\\": b"\\"}.get(m[1]) or bytes([int(m[1], 16)]), s)


def _binaries(f):
    """The code objects in a file of FlyDSL's cache: a pickle with the compressed IR, or plain ELF."""
    d = open(f, "rb").read()
    if not f.endswith(".pkl"):
        return [d[m.start():] for m in re.finditer(rb"\x7fELF\x02\x01\x01\x40", d)]
    at = d.find(b"\x78\x9c")
    return [_unescape(m[1]) for m in re.finditer(rb'"((?:\\7F|\x7f)ELF(?:[^"\\]|\\.)*)"', zlib.decompressobj().decompress(d[at:]))] if at >= 0 else []


def registers(store, names):
    """What the compiler made of the kernels that a case launches: fewer waves fit with more registers, a spill costs in every loop."""
    rows, seen = [["kernel", "VGPR", "SGPR", "溢出 V", "溢出 S", "LDS", "栈"]], set()
    if not os.path.exists(LLVM):
        return ""
    for f in sorted((f for f in glob.glob(f"{store}/**/*", recursive=True) if f.endswith((".o", ".pkl"))), key=os.path.getmtime, reverse=True):
        for code in _binaries(f):
            with tempfile.NamedTemporaryFile(suffix=".elf") as t:
                t.write(code); t.flush(); notes = subprocess.run([LLVM, "--notes", t.name], capture_output=True, text=True).stdout
            name = (re.findall(r"\.name:\s+(\S+)\s*\n\s+\.private_segment", notes) or ["?"])[0]; g = lambda key: (re.search(rf"\.{key}:\s+(\S+)", notes) or [0, "?"])[1]
            if name in seen or not any(n and (n.startswith(name) or name.startswith(n)) for n in names):
                continue
            seen.add(name); rows.append([name, *(g(k) for k in ("vgpr_count", "sgpr_count", "vgpr_spill_count", "sgpr_spill_count", "group_segment_fixed_size", "private_segment_fixed_size"))])
    return cells(rows) if len(rows) > 1 else ""


def tracing(kernel, gpu, folder):
    """The profiler in front of a process: one launch of the kernel, once the calls follow each other."""
    return (f"{ROCPROF} --att --att-gpu-index {gpu} --att-target-cu 1 --att-shader-engine-mask 0x1 --att-buffer-size {1 << 30} --kernel-include-regex '{kernel}' --kernel-iteration-range '[30]' "
            f"-d {folder} -- ")


def traced(folder):
    """Where the waves of one CU spend their time: an instruction issues, or stalls until it can; and how busy the MFMA units are over the kernel's time."""
    found = glob.glob(f"{folder}/**/ui_*", recursive=True)
    if not found:
        return "没有抓到：--kernel 要写编译后的名字，就是上面寄存器表里的那一列（可以只写一段）"
    read = lambda f: json.loads(Path(f).read_text()); code = [x[0] for x in read(f"{found[0]}/code.json")["code"]]; waves = [read(f)["wave"] for f in glob.glob(f"{found[0]}/se*_*.json")]
    waves = [w for w in waves if len(w["instructions"]) > max(len(x["instructions"]) for x in waves) / 2]  # a wave that finds no work ends at once
    kind = lambda text: "认不出" if text.startswith(";") else next((k for k, starts in KINDS if text.startswith(starts)), "标量"); n, issue, stall, at, busy, whole = *(collections.Counter() for _ in range(4)), collections.defaultdict(list), 0
    for w in waves:
        steps = w["instructions"]; whole += steps[-1][0] - steps[0][0]
        for (t, _, waits, takes, k), (after, *_) in zip(steps, [*steps[1:], [w["end"]]]):
            n[kind(code[k])] += 1; issue[kind(code[k])] += takes - waits; stall[kind(code[k])] += waits; at[k] += after - t
            if code[k].startswith("v_mfma"):
                busy[w["simd"]].append((t + waits, 32 if "_32x32" in code[k] else 16))  # cycles that it keeps the unit
    out = [f"{os.path.basename(found[0])}：一个计算单元上的 {len(waves)} 个 wave，平均 {whole / len(waves):.0f} 拍", "", cells([["指令", "每个 wave 几条", "发出占", "等待占"], *([k, f"{n[k] / len(waves):.0f}", f"{issue[k] / whole:.1%}", f"{stall[k] / whole:.1%}"] for k in sorted(n, key=lambda k: -issue[k] - stall[k]))])]
    if busy:
        every = [x for b in busy.values() for x in b]; first, last = min(t for t, _ in every), max(t + c for t, c in every); part = [0] * 20
        for t, c in every:
            part[(t - first) * 20 // (last - first)] += c
        out += ["", f"乘加单元从第一条到最后一条乘加，忙 {sum(part) / len(busy) / (last - first):.0%}；分 20 段看（%）：{' '.join(f'{x / len(busy) * 20 / (last - first) * 100:.0f}' for x in part)}"]
    out += ["", "停得最久的指令：", cells([["指令", "第几条", "占全部时间", "平均拍数"], *([code[k][:60], str(k), f"{v / whole:.1%}", f"{v / sum(1 for w in waves for x in w['instructions'] if x[4] == k):.0f}"] for k, v in at.most_common(9) if not code[k].startswith(";"))])]
    return "\n".join(out)
