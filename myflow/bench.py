"""Runs versions of the code against each other. Every version has its own processes, one a GPU; all versions are up at once and get their work in turn.
No version can change another one. Two versions never run at the same time: kernels that wait for other GPUs would lock each other out. Every start of the
processes has its own luck with memory and queues: two copies of the same code differ by 1-2 %, now and then by 5 % where a call takes about a millisecond,
however small the error within a start is."""
import json, os, queue, random, shutil, signal, statistics as st, subprocess, tempfile, threading, time
from pathlib import Path

from . import method

HOME = Path(__file__).resolve().parent.parent
BLOCK_S = 0.6  # one block of sustained calls; the memory clock needs 0.3-0.5 s to settle, the first third of a block is dropped
MOST = 8       # blocks of a comparison that stays undecided


class Failure(Exception):
    """A version crashed, hung or gave a wrong answer; the text says where."""


class Version:
    """The processes of one version of the code: `tree` first on PYTHONPATH, MF_ARM = its arm (none for the old version); under: a profiler that the first
    process runs under; env: more variables for them."""

    def __init__(self, name, tree, task, gpus, counters, arm="", under="", **env):
        self.name, self.task, self.log, self.dead, self.up = name, task, Path(task.logs) / f"{name}.log", "", False
        self.world, self.lines, self.procs = len(gpus), queue.Queue(), []
        self.store = tempfile.mktemp(prefix="mf-", suffix=".store")  # where the processes find each other: a port could be taken before they get it
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MF_WORLD": str(self.world), "MF_STORE": self.store, "MF_CACHE": str(Path(task.state) / f"cache{task.place}" / name), "MF_ARM": arm, **env}
        if not arm:
            del env["MF_ARM"]
        first = f". {task.env} >/dev/null && " if task.env else ""
        after = f"export PYTHONPATH={tree}:{HOME}:$PYTHONPATH HIP_VISIBLE_DEVICES={','.join(map(str, gpus))} && " if gpus[0] is not None else f"export PYTHONPATH={tree}:{HOME}:$PYTHONPATH && "
        count = f"export MF_COUNTERS={counters} LD_PRELOAD={counters}:$LD_PRELOAD && " if counters else ""  # on one GPU: they all do the same work
        log = open(self.log, "ab")
        for rank in range(self.world):
            p = subprocess.Popen(["bash", "-c", f"{first}{after}{'' if rank else count}exec {'' if rank else under}{task.python} {task.adapter}"], cwd=tree, env={**env, "MF_RANK": str(rank)}, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
            threading.Thread(target=self._read, args=(rank, p), daemon=True).start()
            self.procs.append(p)
        log.close()

    def _read(self, rank, p):
        for line in p.stdout:
            if line.startswith("MF "):
                self.lines.put((rank, json.loads(line[3:])))
        self.lines.put((rank, None))

    def start(self):
        """Builds the layer. One version after the other: built at the same time, two copies of the same code differ by up to 1.5 %."""
        if not self.up:
            self.up = True; self.ask("setup")
        return True

    def ask(self, do, **kw):
        """Every GPU's answer to a job. A GPU that fails, or a job three times as slow as ever before, ends the version at once."""
        limit, began, got, wrong = self.task.limit(do), time.time(), {}, {}
        for p in self.procs:
            try:
                p.stdin.write(json.dumps({"do": do, **kw}) + "\n"); p.stdin.flush()
            except OSError:
                pass  # it is gone: its end of the pipe says so
        while len(got) + len(wrong) < self.world:
            left = began + limit - time.time()
            if wrong:
                left = min(left, 3)  # the others may be waiting for the one that failed
            try:
                rank, x = self.lines.get(timeout=max(0.01, left))
            except queue.Empty:
                break
            if x is None or not x["ok"]:
                wrong[rank] = "进程退出" if x is None else x["error"]
            else:
                got[rank] = x["is"]
        if len(got) < self.world:
            if not wrong:  # a hang: every process writes to the log where it is
                for p in self.procs:
                    p.send_signal(signal.SIGUSR1); time.sleep(0.2)  # one after the other: they share the log
            self.close(now=True)
            why = "\n".join(f"GPU {r}: {t.strip().splitlines()[-1]}\n{t.strip()[-1500:]}" for r, t in sorted(wrong.items())[:1]) or f"{do} 超过 {limit:.0f} 秒没有回答（卡死，或者比以往慢 3 倍以上）"
            self.dead = f"{self.name} 在 {' '.join(filter(None, (do, kw.get('case'), kw.get('setting'))))} 失败：{why}\n日志 {self.log} 的末尾：\n{self.tail()}"
            raise Failure(self.dead)
        self.task.took(do, time.time() - began)
        return [got[r] for r in range(self.world)]

    def tail(self, lines=12):
        text = self.log.read_text(errors="replace").splitlines() if self.log.exists() else []
        return "\n".join(x[:300] for x in [*[x for x in text[:-lines] if "Memory Fault Error" in x][:1], *text[-lines:]])

    def close(self, now=False, patience=20):
        for p in self.procs:
            if not now:
                try:
                    p.stdin.close()
                except OSError:
                    pass
        for p in self.procs:
            try:
                p.wait(0 if now else patience)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
        Path(self.store).unlink(missing_ok=True)


def share_kernels(task, names):
    """Gives versions that are about to start the kernels compiled for the old and the new one (as links): only what differs is compiled again. Every version
    has its own store, so that no two processes write into one; the stores of other names go."""
    def link(a, b):
        if not os.path.exists(b) and not a.endswith(".lock") and time.time() - os.stat(a).st_mtime > 60:  # another command may just be writing it
            os.link(a, b)
    stores = task.state / f"cache{task.place}"
    for name in names:
        for other in (x / n for x in (stores, *task.state.glob("cache*")) for n in ("old", "new")):
            if other != stores / name and other.exists():
                shutil.copytree(other, stores / name, dirs_exist_ok=True, copy_function=link)
    for x in stores.iterdir():
        if x.name not in ("old", "new", *names):
            shutil.rmtree(x)


def compare(task, lease, versions, cases, *, right=(), split=(), ship=False, steady=0.5, say=print):
    """Measures versions[0], the old version, against the others on every case: {case: {"need", "us", "arms": {name: {...}}, "gap"}}.
    right: names whose outputs are checked, over `steady` seconds of calls; split: names whose gap is taken apart; ship: a loss has to be ruled out too.
    say(case, result) after a case."""
    old, out = versions[0], {}
    for v in versions:
        _try(v, old, v.start)
    for case in cases:
        live, us, worst, load = [v for v in versions if not v.dead], {}, {}, {}
        need = old.ask("need", case=case)[0]
        first = {v: r for v in live if (r := _try(v, old, lambda: v.ask("case", case=case)))}
        # the CPU's time of a busy GPU: some may have no part in the case, and the slowest one jumps
        rough, host = {v: r[0]["us"] for v, r in first.items()}, {v: sorted(x["host"] for x in r)[(3 * len(r) - 1) // 4] for v, r in first.items()}
        if versions[1:] and set(rough) == {old}:  # all the new ones have failed: the other cases would tell nothing
            out[case] = {"need": need, "us": rough[old], "arms": {v.name: {"verdict": "失败", "why": v.dead} for v in versions[1:]}, "gap": {}}; say(case, out[case])
            break
        lease.settled(); held, most = lease.queues()  # queues come with the first launches
        task.saved["queues"] = max(task.saved.get("queues", 0), -(-held // len(live)))
        if held > most:
            raise Failure(f"{len(live)} 个版本同时在，每张卡要 {held} 个硬件队列，最多 {most} 个；超了就分时轮转，慢几十倍，测出的数没有意义。一次少比几个")
        calls = int(min(1500, max(40, BLOCK_S * 1e6 / rough[old])))

        def block(v):
            while True:
                began = time.time(); r = v.ask("block", calls=calls); ended = time.time()
                if not lease.strangers():
                    break
            slowest = [max(x) for x in zip(*(q["us"] for q in r))]
            us.setdefault(v, []).append(st.median(slowest))
            worst[v] = max(slowest + [worst.get(v, 0)]); load.setdefault(v, []).append(lease.meter.mean(began, ended) if rough[old] >= 1000 else {})
        block(old); [x.clear() for x in (us, worst, load)]  # settles the clocks; no power below a millisecond: it would be that of emptying the caches
        again = int(min(20000, steady * 1e6 / rough[old]))
        said, left = {}, [v for v in rough if v is not old]
        for k in range(MOST if left else 2):
            for v in random.Random(f"{case}{k}").sample([old, *left], len(left) + 1):
                if _try(v, old, lambda: block(v) or True) is None and v in left:
                    left.remove(v)
            left = [v for v in left if not v.dead]
            for v in list(left):
                if w := method.verdict([a - b for a, b in zip(us[v], us[old])], us[old][0], ship, last=k == MOST - 1):
                    said[v] = w; left.remove(v)
            if versions[1:] and not left:
                break
        res = out[case] = {"need": need, "us": st.mean(us[old]), "worst": worst[old], "host": host[old], "arms": {}, "gap": {}}
        ref = old.ask("check", against=old.name in right, again=again if old.name in right else 0) if old.name in right or any(v.name in right for v in rough) else None
        if old.name in right:
            res["right"], res["word"] = judged(ref)
        for v in versions[1:]:
            if v.dead or v not in us or len(us[v]) < 2:
                res["arms"][v.name] = {"verdict": "失败", "why": v.dead or "没有测到"}
                continue
            d = [a - b for a, b in zip(us[v], us[old])]
            x = res["arms"][v.name] = {"diff": st.mean(d), "sem": st.stdev(d) / len(d) ** 0.5, "blocks": len(d), "verdict": said.get(v, "看不清"), "worst": worst[v], "host": host[v]}
            if v.name in right and (c := _try(v, old, lambda: v.ask("check", against=True, again=again))):
                (x["right"], x["word"]), x["same"] = judged(c), [q["digest"] for q in c] == [q["digest"] for q in ref]
        for v in [v for v in versions if v.name in split and not v.dead and v in us and need]:
            call = res["us"] + res["arms"].get(v.name, {}).get("diff", 0.0)
            work = [w for w in _try(v, old, lambda: v.ask("work")) or () if w]
            times = work and _try(v, old, lambda: v.ask("times", calls=int(min(1500, max(200, 1e6 / rough[old])))))
            if times:
                did = [(work[0][k][0], *(st.mean(w[k][q] for w in work) for q in (1, 2))) for k in range(len(work[0]))]
                res["gap"][v.name] = {**method.gap(call, need, did, times, task.machine), **_mean(load[v])}
                res.setdefault("launches", {})[v.name] = [(n, *(st.mean(t[k][q] for t in times) for q in (1, 2)), b, f, bool(times[0][k][0])) for k, (n, b, f) in enumerate(did)]
        say(case, res)
    return out


def scan(make, lease, settings, cases, say):
    """One version under several numbers of its own, switched while it runs: no start of processes between them, neither its time nor its luck. make(): a new
    version, also after a setting that ended the last one. say(case, {setting: us, None when it failed}) after a case; "" is the code's own."""
    v, bad = make(), set()  # a start of the processes for every failure: a setting gets one
    try:
        for case in cases:
            us, rough = {}, None
            for s in ("", *(s for s in settings if s not in bad)):
                try:
                    fresh = v.dead
                    if fresh:
                        v = make()
                    v.start()
                    if fresh and s:
                        v.ask("case", case=case, setting="")
                    r = v.ask("case", case=case, setting=s, inputs=s == ""); rough, us[s] = rough or r[0]["us"], []
                except Failure as e:
                    if s == "":
                        raise
                    bad.add(s); print(f"  {s} 在 {case} 上失败，后面不再试：{str(e).splitlines()[0][:200]}", flush=True)
            if v.dead:
                v = make(); v.start(); v.ask("case", case=case, setting="")
            lease.settled(); calls = int(min(1000, max(30, 0.4e6 / rough)))
            for k in range(8):
                if k >= 3 and all(max(x) - min(x) < 0.02 * min(x) for x in us.values()):
                    break  # something that slows the machine down for some seconds can cover most of three rounds
                for s in random.Random(f"{case}{k}").sample(list(us), len(us)):
                    while True:
                        r = v.ask("block", calls=calls, setting=s)
                        if not lease.strangers():
                            break
                    us[s].append(st.median(max(x) for x in zip(*(q["us"] for q in r))))
            say(case, {s: st.median(us[s]) if s in us else None for s in ("", *settings)})
    finally:
        v.close()


def _mean(rows):
    rows = [r for r in rows if r]
    return {k: round(st.mean(r[k] for r in rows)) for k in rows[0]} if rows else {}


def judged(answers):
    """(right on every GPU?, the words of a GPU where it is not, else of the first)."""
    bad = [(g, x) for g, x in enumerate(answers) if not x["ok"]]
    return not bad, f"GPU {bad[0][0]}：{bad[0][1]['word']}" if bad else answers[0]["word"]


def _try(v, old, job):
    """job(), or None when it fails for a version that is only being tried; without the old one there is nothing to compare."""
    if v.dead:
        return None
    try:
        return job()
    except Failure:
        if v is old:
            raise
        return None
