"""mf look, the inside of one case: every launch on every GPU, the calls that are slower than the others and where they lose their time, the registers of the kernels."""
import glob, os, re, statistics as st, subprocess, tempfile, zlib

from .report import cells

LLVM = "/opt/rocm/llvm/bin/llvm-readelf"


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
