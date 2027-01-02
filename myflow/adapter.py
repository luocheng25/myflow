"""The measured side. A task's adapter.py subclasses Adapter - how to build the code under test, how to call it, what it has to do at least - and ends
with serve(ThatClass). mf runs that program once a GPU for every version of the code, with the version's tree first on PYTHONPATH, and sends it one JSON
job a line; an answer is a line that starts with "MF ". Timing, counting and comparing are done here and in mf, not in the adapter."""
import collections, ctypes, faulthandler, hashlib, json, os, resource, signal, statistics as st, sys, time, traceback

COUNTERS = (("TCC_EA0_RDREQ", "TCC_EA0_RDREQ_32B"), ("TCC_BUBBLE",),  # reads beyond L2: 128-byte ones (BUBBLE), 32-byte ones, the others 64
            ("SQ_INSTS_VALU_MFMA_MOPS_F8", "SQ_INSTS_VALU_MFMA_MOPS_F16"), ("SQ_INSTS_VALU_MFMA_MOPS_BF16", "SQ_INSTS_VALU_MFMA_MOPS_F32"))  # in 512 FLOP


class Adapter:
    sets = 1       # sets of inputs (best with weights of their own) that call(i) goes through (i % sets): random routes, seeds, ...
    cpu = False    # no GPU: calls are timed by the wall clock (examples/toy)
    exact = True   # the same inputs give the same bits every time; False where they need not (atomic sums of floats)
    rank, world, device = 0, 1, None  # with more than one GPU torch.distributed is up before setup()

    def setup(self):
        """Once: import the code under test, make the weights (random numbers), build the layer."""

    def need(self, case):
        """The least one GPU has to do for a call: {"bytes": read from HBM, every byte once, "flops": without padding, "link_us": on one link}.
        Arithmetic only: `mf start --plan` asks for it before there is any code. {}: a case that is only guarded (another model that shares the code):
        it has to stay right and must not get slower."""
        return {}

    def case(self, case):
        """Make the inputs of a case (all `sets` of them)."""
        raise NotImplementedError

    def call(self, i):
        """One call on set i % sets, its output returned. It only has to be issued: mf times it on the GPU."""
        raise NotImplementedError

    def right(self, outputs):
        """(are they right?, a few words on the largest error) for the outputs of call(0) ... call(sets - 1), against an independent reference."""
        raise NotImplementedError

    def between(self):
        """Before every call, not timed: reads 512 MB, so that the call does not find in the caches what the last one left there (in a model other layers run
        in between), then lets the GPUs start together. Written instead of read, they would slow the call down: by up to 15 % on a MI325X."""
        if self.cpu:
            return
        import torch
        if not hasattr(self, "_other"):
            self._other, self._tick = torch.zeros(1 << 27, device=self.device), torch.ones(1, device=self.device)
        self._other.sum()
        if self.world > 1:
            torch.distributed.all_reduce(self._tick)

    def hook(self, around):
        """Have every kernel launch of the code go through around(launch, name): launch() does it, its result has to be returned. Without a hook a call
        counts as one launch, and the gap has no parts outside the GEMMs."""

    def work(self):
        """[(launch, bytes read, FLOPs)] of a call where the GPU has no counters for them; None: read the counters."""
        return None

    def setting(self, text):
        """For mf scan, which starts the process with MF_SCAN=1: has the layer that is already built run with other numbers of its own (a row of its tables,
        a tile, a constant), written the way you like; "": the code's own again."""
        raise NotImplementedError("mf scan 要在 adapter.py 里写 setting(text)，见 docs/adapter.md")


