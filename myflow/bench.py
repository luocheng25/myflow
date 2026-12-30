"""Runs versions of the code against each other. Every version has its own processes, one a GPU; all versions are up at once and get their work in turn.
No version can change another one. Two versions never run at the same time: kernels that wait for other GPUs would lock each other out. Every start of the
processes has its own luck with memory and queues: two copies of the same code differ by 0.1-0.3 % where a call takes a millisecond or more, by up to
0.6 % where it is shorter, however small the error within a run is."""
import json, os, queue, random, shutil, signal, socket, statistics as st, subprocess, threading, time
from pathlib import Path

from . import method

HOME = Path(__file__).resolve().parent.parent
BLOCK_S = 0.6  # one block of sustained calls; the memory clock needs 0.3-0.5 s to settle, the first third of a block is dropped
MOST = 8       # blocks of a comparison that stays undecided


class Failure(Exception):
    """A version crashed, hung or gave a wrong answer; the text says where."""


class Version:
    """The processes of one version of the code: `tree` first on PYTHONPATH, MF_ARM = its arm (none for the old version)."""

    def __init__(self, name, tree, task, run_dir, gpus, counters, arm=""):
        self.name, self.task, self.log, self.dead, self.up = name, task, Path(run_dir) / f"{name}.log", "", False
        self.world, self.lines, self.procs = len(gpus), queue.Queue(), []
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        env = {**os.environ, "MF_WORLD": str(self.world), "MF_PORT": str(port), "MF_CACHE": str(Path(task.state) / "cache" / name), "MF_ARM": arm}
        if not arm:
            del env["MF_ARM"]
        first = f". {task.env} >/dev/null && " if task.env else ""
        after = f"export PYTHONPATH={tree}:{HOME}:$PYTHONPATH HIP_VISIBLE_DEVICES={','.join(map(str, gpus))} && " if gpus[0] is not None else f"export PYTHONPATH={tree}:{HOME}:$PYTHONPATH && "
        count = f"export MF_COUNTERS={counters} LD_PRELOAD={counters}:$LD_PRELOAD && " if counters else ""  # on one GPU: they all do the same work
        log = open(self.log, "ab")
        for rank in range(self.world):
            p = subprocess.Popen(["bash", "-c", f"{first}{after}{'' if rank else count}exec {task.python} {task.adapter}"], cwd=tree, env={**env, "MF_RANK": str(rank)}, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
            threading.Thread(target=self._read, args=(rank, p), daemon=True).start()
            self.procs.append(p)
        log.close()

    def _read(self, rank, p):
        for line in p.stdout:
            if line.startswith("MF "):
                self.lines.put((rank, json.loads(line[3:])))
        self.lines.put((rank, None))

    def ask(self, do, **kw):
        self.post(do, **kw)
        return self.answers()

    def post(self, do, **kw):
        self.job, self.began = (do, kw), time.time()
        for p in self.procs:
            try:
                p.stdin.write(json.dumps({"do": do, **kw}) + "\n"); p.stdin.flush()
            except OSError:
                pass  # it is gone: answers() finds out

    def answers(self):
        """Every GPU's answer to the job. A GPU that fails, or a job three times as slow as ever before, ends the version at once."""
        (do, kw), began, got, wrong = self.job, self.began, {}, {}
        limit = self.task.limit(do)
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
            self.close(now=True)
            why = "\n".join(f"GPU {r}: {t.strip()[-1500:]}" for r, t in sorted(wrong.items())[:1]) or f"{do} 超过 {limit:.0f} 秒没有回答（卡死，或者比以往慢 3 倍以上）"
            self.dead = f"{self.name} 在 {do} {kw.get('case', '')} 失败：{why}\n日志 {self.log} 的末尾：\n{self.tail()}"
            raise Failure(self.dead)
        self.task.took(do, time.time() - began)
        return [got[r] for r in range(self.world)]

    def tail(self, lines=12):
        text = self.log.read_text(errors="replace").splitlines() if self.log.exists() else []
        return "\n".join(x[:300] for x in text[-lines:])

    def close(self, now=False):
        for p in self.procs:
            if not now:
                try:
                    p.stdin.close()
                except OSError:
                    pass
        for p in self.procs:
            try:
                p.wait(0 if now else 20)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()


def share_kernels(task, names):
    """Kernels already compiled for the old and the new version, for versions about to start: only what differs is compiled again. Every version keeps its
    own store, so that no two processes write into one."""
    stores = task.state / "cache"
    for name in names:
        for other in ("old", "new"):
            if other != name and (stores / other).exists():
                shutil.copytree(stores / other, stores / name, dirs_exist_ok=True)


def compare(task, lease, versions, cases, *, right=(), split=(), ship=False, say=print):
    """Measures versions[0], the old version, against the others on every case: {case: {"need", "us", "arms": {name: {...}}, "gap"}}.
    right: names whose outputs are checked; split: names whose gap is taken apart; ship: a loss has to be ruled out too. say(case, result) after a case."""
    old, out = versions[0], {}
    for v in versions:  # one after the other: built at the same time, two copies of the same code differ by up to 1.5 %, else by 0.6 %
        if not v.up:
            v.up = True; _try(v, old, lambda: v.ask("setup"))
    for case in cases:
        live, us, own = [v for v in versions if not v.dead], {}, {}
        need = old.ask("need", case=case)[0]
        rough = {v: r[0]["us"] for v in live if (r := _try(v, old, lambda: v.ask("case", case=case)))}
        if versions[1:] and set(rough) == {old}:  # all the new ones have failed: the other cases would tell nothing
            out[case] = {"need": need, "us": rough[old], "arms": {v.name: {"verdict": "失败", "why": v.dead} for v in versions[1:]}, "gap": {}}; say(case, out[case])
            break
        lease.settled(); held, most = lease.queues()  # queues come with the first launches
        task.saved["queues"] = max(task.saved.get("queues", 0), -(-held // len(live)))
        if held > most:
            raise Failure(f"{len(live)} 个版本同时在，每张卡要 {held} 个硬件队列，最多 {most} 个；超了就分时轮转，慢几十倍，测出的数没有意义。一次少比几个")
        repeat = max(1, -(-100 // max(1, int(rough[old]))))
        calls = int(min(1500, max(40, BLOCK_S * 1e6 / rough[old] / repeat)))

        def block(v):
            while True:
                r = v.ask("block", calls=calls, repeat=repeat)
                if not lease.strangers():
                    break
            slowest = [max(x) for x in zip(*(q["us"] for q in r))]
            us.setdefault(v, []).append(st.median(slowest)); own.setdefault(v, []).append(st.mean(st.median(q["us"]) for q in r))
        block(old); us.clear(); own.clear()  # settles the clocks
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
        res = out[case] = {"need": need, "us": st.mean(us[old]), "arms": {}, "gap": {}}
        ref = old.ask("check", against=old.name in right) if old.name in right or any(v.name in right for v in rough) else None
        if old.name in right:
            res["right"] = all(x["ok"] for x in ref); res["word"] = ref[0]["word"]
        for v in versions[1:]:
            if v.dead or v not in us or len(us[v]) < 2:
                res["arms"][v.name] = {"verdict": "失败", "why": v.dead or "没有测到"}
                continue
            d = [a - b for a, b in zip(us[v], us[old])]
            x = res["arms"][v.name] = {"diff": st.mean(d), "sem": st.stdev(d) / len(d) ** 0.5, "blocks": len(d), "verdict": said.get(v, "看不清")}
            if v.name in right and (c := _try(v, old, lambda: v.ask("check", against=True))):
                x["right"], x["word"], x["same"] = all(q["ok"] for q in c), c[0]["word"], [q["digest"] for q in c] == [q["digest"] for q in ref]
        for v in [v for v in versions if v.name in split and not v.dead and v in us]:
            call = res["us"] + res["arms"].get(v.name, {}).get("diff", 0.0)
            work = [w for w in _try(v, old, lambda: v.ask("work")) or () if w]
            times = work and _try(v, old, lambda: v.ask("times", calls=int(min(1500, max(200, 1e6 / rough[old])))))
            if times:
                mean = [(work[0][k][0], *(st.mean(w[k][q] for w in work) for q in (1, 2))) for k in range(len(work[0]))]
                res["gap"][v.name] = {**method.gap(call, call - st.mean(us[v]) + st.mean(own[v]), need, mean, times, task.machine), "launches": len(mean)}
        say(case, res)
    return out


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
