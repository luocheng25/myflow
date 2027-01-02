"""mf: start (where are we), run (is this change better, or: what is this part worth), scan (which of the numbers it has is best where), ship (commit what run has measured), final (every case against the first
baseline), line (one more direction at the same time), status, note (for whoever reads on), keep (who goes on when the chat falls silent)."""
import argparse, contextlib, copy, fcntl, functools, json, os, random, re, signal, subprocess, sys, threading, time
from pathlib import Path

from . import bench, inside, keep, method, report
from .gpus import Lease, groups
from .repo import RepoError, changed, git, move, outside, snapshot, tree_at, undefined

CARD_LINES = 20
LINES = 4  # of work at the same time, and groups of GPUs for one command: more than that nobody can follow
SAID = {"plan": "优化方向：从差距得出，每条针对哪一项、依据、估多少、改多大，按顺序", "ask": "要用户定的事：建议、依据、代价", "tell": "不用他定、但该知道的：换了做法、有取舍、意外", "idea": "他提的新思路，用他的原话", "settled": "他定了什么",
        "result": "结论：每个方向做成了没有、差距还剩什么、下一步"}
TESTS = float(os.environ.get("MF_TESTS", 3600))  # s that the repository's own tests may take
MOVED = 0.02  # a change worth a line in a card: less than this can be the luck of a start
SLOWER = lambda us: 0.01 if us >= 1000 else 0.02  # of a call: a case that loses this much on average over the starts of the processes stops a commit
FIELDS = {"goal": None, "repo": None, "cases": None, "scope": None, "adapter": "adapter.py", "python": "python3", "env": "", "gpus": 1, "dtype": "fp8", "avoid": "",
          "show": [], "target": "enough", "tests": "", "push": "", "machine": {}}


class Stop(Exception):
    """mf refuses, or cannot go on; the text says what to do."""


