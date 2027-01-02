"""One mf command at a time on a GPU, and never beside somebody else's job (also one in another container: the kernel driver lists every process)."""
import fcntl, os, statistics as st, threading, time
from pathlib import Path

KFD = Path("/sys/class/kfd/kfd")
GIB = 1 << 30
LOCK = "/tmp/mf-gpu"


def _gpu_ids():
    """The driver's id of every GPU, in the order HIP numbers them."""
    nodes = sorted((KFD / "topology/nodes").glob("*"), key=lambda p: int(p.name)) if KFD.exists() else []
    ids = [(n / "gpu_id").read_text().strip() for n in nodes]
    return [x for x in ids if x != "0"]


def groups(n):
    """How many measurements of n GPUs fit on this machine at once; one on a machine without GPUs (MF_GROUPS: for the tests)."""
    return len(_gpu_ids()) // n if n else int(os.environ.get("MF_GROUPS", 1))


class Meter:
    """Power and clocks of GPUs, from the driver's files every 20 ms: mean(from, to) = {"W", "cap", "GPU MHz", "HBM MHz"}, {} where there are none."""

    def __init__(self, gpus):
        self.files, self.rows, self.on = [], [], True
        nodes = [n for n in sorted((KFD / "topology/nodes").glob("*"), key=lambda p: int(p.name)) if (n / "gpu_id").read_text().strip() != "0"] if gpus[0] is not None else []
        for g in gpus if nodes else ():
            at = dict(x.split() for x in (nodes[g] / "properties").read_text().splitlines()); where = int(at["location_id"])
            self.files += Path(f"/sys/bus/pci/devices/{int(at.get('domain', 0)):04x}:{where >> 8 & 255:02x}:{where >> 3 & 31:02x}.{where & 7}/hwmon").glob("hwmon*")
        if self.files:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        def one(d, *names):
            for n in names:
                try:
                    return int((d / n).read_text()) / 1e6
                except (OSError, ValueError):
                    continue
            return 0.0
        while self.on:
            self.rows.append((time.time(), *(st.mean(one(d, *n) for d in self.files) for n in (("power1_average", "power1_input"), ("power1_cap",), ("freq1_input",), ("freq2_input",)))))
            time.sleep(0.02)

    def mean(self, start, end):
        x = [r[1:] for r in self.rows if start + (end - start) / 3 <= r[0] <= end]  # the first third settles
        return dict(zip(("W", "cap", "GPU MHz", "HBM MHz"), (round(st.mean(c)) for c in zip(*x)))) if x else {}


def _limit():
    """Compute queues a GPU runs at once. With more than that it switches between them, and everything is many times slower."""
    for n in (KFD / "topology/nodes").glob("*/properties"):
        for line in n.read_text().splitlines():
            if line.startswith("num_cp_queues ") and not line.endswith(" 0"):
                return int(line.split()[1])
    return 24


def _users():
    """{process: GPUs on which it holds more than 1 GiB}, of the processes with queues."""
    ids, out = _gpu_ids(), {}
    for p in (KFD / "proc").glob("*"):
        try:
            if any((p / "queues").iterdir()):
                out[p.name] = {i for i, g in enumerate(ids) if int((p / f"vram_{g}").read_text() or 0) > GIB}
        except (OSError, ValueError):
            continue
    return out


class Lease:
    """with Lease(n) as l: l.gpus are n free GPUs (GPU 0 last), [None] on a machine without any; parts=k: up to k times n, as many as are free. Every GPU has a
    lock of its own: two commands that need half of the GPUs each run side by side."""

    def __init__(self, n, say=print, patience=3600, parts=1):
        self.n, self.say, self.patience, self.parts, self.ours, self.held = n, say, patience, parts, set(), {}

    def __enter__(self):
        until, told = time.time() + self.patience, False
        while len(self.held) < self.n:
            with open(f"{LOCK}s.lock", "w") as turn:  # one chooses at a time
                fcntl.flock(turn, fcntl.LOCK_EX); used = set().union(*_users().values()); self._take(used)
            if len(self.held) < self.n:
                busy = sorted(set(range(len(_gpu_ids()))) - set(self.held)); self._drop()
                if time.time() > until:
                    raise SystemExit(f"等了 {self.patience // 60} 分钟，仍没有 {self.n} 张空闲的 GPU（被占用：{busy}）")
                if not told:
                    told = True; self.say(f"GPU {busy} 有任务在跑，等它结束……", flush=True)
                time.sleep(3)
        self.gpus = sorted(self.held) or [None]; self.meter = Meter(self.gpus)
        return self

    def split(self):
        """The same GPUs as leases of n each, from the last GPU down; each is given back on its own, what is left over at once."""
        cards, out = sorted(self.held, reverse=True), []
        for k in range(len(cards) // self.n if self.n else min(self.parts, groups(0))):
            out.append(Lease(self.n, self.say)); out[-1].held = {g: self.held.pop(g) for g in cards[k * self.n : (k + 1) * self.n]}
        self._drop(); self.meter.on = False
        return out

    def _take(self, used):
        for g in reversed(range(len(_gpu_ids()))):
            if g not in used and len(self.held) < self.n * self.parts:
                f = open(f"{LOCK}{g}.lock", "w")
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); self.held[g] = f
                except BlockingIOError:
                    f.close()

    def _drop(self):
        for f in self.held.values():
            f.close()
        self.held = {}

    def __exit__(self, *_):
        self.meter.on = False; self._drop()

    def settled(self):
        """All our processes are up: whoever comes later is a stranger."""
        self.ours = set(_users()) if self.n else set()

    def queues(self):
        """The compute queues our processes hold on the fullest GPU, and how many it can run at once."""
        ids, count = _gpu_ids(), {}
        for p in self.ours:
            for q in (KFD / "proc" / p / "queues").glob("*"):
                try:
                    if (q / "type").read_text().strip() == "0" and (g := ids.index((q / "gpuid").read_text().strip())) in self.gpus:
                        count[g] = count.get(g, 0) + 1
                except (OSError, ValueError):
                    continue
        return max(count.values(), default=0), _limit()

    def strangers(self):
        """Did somebody else's job run on our GPUs just now? Then waits until it is gone; the block has to be measured again."""
        if not self.n:
            return False
        new = lambda: {p for p, g in _users().items() if p not in self.ours and g & set(self.gpus)}
        if not new():
            return False
        self.say(f"别人的任务上了我们的 GPU，这一块作废，等它结束……")
        while new():
            time.sleep(10)
        return True
