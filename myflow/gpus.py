"""One mf command at a time on the GPUs, and never beside somebody else's job (also one in another container: the kernel driver lists every process)."""
import fcntl, time
from pathlib import Path

KFD = Path("/sys/class/kfd/kfd")
GIB = 1 << 30


def _gpu_ids():
    """The driver's id of every GPU, in the order HIP numbers them."""
    nodes = sorted((KFD / "topology/nodes").glob("*"), key=lambda p: int(p.name)) if KFD.exists() else []
    ids = [(n / "gpu_id").read_text().strip() for n in nodes]
    return [x for x in ids if x != "0"]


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
    """with Lease(n) as l: l.gpus are n free GPUs (GPU 0 last), [None] on a machine without any."""

    def __init__(self, n, say=print, patience=3600):
        self.n, self.say, self.patience, self.ours = n, say, patience, set()

    def __enter__(self):
        if not self.n:
            self.gpus = [None]
            return self
        self.file = open("/tmp/mf-gpus.lock", "w")
        fcntl.flock(self.file, fcntl.LOCK_EX)
        every = range(len(_gpu_ids()))
        until = time.time() + self.patience
        while True:
            taken = set().union(*_users().values()) if _users() else set()
            free = [i for i in every if i not in taken]
            if len(free) >= self.n:
                self.gpus = sorted(sorted(free, reverse=True)[: self.n])
                return self
            if time.time() > until:
                raise SystemExit(f"等了 {self.patience // 60} 分钟，仍没有 {self.n} 张空闲的 GPU（被占用：{sorted(taken)}）")
            self.say(f"GPU {sorted(taken)} 有别人的任务，等它结束……"); time.sleep(30)

    def __exit__(self, *_):
        if self.n:
            self.file.close()

    def settled(self):
        """All our processes are up: whoever comes later is a stranger."""
        self.ours = set(_users()) if self.n else set()

    def queues(self):
        """The compute queues our processes hold on the fullest GPU, and how many it can run at once."""
        ids, count = _gpu_ids(), {}
        for p in self.ours:
            for q in (KFD / "proc" / p / "queues").glob("*"):
                try:
                    if (q / "type").read_text().strip() == "0":
                        g = ids.index((q / "gpuid").read_text().strip()); count[g] = count.get(g, 0) + 1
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