class Task:
    """task.json, and in .mf next to it: state.json, log.jsonl, runs/ (logs), trees/ (the versions), cache/ (compiled kernels); trees2/, cache2/ for a second
    command, or a second group of GPUs, at the same time. line2/, line3/, ...: the working trees of the other lines of work; the first line is the repository
    itself. All commits go one on top of the other on its branch."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve(); path = self.folder / "task.json"
        if not path.exists():
            raise Stop(f"{self.folder} 里没有 task.json。照 {bench.HOME}/examples/toy 写 task.json 和 adapter.py（说明在 docs/adapter.md）")
        d = json.loads(path.read_text())
        if wrong := (set(d) - set(FIELDS)) | {k for k, v in FIELDS.items() if v is None and k not in d}:
            raise Stop(f"task.json 的字段不对：{'、'.join(sorted(wrong))}。必填 goal repo cases scope，可选 {'、'.join(k for k, v in FIELDS.items() if v is not None)}")
        for k, v in FIELDS.items():
            setattr(self, k, d.get(k, v))
        self.line, self.main = 1, str((self.folder / self.repo).resolve()); self.repo = self.main; self.adapter = str((self.folder / self.adapter).resolve()); self.env = self.env and str((self.folder / self.env).resolve())
        self.state = self.folder / ".mf"
        (self.state / "runs").mkdir(parents=True, exist_ok=True); self.place = ""
        self.saved = json.loads(self._file("state.json").read_text()) if self._file("state.json").exists() else {}
        self.machine, self.added, self.clock = self.machine or self.saved.get("machine", {}), False, {}

    def _file(self, name):
        return self.state / name

    def save(self, **kw):
        """What this command has found out; the rest stays as another command may have saved it meanwhile."""
        with open(self._file("state.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX); f, mine = self._file("state.json"), self.saved; now = json.loads(f.read_text()) if f.exists() else {}
            took = {k: max(d.get("took", {}).get(k, 0) for d in (now, mine)) for k in {**now.get("took", {}), **mine.get("took", {})}}
            self.saved = {**now, "took": took, "queues": max(now.get("queues", 0), mine.get("queues", 0)), **kw}
            new = f.with_suffix(f".{os.getpid()}"); new.write_text(json.dumps(self.saved, ensure_ascii=False, indent=1)); new.replace(f)

    @contextlib.contextmanager
    def at_work(self):
        """A place for the versions that nobody else of this task uses."""
        for self.place in ("", *map(str, range(2, 17))):
            with open(self._file(f"place{self.place}.lock"), "w") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                for d in ("trees", "cache"):
                    (self.state / f"{d}{self.place}").mkdir(exist_ok=True)
                yield
                return

    @contextlib.contextmanager
    def committing(self):
        """No other line commits meanwhile; what the last one has saved is read."""
        with open(self._file("ship.lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX); self.save()
            yield

    def lines(self):
        """{number of a line of work: its working tree}."""
        return {1: self.main, **{k: str(d) for k in range(2, LINES + 1) if (d := self.folder / f"line{k}").exists()}}

    def on(self, line):
        """From now on this line of work is meant."""
        if line not in self.lines():
            raise Stop(f"没有第 {line} 条线：先 mf line {line}")
        self.line, self.repo = line, self.lines()[line]

    def tree(self, name, commit):
        return tree_at(self.repo, commit, self.state / f"trees{self.place}" / name)

    def log(self):
        f = self._file("log.jsonl")
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def add(self, **kw):
        self.added = True; more = {"line": self.line} if self.line > 1 else {}
        with open(self._file("log.jsonl"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)  # one after the other: the pages are written from the whole log
            f.write(json.dumps({**kw, **more, "clock": {k: round(v, 1) for k, v in self.clock.items()}, "chat": os.environ.get("COPILOT_AGENT_SESSION_ID", "")}, ensure_ascii=False) + "\n"); f.flush()
            log = self.log(); (self.folder / "opt.md").write_text(report.document(self, log)); (self.folder / "history.md").write_text(report.ledger(self, self.saved, log))

    def told(self, kind, text):
        """The line for the chat; the whole report is the last one in opt.md."""
        print(f"全文是 opt.md 第 {len(report.sections(self, self.log()))} 节，聊天里发这一行：\n【{kind}】{text}")

    def limit(self, do):
        """Seconds a job may take: three times the longest so far, but a minute; the first time long enough to compile everything."""
        known = self.saved.get("took", {}).get(do)
        return max(float(os.environ.get("MF_LEAST", 60)), 3 * known) if known else 900

    def took(self, do, seconds):
        self.clock[do] = self.clock.get(do, 0) + seconds
        self.saved.setdefault("took", {})[do] = round(max(seconds, self.saved.get("took", {}).get(do, 0)), 1)


class Share(list):
    """The cases of one group of GPUs. Going through them ends when another group has failed."""

    def __init__(self, cases, failed):
        super().__init__(cases); self.failed = failed

    def __iter__(self):
        return (c for c in super().__iter__() if not self.failed)


def spread(task, what, cases, job, most=LINES):
    """job(task, lease, its cases) on every group of GPUs that is free, at most so many. Each gets a run of neighbours: they share their kernels, and every group has
    to compile those it needs. The same ones every time: two groups of GPUs differ by up to 4 % in some sizes. They do not disturb each other."""
    task.out, failed = folder(task, what), []

    def work(k, lease):
        mine = copy.copy(task); mine.logs = task.out / (f"group{k + 1}" if k else ""); mine.logs.mkdir(exist_ok=True)
        try:
            with lease, mine.at_work():
                job(mine, lease, Share(cases[len(cases) * k // len(parts) : len(cases) * (k + 1) // len(parts)], failed))
        except BaseException as e:  # noqa: BLE001 - also the end of waiting, and Ctrl-C: told below
            failed.append(e)
    with Lease(task.gpus, parts=min(most, len(cases))) as all_:
        parts = all_.split(); others = [threading.Thread(target=work, args=x, daemon=True) for x in [*enumerate(parts)][1:]]
        [t.start() for t in others]; work(0, parts[0]); [t.join() for t in others]
    if failed:
        raise failed[0]


def free(task):
    """The groups of GPUs a command of the loop may take: all, but one as long as several lines are at work, each needs one."""
    return 1 if sum(bool(hand(task, n)[0]) for n in task.lines()) > 1 else LINES


def aloud(say, lock=threading.RLock()):
    """For what several groups of GPUs report: one after the other."""
    @functools.wraps(say)
    def one(*a):
        with lock:
            say(*a)
    return one


def start(task, a):
    if a.plan:
        return plan(task)
    began, repo = time.time(), task.repo
    if dirty := changed(repo, "HEAD", snapshot(repo, "mf")):
        raise Stop(f"工作区有没提交的改动：{'、'.join(dirty[:5])}。先提交或撤销，基线必须是一个提交")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if branch in ("HEAD", "main", "master"):
        branch = f"mf/{task.folder.name}"; git(repo, "switch", "-q", "-c", branch); print(f"在新分支 {branch} 上改")
    base = git(repo, "rev-parse", "HEAD")
    peak(task)
    gaps, wrong, cases, lib = {}, [], a.cases or task.cases, counters(task)

    @aloud
    def say(case, r):
        gaps.update({case: r["gap"]["old"]} if "old" in r["gap"] else {}); launches(task, case, r)
        print(f"{case}  {r['us']:.0f} us，输出{'对' if r['right'] else '**错**'}（{r['word']}）{report.issued(r['us'], r['host'])}", flush=True)
        if not r["right"]:
            wrong.append(case)

    def job(task, lease, cases):
        old = bench.Version("old", task.tree("old", base), task, lease.gpus, lib)
        try:
            bench.compare(task, lease, [old], cases, right=("old",), split=("old",), say=say)
        finally:
            old.close()
    spread(task, "start", cases, job); gaps = {c: gaps[c] for c in cases if c in gaps}
    if wrong:
        raise Stop(f"基线在 {'、'.join(wrong)} 上输出就是错的。先修对：错的基线没有可比性")
    with task.committing():
        if git(repo, "rev-parse", "HEAD") != base:
            raise Stop("测的时候有了新的提交：再运行一次")
        table = gaps if not a.cases else {**task.saved.get("table", {}), **gaps}; task.save(base=base, first=task.saved.get("first", base), table=table)
    task.add(do="start", began=began, ended=time.time(), found=f"{len(gaps)} 个 case，{sum(1 for g in gaps.values() if report.room(g))} 个没过线", **({} if a.cases else {"gaps": gaps}))
    print("\n" + report.table(table) + "\n\n" + report.advice(table) + f"\n同时能测 {min(LINES, groups(task.gpus))} 条线：一次测量占 {task.gpus} 张卡。" * (groups(task.gpus) > 1))


def plan(task):
    """The references before there is any code: what limits every case, and how fast it could be."""
    peak(task)
    task.logs = folder(task, "plan"); v = bench.Version("plan", str(task.folder), task, [None], None)
    rows = [["case", "必需字节", "必需 FLOPs", "FLOP/B", "受限于", "参考 us"]]
    try:
        for case in task.cases:
            need = v.ask("need", case=case)[0]
            if not need:
                continue
            us, limit = method.reference(need, task.machine); b, f = need.get("bytes", 0), need.get("flops", 0)
            rows.append([case, f"{b / 1e6:.1f} MB", f"{f / 1e9:.1f} G", f"{f / b:.0f}" if b else "-", limit, f"{us:.0f}"])
    finally:
        v.close(now=True)
    print(report.cells(rows) + f"\n\n这台机器单卡：读 {task.machine['tbps']} TB/s，稠密 GEMM {task.machine['tflops']} TFLOPS，转折点 {task.machine['tflops'] / task.machine['tbps']:.0f} FLOP/B。"
          "\n受带宽限制的 case：先保证每份数据只读一遍。受算力限制的：先让 MFMA 不停、少 padding。")


def run(task, a):
    began, repo = time.time(), task.repo; base, commit = taken(task, f"mf run: {a.idea}"); diff = git(repo, "diff", base, commit); arms = [*a.tries, *a.remove]
    if not diff:
        raise Stop("和原版没有差别，没有可比的")
    if lost := [x for x in arms if not re.search(rf"['\"]{re.escape(x)}['\"]", diff)]:
        raise Stop(f"改动里没有 {'、'.join(lost)} 这个名字。几个写法放在一起试时，代码里用 os.environ.get(\"MF_ARM\") == \"{lost[0]}\" 区分；拼错的名字测出来只会是原版")
    if "MF_ARM" in diff and not arms:
        raise Stop("代码里有 MF_ARM 开关，但没有说要测哪个：mf run --try 名字 … 或 --remove 名字 …")
    readable(repo, base, commit); names = arms or ["new"]; tries = a.tries or ([] if arms else ["new"])
    cases = a.cases or report.focus(task.saved["table"]) or task.cases[-1:]
    found, lib = {}, counters(task)
    if len(task.lines()) > 1:
        print(f"第 {task.line} 条线，改了 {'、'.join(changed(repo, base, commit))}", flush=True)

    @aloud
    def say(case, r):
        found[case] = {**r, "arms": {**found.get(case, r)["arms"], **r["arms"]}, "gap": {**r["gap"], **found.get(case, r)["gap"]}}; print(report.compared(case, r) + "\n", flush=True); launches(task, case, r)

    def job(task, lease, cases):
        new = task.tree("new", commit); bench.share_kernels(task, ["old", *names])
        versions = [bench.Version("old", task.tree("old", base), task, lease.gpus, lib)]
        fit = max(1, lease.queues()[1] // max(1, task.saved.get("queues", 1)) - 1)  # versions beside the old one that the GPUs have hardware queues for
        try:
            for k in range(0, len(names), fit):
                versions[1:] = [bench.Version(n, new, task, lease.gpus, lib, arm=n if arms else "") for n in names[k : k + fit]]
                bench.compare(task, lease, versions, cases, right=tries, split=["old", *tries] if not k else tries, steady=2 if tries == ["new"] else 0.5, say=say)
                for v in versions[1:]:
                    v.close()
        finally:
            for v in versions:
                v.close()
    spread(task, "run", cases, job, free(task)); found = {c: found[c] for c in cases if c in found}
    task.save()
    task.add(do="run", idea=a.idea, began=began, ended=time.time(), commit=commit, base=base, tree=git(repo, "rev-parse", f"{commit}^{{tree}}") if tries == ["new"] else "", tries=tries, remove=a.remove, cases=found, found=brief(found, a.remove))
    if a.remove:
        print(f"移除后省不到 {report.WORTH:.0%} 的部分不值得为它写新 kernel 或改数据流。")
    print(f"每个 kernel 从什么时候到什么时候、读了多少：{task.out}/launches.txt")
    won = {n: [c for c, r in found.items() if r["arms"].get(n, {}).get("verdict") == "快"] for n in tries}; lost = {n: [c for c, r in found.items() if r["arms"].get(n, {}).get("verdict") == "慢"] for n in tries}
    if best := next((n for n in tries if won[n] and not lost[n]), None):
        print(f"{'这个写法' if best == 'new' else best} 有收益、没有变慢的 case：先 mf ship，再做下一项。")
    bad = [f"{c} {n}" for c, r in found.items() for n, x in r["arms"].items() if x["verdict"] == "失败" or x.get("right") is False]
    if bad:
        raise Stop(f"失败或输出错：{'、'.join(bad)}")


def scan(task, a):
    """Which of the numbers the code already has - a row of its tables, a tile, a constant - is the best one where? The adapter's setting() switches them."""
    began, found, cases, letters = time.time(), {}, a.cases or task.cases, [chr(65 + k) for k in range(len(a.settings))]; base, commit = taken(task, "mf scan"); readable(task.repo, base, commit)
    print("\n".join(f"{x}  {s}" for x, s in zip(letters, a.settings)) + "\n", flush=True)

    @aloud
    def say(case, us):
        found[case] = us; print(report.scanned({case: us}, letters, head=len(found) == 1), flush=True)

    def job(task, lease, cases):
        tree = task.tree("new", commit); bench.share_kernels(task, ["new"])
        bench.scan(lambda: bench.Version("new", tree, task, lease.gpus, None, MF_SCAN="1"), lease, a.settings, cases, say)
    spread(task, "scan", cases, job, free(task)); found = {c: found[c] for c in cases if c in found}
    task.save(); best = {c: min((s for s in us if us[s]), key=us.get) for c, us in found.items()}
    task.add(do="scan", idea=f"{len(a.settings)} 种设置", began=began, ended=time.time(), found="；".join(f"{c} {s or '现在的'} {us[s] / us[''] - 1:+.1%}" for c, us in found.items() for s in [best[c]]))
    print("\n同一组进程里切换，差 1% 以上可信；没有查对错。改好表以后 mf run 确认。")


