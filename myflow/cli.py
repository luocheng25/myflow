"""mf: start (where are we), run (is this change better, or: what is this part worth), ship (no case slower: commit), final (against the first baseline), status."""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

from . import bench, method, report
from .gpus import Lease
from .repo import RepoError, changed, git, outside, snapshot, tree_at

CARD_LINES = 20
SLOWER = lambda us: 0.01 if us >= 1000 else 0.02  # of a call: a case that loses this much, and again in two more starts of the processes, stops a commit
FIELDS = {"goal": None, "repo": None, "cases": None, "scope": None, "adapter": "adapter.py", "python": "python3", "env": "", "gpus": 1, "dtype": "fp8", "avoid": "",
          "target": "enough", "tests": "", "push": "", "machine": {}}


class Stop(Exception):
    """mf refuses, or cannot go on; the text says what to do."""


class Task:
    """task.json, and in .mf next to it: state.json, log.jsonl, runs/ (logs), trees/ (the versions), cache/ (compiled kernels)."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve(); path = self.folder / "task.json"
        if not path.exists():
            raise Stop(f"{self.folder} 里没有 task.json。照 {bench.HOME}/examples/toy 写 task.json 和 adapter.py（说明在 docs/adapter.md）")
        d = json.loads(path.read_text())
        if wrong := (set(d) - set(FIELDS)) | {k for k, v in FIELDS.items() if v is None and k not in d}:
            raise Stop(f"task.json 的字段不对：{'、'.join(sorted(wrong))}。必填 goal repo cases scope，可选 {'、'.join(k for k, v in FIELDS.items() if v is not None)}")
        for k, v in FIELDS.items():
            setattr(self, k, d.get(k, v))
        self.repo = str((self.folder / self.repo).resolve()); self.adapter = str((self.folder / self.adapter).resolve()); self.env = self.env and str((self.folder / self.env).resolve())
        self.state = self.folder / ".mf"
        for d in ("runs", "trees", "cache"):
            (self.state / d).mkdir(parents=True, exist_ok=True)
        self.saved = json.loads(self._file("state.json").read_text()) if self._file("state.json").exists() else {}
        self.machine, self.added, self.clock = self.machine or self.saved.get("machine", {}), False, {}

    def _file(self, name):
        return self.state / name

    def save(self, **kw):
        self.saved.update(kw); self._file("state.json").write_text(json.dumps(self.saved, ensure_ascii=False, indent=1))

    def log(self):
        f = self._file("log.jsonl")
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def add(self, **kw):
        self.added = True
        with open(self._file("log.jsonl"), "a") as f:
            f.write(json.dumps({**kw, "clock": {k: round(v, 1) for k, v in self.clock.items()}}, ensure_ascii=False) + "\n")
        (self.folder / "report.md").write_text(report.report(self, self.saved, self.log()))

    def limit(self, do):
        """Seconds a job may take: three times the longest so far, but a minute; the first time long enough to compile everything."""
        known = self.saved.get("took", {}).get(do)
        return max(float(os.environ.get("MF_LEAST", 60)), 3 * known) if known else 900

    def took(self, do, seconds):
        self.clock[do] = self.clock.get(do, 0) + seconds
        self.saved.setdefault("took", {})[do] = round(max(seconds, self.saved.get("took", {}).get(do, 0)), 1)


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
    gaps, wrong = {}, []

    def say(case, r):
        gaps.update({case: r["gap"]["old"]} if "old" in r["gap"] else {}); launches(task, case, r)
        print(f"{case}  {r['us']:.0f} us，输出{'对' if r['right'] else '**错**'}（{r['word']}）{report.issued(r['us'], r['host'])}", flush=True)
        if not r["right"]:
            wrong.append(case)
    with Lease(task.gpus) as lease:
        out = task.out = folder(task, "start"); old = bench.Version("old", tree_at(repo, base, task.state / "trees/old"), task, out, lease.gpus, counters(task))
        try:
            bench.compare(task, lease, [old], a.cases or task.cases, right=("old",), split=("old",), say=say)
        finally:
            old.close()
    if wrong:
        raise Stop(f"基线在 {'、'.join(wrong)} 上输出就是错的。先修对：错的基线没有可比性")
    table = gaps if not a.cases else {**task.saved.get("table", {}), **gaps}
    task.save(base=base, first=task.saved.get("first", base), table=table)
    task.add(do="start", began=began, ended=time.time(), found=f"{len(gaps)} 个 case，{sum(1 for g in gaps.values() if report.room(g))} 个没过线")
    print("\n" + report.table(table) + "\n\n" + report.advice(table))


def plan(task):
    """The references before there is any code: what limits every case, and how fast it could be."""
    peak(task)
    v = bench.Version("plan", str(task.folder), task, folder(task, "plan"), [None], None)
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
    began, repo, base = time.time(), task.repo, based(task)
    commit = snapshot(repo, f"mf run: {a.idea}"); diff = git(repo, "diff", base, commit); arms = [*a.tries, *a.remove]
    if not diff:
        raise Stop("和原版没有差别，没有可比的")
    if lost := [x for x in arms if not re.search(rf"['\"]{re.escape(x)}['\"]", diff)]:
        raise Stop(f"改动里没有 {'、'.join(lost)} 这个名字。几个写法放在一起试时，代码里用 os.environ.get(\"MF_ARM\") == \"{lost[0]}\" 区分；拼错的名字测出来只会是原版")
    if "MF_ARM" in diff and not arms:
        raise Stop("代码里有 MF_ARM 开关，但没有说要测哪个：mf run --try 名字 … 或 --remove 名字 …")
    names = arms or ["new"]; tries = a.tries or ([] if arms else ["new"])
    cases = a.cases or report.focus(task.saved["table"]) or task.cases[-1:]
    found = {}

    def say(case, r):
        found[case] = {**r, "arms": {**found.get(case, r)["arms"], **r["arms"]}, "gap": {**r["gap"], **found.get(case, r)["gap"]}}; print(report.compared(case, r) + "\n", flush=True); launches(task, case, r)
    with Lease(task.gpus) as lease:
        out, lib = folder(task, "run"), counters(task); task.out, new = out, tree_at(repo, commit, task.state / "trees/new")
        bench.share_kernels(task, ["old", *names])
        versions = [bench.Version("old", tree_at(repo, base, task.state / "trees/old"), task, out, lease.gpus, lib)]
        fit = max(1, lease.queues()[1] // max(1, task.saved.get("queues", 1)) - 1)  # versions beside the old one that the GPUs have hardware queues for
        try:
            for k in range(0, len(names), fit):
                versions[1:] = [bench.Version(n, new, task, out, lease.gpus, lib, arm=n if arms else "") for n in names[k : k + fit]]
                bench.compare(task, lease, versions, cases, right=tries, split=["old", *tries] if not k else tries, say=say)
                for v in versions[1:]:
                    v.close()
        finally:
            for v in versions:
                v.close()
    task.save()
    task.add(do="run", idea=a.idea, began=began, ended=time.time(), commit=commit, tries=tries, remove=a.remove, cases=found, found=brief(found, a.remove))
    if a.remove:
        print(f"移除后省不到 {report.WORTH:.0%} 的部分不值得为它写新 kernel 或改数据流。")
    print(f"每个 kernel 从什么时候到什么时候、读了多少：{out}/launches.txt")
    won = {n: [c for c, r in found.items() if r["arms"].get(n, {}).get("verdict") == "快"] for n in tries}; lost = {n: [c for c, r in found.items() if r["arms"].get(n, {}).get("verdict") == "慢"] for n in tries}
    if best := next((n for n in tries if won[n] and not lost[n]), None):
        print(f"{'这个写法' if best == 'new' else best} 有收益、没有变慢的 case：先 mf ship，再做下一项。")
    bad = [f"{c} {n}" for c, r in found.items() for n, x in r["arms"].items() if x["verdict"] == "失败" or x.get("right") is False]
    if bad:
        raise Stop(f"失败或输出错：{'、'.join(bad)}")


def ship(task, a):
    began, repo, base = time.time(), task.repo, based(task)
    card = Path(a.card).read_text().strip(); check_card(card)
    commit = snapshot(repo, "mf ship"); files = changed(repo, base, commit)
    if not files:
        raise Stop("和上一次提交没有差别")
    if far := outside(files, task.scope):
        raise Stop(f"超出范围的改动不能提交：{'、'.join(far[:8])}。范围是 {'、'.join(task.scope)}。撤销它；确实该改的，先问用户")
    if "MF_ARM" in git(repo, "diff", base, commit):
        raise Stop("代码里还有 MF_ARM 开关。只留下要提交的写法")
    found, more = {}, []
    with Lease(task.gpus) as lease:
        every(task, lease, base, commit, task.cases, found, right=("new",), split=("new",), steady=2)
        wrong = [c for c in task.cases if c not in found or failed(found[c]) or not found[c]["arms"]["new"]["right"]]
        slow = [c for c in found if c not in wrong and loss(found[c]) >= SLOWER(found[c]["us"])]
        for names in (("new", "old"), ("old", "new")):  # a start of the processes alone can make this much: two more decide, without the first one, which was picked for its bad luck
            if slow and not wrong:
                print(f"{'、'.join(slow)} 看着慢了，重启进程再测一次："); more.append({}); every(task, lease, base, commit, slow, more[-1], names=names)
                wrong = [c for c in more[-1] if failed(more[-1][c])]
                slow = [c for c in slow if c in more[-1] and loss(more[-1][c]) >= SLOWER(found[c]["us"]) / 2]
        slow = [c for c in slow if not wrong and slower(*(m[c] for m in more))]
    record = dict(do="ship", idea=card.splitlines()[0], began=began, cases=found, again=[{c: {"diff": loss(r), "verdict": r["arms"]["new"]["verdict"]} for c, r in m.items()} for m in more], card=card)
    if wrong or slow:
        task.save(); task.add(**record, ended=time.time(), found="没有提交：" + "；".join(f"{t} {'、'.join(x)}" for t, x in (("失败或输出错", wrong), ("变慢", slow)) if x))
        raise Stop((f"失败或输出错：{'、'.join(wrong)}。" if wrong else "") + (f"变慢的 case：{'、'.join(slow)}。只在有收益的 case 上启用，或者查清原因再来。" if slow else ""))
    before, table = task.saved["table"], {**task.saved["table"], **{c: r["gap"]["new"] for c, r in found.items() if "new" in r["gap"]}}
    git(repo, "add", "-A", "--", *files)
    body, tail = split_card(card)
    git(repo, "commit", "-q", "-m", "\n\n".join(x for x in (body, numbers(found, before, table), tail) if x))
    new = git(repo, "rev-parse", "HEAD")
    task.save(base=new, table=table)
    task.add(**{**record, "card": git(repo, "log", "-1", "--format=%B")}, ended=time.time(), commit=new, found=brief(found, ()))
    print(f"\n已提交 {new[:10]}，它是新的原版。\n\n{report.table(table)}\n\n{report.advice(table)}")
    if a.push:
        push(task)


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
    def say(case, r):
        into[case] = r; print(report.compared(case, r).splitlines()[1].replace("new", case, 1), flush=True); launches(task, case, r)
    trees = {"old": tree_at(task.repo, old, task.state / "trees/old"), "new": tree_at(task.repo, new, task.state / "trees/new")}
    task.out, lib = folder(task, "ship"), counters(task)
    bench.share_kernels(task, names)
    versions = {n: bench.Version(n, trees[n], task, task.out, lease.gpus, lib) for n in names}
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
    with Lease(task.gpus) as lease:
        every(task, lease, first, now, task.cases, found, right=("new",), steady=10)
        print("重启进程，换个启动顺序再测一遍："); every(task, lease, first, now, task.cases, again, names=("new", "old"))
    both = {c: (loss(found[c]) + loss(again.get(c, found[c]))) / 2 for c in found}
    apart = {c: abs(loss(found[c]) - loss(again.get(c, found[c]))) / 2 for c in found}
    rows = [["case", "最初 us", "现在", "变化", "两次启动差", "达成率"]] + [[c, f"{found[c]['us']:.0f}", f"{found[c]['us'] * (1 + d):.0f}", f"{d:+.1%}", f"±{apart[c]:.1%}", f"{method.reference(found[c]['need'], task.machine)[0] / (found[c]['us'] * (1 + d)):.0%}" if found[c]["need"] else "-"] for c, d in both.items()]
    wrong = [c for c in task.cases if any(c not in x or failed(x[c]) for x in (found, again)) or not found[c]["arms"]["new"]["right"]]
    slow = [c for c in both if c not in wrong and slower(found[c], again[c])]
    task.save(); task.add(do="final", began=began, ended=time.time(), found="；".join(f"{c} {d:+.1%}" for c, d in both.items()), table=report.cells(rows))
    print("\n" + report.cells(rows))
    tested(task)
    if slow or wrong:
        raise Stop((f"输出错：{'、'.join(wrong)}。" if wrong else "") + (f"比最初慢的 case：{'、'.join(slow)}。一次次小的变慢加起来了：查清是哪次提交，补回来，或者在报告里写明代价。" if slow else ""))


def push(task):
    if not task.push:
        raise Stop("task.json 没有写推送到哪（push: \"远端 分支\"）")
    remote, branch = task.push.split()
    if branch in ("main", "master"):
        raise Stop("不推 main")
    tested(task)
    git(task.repo, "push", remote, f"HEAD:{branch}"); print(f"已推送到 {task.push}")


def tested(task):
    """The repository's own tests on what has been committed."""
    if not task.tests:
        return
    began = time.time()
    with Lease(task.gpus):
        r = subprocess.run(["bash", "-c", f"{f'. {task.env} && ' if task.env else ''}export PYTHONPATH={task.repo}:$PYTHONPATH && {task.tests}"], cwd=task.repo, capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    task.add(do="tests", began=began, ended=time.time(), found=last[:200]); print(f"仓库自己的测试：{last}")
    if r.returncode:
        raise Stop(f"仓库自己的测试没过：\n{(r.stdout + r.stderr)[-3000:]}")


def status(task, a):
    if not task.saved.get("table"):
        raise Stop("还没有开工：mf start")
    log = task.log(); saved = {}
    for e in log[max((i for i, e in enumerate(log) if e["do"] == "ship" and e.get("commit")), default=0):]:
        for case, r in e.get("cases", {}).items():
            for n in e.get("remove", ()):
                if "diff" in r["arms"].get(n, {}):
                    saved.setdefault(case, []).append(f"{n} {r['arms'][n]['diff'] / r['us']:+.1%}")
    print(f"{report.table(task.saved['table'])}\n\n{report.advice(task.saved['table'])}\n\n{report.spent(log)}")
    if saved:
        print("上次提交以来的移除实验：" + "；".join(f"{c}：{'，'.join(x)}" for c, x in saved.items()))
    print(f"全过程见 {task.folder / 'report.md'}")


# ---- helpers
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
    """What mf adds to a card: every case, and what became of the parts where the change helps most."""
    rows = "\n".join(f"  {c}：{r['us']:.0f} → {r['us'] + r['arms']['new']['diff']:.0f} us（{r['arms']['new']['diff'] / r['us']:+.1%}，{r['arms']['new']['verdict']}）" for c, r in found.items())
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


def main():
    ap = argparse.ArgumentParser(prog="mf", description="GPU kernel 优化：找差距 → 估值 → 改 → 比 → 提交。说明见 README.md")
    ap.add_argument("-C", default=".", metavar="目录", help="任务目录（有 task.json 的那个），默认当前目录")
    sub = ap.add_subparsers(dest="do", required=True); cases = dict(type=lambda t: t.split(","), metavar="a,b", help="只测这些 case")
    p = sub.add_parser("start", help="记下基线，扫全部 case：离参考时间多远，差在哪里"); p.add_argument("--plan", action="store_true", help="只算参考时间，还没有代码时用"); p.add_argument("--cases", **cases)
    p = sub.add_parser("run", help="改动和原版比；或者去掉一部分，看它值多少"); p.add_argument("idea", help="一句话：试什么，为什么")
    p.add_argument("--try", dest="tries", nargs="+", default=[], metavar="名字", help="几个写法一起比，代码里用环境变量 MF_ARM 区分"); p.add_argument("--remove", nargs="+", default=[], metavar="名字", help="移除实验：只看时间，不查输出")
    p.add_argument("--cases", **cases)
    p = sub.add_parser("ship", help="全部 case 都对、都不慢：提交"); p.add_argument("card", help="卡片文件，它就是提交信息"); p.add_argument("--push", action="store_true", help="跑功能测试，然后推送")
    sub.add_parser("final", help="停下来之前：全部提交加起来，和最初的基线比")
    sub.add_parser("status", help="现在的差距、移除实验、时间花在哪")
    a, task, began = ap.parse_args(), None, time.time()
    try:
        task = Task(a.C); {"start": start, "run": run, "ship": ship, "final": final, "status": status}[a.do](task, a)
    except (Stop, bench.Failure, RepoError) as e:
        print(f"\nmf {a.do}：{e}", file=sys.stderr)
        if task and not task.added and time.time() - began > 5:  # time went into it: it belongs to the history
            task.add(do=a.do, idea=getattr(a, "idea", ""), began=began, ended=time.time(), found=f"失败：{str(e).splitlines()[0][:160]}")
        return 1
    except FileNotFoundError as e:
        print(f"\nmf {a.do}：找不到 {e.filename}", file=sys.stderr)
        return 1
    return 0