class _Rank:
    """Answers mf's jobs on one GPU."""

    def __init__(self, a):
        self.a, self.watch, self.ready, self.hooked, self.hw, self.seen = a, None, False, False, None, {}

    # ---- jobs
    def need(self, case):
        return self.a.need(case)

    def setup(self):
        a = self.a
        if not a.cpu:
            import torch
            a.device = torch.device("cuda", a.rank % torch.cuda.device_count())
            torch.cuda.set_device(a.device)
            if a.world > 1:
                torch.distributed.init_process_group("nccl", init_method=f"file://{os.environ['MF_STORE']}", rank=a.rank, world_size=a.world)
        a.setup()

        def around(launch, name):
            self.hooked = True
            return self.watch(launch, name) if self.watch else launch()
        a.hook(around)

    def case(self, case, setting=None, inputs=True):
        """Inputs and the first calls, which compile; how long a call takes, and how long the CPU to issue one: it can be the slower of the two in a short case.
        setting: with which of its own numbers; without inputs only that changes."""
        if setting is not None:
            self.a.setting(setting)
        if inputs:
            self.a.case(case)
        for i in range(max(3, self.a.sets)):
            self._call(i); self._sync()
        marks = self._timed(40)[10:]
        return {"us": st.median(self._us(a, b) for a, b, _ in marks), "host": 0 if self.a.cpu else st.median(host for *_, host in marks)}

    def block(self, calls, setting=None):
        """us of every single call; the first third settles the clocks."""
        if setting is not None:
            self.a.setting(setting)
        marks = self._timed(calls)
        self._sync()
        return {"us": [round(self._us(a, b), 3) for a, b, _ in marks][calls // 3 :]}

    def check(self, against, again=0):
        """A digest of the outputs, so that two versions can be compared bit by bit; against: also whether they are right, and whether they stay the same
        in `again` more calls: a race shows only now and then. Every other round of them follows without a pause, as in a model."""
        outs, h, off = [], hashlib.sha1(), 0
        for i in range(self.a.sets):
            self.a.between(); y = self.a.call(i); outs.append(y.clone() if hasattr(y, "clone") else y)
            h.update(self._bytes(y) if hasattr(y, "clone") else repr(y).encode())
        ok, word = self.a.right(outs) if against else (True, "")
        for i in range(again if self.a.exact else 0):
            if i // self.a.sets % 2:
                self.a.between()
            y, was = self.a.call(i), outs[i % self.a.sets]
            off = off + ((y != was).any().int() if hasattr(y, "clone") else int(y != was))  # on the GPU: nothing waits
        return {"ok": bool(ok) and not int(off), "word": f"连续调用 {again} 次，{int(off)} 次输出和第一次不同（竞争？）" if int(off) else str(word), "digest": h.hexdigest()}

    def odd(self, case):
        """A case as measuring never has it: behind another size, and with every buffer at the end of its memory (fence). Checked the first time; after that
        the output has to be the same."""
        self.a.case(case); r = self.check(case not in self.seen)
        if self.a.exact and self.seen.setdefault(case, r["digest"]) != r["digest"]:
            r.update(ok=False, word="跑过别的尺寸以后，输出和之前不同：有东西从上一次调用留了下来")
        return r

    def work(self):
        """[(launch, bytes, FLOPs)] of a call: the counters are read between its launches, the GPU idle at each read. Only the process with MF_COUNTERS
        reads (they take hardware queues on every GPU); the others make the same calls and answer nothing."""
        if (own := self.a.work()) is not None:
            return own
        import torch
        self.hw = self.hw or (_Counters(self.a.device) if "MF_COUNTERS" in os.environ else _NoCounters())
        n, got = max(2, self.a.sets), []
        for names in COUNTERS:
            at, last = [0], [None]

            def seen(name):
                x = self.hw.read(len(names))
                if at[0] == len(got):
                    got.append((name, collections.Counter()))
                for k, u, v in zip(names, last[0], x):
                    got[at[0]][1][k] += (v - u) / n
                last[0], at[0] = x, at[0] + 1

            def watch(launch, name):
                out = launch(); torch.cuda.synchronize(self.a.device); seen(name)
                return out
            self._sync(); self.hw.start(names)
            try:
                for i in range(n):
                    self.a.between(); self._sync(); at[0], last[0] = 0, self.hw.read(len(names)); self._watched(watch, i)
                    if not self.hooked:
                        self._sync(); seen("call")
            finally:
                self.hw.stop()
        if isinstance(self.hw, _NoCounters):
            return None
        size = lambda x: 128 * x["TCC_BUBBLE"] + 64 * (x["TCC_EA0_RDREQ"] - x["TCC_BUBBLE"] - x["TCC_EA0_RDREQ_32B"]) + 32 * x["TCC_EA0_RDREQ_32B"]
        return [(name, size(x), 512 * sum(v for k, v in x.items() if "MFMA" in k)) for name, x in got]

    def times(self, calls):
        """[(on a side stream?, start, end)] of a call's launches, us from its start. One launch a call is timed, in turn: a pair of events costs 2-3 us."""
        home, count, pick, pair, seen = self._stream(), 1, 0, [], []

        def watch(launch, name):
            k, now[0] = now[0], now[0] + 1
            if k != pick:
                return launch()
            s = self._stream(); a = self._mark(s); out = launch(); pair[:] = [s != home, a, self._mark(s)]
            return out
        for i in range(calls):
            self.a.between(); now, pair[:] = [0], []; a = self._mark(); self._watched(watch, i)
            if not self.hooked:
                now, pair[:] = [1], [False, a, self._mark()]
            count = now[0]; seen.append((pick, a, tuple(pair))); pick = (i + 1) // self.a.sets % count
        self._sync(); at = collections.defaultdict(list)
        for k, a, p in seen[calls // 4 :]:
            at[k].append((p[0], self._us(a, p[1]), self._us(a, p[2])))
        return [(at[k][0][0], st.median(x[1] for x in at[k]), st.median(x[2] for x in at[k])) for k in range(count)]

    def look(self, calls):
        """Of every call, when each launch ends, us from the start of the call, and last the call itself."""
        marks, names = [], []

        def watch(launch, name):
            out = launch(); now.append(self._mark()); names.append(name or ""); return out
        for i in range(calls):
            names.clear(); self.a.between(); now = [self._mark()]; self._watched(watch, i); now.append(self._mark()); marks.append(now)
        self._sync()
        return {"names": names, "ends": [[round(self._us(m[0], x), 1) for x in m[1:]] for m in marks[calls // 4 :]]}

    # ---- calls and clocks
    def _call(self, i):
        self.a.between(); self.a.call(i)

    def _watched(self, watch, i):
        self.watch = watch
        try:
            self.a.call(i)
        finally:
            self.watch = None

    def _timed(self, calls):
        """[(start, end, us of the CPU to issue it)] of every call."""
        marks = []
        for i in range(calls):
            self.a.between(); a = self._mark(); t = time.perf_counter(); self.a.call(i); t = time.perf_counter() - t; marks.append((a, self._mark(), t * 1e6))
        return marks

    def _stream(self):
        if self.a.cpu:
            return 0
        import torch
        return torch.cuda.current_stream(self.a.device)

    def _mark(self, stream=None):
        if self.a.cpu:
            return time.perf_counter()
        import torch
        e = torch.cuda.Event(enable_timing=True); e.record(stream or torch.cuda.current_stream(self.a.device))
        return e

    def _us(self, a, b):
        if self.a.cpu:
            return (b - a) * 1e6
        b.synchronize()
        return a.elapsed_time(b) * 1e3

    def _sync(self):
        if not self.a.cpu:
            import torch
            torch.cuda.synchronize(self.a.device)

    def _bytes(self, t):
        import torch
        return t.detach().contiguous().view(-1).view(torch.uint8).cpu().numpy().tobytes()


class _Counters:
    """Hardware counters of this process's GPU (hwc.cpp, which mf builds and preloads)."""

    def __init__(self, device):
        import torch
        self.lib = ctypes.CDLL(os.environ["MF_COUNTERS"])
        p = torch.cuda.get_device_properties(device)
        want = p.pci_domain_id << 16 | p.pci_bus_id << 8 | p.pci_device_id << 3
        self.i = next(i for i in range(self.lib.hwc_agents()) if self.lib.hwc_bdf(i) == want)

    def start(self, names):
        assert self.lib.hwc_start(self.i, ",".join(names).encode()) == len(names), names

    def read(self, n):
        x = (ctypes.c_double * n)()
        assert self.lib.hwc_read(self.i, x) > 0
        return list(x)

    def stop(self):
        self.lib.hwc_stop(self.i)


class _NoCounters:
    start = stop = lambda self, *_: None
    read = lambda self, n: [0.0] * n


def serve(cls):
    """mf's jobs from stdin, answers to stdout, until stdin closes."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # a GPU fault's core dump takes tens of GB
    a = cls(); a.rank, a.world = int(os.environ.get("MF_RANK", 0)), int(os.environ.get("MF_WORLD", 1))
    if cache := os.environ.get("MF_CACHE"):  # compiled kernels, apart for every version and GPU: two processes must not write one entry
        os.environ["FLYDSL_RUNTIME_CACHE_DIR"] = os.path.join(cache, f"rank{a.rank}")
        os.makedirs(os.environ["FLYDSL_RUNTIME_CACHE_DIR"], exist_ok=True)
    if not a.cpu:
        if "MF_FENCE" in os.environ:
            from . import fence; fence.on()
        import torch  # noqa: F401 - seconds; all processes do it at once while mf is still starting them
    out, rank = os.fdopen(os.dup(1), "w", buffering=1), _Rank(a)
    os.dup2(2, 1)  # whatever the code prints goes to the log
    faulthandler.register(signal.SIGUSR1, all_threads=False)  # mf asks a process that hangs where it is
    for line in sys.stdin:
        job = json.loads(line); do = job.pop("do")
        try:
            out.write("MF " + json.dumps({"ok": True, "is": getattr(rank, do)(**job)}) + "\n")
        except BaseException:  # noqa: BLE001 - mf decides
            out.write("MF " + json.dumps({"ok": False, "error": traceback.format_exc()}) + "\n")
    if "MF_TRACED" in os.environ and not a.rank:
        sys.exit(0)  # the profiler writes what it has when the process ends by itself
    os._exit(0)  # no teardown: a hanging peer must not keep the GPU