def look(task, a):
    """One case from inside, with the code as it is; or one of its kernels, instruction by instruction."""
    base, commit = taken(task, "mf look"); readable(task.repo, base, commit)

    def job(task, lease, cases):
        tree = task.tree("new", commit); bench.share_kernels(task, ["new"]); store = task.state / f"cache{task.place}/new/rank0"
        if a.kernel:
            v = bench.Version("new", tree, task, lease.gpus, None, under=inside.tracing(a.kernel, lease.gpus[0], task.logs / "trace"), MF_TRACED="1")
            try:
                v.start(); v.ask("case", case=cases[0])
            finally:
                v.close(patience=300)
            return print(f"{cases[0]}，{inside.traced(task.logs / 'trace')}\n")
        v = bench.Version("new", tree, task, lease.gpus, None)
        try:
            v.start()
            for case in cases:
                us = v.ask("case", case=case)[0]["us"]; got = v.ask("look", calls=int(min(800, max(100, 0.4e6 / us))))
                print("\n\n".join(x for x in (f"{case}：", inside.launches(got), inside.registers(store, got[0]["names"])) if x) + "\n", flush=True)
        finally:
            v.close()
    spread(task, "look", a.cases or report.focus(task.saved["table"], 1) or task.cases[-1:], job, 1); task.save()


def ship(task, a):
    """Commits what mf run has measured: this very code. Nothing is measured again; every case is before the end, by mf final."""
    card = Path(a.card).read_text().strip(); check_card(card)
    with task.committing():
        _ship(task, card)


def _ship(task, card):
    began, repo, late = time.time(), task.repo, catch_up(task); base = based(task)
    if late:
        raise Stop("别的线先提交了，代码变了：受影响最大的 1–2 个尺寸再 mf run 一次，然后提交")
    if task.line > 1 and (git(task.main, "rev-parse", "HEAD") != base or git(task.main, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"):
        raise Stop(f"{task.main} 不在最新的提交 {base[:10]} 上（手动提交过，或者切走了）：先切回去，提交都落在那里的分支上")
    commit = snapshot(repo, "mf ship"); files = changed(repo, base, commit)
    if not files:
        raise Stop("和上一次提交没有差别")
    if far := outside(files, task.scope):
        raise Stop(f"超出范围的改动不能提交：{'、'.join(far[:8])}。范围是 {'、'.join(task.scope)}。撤销它；确实该改的，先问用户")
    if "MF_ARM" in git(repo, "diff", base, commit):
        raise Stop("代码里还有 MF_ARM 开关。只留下要提交的写法")
    tree, found, starts = git(repo, "rev-parse", f"{commit}^{{tree}}"), {}, {}
    for e in task.log():
        if e["do"] == "run" and e.get("tree") == tree and e["base"] == base:
            for c, r in e["cases"].items():
                starts.setdefault(c, []).append(r)
    for c, x in starts.items():  # several starts: their mean
        found[c] = {**x[-1], "arms": {"new": {**x[-1]["arms"]["new"], "diff": sum(map(loss, x)) / len(x) * x[-1]["us"]}}}
    if not found:
        raise Stop("这份代码还没测过（接到别的线的提交上以后，也算没测过）：先 mf run \"改了什么\" --cases 受影响的尺寸")
    wrong = [c for c, x in starts.items() if any(failed(r) or not r["arms"]["new"]["right"] for r in x)]
    slow = [f"{c}（{sum(map(loss, x)) / len(x):+.1%}，{len(x)} 次启动）" for c, x in starts.items() if c not in wrong and sum(map(loss, x)) >= len(x) * SLOWER(x[0]["us"])]
    if wrong or slow:
        raise Stop((f"失败或输出错：{'、'.join(wrong)}。" if wrong else "") + (f"变慢的 case：{'、'.join(slow)}。只启动一次可能是运气：原样再 mf run 一次，几次会取平均；仍慢就只在有收益的 case 上启用。" if slow else ""))
    before, table = task.saved["table"], {**task.saved["table"], **{c: r["gap"]["new"] for c, r in found.items() if "new" in r["gap"]}}
    git(repo, "add", "-A", "--", *files)
    body, tail = split_card(card); text = "\n\n".join(x for x in (body, numbers(found, before, table), tail) if x)
    git(repo, "commit", "-q", "-m", text)
    new = git(repo, "rev-parse", "HEAD")
    try:
        left = move(task.main, new)[0] if task.line > 1 else []
    except RepoError:
        git(repo, "reset", "-q", "--soft", base); raise  # not committed, then: the branch would not have it
    task.save(base=new, table=table)
    task.add(do="ship", idea=card.splitlines()[0], began=began, ended=time.time(), cases=found, card=text, commit=new, found=brief(found, ()))
    print(f"已提交 {new[:10]}，它是新的原版。" + (f"\n**第 1 条线手上的改动和它冲突**，先改好冲突标记：{'、'.join(left)}" if left else "第 1 条线的文件也更新了，手上的改动还在。" * (task.line > 1))); task.told("提交", f"{card.splitlines()[0]}（{report.moved({'cases': found})}）"); print("\n" + report.advice(table))


def line(task, a):
    """One more direction at the same time: a working tree of its own, on the newest commit. Called again, its changes go on top of what was committed since."""
    n, fit, base = a.number, min(LINES, groups(task.gpus)), based(task); most = max(2, fit)  # where a measurement takes all GPUs, the next change can at least be written
    if not 1 <= n <= most:
        raise Stop(f"最多 {most} 条线：一次测量占 {task.gpus} 张卡，同时只能测 {fit} 个")
    with task.committing():
        if n not in task.lines():
            git(task.main, "worktree", "add", "-q", "-f", "--detach", str(task.folder / f"line{n}"), base)
        task.on(n); files, fork, kept = hand(task, n)
        if a.new and files:
            patch = next(p for k in range(1, 999) if not (p := task.folder / f"line{n}-{k}.patch").exists()); git(task.repo, "diff", "--binary", f"--output={patch}", fork, kept)
            git(task.repo, "add", "-A"); git(task.repo, "reset", "-q", "--hard", fork); print(f"手上的改动存成了 {patch}")
        catch_up(task)
    print(at_hand(task, n) + (f"\n在这个目录里改；mf run、scan、look、ship、note 都加 --line {n}" + "。一次测量占满了卡：要等别的线测完才轮到它，先写" * (fit < 2) if n > 1 else ""))


def hand(task, n):
    """What a line of work has that the branch has not, also committed by hand: the files, the commit it began from, and a commit with all of it."""
    repo = task.lines()[n]; fork, kept = git(repo, "merge-base", "HEAD", based(task)), snapshot(repo, "mf")
    return changed(repo, fork, kept), fork, kept


def at_hand(task, n):
    files, fork, _ = hand(task, n)
    return f"第 {n} 条线：{task.lines()[n]}，{'最新' if fork == based(task) else '别的线提交以前'}的代码 {fork[:10]}，" + (f"手上改了 {'、'.join(files)}" if files else "手上没有改动")


def taken(task, note):
    """What this line of work is compared with, and what it has now, as a commit. Nobody else commits meanwhile: that changes the files of the first line."""
    with task.committing():
        catch_up(task)
        return based(task), snapshot(task.repo, note)


def catch_up(task):
    """Another line has committed since this one began: what it has changed goes on top of that, before anything is measured. True if it did."""
    new = based(task)
    if task.line == 1 or git(task.repo, "rev-parse", "HEAD") == new:  # a commit by another line has moved the first one already
        return False
    left, kept = move(task.repo, new)
    if left:
        raise Stop(f"第 {task.line} 条线接到最新提交 {new[:10]} 上时有冲突：{'、'.join(left)}。改好冲突标记再来；接之前的样子在 {kept[:10]}")
    print(f"第 {task.line} 条线接到了最新提交 {new[:10]} 上", flush=True)
    return True


def loss(r):
    return r["arms"]["new"].get("diff", 0) / r["us"]


def slower(*starts):
    """Slower in each of these starts of the processes, and by enough on average."""
    x, line = [loss(r) for r in starts], SLOWER(starts[0]["us"])
    return min(x) >= line / 2 and sum(x) >= len(x) * line


def failed(r):
    return r["arms"]["new"]["verdict"] == "失败"


def every(task, lease, old, new, cases, into, names=("old", "new"), **kw):
    """Two commits against each other; names: which of them starts first."""
    @aloud
    def say(case, r):
        into[case] = r; print(report.compared(case, r).splitlines()[1].replace("new", case, 1), flush=True); launches(task, case, r)
    trees = {"old": task.tree("old", old), "new": task.tree("new", new)}
    bench.share_kernels(task, names)
    versions = {n: bench.Version(n, trees[n], task, lease.gpus, counters(task)) for n in names}
    try:
        for n in names:
            versions[n].start()
        bench.compare(task, lease, [versions["old"], versions["new"]], cases, ship=True, say=say, **kw)
    finally:
        for v in versions.values():
            v.close()


def final(task, a):
    """What all commits together are worth, and the repository's own tests. Every commit may have been a little slower somewhere without anybody seeing it:
    against the first baseline it shows."""
    began, now, found, again = time.time(), based(task), {}, {}; first = task.saved["first"]
    if now == first:
        raise Stop("还没有提交过，没有可比的")
    if hand(task, 1)[0]:
        raise Stop(f"{at_hand(task, 1)}。先提交，或者用 mf line 1 --new 存成补丁：收尾测的、跑仓库测试的都是提交了的代码")
    for n, d in list(task.lines().items())[1:]:
        if hand(task, n)[0]:
            print(f"没有算进来：{at_hand(task, n)}。不要了就 mf line {n} --new，存成补丁")
        else:
            git(task.main, "worktree", "remove", "--force", d)
    counters(task); print("每个尺寸测两遍，第二遍重启进程、换个启动顺序：", flush=True)

    def job(task, lease, cases):
        odd(task, lease, now, cases)
        every(task, lease, first, now, cases, found, right=("new",), steady=10, split=("new",)); every(task, lease, first, now, cases, again, names=("new", "old"))
    spread(task, "final", task.cases, job); found = {c: found[c] for c in task.cases if c in found}
    both = {c: (loss(found[c]) + loss(again.get(c, found[c]))) / 2 for c in found}
    apart = {c: abs(loss(found[c]) - loss(again.get(c, found[c]))) / 2 for c in found}
    rows = [["case", "最初 us", "现在", "变化", "两次启动差", "达成率"]] + [[c, f"{found[c]['us']:.0f}", f"{found[c]['us'] * (1 + d):.0f}", f"{d:+.1%}", f"±{apart[c]:.1%}", f"{method.reference(found[c]['need'], task.machine)[0] / (found[c]['us'] * (1 + d)):.0%}" if found[c]["need"] else "-"] for c, d in both.items()]
    wrong = [c for c in task.cases if any(c not in x or failed(x[c]) for x in (found, again)) or not found[c]["arms"]["new"]["right"]]
    slow = [c for c in both if c not in wrong and slower(found[c], again[c])]
    gaps = {c: r["gap"]["new"] for c, r in found.items() if "new" in r["gap"]}; task.save(table={**task.saved["table"], **gaps})
    results = {c: [found[c]["us"], found[c]["us"] * (1 + d), d, apart[c], method.reference(found[c]["need"], task.machine)[0] / (found[c]["us"] * (1 + d)) if found[c]["need"] else None] for c, d in both.items()}
    task.add(do="final", began=began, ended=time.time(), found="；".join(f"{c} {d:+.1%}" for c, d in both.items()), table=report.cells(rows), results=results, gaps=gaps)
    print("\n" + report.cells(rows))
    tested(task)
    if slow or wrong:
        raise Stop((f"输出错：{'、'.join(wrong)}。" if wrong else "") + (f"比最初慢的 case：{'、'.join(slow)}。查清是哪次提交（切到那次提交，mf run 这些 case），补回来，或者把代价报告给用户。" if slow else ""))
    if a.push:
        push(task)


def odd(task, lease, commit, cases):
    """What measuring does not see: an access past a buffer, and a call that depends on the one before it. Its own cases, then all of them in any order."""
    tree = task.tree("new", commit); bench.share_kernels(task, ["new"]); v = bench.Version("new", tree, task, lease.gpus, None, MF_FENCE="1")
    try:
        v.start()
        for case in [*cases, *random.Random(cases[0]).sample(task.cases, len(task.cases))]:
            ok, word = bench.judged(v.ask("odd", case=case))
            if not ok:
                raise Stop(f"{case}：{word}（缓冲贴着内存末尾放、换着尺寸跑）")
    finally:
        v.close()
    print(f"缓冲贴着内存末尾放、换着尺寸跑，{len(task.cases)} 个尺寸：没有越界，输出都对", flush=True)


def note(task, a):
    """A line for whoever goes on with the work. With one of SAID it is a report to the user: the first line says it all, the others the details."""
    kind = next((k for k in SAID if getattr(a, k)), "note"); text = " ".join(a.text).strip()
    task.add(do=kind, idea=text, began=time.time(), ended=time.time())
    if kind not in ("note", "idea", "settled"):
        task.told({"plan": "优化方向", "ask": "请你定", "tell": "请你知道", "result": "结论"}[kind], text.splitlines()[0])


def night(task, a):
    """Somebody has to go on when this chat falls silent."""
    if a.stop:
        k = keep.state(task)
        if keep.stop(task):
            did = [e for e in task.log() if e["began"] >= k["since"]]; print("\n".join(["活接回来了。不在的时候："] + [f"  {time.strftime('%H:%M', time.localtime(e['began']))} {e['do']} {e.get('idea', '')} {e.get('found', '')}"[:300] for e in did]))
        else:
            print("没有人接过手，已经关掉")
        return
    k, said = keep.start(task, a.hours)
    if not k:
        raise Stop(said)
    print(f"{said}。做完了，或者只剩要用户决定的：mf keep --stop")


def push(task):
    if not task.push:
        raise Stop("task.json 没有写推送到哪（push: \"远端 分支\"）")
    remote, branch = task.push.split()
    if branch in ("main", "master"):
        raise Stop("不推 main")
    git(task.repo, "push", remote, f"HEAD:{branch}"); print(f"已推送到 {task.push}")


def tested(task):
    """The repository's own tests on what has been committed."""
    if not task.tests:
        return
    began = time.time()
    with Lease(task.gpus, parts=99) as lease:
        see = f"HIP_VISIBLE_DEVICES={','.join(map(str, lease.gpus))}" if task.gpus else ""
        p = subprocess.Popen(["bash", "-c", f"{f'. {task.env} && ' if task.env else ''}export PYTHONPATH={task.repo}:$PYTHONPATH {see} && {task.tests}"],
                             cwd=task.repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            said = p.communicate(timeout=TESTS)[0]
        except subprocess.TimeoutExpired:  # tests with a process per GPU often wait for each other for ever once one has failed
            os.killpg(p.pid, signal.SIGKILL); said = p.communicate()[0] + f"\n{TESTS / 60:.0f} 分钟没跑完，停掉了（卡住？）"
    last = (said.strip().splitlines() or [""])[-1]
    task.add(do="tests", began=began, ended=time.time(), found=last[:200]); print(f"仓库自己的测试：{last}")
    if p.returncode:
        raise Stop(f"仓库自己的测试没过：\n{said[-3000:]}")


def status(task, a):
    if keep.on_duty(task):
        print("**服务器上的另一个会话正在做这个任务。** 接回来：mf keep --stop\n")
    if not task.saved.get("table"):
        raise Stop("还没有开工：mf start")
    log = task.log(); saved = {}
    print("\n".join(report.now(task, log)) + ("\n".join(at_hand(task, n) for n in task.lines()) + "\n" if len(task.lines()) > 1 else ""))
    for e in log[max((i for i, e in enumerate(log) if e["do"] == "ship" and e.get("commit")), default=0):]:
        for case, r in e.get("cases", {}).items():
            for n in e.get("remove", ()):
                if "diff" in r["arms"].get(n, {}):
                    saved.setdefault(case, []).append(f"{n} {r['arms'][n]['diff'] / r['us']:+.1%}")
    print(f"{report.table(task.saved['table'])}\n\n{report.advice(task.saved['table'])}\n\n{report.spent(log)}")
    if saved:
        print("上次提交以来的移除实验：" + "；".join(f"{c}：{'，'.join(x)}" for c, x in saved.items()))
    print(f"给用户的汇报在 {task.folder / 'opt.md'}，流水账在 history.md")


# ---- helpers
def readable(repo, base, commit):
    """Before any GPU is taken: does Python understand what was changed?"""
    for f in changed(repo, base, commit):
        if f.endswith(".py") and git(repo, "ls-tree", commit, "--", f):
            try:
                if lost := undefined(git(repo, "show", f"{commit}:{f}")):
                    raise Stop(f"{f} 用了没有定义的名字：{'、'.join(lost)}")
            except SyntaxError as e:
                raise Stop(f"{f} 第 {e.lineno} 行语法错：{e.msg}")


def based(task):
    if not task.saved.get("base"):
        raise Stop("还没有基线：先 mf start")
    return task.saved["base"]


def folder(task, what):
    name = f"{time.strftime('%m%d-%H%M%S')}-{what}"
    out = next(p for k in range(1, 99) if not (p := task.state / "runs" / (name if k == 1 else f"{name}-{k}")).exists()); out.mkdir(parents=True)
    return out


def peak(task):
    """What the machine reaches, measured once a task."""
    if task.machine:
        return
    with Lease(1) as lease:
        first = f". {task.env} >/dev/null && " if task.env else ""
        r = subprocess.run(["bash", "-c", f"{first}export PYTHONPATH={bench.HOME}:$PYTHONPATH HIP_VISIBLE_DEVICES={lease.gpus[0]} && {task.python} -m myflow.peak {task.dtype}"], capture_output=True, text=True)
    m = re.search(r"^PEAK (.*)$", r.stdout, re.M)
    if not m:
        raise Stop(f"测不出这台机器的上限，可以在 task.json 里写 machine: {{\"tbps\": …, \"tflops\": …}}：\n{r.stderr[-1500:]}")
    task.machine = json.loads(m.group(1)); task.save(machine=task.machine)
    print(f"这台机器单卡（{task.dtype}）：读 {task.machine['tbps']} TB/s，稠密 GEMM {task.machine['tflops']} TFLOPS")


def launches(task, case, r):
    with open(task.out / "launches.txt", "a") as f:
        f.write(report.timeline(case, r))


def counters(task):
    """The library that reads the GPU's counters, built once; None where that does not work (then no part is called extra work)."""
    lib = Path(os.path.expanduser("~/.cache/myflow/libhwc.so")); src = bench.HOME / "myflow/hwc.cpp"
    if not task.gpus or not Path("/opt/rocm/include/rocprofiler-sdk").exists():
        return None
    if not lib.exists() or lib.stat().st_mtime < src.stat().st_mtime:
        lib.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["g++", "-O2", "-std=c++17", "-shared", "-fPIC", "-D__HIP_PLATFORM_AMD__", "-I/opt/rocm/include", str(src), "-o", str(lib), "-L/opt/rocm/lib", "-Wl,-rpath,/opt/rocm/lib", "-lrocprofiler-sdk"], capture_output=True, text=True)
        if r.returncode:
            raise Stop(f"计数器库编译不过：{r.stderr[-1500:]}")
    return lib


def split_card(card):
    """The card without its trailing Co-authored-by lines, and those."""
    lines = card.splitlines(); k = len(lines)
    while k and re.match(r"(Co-authored-by|Signed-off-by):", lines[k - 1]):
        k -= 1
    return "\n".join(lines[:k]).strip(), "\n".join(lines[k:])


def check_card(card):
    body, _ = split_card(card); lines = [x for x in body.splitlines() if x.strip()]
    if lost := [x for x in ("改前", "改后", "先读", "注意") if not any(y.startswith(x) for y in lines[1:])]:
        raise Stop(f"卡片缺 {'、'.join(lost)}。第一行说清改了什么、为什么快；再写 改前、改后（伪代码，变量名和代码一致）、先读（文件:行）、注意。数字由 mf 填")
    if len(lines) > CARD_LINES:
        raise Stop(f"卡片 {len(lines)} 行，最多 {CARD_LINES} 行")


def numbers(found, before, after):
    """What mf adds to a card: the cases that changed, and what became of the parts where the change helps most."""
    far = [c for c, r in found.items() if abs(loss(r)) >= MOVED] or list(found)[:1]
    rows = "\n".join(f"  {c}：{found[c]['us']:.0f} → {found[c]['us'] + found[c]['arms']['new']['diff']:.0f} us（{loss(found[c]):+.1%}）" for c in far) + (f"\n  另测了 {len(found) - len(far)} 个，变化不到 {MOVED:.0%}" if len(found) > len(far) else "")
    best = min(found, key=lambda c: found[c]["arms"]["new"]["diff"] / found[c]["us"])
    same = "全部逐位相同" if all(r["arms"]["new"]["same"] for r in found.values()) else "不全逐位相同，误差都在允许范围内"
    parts = "，".join(f"{n} {before[best]['parts'][k]:.0f} → {after[best]['parts'][k]:.0f}" for k, n in method.PARTS.items()) if best in before and best in after else ""
    return f"数字（输出{same}）\n{rows}" + (f"\n差距 {best}：{parts}" if parts else "")


def brief(found, removed):
    """One line for the history."""
    out = []
    for c, r in found.items():
        for n, x in r["arms"].items():
            out.append(f"{c} {'' if n == 'new' else ('去掉 ' if n in removed else '') + n + ' '}{'失败' if x['verdict'] == '失败' else '输出错' if x.get('right') is False else format(x['diff'] / r['us'], '+.1%') + ' ' + x['verdict']}")
    return "；".join(out)


def line_of(p):
    p.add_argument("--line", type=int, default=1, metavar="N", help="第几条线，不写就是第 1 条：仓库本身")


def main():
    ap = argparse.ArgumentParser(prog="mf", description="GPU kernel 优化：找差距 → 估值 → 改 → 比 → 提交。说明见 README.md")
    ap.add_argument("-C", default=".", metavar="目录", help="任务目录（有 task.json 的那个），默认当前目录")
    sub = ap.add_subparsers(dest="do", required=True); cases = dict(type=lambda t: t.split(","), nargs="+", metavar="a,b", help="只测这些 case，逗号或空格隔开")
    p = sub.add_parser("start", help="记下基线，扫全部 case：离参考时间多远，差在哪里"); p.add_argument("--plan", action="store_true", help="只算参考时间，还没有代码时用"); p.add_argument("--cases", **cases)
    p = sub.add_parser("run", help="改动和原版比；或者去掉一部分，看它值多少"); p.add_argument("idea", help="一句话：试什么，为什么")
    p.add_argument("--try", dest="tries", nargs="+", default=[], metavar="名字", help="几个写法一起比，代码里用环境变量 MF_ARM 区分"); p.add_argument("--remove", nargs="+", default=[], metavar="名字", help="移除实验：只看时间，不查输出")
    p.add_argument("--cases", **cases); line_of(p)
    p = sub.add_parser("scan", help="代码里现成的数字（表里的一行、tile、常量）各是多少最好：同一组进程里切换，不用重启"); p.add_argument("settings", nargs="+", metavar="设置", help="adapter 的 setting() 认得的写法"); p.add_argument("--cases", **cases); line_of(p)
    p = sub.add_parser("look", help="一个 case 的里面：每张卡每个 kernel 何时结束，慢的调用慢在哪，寄存器和溢出"); p.add_argument("--cases", **cases); line_of(p)
    p.add_argument("--kernel", metavar="名字", help="抓这个 kernel 的指令跟踪：乘加忙多少，等显存、barrier、别的指令各占多少。写编译后的名字，可以只写一段")
    p = sub.add_parser("ship", help="提交 mf run 测过的这份代码，不再重测"); p.add_argument("card", help="卡片文件，它就是提交信息"); line_of(p)
    p = sub.add_parser("line", help="再开一条线，同时做另一个方向：单独的代码目录，在最新的提交上；再运行一次就接到别的线的新提交上"); p.add_argument("number", type=int, help="第几条，2 起；1 是仓库本身"); p.add_argument("--new", action="store_true", help="手上的改动存成补丁，从最新的提交重新开始")
    p = sub.add_parser("final", help="收尾：全部 case，全部提交加起来和最初的基线比，再跑仓库的测试"); p.add_argument("--push", action="store_true", help="都过了就推送，用户同意以后用")
    sub.add_parser("status", help="现在的差距、移除实验、时间花在哪")
    p = sub.add_parser("note", help="记一行给接手的人：在做什么、为什么、接下来。带选项的是给用户的汇报，第一行要能单独看懂"); p.add_argument("text", nargs="+"); line_of(p)
    for k, text in SAID.items():
        p.add_argument(f"--{k}", action="store_true", help=text)
    p = sub.add_parser("keep", help="聊天没动静了（断网、关窗口、卡死），由服务器上的另一个会话接着做"); p.add_argument("--hours", type=float, default=14, help="管多久，默认 14 小时"); p.add_argument("--stop", action="store_true", help="把活接回来")
    a, task, began = ap.parse_args(), None, time.time()
    a.cases = [c for part in getattr(a, "cases", None) or () for c in part if c]
    try:
        task = Task(a.C)
        if a.do in ("start", "run", "scan", "look", "ship", "final", "line") and keep.on_duty(task):
            raise Stop("服务器上的另一个会话正在做这个任务。先把活接回来：mf keep --stop")
        task.on(getattr(a, "line", 1))
        wait = keep.getting_ready() if a.do == "start" and not task.saved.get("ready") else None  # a new task: who goes on if the chat breaks off?
        {"start": start, "run": run, "scan": scan, "look": look, "ship": ship, "line": line, "final": final, "status": status, "note": note, "keep": night}[a.do](task, a)
        if wait:
            wrong = wait(); task.save(ready=not wrong); print(f"\n{wrong}\n这句要告诉用户。" if wrong else "", end="\n" if wrong else "")
        if a.do != "keep" and (new := report.ideas(task.log())):
            print("\n**用户提了新思路，还没排进方向**：手上这一项做完以前，估一下它针对哪项差距、省多少，用 mf note --plan 写新一版方向，说明它排第几。\n" + "\n".join(f"- {e['idea'].splitlines()[0]}" for e in new))
        if a.do != "keep" and (quiet := keep.unsaid(task, began)):
            print("\n**还没告诉用户**：聊天里找不到。写在思考里不算；带着工具调用发的长正文也常常到不了。每条再发一行，全文他看 opt.md：\n" + "\n".join(f"- {x}" for x in quiet))
    except (Stop, bench.Failure, RepoError) as e:
        print(f"\nmf {a.do}：{e}", file=sys.stderr)
        if task and not task.added and time.time() - began > 5:  # time went into it: it belongs to the history
            task.add(do=a.do, idea=getattr(a, "idea", ""), began=began, ended=time.time(), found=f"失败：{str(e).splitlines()[0][:160]}")
        return 1
    except FileNotFoundError as e:
        print(f"\nmf {a.do}：找不到 {e.filename}", file=sys.stderr)
        return 1
    return 0
