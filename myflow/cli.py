"""`mf` command line. Every repeated step of the flow is one command, so all lanes do it the same way.

Exit codes (as in README): 0 ok · 1 a check did not pass (the audit of mf report; also kb check, teachback check,
doc gen --check, and the command of mf run) · 2 error · 3 refused by a guard (budget, unanswered question, stopped,
stalled, close conditions not met).
"""

from __future__ import annotations

import argparse
import ast
import fcntl
import json
import math
import os
import random
import re
import shlex
import shutil
import statistics
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from myflow import __version__, asks, golden, guard, kb, render
from myflow.core import (DEFAULTS, LANG_ZH, PASS, PHASES, PKG_ROOT, LOOP_PHASES, TOUCHES, MfError, MfRefused, State,
                         append_event, atomic_write, audit_chain, contract_hash, file_hash, flocked, gate_key, geomean,
                         get_key, goalposts, lang_rule, refreezes, register, registry, save_task, set_key, sha16,
                         task_dir_of, CONFIG_KEYS, config_path, load_config, setting, tasks_root)
from myflow.gitops import (DEFAULT_IGNORE, changed_files, diffstat, ensure_worktree, git, is_ancestor, is_repo, merge,
                           pending_files, protect_problems, reset_detached, rev_parse, scope_violations, snapshot,
                           tree_blobs, write_patch)
from myflow.runner import (CALL_ZH, FP_PROBLEM, Lease, analyze_abba, analyze_rounds, build_env, case_call,
                           combine_kernels, combine_runs, env_mismatch, env_txt, expand, gate_passes, gate_snapshot,
                           install_signal_handlers, iqr, lease_holders, parse_ab, parse_env, parse_fp, parse_kernels,
                           parse_metrics, parse_perf, parse_pool, parse_res, purge_pycache, res_alerts, run_cmd,
                           smi_snapshot, speedup, tail)

MF = str(PKG_ROOT / "bin" / "mf")
# user rule 11-22 (model: 12-24): every agent / sub-agent is launched with this model at max reasoning effort
SUBAGENT_MODEL = 'Claude Opus 5.6、推理强度 max（runSubagent 传 model="Claude Opus 5.6 (copilot)"）'
NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}$")
LANE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
APPROACH_MAX_LINES = 15  # 用户 12-20: an approach card is read at a glance
# 用户 12-21 (K6): the lines of templates/APPROACH.md a card must fill (访存方式 became optional)
APPROACH_REQUIRED = ("参考", "瓶颈类型", "上限", "做法", "怎么验证")
APPROACH_ALIASES = {"上限": ("三层上限",)}  # 用户 12-21: 「三层上限」became 「上限」; the old label still counts
APPROACH_UPPER = ("「- 上限：」写可达峰值（torch.mm 实测 TFLOPS 或带宽脚本实测 TB/s，skills/myflow-kernel-opt/peak.py 测，"
                  "记在 SPEC 第 3 节）与本 kernel 现在的 TFLOPS 或读写带宽、占比")
APPROACH_HELP = "模板 templates/APPROACH.md，常见错误 skills/myflow-kernel-opt/common-mistakes.md"


# ---------------------------------------------------------------- helpers


def _st(ref) -> State:
    return State(ref if isinstance(ref, Path) else task_dir_of(ref))


def _lane(st: State, name: str) -> dict:
    if name not in st.lanes:
        raise MfError(f"unknown lane '{name}' in {st.id}; lanes: {', '.join(st.lanes) or '(none)'} (mf lane new)")
    return st.lanes[name]


def _run_dir(st: State, lane: str, kind: str) -> Path:
    d = st.dir / "runs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{lane}-{kind}-{os.urandom(2).hex()}"
    d.mkdir(parents=True)
    return d


def _ctx(st: State, lane: str, wt, run_dir, seed=0, gpu=None) -> dict:
    lane_dir = st.dir / "lanes" / lane
    for sub in ("tmp", "cache"):
        (lane_dir / sub).mkdir(parents=True, exist_ok=True)
    return {"wt": str(wt), "lane": lane, "task": st.id, "run": str(run_dir), "gpu": gpu, "seed": seed,
            "lane_dir": str(lane_dir), "task_dir": str(st.dir), "repo": st.task["repo"],
            "base": (st.freeze or {}).get("base") or st.task.get("base")}


@contextmanager
def _lane_lock(st: State, name: str):
    """One mf try / verify at a time per lane: refuse instead of letting two agents clobber one worktree."""
    path = st.dir / "lanes" / f".{name}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MfRefused(f"another mf command is already running on {name} (one try/verify per lane at a time)") from None
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _timeout(st: State, a=None) -> int:
    return int(getattr(a, "timeout", None) or st.task["budget"].get("timeout_s") or 1800)


def _pool(st: State):
    return parse_pool(st.task["gpu"].get("pool"))


def _who(st: State, lane: str, what: str) -> str:
    return f"{st.id}/{lane}/{what}"


def _resolve_commit(st: State, ref: str) -> str:
    """A milestone id (M3) or any git revision."""
    if ref and re.match(r"M\d{1,3}[a-z]?$", ref):
        c = st.ms_commit(ref)
        m = st.milestones.get(ref) or {}
        if not c and m.get("status") == "closing":  # pipelining: build on the candidate while it is reviewed
            c = m["prep"]["candidate"]
        if not c:
            raise MfError(f"milestone {ref} is neither closed nor closing (mf status {st.id})")
        return c
    return rev_parse(Path(st.task["repo"]), ref)


def _scope_base(st: State, ln: dict) -> str:
    """Scope/oracle checks are relative to a trusted start: the newest milestone the lane's start descends from, else
    the frozen base. Every change after it is checked. Without this, docs/tests legitimately added by a milestone would
    flag every later attempt. Trusted: a closed milestone's close commit (created only by mf ms close) or prep
    candidate, and the prep candidate of the milestone being closed (pipelining: the lane started while it was
    reviewed; a --tests lane's test changes in it were checked at prep and are explained at its close; if it is
    dropped instead, the lane falls back to the older milestones and those changes are flagged again)."""
    start = ln.get("start")
    if start:
        repo = Path(st.task["repo"])
        fb = st.freeze["base"]
        for m in ([st.open_ms] if st.open_ms else []) + list(reversed(st.closed_ms)):
            for c in ((m.get("close") or {}).get("commit"), (m.get("prep") or {}).get("candidate")):
                if c and (c == start or is_ancestor(repo, c, start)):
                    if fb != c and is_ancestor(repo, c, fb) and (fb == start or is_ancestor(repo, fb, start)):
                        return fb  # re-frozen after that milestone (the measurement changed): the new freeze is the oracle
                    return c
    return st.freeze["base"]


def _oracle_map(st: State, sbase: str) -> dict:
    globs = st.task["scope"]["protect"]
    if not globs or sbase == st.freeze["base"]:
        return st.freeze["protect"]
    return tree_blobs(Path(st.task["repo"]), sbase, globs)


def _oracle_check(st: State, ln: dict, wt, sbase: str, ignore) -> tuple:
    """(oracle problems, scope problems, tests changed) of a lane's tree against its trusted start. A lane created with
    --tests may change the tests of protected test files, never what the bench runs (ms.tests_only_change): those
    files are "tests changed", not problems; the closing review explains them (--tests-why)."""
    t = st.task
    protect = t["scope"]["protect"]
    frozen = _oracle_map(st, sbase) if protect else {}
    oracle, tests = (protect_problems(wt, frozen, protect) if protect else []), []
    if oracle and ln.get("tests"):
        from myflow import ms
        pins, repo, keep = ms.pins_now(st), Path(t["repo"]), []
        for p in oracle:
            path, _, what = p.rpartition(": ")
            if what == "modified" and ms.tests_only_change(repo, wt, path, frozen.get(path), pins):
                tests.append(path)
            else:
                keep.append(p)
        oracle = keep
    scope = scope_violations([f for f in changed_files(wt, sbase) if f not in tests], t["scope"]["allow"], protect,
                             ignore)
    return oracle, scope, tests


def lane_reference(st: State, ln: dict):
    """用户 12-20: the numbers a lane starts from, per case. Its start is the frozen base: the freeze's values; the
    candidate or close commit of a milestone (closed, or being closed) measured under this freeze: that milestone's
    cumulative acceptance measurement, the candidate arm (per case "b"). {"label", "values", "src"} or None."""
    fz, start = st.freeze or {}, ln.get("start")
    if not (fz and start):
        return None
    if start == fz.get("base"):
        return {"label": "冻结基线", "values": dict(fz.get("baseline") or {}), "src": {"freeze_seq": fz.get("seq")}}
    for m in ([st.open_ms] if st.open_ms else []) + list(reversed(st.closed_ms)):
        prep = m.get("prep") or {}
        if start not in ((m.get("close") or {}).get("commit"), prep.get("candidate")):
            continue
        n = (prep.get("cum") or {}).get("v")
        v = next((x for x in st.verifies if x.get("n") == n), None) if n is not None else None
        if not v or not st.same_epoch(v) or prep.get("freeze_seq") != fz.get("seq"):
            return None
        vals = {c: d["b"] for c, d in (v.get("per_case") or {}).items() if isinstance(d.get("b"), (int, float))}
        return {"label": m["id"], "values": vals, "src": {"verify": n}}
    return None


def case_bar(st: State) -> float:
    """How much slower a case may look before it is called slower: max(verify.max_case_regress, 2×the frozen base's
    noise); the noise unknown (用户 12-20: a freeze that ran the bench once): verify.max_case_regress."""
    mcr = float(st.task["verify"].get("max_case_regress", 0.02))
    noise = st.base_noise()[0]
    return max(mcr, 2 * noise) if noise is not None else mcr


def weight0(st: State) -> list:
    """用户 12-21 (A5): the frozen cases of weight 0 (metric.weights): an acceptance measurement does not time them
    (recorded as weight0, shown as —（权重 0，未测）); only the functional tests and path fingerprints watch them."""
    w = st.task["metric"].get("weights") or {}
    return render.case_order(c for c in (st.freeze or {}).get("baseline") or {} if c in w and float(w[c] or 0) == 0)


def slower_cases(st: State, metrics: dict, ref: dict) -> list:
    """Cases of `metrics` slower than `ref` by more than case_bar(st), slowest first."""
    d, bar, out = st.task["metric"].get("direction", "min"), case_bar(st), []
    for c, v in metrics.items():
        r = ref.get(c)
        if r and v and r > 0 and v > 0:
            sp = r / v if d == "min" else v / r
            if sp < 1 - bar:
                out.append((sp, c))
    return [c for _, c in sorted(out)]


def _cases_line(per_case: dict) -> str:
    items = sorted(per_case.items(), key=lambda kv: kv[1])
    if len(items) > 6:
        items = items[:3] + [("…", None)] + items[-3:]
    return " | ".join(f"{c} {render.fx(s)}" if s else c for c, s in items)


def _after(tdir: Path, lane=None) -> None:
    """Re-render views, then show the agent everything it must react to (alerts, user messages, gates)."""
    st = State(tdir)
    try:
        render.render_task(st)
        render.render_index()
    except Exception as e:  # views must never break the command that produced the facts
        print(f"[mf] render warning: {e}", file=sys.stderr)
    al = [a for a in guard.alerts(st) if (a["level"] in ("crit", "ask", "warn") or a["code"] in ("stop", "target_met"))
          and not (lane and a["code"] in guard.ORCHESTRATOR_ONLY)]  # a lane agent cannot talk to the user
    steers = st.unacked(lane)
    if not al and not steers:
        return
    print("──── mf 提醒（每次 mf 调用都会显示，处理后消失）────")
    for a in al[:8]:
        print(f"{render.ICON[a['level']]} {a['level']:<4} {a['msg']}")
    for s in steers:
        who = f"lane {s['lane']}" if s["lane"] else "全体"
        print(f"📨 用户留言 #{s['n']}（{render.age(time.time() - s['t'])} 前，{who}）：{s['text']}")
        print(f"   处理后回执：{MF} note {st.id} --ack {s['n']} \"<如何处理>\"")


def _parse_value(v: str):
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return v


def _set(tdir: Path, pairs: list, why: str, by: str) -> list:
    st = State(tdir)
    task = json.loads((tdir / "task.json").read_text(encoding="utf-8"))
    changed = []
    for key, value in pairs:
        old = get_key(st.task, key)
        if old == value:
            continue
        set_key(task, key, value)
        refreeze = bool(st.freeze) and refreezes(key)
        append_event(tdir, "contract.change", why, by=by, key=key, old=old, new=value, refreeze=refreeze)
        changed.append((key, old, value, refreeze))
    save_task(tdir, task)
    return changed


# ---------------------------------------------------------------- task lifecycle


def cmd_new(a):
    if not NAME_RE.match(a.id):
        raise MfError("task id: lowercase letters/digits/._- (2-64 chars)")
    if a.id in registry():
        raise MfError(f"task '{a.id}' already exists at {registry()[a.id]['dir']}")
    repo = Path(a.repo).expanduser().resolve()
    if not is_repo(repo):
        raise MfError(f"{repo} is not a git repository")
    tdir = Path(a.dir).expanduser().resolve() if a.dir else tasks_root() / a.id
    if tdir.exists() and any(tdir.iterdir()):
        raise MfError(f"{tdir} exists and is not empty")
    task = json.loads(json.dumps(DEFAULTS))
    task["tests"]["golden"] = True  # 用户 12-20: new tasks record the golden from the freeze on (old ones keep theirs)
    if a.from_file:
        tpl = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
        tpl = {k: v for k, v in tpl.items() if not k.startswith("_")}
        from myflow.core import deep_merge
        deep_merge(task, tpl)
    task.update(id=a.id, title=a.title or task.get("title") or a.id, goal=a.goal or task.get("goal", ""),
                repo=str(repo), parent=a.parent)
    if a.target:
        task["metric"]["target"] = a.target
    rule = lang_rule(task)
    if rule:  # what this task publishes there must be in that language
        task["git"]["lang"] = task["doc"]["lang"] = rule[1]
    for sub in ("runs", "notes", "lanes", "tools", "wt"):
        (tdir / sub).mkdir(parents=True, exist_ok=True)
    save_task(tdir, task)
    spec = (PKG_ROOT / "templates" / "SPEC.md").read_text(encoding="utf-8")
    for k in ("id", "title", "goal", "repo"):
        spec = spec.replace("{{" + k + "}}", str(task[k]))
    atomic_write(tdir / "SPEC.md", spec)
    register(a.id, tdir)
    append_event(tdir, "task.new", task["title"], by="agent", repo=str(repo), parent=a.parent)
    append_event(tdir, "phase", "创建任务", by="mf", phase="spec", round=1)
    print(f"created task {a.id}: {tdir}")
    if rule:
        print(f"语言规则：在 {rule[0]} 开发 / 推送到 {rule[0]} 时，文档、提交信息、PR 描述一律用{LANG_ZH.get(rule[1], rule[1])}"
              f"（已设 git.lang = doc.lang = {rule[1]}）")
    print(f"next: 1) 填 {tdir}/task.json（commands/parse/scope/metric）或用 `mf set`  2) 写 SPEC.md（尤其第 7、8 节）\n"
          f"      3) {MF} brief {a.id} --ask \"<一句话复述目标+关键假设+待确认问题>\"  4) 等用户回复后 {MF} decide {a.id} --gate spec \"<用户原话>\"")
    _after(tdir)


def cmd_set(a):
    tdir = task_dir_of(a.task)
    pairs = []
    for item in a.pairs:
        if "=" not in item:
            raise MfError(f"expected key=value, got {item!r}")
        k, v = item.split("=", 1)
        pairs.append((k.strip(), _parse_value(v)))
    asks.check_set(pairs)
    bad = [k for k, _ in pairs if asks.irreversible_key(k)] if a.by != "user" else []
    why = asks.refusal(State(tdir), f"mf set {'、'.join(bad)}（改目标、度量契约或放宽验收）") if bad else None
    if why:  # 用户 12-21 (A1)
        raise MfRefused(why)
    for key, old, new, refreeze in _set(tdir, pairs, a.why or "", a.by):
        print(f"{key}: {json.dumps(old, ensure_ascii=False)} -> {json.dumps(new, ensure_ascii=False)}"
              + ("   ⚠ 已冻结：度量契约变了，需重新 mf freeze" if refreeze else ""))
    _after(tdir)


def cmd_brief(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    text = " ".join(a.text).strip()
    if getattr(a, "digest", False):  # 用户 12-20: the digest is the report (and what to relay to the user)
        if a.ask or a.gate or a.lane:
            raise MfError("--digest is a task-level report: drop --ask / --gate / --lane")
        from myflow import digest
        body = digest.lines(st, digest.since(st))
        print("\n".join(body + ([f"补充：{text}"] if text else [])))
        text = " ｜ ".join(body) + (f" ｜ 补充：{text}" if text else "")
    elif not text:
        raise MfError("mf brief <task> \"<text>\" (or --digest [\"<one more sentence>\"])")
    if len(text) > 600:
        print("[mf] brief 超过 600 字已截断：brief 是给人一眼看的，细节请写文件并用 mf note --file", file=sys.stderr)
        text = text[:600] + "…"
    if (a.ask or a.gate) and a.lane:
        raise MfError("--ask / --gate are task-level (questions belong to the orchestrator), drop --lane")
    default = (getattr(a, "default", None) or "").strip()  # 用户 12-21 (A1)
    if default and not a.ask:
        raise MfError("--default is the recommended answer of a question: use it with --ask")
    phase = "plan" if a.ask and st.freeze and st.phase in ("freeze", "survey") else st.phase
    if a.ask and phase == "plan" and st.freeze:
        from myflow import ms
        notice = ms.plan_notice(st)
        if ms.ensure_plan_gate(st, st.round):  # user rules 11-22 / 12-20: the first plan, or one on the pushed promise
            append_event(tdir, "brief", text, lane=a.lane, by="agent", phase=phase, round=st.round, ask=False)
            print(f"gate【{gate_key(phase, st.round)}】不需要问用户：{notice}；brief 已作为通知记录")
            _after(tdir, a.lane)
            return
    if a.ask and phase == "spec":  # user rule 11-22: the push target is confirmed together with the requirements
        from myflow import ms
        key = ms.spec_push_key(st)
        if key:
            text += f"（推送目标：{st.task['git']['url']} 分支 {ms.remote_branch(st)}，含里程碑 tag；批准需求即同时批准推送到这里）"
        else:
            print("[mf] ⚠ git.url / git.branch 未设置：先 mf set 推送目标并写进 SPEC，批准需求时一并确认；"
                  "否则首次推送还要单独问用户一次", file=sys.stderr)
    for key in a.gate or []:  # mf's own question, now put to the user: from here on it is the user's turn
        g = st.gates.get(key)
        if not g or g.get("state") != "pending":
            raise MfError(f"no pending question '{key}'; pending: {[x['key'] for x in st.pending_gates()] or 'none'}")
    append_event(tdir, "brief", text, lane=a.lane, by="agent", phase=phase, round=st.round, ask=a.ask,
                 **({"default": default[:300]} if default and a.ask else {}))
    for key in a.gate or []:
        append_event(tdir, "gate.asked", "", by="agent", gate=key, via="chat")
        print(f"【{key}】已转达给用户；用户答复后：{MF} decide {st.id} --gate {key} \"<用户原话>\"")
    if a.ask:
        print(f"gate【{gate_key(phase, st.round)}】已挂起：请向用户展示这段 brief 并等待回复；"
              f"回复后：{MF} decide {st.id} --gate {gate_key(phase, st.round)} \"<用户原话>\"")
        if default:
            n = asks.default_min(st)
            print(f"默认答案「{default[:120]}」：" + (f"{n:g} 分钟（ask.default_min）没答复就由 mf 按它记下决定、可撤回的工作照常继续；"
                                                   "推送、再冻结、改目标、结束任务等不可撤回的操作仍等用户确认" if n > 0 else
                                                   "ask.default_min=0：不会自动生效，只是标出来"))
    _after(tdir, a.lane)


def cmd_decide(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    if a.delegate is not None:
        return _delegate(tdir, st, a.delegate, a.quote or " ".join(a.text).strip())
    gate = a.gate
    if gate == "auto":
        pend = st.pending_gates()
        if len(pend) != 1:
            raise MfError(f"--gate auto needs exactly one pending gate; pending: {[g['key'] for g in pend]}")
        gate = pend[0]["key"]
    elif gate and gate in PHASES:
        gate = gate_key(gate, st.round)
    extra = {}
    if gate == "spec":
        from myflow import ms
        extra["spec_hash"] = file_hash(tdir / "SPEC.md")
        extra["push_key"] = ms.spec_push_key(st)
    quote = a.quote or ""
    if a.default:
        dl = st.delegated()
        if not dl:
            raise MfRefused("没有生效的用户授权（mf decide --delegate）：这件事要先问用户")
        by, quote = "default", dl["quote"]
        extra["delegation_t"] = dl["t"]
    else:
        by = a.by or ("user" if gate else "agent")
    with flocked(tdir / ".asks.lock"):  # 用户 12-21 (A1): never interleaved with a default answer being recorded
        taken = State(tdir).timeouts.get(gate) or [] if gate else []
        append_event(tdir, "decide", " ".join(a.text).strip(), by=by, gate=gate, quote=quote, **extra)
    print(f"decision recorded{(' for gate ' + gate) if gate else ''} (by {by})")
    if taken and by == "user":
        print(f"【{gate}】用户确认了按默认答案超时生效的决定（默认：{'；'.join('「' + x['text'][:120] + '」' for x in taken)}）："
              "若与默认答案不同，撤回按默认做的部分")
    _after(tdir)


def _delegate(tdir: Path, st: State, hours: float, quote) -> None:
    """The user lets the orchestrator decide by the defaults for a while; every such decision stays listed for review."""
    if hours <= 0:
        append_event(tdir, "delegate", "授权结束", by="user", until=0)
        print(f"授权已结束：之后需要确认的问题照常问用户（期间按默认值决定的 {len(st.default_decisions())} 项见 mf status {st.id}）")
    else:
        if not quote:
            raise MfError("mf decide <task> --delegate HOURS \"<the user's exact words>\"")
        until = time.time() + hours * 3600
        append_event(tdir, "delegate", f"用户授权 {hours:g} 小时内按默认值决定", by="user", until=until, quote=quote)
        print(f"授权至 {time.strftime('%m-%d %H:%M', time.localtime(until))}：期间需要确认的问题由编排者按默认值（推荐项）决定，"
              f"用 {MF} decide {st.id} [--gate <key>] --default \"<选了什么、为什么>\"；这些决定会单独列出，供用户回来过目")
    _after(tdir)


def auto_phase(st: State, phase: str, why: str) -> None:
    """Phases follow the actions (user request 11-22); `mf report --done` finishes.
    Planning a milestone after a round was integrated, or after the task was done (more work asked for), starts the next
    round: mf await, the stall signals and the report reminders watch it again. Gates still apply."""
    if phase not in PHASES or st.phase not in PHASES:
        return
    cur, new, rnd = PHASES.index(st.phase), PHASES.index(phase), st.round
    if new <= cur:
        if not (phase == "plan" and st.phase in ("integrate", "report", "done")):
            return
        rnd += 1
    from myflow import ms
    for p in PHASES[cur:new]:
        r = 1 if p == "spec" else st.round
        if st.gate_mode(p) == "ask" and not st.gate_ok(p, r) and not (p == "plan" and ms.ensure_plan_gate(st, r)):
            return  # the gate decides; the action reports what is missing
    append_event(st.dir, "phase", why, by="mf", phase=phase, round=rnd)


# ---------------------------------------------------------------- measurement


def _bench(st: State, ctx: dict, cmd_key: str, lease: Lease, out_dir: Path, timeout: int, cases=None,
           refs: bool = False) -> dict:
    """One frozen bench invocation with idle gates around it. Raw log + parsed metrics stay in out_dir. cases (用户
    12-20): time only these, MF_CASES=<a,b,...> tells the bench; a bench that ignores it times all, and mf keeps only
    these (res["cases"]). refs (用户 12-21): MF_REFS=1, the bench also times its reference implementation (MF_REF):
    the freeze's runs only."""
    t = st.task
    cmd = t["commands"].get(cmd_key)
    if not cmd:
        raise MfError(f"commands.{cmd_key} is empty")
    ctx = dict(ctx, **lease.gpu_fields(), run=str(out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    env = build_env(t, ctx)
    if cases is not None:
        env["MF_CASES"] = ",".join(sorted(cases))
    if refs:
        env["MF_REFS"] = "1"
    target = lease.gpus if len(lease.gpus) > 1 else lease.gpu  # a multi-GPU lease gates every GPU
    before = gate_snapshot(target, t["gpu"], settle_s=float(t["gpu"].get("settle_s", 30)))
    hook_rc = None
    if t["commands"].get("gate"):
        hook_rc = run_cmd(expand(t["commands"]["gate"], ctx), ctx["wt"], env, out_dir / "gate.log", 120)["rc"]
    res = run_cmd(expand(cmd, ctx), ctx["wt"], env, out_dir / "out.log", timeout, purge=True)
    after = gate_snapshot(target, t["gpu"], after=True)
    res.update(**lease.gpu_fields(), gate_before=before, gate_after=after, gate_hook_rc=hook_rc,
               gate_ok=gate_passes(before) and gate_passes(after) and hook_rc in (None, 0))
    try:
        text = Path(res["log"]).read_text(encoding="utf-8", errors="replace")
        env_ = parse_env(text)  # 用户 12-21 (B4): the measurement environment the run printed
        if env_:
            res["env"] = env_
        kernels = parse_kernels(text)  # 用户 12-21 (D1): per case, the kernels of its path and their times
        if kernels:
            res["kernels"] = [r for r in kernels if cases is None or r["case"] in cases]
        res["metrics"], samples = parse_metrics(text, t["parse"], ctx)
        if cases is not None:
            res["cases"] = sorted(cases)
            res["metrics"] = {c: v for c, v in res["metrics"].items() if c in res["cases"]}
        atomic_write(out_dir / "mf_parsed.json", json.dumps({"metrics": res["metrics"], "samples": samples,
                                                             **({"cases": res["cases"]} if cases is not None else {})},
                                                            indent=1))
    except (OSError, ValueError, KeyError, MfError) as e:
        res["metrics"], res["parse_error"] = {}, str(e)
    return res


def _slim(res: dict) -> dict:
    keep = ("rc", "dur", "timeout", "log", "gpu", "gpus", "gate_before", "gate_after", "gate_ok", "gate_hook_rc",
            "parse_error", "golden_out", "cases", "env", "kernels")
    return {k: res[k] for k in keep if k in res}


def _freeze_ref(st: State) -> dict:
    """Per case, the reference implementation's time at freeze (MF_REF, timed in the same process as the metric):
    the median over the freeze's bench runs. Empty when the bench prints no reference."""
    vals = {}
    for log in sorted(Path(str((st.freeze or {}).get("run") or "/nonexistent")).glob("bench*/out.log")):
        for c, d in parse_perf(log.read_text(encoding="utf-8", errors="replace"), st.task.get("perf") or {}).items():
            if d.get("ref_us"):
                vals.setdefault(c, []).append(d["ref_us"])
    out = {c: statistics.median(v) for c, v in vals.items()}
    # 用户 12-21 (A5): a freeze --add-cases did not time its carried cases: their reference time is the earlier one's
    return dict((st.freeze or {}).get("ref_carried") or {}, **out)


def _regime(st: State, log, ref0: dict, cases=None):
    """Geomean over cases of this run's reference time / its freeze time; None when too few cases have one (a run
    that timed only some cases, MF_CASES: at least min(3, how many of them have one))."""
    d = parse_perf(Path(str(log)).read_text(encoding="utf-8", errors="replace"), st.task.get("perf") or {})
    cs = [c for c in d if c in ref0 and d[c].get("ref_us")]
    need = max(3, len(ref0) // 2) if cases is None else max(1, min(3, len(set(cases) & set(ref0))))
    if len(cs) < need:
        return None
    return math.exp(sum(math.log(d[c]["ref_us"] / ref0[c]) for c in cs) / len(cs))


def _bench_steady(st: State, ctx: dict, lease: Lease, out_dir: Path, timeout: int, ref0: dict, redone: list,
                  cases=None) -> dict:
    """_bench, redone while the machine is in another state: the run's reference implementation (fixed code timed in
    the same process) is off its freeze time by more than verify.max_regime. Seen: a host-level clock cap made whole
    runs 15-22% slower for 10-30 minutes with every GPU idle around the run. The criterion ignores the measured code,
    so a redo is not shopping; the disturbed runs are kept next to the run (`<run>~<k>`) and listed in abba.json."""
    v = st.task["verify"]
    lim, tries, wait = float(v.get("max_regime", 0.02)), int(v.get("regime_retries", 8)), int(v.get("regime_wait_s", 300))
    for k in range(tries + 1):
        r = _bench(st, ctx, "bench", lease, out_dir, timeout, cases=cases)
        if not ref0 or r["rc"] != 0 or r["timeout"] or not r["gate_ok"]:
            return r
        g = r["regime"] = _regime(st, r["log"], ref0, cases)
        if g is None or abs(g - 1) <= lim:
            return r
        if k == tries:
            r["regime_failed"] = True
            return r
        kept = out_dir.with_name(f"{out_dir.name}~{k + 1}")
        shutil.rmtree(kept, ignore_errors=True)
        out_dir.rename(kept)
        redone.append({"run": out_dir.name, "regime": round(g, 4), "log": str(kept / "out.log")})
        print(f"[mf] {out_dir.name}：对照实现是冻结时的 {g:.3f}×（超出 ±{render.pctg(lim)}）：机器状态不同，{wait}s 后重跑这一轮",
              flush=True)
        time.sleep(wait)
    return r


def _regime_reason(r: dict, label: str, st: State) -> str:
    v = st.task["verify"]
    return (f"{label} 重跑 {v.get('regime_retries', 8)} 次后对照实现仍是冻结时的 {r.get('regime', 0):.3f}×"
            f"（超出 ±{render.pctg(v.get('max_regime', 0.02))}）：机器状态没有恢复，结果无效；稍后重跑")


def _correctness(st: State, ctx: dict, wt, out: Path, timeout: int, key: str = "correctness",
                 golden_in: bool = True) -> dict:
    """One functional run. With tests.golden on (用户 12-18) the tests get MF_GOLDEN_OUT = <out>/golden (new, empty)
    and, unless golden_in is False (the freeze), MF_GOLDEN_IN = the current golden; res["golden_out"] is that dir."""
    cmd = st.task["commands"].get(key)
    if not cmd:
        raise MfError(f"commands.{key} is empty: correctness must be defined before any measurement")
    with Lease(_pool(st), exclusive=False, who=_who(st, ctx["lane"], key), gpu_cfg=st.task["gpu"],
               wait_s=st.task["gpu"].get("wait_s", 3600)) as L:
        c = dict(ctx, **L.gpu_fields())
        env = build_env(st.task, c)
        if golden.enabled(st.task):
            env.update(golden.env(st, out / "golden", with_in=golden_in))
        res = run_cmd(expand(cmd, c), wt, env, out / "out.log", timeout, purge=True)
        res.update(L.gpu_fields())
        if golden.enabled(st.task):
            res["golden_out"] = str(out / "golden")
    return res


def cpu_run(st: State, ctx: dict, wt, cmd: str, log: Path, timeout: int) -> dict:
    """A command that must not use a GPU (commands.static_check, forbid, fingerprint): no lease, and the gpu.env
    variable emptied (HIP also reads CUDA_VISIBLE_DEVICES, so that one goes too)."""
    t = st.task
    env = build_env(t, ctx)
    gpu_env = t["gpu"].get("env") or "HIP_VISIBLE_DEVICES"
    env[gpu_env] = ""
    if gpu_env != "CUDA_VISIBLE_DEVICES":
        env.pop("CUDA_VISIBLE_DEVICES", None)
    return run_cmd(expand(cmd, ctx), wt, env, log, timeout)


def out_tail(log, n: int = 5) -> str:
    """The last n non-empty lines a command printed (without the command line and rc line mf adds to its log)."""
    lines = [ln.strip() for ln in tail(log, n + 6).splitlines()
             if ln.strip() and not ln.startswith(("$ ", "# cwd=", "# rc="))]
    return " / ".join(lines[-n:])[-600:] or "（没有输出）"


def forbid_check(st: State, ctx: dict, wt, out_dir: Path):
    """用户 12-20: commands.forbid, the implementation rules a machine can check (pass / fail only), CPU only, with
    budget.forbid_timeout_s (300 s). {rc, dur, timeout, log}, or None when it is not set."""
    cmd = (st.task["commands"].get("forbid") or "").strip()
    if not cmd:
        return None
    return cpu_run(st, ctx, wt, cmd, out_dir / "out.log", int(st.task["budget"].get("forbid_timeout_s") or 300))


def fp_cmd(st: State) -> str:
    return (st.task["commands"].get("fingerprint") or "").strip()


def tree_key(st: State, commit: str, cmd: str) -> str:
    """What a CPU-only tool's result depends on: the runtime tree of `commit` (+ the command and env)."""
    from myflow import ms
    repo, pins = Path(st.task["repo"]), ms.pins_now(st)
    pins["bench_split"] = ms.bench_split(repo, commit, pins)
    return sha16(f"{ms.runtime_hash(repo, commit, pins)}|{cmd}|{json.dumps(st.task.get('env') or {}, sort_keys=True)}")


def fp_key(st: State, commit: str) -> str:
    """用户 12-20: fingerprints are cached by runtime tree (+ the command and env that compute them)."""
    return tree_key(st, commit, fp_cmd(st))


def fp_cached(st: State, commit: str):
    try:
        return json.loads((st.dir / "fp" / f"{fp_key(st, commit)}.json").read_text(encoding="utf-8"))["fp"]
    except (OSError, ValueError, KeyError, TypeError, MfError):
        return None


def fp_store(st: State, commit: str, fps: dict, log) -> None:
    atomic_write(st.dir / "fp" / f"{fp_key(st, commit)}.json",
                 json.dumps({"commit": commit, "fp": fps, "log": str(log), "t": time.time()}, indent=1, ensure_ascii=False))


def fp_run(st: State, ctx: dict, wt, out_dir: Path) -> tuple:
    """commands.fingerprint in worktree `wt`, CPU only: ({case: hash} or None when it failed, run result)."""
    r = cpu_run(st, ctx, wt, fp_cmd(st), out_dir / "out.log", _timeout(st))
    if r["rc"] != 0 or r["timeout"]:
        return None, r
    return parse_fp(Path(r["log"]).read_text(encoding="utf-8", errors="replace")), r


@contextmanager
def _cpu_tree(st: State, commit: str, out_dir=None, kind: str = "fp"):
    """The task's own clean worktree wt/_fp at `commit`, one user at a time, after commands.setup, for CPU-only tools
    whose results are cached by runtime tree: yields (wt, ctx, out_dir, why setup failed or "")."""
    with flocked(st.dir / "wt" / ".fp.lock"):
        wt = st.dir / "wt" / "_fp"
        ensure_worktree(Path(st.task["repo"]), wt, commit)
        reset_detached(wt, commit, "fd")
        out_dir = out_dir or _run_dir(st, "_fp", kind)
        ctx = _ctx(st, "_fp", wt, out_dir)
        bad = ""
        if st.task["commands"].get("setup"):
            r = run_cmd(expand(st.task["commands"]["setup"], ctx), wt, build_env(st.task, ctx),
                        out_dir / "setup" / "out.log", _timeout(st))
            if r["rc"] != 0:
                bad = f"setup rc={r['rc']}，{r['log']}"
        yield wt, ctx, out_dir, bad


def fp_of(st: State, commit: str, wt=None, ctx=None, out_dir=None) -> tuple:
    """(fingerprints of `commit` or None, how): from the cache, else computed in `wt` (a clean worktree at `commit`)
    or in the task's own worktree wt/_fp (one at a time), and cached."""
    hit = fp_cached(st, commit)
    if hit is not None:
        return hit, "缓存"
    if wt is None:
        with _cpu_tree(st, commit, out_dir) as (wt, ctx, out_dir, bad):
            if bad:
                return None, bad
            fps, r = fp_run(st, ctx, wt, out_dir)
    else:
        fps, r = fp_run(st, ctx, wt, out_dir)
    if fps is None:
        return None, f"rc={r['rc']}{'（超时）' if r.get('timeout') else ''}，{r['log']}"
    fp_store(st, commit, fps, r["log"])
    return fps, "现算"


def res_cmd(st: State) -> str:
    return (st.task["commands"].get("resources") or "").strip()


def res_run(st: State, ctx: dict, wt, out_dir: Path) -> dict:
    """用户 12-21 (B5): commands.resources in `wt`, CPU only, budget.forbid_timeout_s: {rc, dur, timeout, log, res}
    with res = {kernel: {field: number}} (parse_res), or None when it failed."""
    r = cpu_run(st, ctx, wt, res_cmd(st), out_dir / "out.log", int(st.task["budget"].get("forbid_timeout_s") or 300))
    ok = r["rc"] == 0 and not r["timeout"]
    return dict(r, res=parse_res(Path(r["log"]).read_text(encoding="utf-8", errors="replace")) if ok else None)


def res_of(st: State, commit: str) -> tuple:
    """(resources of `commit` or None, how): cached by runtime tree (+ the command and env), else computed in the
    task's own clean worktree wt/_fp (as fp_of)."""
    path = st.dir / "res" / f"{tree_key(st, commit, res_cmd(st))}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["res"], "缓存"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with _cpu_tree(st, commit, kind="res") as (wt, ctx, out_dir, bad):
        if bad:
            return None, bad
        r = res_run(st, ctx, wt, out_dir / "resources")
    if r["res"] is None:
        return None, f"rc={r['rc']}{'（超时）' if r.get('timeout') else ''}，{r['log']}"
    atomic_write(path, json.dumps({"commit": commit, "res": r["res"], "log": r["log"], "t": time.time()}, indent=1,
                                  ensure_ascii=False))
    return r["res"], "现算"


def try_resources(st: State, ln: dict, ctx: dict, wt, run_dir: Path) -> dict:
    """用户 12-21 (B5): commands.resources on the attempt, compared with the lane's start: {rc, dur, log, kernels,
    alerts: ["k1 spill 0→12", ...], note}. Warnings only: never changes the attempt's status."""
    r = res_run(st, ctx, wt, run_dir / "resources")
    out = {"rc": r["rc"], "dur": r["dur"], "log": r["log"], "ref": ln["start"]}
    if r["res"] is None:
        out["note"] = (f"资源检查出错（commands.resources rc={r['rc']}{'，超时' if r['timeout'] else ''}）：只提醒，"
                       f"{out_tail(r['log'])}")
        return out
    try:
        start, how = res_of(st, ln["start"])
    except MfError as e:  # e.g. the start's worktree cannot be made: a warning tool never stops the attempt
        start, how = None, str(e)[:200]
    if start is None:
        out["note"] = f"lane 起点的资源算不出（{how}）：只看新出现的 spill、v_pk 与循环内 vmcnt(0)"
    out.update(kernels=len(r["res"]), alerts=res_alerts(start or {}, r["res"]))
    return out



def _try_carry(st: State, ln: dict, ctx: dict, wt, run_dir: Path) -> tuple:
    """用户 12-20: the cases of an attempt whose path fingerprint equals the lane start's are not timed; their
    self-test number is the start's (lane_reference). Returns ({case: value}, info for the record)."""
    ref = lane_reference(st, ln)
    if not ref:
        return {}, {"note": "起点不是冻结基线或里程碑，没有可沿用的数：全部计时"}
    ref_fp, how = fp_of(st, ln["start"])
    if ref_fp is None:
        return {}, {"note": f"起点 {ln['start'][:10]} 的指纹算不出（{how}）：全部计时"}
    fps, r = fp_run(st, ctx, wt, run_dir / "fingerprint")
    info = {"rc": r["rc"], "log": r["log"], "dur": r["dur"]}
    if fps is None:
        return {}, dict(info, note=f"指纹命令出错（rc={r['rc']}{'，超时' if r['timeout'] else ''}）：全部计时")
    same = {c: ref["values"][c] for c in st.freeze["baseline"]
            if c in ref["values"] and fps.get(c) and fps[c] == ref_fp.get(c)}
    info.update(same=len(same), changed=len(st.freeze["baseline"]) - len(same), ref=ref["label"], src=ref["src"])
    return same, info


def forbid_problem(r: dict, st: State) -> str:
    if r.get("timeout"):
        return (f"禁忌检查（commands.forbid）超时 {int(st.task['budget'].get('forbid_timeout_s') or 300)}s"
                f"（budget.forbid_timeout_s）：{r['log']}")
    return f"违反实现禁忌（commands.forbid rc={r['rc']}）：{out_tail(r['log'])}"


def _refreeze_golden_note(st: State) -> None:
    """用户 12-18: after a re-freeze the freeze's golden is the current one (the most recently recorded); for
    information, how its rows differ from the latest milestone's golden."""
    mg, fg = ((st.last_ms or {}).get("close") or {}).get("golden"), (st.freeze or {}).get("golden")
    if not (mg and fg):
        return
    try:
        c = golden.compare(golden.load(fg), golden.load(mg), golden.growth(st.task), {"correctness"})
    except MfError as e:
        print(f"[mf] ⚠ {e}", file=sys.stderr)
        return
    moved = sorted(c["changed"] + c["suspicious"])
    if moved:
        print(f"[mf] 冻结基线上的用例输出与 {st.last_ms['id']} 的金标有 {len(moved)} 行不同（{'、'.join(moved[:3])}"
              f"{' …' if len(moved) > 3 else ''}）：之后以冻结基线的金标为准")


IDLE_POLL_S = 30  # 用户 12-18: how often mf freeze re-reads a busy machine


def _wait_machine_idle(st: State) -> None:
    """用户 12-18: the baseline every later number is compared with is measured on an idle machine, every GPU and not
    only the pool (jobs of other containers are visible only in rocm-smi): busy GPUs are listed and re-read every
    IDLE_POLL_S seconds for up to gpu.wait_s, then the freeze is refused; without telemetry mf warns and goes on."""
    cfg = st.task["gpu"]
    mu, mv, wait_s = cfg.get("max_use", 5), cfg.get("max_vram", 20), float(cfg.get("wait_s", 3600))
    end, told = time.time() + wait_s, False
    while True:
        known = {g: s for g, s in (smi_snapshot() or {}).items() if s.get("use") is not None}
        if not known:
            print("[mf] ⚠ 拿不到 GPU 遥测（rocm-smi）：无法确认整机空闲，照常冻结", file=sys.stderr)
            return
        busy = [(g, s) for g, s in sorted(known.items()) if s["use"] > mu or (s.get("vram") or 0) > mv]
        if not busy:
            if told:
                print("[mf] 整机已空闲，开始冻结", flush=True)
            return
        txt = "、".join(f"GPU{g}（use {s['use']:g}%，vram {s.get('vram') or 0:g}%）" for g, s in busy)
        left = end - time.time()
        if left <= 0:
            raise MfRefused(f"冻结前要整机空闲，但 {txt}一直忙（门槛 use ≤{mu}%、vram ≤{mv}%；别的容器的作业只能这样看到），"
                            f"已等 {wait_s:g}s（gpu.wait_s）：等它们结束后再 {MF} freeze {st.id}；"
                            f"确实不需要整机空闲时 {MF} set {st.id} freeze.idle_machine=false")
        if not told:
            print(f"[mf] 冻结前要整机空闲，现在忙：{txt}（别的容器的作业只能这样看到）；每 {IDLE_POLL_S:g}s 重查，"
                  f"最多等 {wait_s:g}s（gpu.wait_s）…", file=sys.stderr, flush=True)
            told = True
        time.sleep(max(0.0, min(IDLE_POLL_S, left)))


def _add_cases_check(st: State, base: str) -> dict:
    """用户 12-21 (A5): mf freeze --add-cases only when the new base runs the code of the last freeze's (they differ at
    most in documents, tests and the bench) and the fingerprint tool works: then the old cases whose path fingerprint
    did not change keep that freeze's values and only the new or changed cases are timed (MF_CASES). Refuses saying
    why otherwise."""
    fz = st.freeze
    if not fz:
        raise MfRefused("--add-cases 要有上一次冻结：第一次冻结不带 --add-cases")
    if not fp_cmd(st):
        raise MfRefused("--add-cases 要靠路径指纹判断旧 case 变没变，但 commands.fingerprint 没设：不带 --add-cases 整体重新冻结")
    from myflow import ms
    if base != fz["base"] and not ms.same_code(st, fz["base"], base):
        raise MfRefused(f"新基线 {base[:10]} 与上一次冻结的基线 {fz['base'][:10]} 的运行时代码不同（不只差文档 / 用例 / bench，"
                        "或不是在它之后的提交）：旧 case 的数不能沿用，不带 --add-cases 整体重新冻结")
    old_fp = fz.get("fp")
    if old_fp is None:
        old_fp, how = fp_of(st, fz["base"])
        if old_fp is None:
            raise MfRefused(f"上一次冻结的基线 {fz['base'][:10]} 的路径指纹算不出（{how}）：不带 --add-cases 整体重新冻结")
    return {"prev": dict(fz), "old_fp": old_fp, "ref0": _freeze_ref(st)}


def _freeze_bench(st: State, a, ctx: dict, run_dir: Path, timeout: int, cases=None) -> tuple:
    """The freeze's bench runs (and bench_quick) on an exclusive lease; cases (用户 12-21, A5, --add-cases): time only
    these (MF_CASES). Returns (runs, quick, envs, where)."""
    t = st.task
    runs, quick, envs = [], None, []
    with Lease(_pool(st), exclusive=True, who=_who(st, "_baseline", "freeze"), gpu_cfg=t["gpu"], prefer=a.gpu,
               wait_s=t["gpu"].get("wait_s", 3600)) as L:
        for i in range(a.repeats):
            b = _bench(st, ctx, "bench", L, run_dir / f"bench{i + 1}", timeout, cases=cases, refs=True)
            envs.append({"arm": f"第 {i + 1} 遍", "env": b.get("env") or {}, "kernels": b.get("kernels")})
            if b["rc"] != 0 or b["timeout"]:
                raise MfError(f"bench failed on baseline (rc={b['rc']}): {b['log']}\n{tail(b['log'])}")
            if not b["gate_ok"]:
                raise MfError(f"{render.gpu_txt(L.gpu, L.gpus)} not idle during baseline run {i + 1} "
                              f"(before={b['gate_before']}, after={b['gate_after']}); raw kept in {run_dir}")
            if not b["metrics"]:
                raise MfError(f"no metrics parsed from {b['log']} (parse={t['parse']}).\n{tail(b['log'])}")
            runs.append(b["metrics"])
        if t["commands"].get("bench_quick"):
            q = _bench(st, ctx, "bench_quick", L, run_dir / "quick", timeout)
            quick = q["metrics"] if q["rc"] == 0 and q["gate_ok"] else None
        where = L.gpu_fields()
    return runs, quick, envs, where


def cmd_freeze(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    t = st.task
    why = asks.refusal(st, "冻结后再冻结" + ("（--add-cases）" if getattr(a, "add_cases", False) else "")) if st.freeze \
        else None
    if why:  # 用户 12-21 (A1)
        raise MfRefused(why)
    for key in ("correctness", "bench"):
        if not t["commands"].get(key):
            raise MfError(f"commands.{key} is empty; set it first (mf set {st.id} commands.{key}='...')")
    if not st.gate_ok("spec", 1):
        print("[mf] 注意：spec 尚未经用户确认；冻结可以先做（便于用真实基线讨论目标），但 try 会被拒绝", file=sys.stderr)
    repo = Path(t["repo"])
    # bootstrap (new operator): the first freeze defaults to the latest milestone (M0), not the repo HEAD
    ref = a.base or (st.last_ms_commit if not st.freeze else None) or t.get("base") or "HEAD"
    base = _resolve_commit(st, ref) if re.match(r"M\d{1,3}[a-z]?$", ref) else rev_parse(repo, ref)
    add = _add_cases_check(st, base) if getattr(a, "add_cases", False) else None  # 用户 12-21 (A5)
    if t.get("base") != base:
        _set(tdir, [("base", base)], "freeze 解析基线提交", "mf")
        st = State(tdir)
        t = st.task
    t0 = time.time()  # goalposts are read now: an `mf set` during the runs is replayed onto them (guard)
    wt = tdir / "wt" / "_baseline"
    ensure_worktree(repo, wt, base)
    reset_detached(wt, base, "fd")
    protect = tree_blobs(repo, base, t["scope"]["protect"]) if t["scope"]["protect"] else {}
    if not t["scope"]["protect"]:
        print("[mf] ⚠ scope.protect 为空：无法检测 lane 改测试/bench（强烈建议把正确性测试和 bench 脚本列进去）", file=sys.stderr)
    elif not protect:
        raise MfError("scope.protect matched no files at the base commit; check the globs")
    run_dir = _run_dir(st, "_baseline", "freeze")
    timeout = _timeout(st, a)
    ctx = _ctx(st, "_baseline", wt, run_dir)
    ctx["base"] = base
    idle = bool(t["freeze"].get("idle_machine", True))
    append_event(tdir, "run.start", "freeze baseline", by="mf", run=run_dir.name,
                 timeout=timeout * (a.repeats + 2) + (int(float(t["gpu"].get("wait_s", 3600))) if idle else 0))
    try:
        if t["commands"].get("setup"):
            r = run_cmd(expand(t["commands"]["setup"], ctx), wt, build_env(t, ctx), run_dir / "setup" / "out.log", timeout)
            if r["rc"] != 0:
                raise MfError(f"setup failed on baseline (rc={r['rc']}): {r['log']}\n{tail(r['log'])}")
        fps = None
        if fp_cmd(st):  # 用户 12-20: the baseline's path fingerprints (CPU only), before any GPU time
            fps, r = fp_run(st, ctx, wt, run_dir / "fingerprint")
            if fps is None:
                raise MfError(f"commands.fingerprint fails on the BASELINE (rc={r['rc']}): {r['log']}\n{tail(r['log'])}")
        timed = None
        if add is not None:  # 用户 12-21 (A5): the old cases whose fingerprint stayed keep their frozen values
            old = add["prev"]["baseline"]
            add["carried"] = {c: old[c] for c in old if fps.get(c) and add["old_fp"].get(c) == fps[c]}
            timed = [c for c in dict.fromkeys(list(old) + list(fps)) if c not in add["carried"]]
        if idle and timed != []:
            _wait_machine_idle(st)
        c = _correctness(st, ctx, wt, run_dir / "correctness", timeout, golden_in=False)
        if c["rc"] != 0:
            raise MfError(f"correctness fails on the BASELINE (rc={c['rc']}); fix the command first: {c['log']}\n{tail(c['log'])}")
        gold = None
        if golden.enabled(t):  # 用户 12-18: the first golden, kept with the freeze
            gold = golden.write(golden.merge([("correctness", c.get("golden_out"))]), run_dir / "golden.jsonl")
        runs, quick, envs, kernels = [], None, [], []
        if timed == []:  # nothing to time: no GPU needed
            quick, where = add["prev"].get("baseline_quick"), {k: add["prev"][k] for k in ("gpu", "gpus")
                                                                if k in add["prev"]}
        else:
            runs, quick, envs, where = _freeze_bench(st, a, ctx, run_dir, timeout, timed)
            kernels = combine_kernels([x.get("kernels") for x in envs])
    finally:
        append_event(tdir, "run.end", "", by="mf", run=run_dir.name)
    med, noise = combine_runs(runs)
    extra = {}
    if add is not None:
        lost = [x for x in timed if x not in med]
        med = dict(sorted({**add["carried"], **med}.items()))
        extra = {"cases": timed, "added": {"from_seq": add["prev"]["seq"], "carried": sorted(add["carried"]),
                                           "new": [x for x in timed if x not in add["prev"]["baseline"]],
                                           "changed": [x for x in timed if x in add["prev"]["baseline"]],
                                           **({"lost": lost} if lost else {})},
                 "ref_carried": {x: v for x, v in add["ref0"].items() if x in add["carried"]}}
    fz_env = next((x["env"] for x in envs if x["env"]), None)  # 用户 12-21 (B4)
    env_bad = env_mismatch(envs)
    if gold:
        gold = dict(golden.promote(gold, tdir / "golden" / "base.jsonl"), of="base")
    noise_txt = render.pct(noise) if noise is not None else "—（bench 只跑 1 遍：噪声取第一次验收测量）"
    append_event(tdir, "freeze", f"基线 {base[:10]}：{len(med)} cases，噪声 {noise_txt}", by="mf",
                 base=base, protect=protect, contract=contract_hash(t), goalposts=goalposts(t), t0=t0, baseline=med,
                 parse=t["parse"], metric={k: t["metric"][k] for k in ("direction", "aggregate", "weights") if k in t["metric"]},
                 baseline_quick=quick, noise=noise, runs=runs, **where, repeats=a.repeats, run=str(run_dir),
                 correctness_log=c["log"], **({"golden": gold} if gold else {}), **({"fp": fps} if fps is not None else {}),
                 **({"env": fz_env} if fz_env else {}),
                 **({"env_mismatch": f"测量环境不一致：{env_bad}"} if env_bad else {}),
                 **({"kernels": kernels} if kernels else {}), refs=True, **extra)  # refs (用户 12-21): MF_REFS=1
    st = State(tdir)
    if fps is not None:
        fp_store(st, base, fps, run_dir / "fingerprint" / "out.log")
    if st.phase in ("spec", "bootstrap") and st.gate_ok("spec", 1):
        append_event(tdir, "phase", "基线已冻结", by="mf", phase="freeze", round=1)
    print(f"frozen {st.id} @ {base[:10]} on {render.gpu_txt(where.get('gpu'), where.get('gpus'))}: {len(med)} cases, "
          f"noise {noise_txt}")
    if add is not None:
        x = extra["added"]
        print(f"  增量冻结（--add-cases，对第 {x['from_seq']} 号事件的冻结）：沿用 {len(x['carried'])} 个 case（指纹未变），"
              f"计时 {len(timed)} 个（新增 {len(x['new'])}、指纹变了 {len(x['changed'])}）"
              + (f"；⚠ 要计时却没有数、不进基线：{'、'.join(x['lost'][:6])}" if x.get("lost") else ""))
        if not x["new"]:
            print("[mf] ⚠ 没有发现新 case：--add-cases 只从 commands.fingerprint 的输出认识新 case，没有 MF_FP 行的新 case "
                  "不计时、不进基线；漏了就让指纹工具也打印它，或不带 --add-cases 整体重新冻结", file=sys.stderr)
    for c_, v in list(med.items())[:12]:
        print(f"  {render.pad(c_, 40)} {v:g} {t['metric'].get('name', '')}")
    if fz_env:  # 用户 12-21: MF_ENV / MF_KERNEL are added when chasing a performance anomaly; none is no hint
        print(f"  测量环境（MF_ENV）：{env_txt(fz_env)}" + (f"  ⚠ 测量环境不一致：{env_bad}" if env_bad else ""))
    if fps is not None:
        miss = [x for x in med if not fps.get(x)]
        print(f"  路径指纹：{len(med) - len(miss)}/{len(med)} 个 case"
              + (f"（没有指纹、每次都计时：{'、'.join(miss[:6])}{' …' if len(miss) > 6 else ''}）" if miss else ""))
    if gold:
        print(f"  金标：{gold['rows']} 行 → {gold['path']}")
        _refreeze_golden_note(st)
        if not gold["rows"]:
            print("[mf] ⚠ tests.golden 开着，但正确性用例没往 MF_GOLDEN_OUT 写任何行：按约定每个用例行写一行 JSONL "
                  '{"key", "hash", "err"}', file=sys.stderr)
    gaps = render.sweep_gaps(med) if (t.get("perf") or {}).get("sweep", True) else []
    if gaps:
        print("[mf] ⚠ bench 的规模档位按 2 的幂不连续：" + "；".join(gaps[:4]) + "。性能数据是最重要的交付物："
              "主规模维度按 2 的幂细扫（如 batch 1、2、4…32768），见 skill myflow-bench；确实不需要时 perf.sweep=false",
              file=sys.stderr)
    last = st.last_ms_commit
    if last and base != last and is_ancestor(repo, last, base):
        from myflow import ms
        if ms.same_code(st, last, base):  # 用户 12-18
            print(f"[mf] 冻结基线在 {st.last_ms['id']} 之后、运行时代码与它相同（只差用例 / bench / 文档）：新 lane 默认从这里出发，"
                  f"prep 拿它当 {st.last_ms['id']} 那一臂；不需要单独发布它的维护里程碑")
    _after(tdir)


def cmd_lane_new(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    if not LANE_RE.match(a.lane) or a.lane.startswith("_"):
        raise MfError("lane name: letters/digits/_- (max 32), not starting with _")
    if a.lane in st.lanes:
        raise MfError(f"lane {a.lane} exists (mf lane set to change status)")
    if not st.freeze:
        raise MfRefused("freeze the baseline first (mf freeze)")
    over = (a.over_limit or "").strip()
    mx = int((st.task.get("lanes") or {}).get("max_active") or 0)
    active = [ln for ln in st.lanes.values() if ln["status"] == "active"]
    if mx and len(active) >= mx and not over:  # 用户 12-18: probe and integration lanes count too
        raise MfRefused(f"已有 {len(active)} 条活跃 lane（上限 lanes.max_active={mx}，探测 lane 与集成 lane 都算）："
                        + "；".join(f"{ln['name']}（{ln['direction'][:40]}）" for ln in active)
                        + f"。先结束一条：{MF} lane set {st.id} <lane> --status done|abandoned|blocked|paused "
                          f"--reason \"…\"；或加 --over-limit \"<原因>\"")
    repo, base = Path(st.task["repo"]), st.freeze["base"]
    # the next work builds on the latest milestone; while one is being closed, on its candidate (pipelining); 用户 12-18:
    # re-frozen on a commit after the latest milestone (e.g. bench cases added), on that commit: no milestone has to
    # publish it first
    last = st.last_ms_commit
    refrozen = bool(last) and base != last and is_ancestor(repo, last, base)
    start = ((st.open_ms or {}).get("prep") or {}).get("candidate") or (base if refrozen else last) or base
    if a.start == "base":
        start = base
    elif a.start is not None:
        if a.start in st.lanes:
            ln = st.lanes[a.start]
            pick = ln["best_verified"] or ln["best_self"]
            start = pick["commit"] if pick else git(["rev-parse", "HEAD"], ln["wt"])
        else:
            start = _resolve_commit(st, a.start)
    wt = tdir / "wt" / a.lane
    branch = f"mf/{st.id}/{a.lane}"
    ensure_worktree(repo, wt, start, branch)
    merged, conflict = [], None
    items = [x.strip() for x in (a.merge or "").split(",") if x.strip()]
    for i, item in enumerate(items):
        name, _, n = item.partition("@")
        src = _lane(st, name)
        if n:
            at = st.attempt(int(n))
            if not at or at.get("lane") != name:
                raise MfError(f"A{n} is not an attempt of lane {name}")
            commit = at["commit"]
        else:
            pick = src["best_verified"] or src["best_self"]
            if not pick:
                raise MfError(f"lane {name} has no passing attempt to merge")
            commit = pick["commit"]
        try:
            merge(wt, commit, f"mf {st.id}/{a.lane}: merge {item}")
        except MfError as e:  # record the lane anyway: whoever resolves the conflict continues in it
            conflict = (item, commit, items[i + 1:], e)
            break
        merged.append({"lane": name, "commit": commit})
    if st.task["commands"].get("setup") and not conflict:
        run_dir = _run_dir(st, a.lane, "setup")
        ctx = _ctx(st, a.lane, wt, run_dir)
        r = run_cmd(expand(st.task["commands"]["setup"], ctx), wt, build_env(st.task, ctx), run_dir / "out.log",
                    _timeout(st))
        if r["rc"] != 0:
            print(f"[mf] ⚠ setup failed in lane worktree (rc={r['rc']}): {r['log']}", file=sys.stderr)
    tests = (a.tests or "").strip()
    brief = _write_brief(st, a.lane, a.direction, wt, tests, a.probe)
    append_event(tdir, "lane.new", a.direction, lane=a.lane, by="agent", round=st.round, wt=str(wt),
                 branch=branch, start=start, merge=merged, brief=str(brief), **({"tests": tests} if tests else {}),
                 **({"probe": True} if a.probe else {}),
                 **({"over_limit": over} if over and mx and len(active) >= mx else {}),
                 **({"conflict": conflict[0]} if conflict else {}))
    if conflict:
        item, commit, rest, e = conflict
        more = f"；之后还要合并：{', '.join(rest)}" if rest else ""
        raise MfError(f"lane {a.lane} 已建立（{wt}），但合并 {item}（{commit[:10]}）冲突：在该 worktree 里解决冲突并提交{more}，"
                      f"然后照常 mf try 或 mf ms prep --lane {a.lane}。\n{e}")
    auto_phase(State(tdir), "implement", f"lane {a.lane}")
    print(f"lane {a.lane}: worktree {wt} (branch {branch}, from {start[:10]})")
    if a.start is None and refrozen and start == base:
        print(f"[mf] 起点是冻结基线 {base[:10]}：它是在 {st.last_ms['id']} 之后重新冻结的（含改过的用例 / bench），新 lane 默认从这里出发")
    if over and mx and len(active) >= mx:
        print(f"[mf] 超出活跃 lane 上限 lanes.max_active={mx}（现有 {len(active)} 条）：已记下原因「{over}」")
    print(f"brief: {brief}")
    print(f"subagent model: {SUBAGENT_MODEL}")
    print(f"subagent prompt: 使用 skill myflow-lane。先完整阅读 {brief} 再开始；所有尝试必须用 `{MF} try {st.id} --lane {a.lane} ...` 提交。")
    _after(tdir)


def _write_brief(st: State, lane: str, direction: str, wt: Path, tests: str = "", probe: bool = False) -> Path:
    t, b = st.task, st.task["budget"]
    tools = _tool_index(st) or "（暂无）"
    repl = {
        "task": st.id, "lane": lane, "direction": direction, "goal": t.get("goal", ""), "target": f"{st.target:g}",
        "wt": str(wt), "mf": MF,
        "task_dir": str(st.dir), "allow": ", ".join(t["scope"]["allow"]) or "（不限，protect 除外）",
        "protect": ", ".join(t["scope"]["protect"]) or "（未设置）", "correctness": t["commands"]["correctness"],
        "bench": t["commands"]["bench"], "bench_quick": t["commands"].get("bench_quick") or "（无）",
        "max_fail_streak": str(b.get("max_fail_streak")), "tools": tools, "kb": str(kb.kb_dir() / "INDEX.md"),
        "spec": str(st.dir / "SPEC.md"), "survey": str(st.dir / "survey.md"),
    }
    text = (PKG_ROOT / "templates" / "lane_brief.md").read_text(encoding="utf-8")
    for k, v in repl.items():
        text = text.replace("{{" + k + "}}", v)
    if tests:
        text += ("\n## 用例期望（本线带 --tests 建立）\n"
                 f"本线可以改受保护用例文件里的用例（{', '.join(t['scope']['protect'])}），bench 运行的部分不能改（mf 按 AST 核对）。"
                 "只改你的改动有意改变的期望（例如字面路径表），不放宽容差、不删覆盖；实现报告里逐条列出。"
                 f"收尾时复核逐条核对并用 --tests-why 说明。原因：{tests}\n")
    if probe:
        text += ("\n## 探测 lane（只测量、永不合入）\n本线只改派发 / 门槛 / 配置来测“去掉某个优化”的代价；无提升是预期，"
                 "不计停滞、不受连续无提升上限限制，也不计入任务的最佳自测。\n")
    path = st.dir / "lanes" / lane / "brief.md"
    atomic_write(path, text)
    return path


def cmd_lane_set(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    _lane(st, a.lane)
    if a.status in ("abandoned", "blocked", "done") and not a.reason:
        raise MfError("--reason is required (why stopped / what evidence); it becomes the lane's epitaph")
    append_event(tdir, "lane.set", " ".join(a.reason or []), lane=a.lane, by="agent", status=a.status,
                 **({"probe": True} if a.probe else {}))
    key = approach_gate(a.lane)
    if a.status in ("done", "abandoned") and (st.gates.get(key) or {}).get("state") == "pending":
        append_event(tdir, "gate.clear", f"lane {a.lane} 已结束：它的方案卡不再等批准", by="mf", gate=key)
    print(f"lane {a.lane}: {a.status}")
    _after(tdir, a.lane)


def approach_gate(lane: str) -> str:
    return f"approach:{lane}"


def approach_exempt(st: State, ln: dict) -> str:
    """Why a lane needs no approach card ("" when it does): lanes.approach=off, an integration lane (it merges others'
    work), a probe lane (it measures a removal)."""
    if str((st.task.get("lanes") or {}).get("approach", "on")).strip().lower() in ("off", "false", "0", "no"):
        return "lanes.approach=off"
    if ln.get("merge") or ln.get("conflict"):
        return "集成 lane"
    return "探测 lane" if ln.get("probe") else ""


def touch_names(touches) -> str:
    return "、".join(TOUCHES.get(x, x) for x in touches) or "不触及"


def approach_gate_set(st: State) -> list:
    """用户 12-21 (B1): the categories whose approach cards wait for the user (lanes.approach_gate)."""
    raw = (st.task.get("lanes") or {}).get("approach_gate", "access,layout,comm,api")
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    return [x.strip() for x in items if x.strip() in TOUCHES]


def card_gated(card: dict) -> bool:
    """Does this card wait for the user's nod? Cards from before 12-21 carry only new_kernel (the rule then)."""
    return bool(card.get("gated") if card.get("touches") is not None else card.get("new_kernel"))


def parse_touches(raw, new_kernel=False) -> list:
    """用户 12-21 (B1): --touches a,b (required; none = nothing); --new-kernel is --touches new-kernel."""
    items = [x.strip().lower() for x in str(raw or "").split(",") if x.strip()]
    if new_kernel and "new-kernel" not in items:
        items = [x for x in items if x != "none"] + ["new-kernel"]
    if not items:
        raise MfError("--touches is required: what the approach touches, comma-separated, of "
                      f"{', '.join(TOUCHES)}; nothing of these: --touches none")
    bad = [x for x in items if x not in TOUCHES and x != "none"]
    if bad:
        raise MfError(f"unknown --touches {', '.join(bad)}: use {', '.join(TOUCHES)} or none")
    if "none" in items and len(items) > 1:
        raise MfError("--touches none goes alone")
    return [] if items == ["none"] else list(dict.fromkeys(items))


def _card_fields(text: str) -> dict:
    """The `- <label>：<value>` lines of an approach card (comments dropped): {label: value}, the first of each."""
    out = {}
    for m in re.finditer(r"^\s*(?:[-*]\s*)?([^\s：:<>#][^：:\n]{0,20}?)\s*[：:]\s*(.*?)\s*$",
                         re.sub(r"<!--.*?-->", "", text, flags=re.S), re.M):
        out.setdefault(m.group(1).strip().lower(), m.group(2))
    return out


def _unchanged(value: str) -> bool:
    return value.startswith(("不变", "不涉及"))


def approach_missing(text: str) -> list:
    """用户 12-21 (K6): the required lines of an approach card that are missing, empty or still «…»."""
    f, out = _card_fields(text), []
    for label in APPROACH_REQUIRED:
        v = next((f[x] for x in (label,) + APPROACH_ALIASES.get(label, ()) if f.get(x)), "")
        if not v or "«" in v:
            out.append(f"「- {label}：」")
    return out


def approach_bytes_ok(text: str, touches) -> bool:
    """用户 12-21 (K6): a card touching access says the bytes per lane per access, on its 做法 or 访存方式 line."""
    f = _card_fields(text)
    return "access" not in touches or any(
        re.search(r"\d+(?:\.\d+)?\s*(?:B(?![A-Za-z])|字节|bytes?\b)", f.get(x, "")) for x in ("做法", "访存方式"))


def approach_warnings(text: str, touches) -> list:
    """用户 12-21 (B1): the access or layout line names a change, but --touches lacks its category (warn only)."""
    f, out = _card_fields(text), []
    for label, key in (("访存方式", "access"), ("layout", "layout")):
        v = f.get(label, "")
        if v and "«" not in v and not _unchanged(v) and key not in touches:
            out.append(f"「{label}：」写了变化（{v[:40]}），--touches 却没有 {key}")
    return out


def approach_refusal(st: State, ln: dict):
    """用户 12-20: a lane tries only after its approach card; 用户 12-21 (B1): one touching a category of
    lanes.approach_gate only after the user's nod (gate approach:<lane>, opened by mf lane approach). None when it may
    try. A card recorded before 12-21 waits when it added a new kernel (the rule then)."""
    if approach_exempt(st, ln):
        return None
    card, name, key = ln.get("approach"), ln["name"], approach_gate(ln["name"])
    if not card:
        return (f"lane {name} 还没有方案卡：动手前先写 ≤{APPROACH_MAX_LINES} 行的方案卡（参考、瓶颈类型、上限、做法、怎么验证五行必填；"
                f"{APPROACH_HELP}），`{MF} lane approach {st.id} {name} --file <方案卡.md> --touches <类别,…>`"
                f"（都不触及写 none；触及 lanes.approach_gate 的类别等用户点头）")
    if card.get("touches") is not None:
        if card_gated(card) and (st.gates.get(key) or {}).get("state") != "approved":
            return (f"lane {name} 的方案卡 #{card.get('n')}（{card.get('title', '')[:60]}）触及{touch_names(card['touches'])}，"
                    f"用户还没点头（gate {key}）：编排者转达用户，用户同意后 `{MF} decide {st.id} --gate {key} "
                    "\"<用户原话>\"`；改了方案就重交一张方案卡")
        return None
    if card.get("new_kernel") and (st.gates.get(key) or {}).get("state") != "approved":
        return (f"lane {name} 的方案卡 #{card.get('n')}（{card.get('title', '')[:60]}）要加新 kernel，用户还没点头（gate {key}）："
                f"编排者转达用户，用户同意后 `{MF} decide {st.id} --gate {key} \"<用户原话>\"`；不加新 kernel 就重交一张不带 "
                "--new-kernel 的方案卡")
    return None


def approach_lines(st: State, ln: dict) -> list:
    """The lane's current approach card for `mf status <task> --lane L`."""
    why = approach_exempt(st, ln)
    card = ln.get("approach")
    if not card:
        return [f"  方案卡：不需要（{why}）" if why else
                f"  方案卡：还没有（mf try 会拒绝；{MF} lane approach {st.id} {ln['name']} --file <方案卡.md>）"]
    if card.get("touches") is not None:  # 用户 12-21 (B1)
        g = (st.gates.get(approach_gate(ln["name"])) or {}).get("state")
        names = touch_names(card["touches"])
        state = (f"触及{names}：" + {"approved": "用户已点头", "pending": "等用户点头"}.get(g, "未批准") if card_gated(card) else
                 f"触及{names}：只通知，不需要批准" if card["touches"] else "不触及要点头的类别：不需要批准")
    elif card.get("new_kernel"):
        g = (st.gates.get(approach_gate(ln["name"])) or {}).get("state")
        state = {"approved": "新 kernel：用户已点头", "pending": "新 kernel：等用户点头"}.get(g, "新 kernel：未批准")
    else:
        state = "不加新 kernel：不需要批准"
    return [f"  方案卡 #{card.get('n')}（{render.hm(card['t'])}，{state}）："] + \
        [f"    {x}" for x in (card.get("text") or "").splitlines()]


def cmd_lane_approach(a):
    """用户 12-20: before changing code a lane writes its approach card (≤15 non-empty lines); mf records it in full
    (event lane.approach); a later card replaces the earlier one. 用户 12-21 (B1): --touches says which categories it
    touches (access, layout, comm, api, new-kernel, numerics; none); one of lanes.approach_gate (access,layout,comm,api)
    opens gate approach:<lane> (the orchestrator relays it, or decides it by the default under a delegation) and the
    lane's mf try waits for it, the others are only notified (--new-kernel = --touches new-kernel). The card must fill
    参考, 瓶颈类型, 上限 (三层上限 still counts), 做法 and 怎么验证 (用户 12-21, K6); touching access, its 做法 or 访存方式
    line says the bytes per lane per access."""
    tdir = task_dir_of(a.task)
    st = State(tdir)
    ln = _lane(st, a.lane)
    touches = parse_touches(getattr(a, "touches", None), a.new_kernel)
    src = Path(a.file).expanduser()
    if not src.is_file():
        raise MfError(f"{src} not found")
    text = src.read_text(encoding="utf-8").strip()
    lines = [x for x in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines() if x.strip()]
    if not lines:
        raise MfError(f"方案卡 {src} 是空的")
    if len(lines) > APPROACH_MAX_LINES:
        raise MfRefused(f"方案卡 {len(lines)} 行（不含空行），上限 {APPROACH_MAX_LINES} 行：每项一行，细节放实现报告"
                        f"（{APPROACH_HELP}）")
    missing = approach_missing(text)
    if missing:
        raise MfRefused(f"方案卡缺必填项：{'；'.join(missing)}（必填 5 行，行首写「- 参考：」「- 瓶颈类型：」「- 上限：」「- 做法：」"
                        "「- 怎么验证：」，值不能空着或留 «…»；没有参考写「- 参考：无：按上限推导（notes/reference.md）」；"
                        f"{APPROACH_UPPER}；{APPROACH_HELP}）")
    if not approach_bytes_ok(text, touches):
        raise MfRefused("方案卡 --touches 含 access，但「- 做法：」「- 访存方式：」都没写每 lane 每次访存的字节数（如 16 B / "
                        f"16 字节）：写进其中一行再交（{APPROACH_HELP}）")
    title = re.sub(r"^#+\s*", "", lines[0]).strip()[:120]
    n = len(ln.get("approaches") or []) + 1
    dst = tdir / "lanes" / a.lane / f"approach-{n}.md"
    atomic_write(dst, text + "\n")
    key = approach_gate(a.lane)
    hit = [x for x in touches if x in approach_gate_set(st)]
    append_event(tdir, "lane.approach", title, lane=a.lane, by="agent", n=n, text=text, file=str(dst),
                 new_kernel="new-kernel" in touches, touches=touches, gated=bool(hit))
    st = State(tdir)
    print(f"lane {a.lane} 方案卡 #{n}：{title}（{len(lines)} 行，触及：{touch_names(touches)}）→ {dst}")
    for w in approach_warnings(text, touches):
        print(f"[mf] ⚠ {w}：确实触及就补上类别重交（照实写，不为免等点头而漏写）", file=sys.stderr)
    if hit:  # asked again for every such card, even after an earlier one was approved
        append_event(tdir, "brief", f"lane {a.lane} 的方案卡 #{n} 触及{touch_names(hit)}（等你点头）：{title}。同意就开工；"
                                    f"全文：mf status {st.id} --lane {a.lane}", by="mf", phase=key, round=st.round, ask=True)
        from myflow import ms
        print(f"⏸ 需要用户确认【{key}】：lane {a.lane} 的方案卡触及{touch_names(hit)}（lanes.approach_gate）；用户点头前本线的 "
              f"mf try 会被拒绝。{ms.relay_hint(st, key)}")
    else:
        if (st.gates.get(key) or {}).get("state") == "pending":
            append_event(tdir, "gate.clear", "新方案卡不触及要点头的类别：不再等批准", by="mf", gate=key)
        why = approach_exempt(st, ln)
        print(f"{'触及' + touch_names(touches) + '，' if touches else ''}不触及 lanes.approach_gate 的类别：只通知、不需要批准，"
              "可以开工（方案卡会出现在 mf digest 里）" + (f"；本线本来就不需要方案卡（{why}）" if why else ""))
    _after(tdir, a.lane)


def cmd_try(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    ln = _lane(st, a.lane)
    t = st.task
    why = guard.refusal(st, "try", a.lane)
    if why and not a.force:
        raise MfRefused(why)
    if why and a.force:
        append_event(tdir, "note", f"强制越过守卫：{why}", lane=a.lane, by="agent", kind="override")
    from myflow import ms
    if not ms.ensure_plan_gate(st, ln["round"]):
        why = ms.plan_follows_promise(st)[1]
        raise MfRefused(f"R{ln['round']} 的计划需要用户确认（gate plan@R{ln['round']}；{why}）：编排者先 "
                        f"`mf ms plan {st.id} M<k> … --ask`，用户同意后 `mf decide {st.id} --gate plan@R{ln['round']} \"...\"`")
    if ln["status"] != "active":
        raise MfRefused(f"lane {a.lane} is {ln['status']}; reactivate with mf lane set --status active")
    why = approach_refusal(st, ln)
    if why:
        raise MfRefused(why)
    cases = None
    if getattr(a, "cases", None) is not None:  # 用户 12-21 (K2): a quick test of named cases with the frozen bench
        if a.quick or a.no_bench:
            raise MfError("--cases 与 --quick / --no-bench 互斥：--cases 用冻结的 bench、只计时这几个 case")
        cases = list(dict.fromkeys(c.strip() for c in a.cases.split(",") if c.strip()))
        frozen = (st.freeze or {}).get("baseline") or {}
        bad = [c for c in cases if c not in frozen]
        if not cases or bad:
            raise MfError(f"--cases：没有冻结的 case {'、'.join(bad) or '（空）'}；冻结的 case："
                          + "、".join(render.case_order(frozen))[:400])
    kind = "nobench" if a.no_bench else ("quick" if a.quick else "cases" if cases else "full")
    if kind == "quick" and not t["commands"].get("bench_quick"):
        raise MfError("commands.bench_quick is not defined")
    if getattr(a, "extra", False) and not t["commands"].get("verify_extra"):
        raise MfError("commands.verify_extra is not defined: --extra runs the other coverage tests after correctness")
    if golden.enabled(t):
        golden.load(golden.current(st))  # a missing or edited golden file is no fault of the lane: stop before running
    with _lane_lock(st, a.lane):
        return _try_locked(a, st, ln, kind, cases)


def _try_locked(a, st: State, ln: dict, kind: str, cases=None):
    tdir, t = st.dir, st.task
    wt = Path(ln["wt"])
    sbase = _scope_base(st, ln)
    ignore = DEFAULT_IGNORE + list(t["scope"].get("ignore") or [])
    run_dir = _run_dir(st, a.lane, "try")
    timeout = _timeout(st, a)
    oracle, scope, tests = _oracle_check(st, ln, wt, sbase, ignore)
    commit = snapshot(wt, t["scope"]["allow"], ignore, f"mf {st.id}/{a.lane}: {a.idea[:100]}", t["scope"]["protect"],
                      also=tests)
    diff = diffstat(wt, sbase, commit)
    write_patch(wt, sbase, commit, run_dir / "diff.patch")
    data = {"idea": a.idea, "kind": kind, "commit": commit, "diff": diff, "note": a.note or "",
            "run": str(run_dir), "round": ln["round"]}
    if tests:
        data["tests_changed"] = tests
    if cases:
        data["cases"] = cases
    status = PASS
    if oracle:
        status, data["problems"] = "oracle_modified", oracle
    elif scope:
        status, data["problems"] = "scope_violation", scope
    else:
        ctx = _ctx(st, a.lane, wt, run_dir)
        cpu_t = int(t["budget"].get("forbid_timeout_s") or 300)
        append_event(tdir, "run.start", f"try {a.lane}: {a.idea[:80]}", lane=a.lane, by="mf", run=run_dir.name,
                     timeout=timeout * ((3 if getattr(a, "extra", False) else 2) + (1 if fp_cmd(st) else 0))
                     + (cpu_t if (t["commands"].get("forbid") or "").strip() else 0)
                     + (timeout + 2 * cpu_t if res_cmd(st) else 0))
        try:
            c = _correctness(st, ctx, wt, run_dir / "correctness", timeout)
            data["correctness"] = _slim(c)
            if c["timeout"]:
                status = "timeout"
            elif c["rc"] != 0:
                status = "fail_correctness"
            elif getattr(a, "extra", False):  # 用户 12-18: the other coverage tests too, before the lane is handed in
                x = _correctness(st, ctx, wt, run_dir / "verify_extra", timeout, key="verify_extra")
                data["verify_extra"] = _slim(x)
                if x["timeout"] or x["rc"] != 0:
                    status = "timeout" if x["timeout"] else "fail_correctness"
                    data["problems"] = [f"其他用例（commands.verify_extra）{'超时' if x['timeout'] else '未通过'}：rc={x['rc']}，"
                                        f"{x['log']}"]
            if status == PASS and golden.enabled(t):  # 用户 12-18: the numbers against the current golden
                outs = [(k, (data.get(k) or {}).get("golden_out")) for k in ("correctness", "verify_extra") if data.get(k)]
                try:
                    g = golden.check(st, outs, getattr(a, "golden_why", None))
                except MfError as e:
                    status, data["problems"] = "fail_correctness", [str(e)]
                else:
                    g.pop("_rows")
                    data["golden"] = g
                    if g["n_suspicious"] and not g.get("why_ok"):
                        status, data["problems"] = "fail_correctness", [golden.refusal(g)]
                    elif g.get("why_ok"):
                        data["golden_why"] = g["why_ok"]
            if status == PASS:  # 用户 12-20: the implementation rules, before any GPU time goes to the bench
                f = forbid_check(st, ctx, wt, run_dir / "forbid")
                if f:
                    data["forbid"] = _slim(f)
                    if f["rc"] != 0 or f["timeout"]:
                        status, data["problems"] = ("timeout" if f["timeout"] else "forbidden"), [forbid_problem(f, st)]
            if status == PASS and res_cmd(st):  # 用户 12-21 (B5): resources against the lane's start, warnings only
                data["resources"] = try_resources(st, ln, ctx, wt, run_dir)
            carried = {}
            if status == PASS and kind == "full" and fp_cmd(st):  # 用户 12-20: unchanged paths are not timed again
                carried, data["fp"] = _try_carry(st, ln, ctx, wt, run_dir)
                if carried:
                    data.update(carried=carried, carried_from=dict(data["fp"]["src"], label=data["fp"]["ref"]))
            if status == PASS and kind != "nobench":
                key = "bench_quick" if kind == "quick" else "bench"
                timed = cases or [c for c in st.freeze["baseline"] if c not in carried]
                b = {"rc": 0, "timeout": False, "gate_ok": True, "metrics": {}}
                if timed:
                    with Lease(_pool(st), exclusive=True, who=_who(st, a.lane, "bench"), gpu_cfg=t["gpu"],
                               wait_s=t["gpu"].get("wait_s", 3600)) as L:
                        b = _bench(st, ctx, key, L, run_dir / "bench", timeout,
                                   cases=timed if carried or cases else None)
                    data["bench"] = _slim(b)
                if b["timeout"]:
                    status = "timeout"
                elif b["rc"] != 0:
                    status = "bench_error"
                elif not b["gate_ok"]:
                    status = "gate_failed"
                elif timed and not b["metrics"]:
                    status, data["problems"] = "bench_error", [b.get("parse_error") or "no metrics parsed"]
                else:
                    data["metrics"] = metrics = dict(b["metrics"], **carried)
                    ref = st.freeze["baseline"] if kind == "full" else (st.freeze.get("baseline_quick") or {})
                    if kind == "cases":  # 用户 12-21 (K2): those cases only, against the frozen base
                        ref = {c: v for c, v in st.freeze["baseline"].items() if c in cases}
                        metrics = data["metrics"] = {c: v for c, v in metrics.items() if c in cases}
                    agg, per, missing = speedup(ref, metrics, t["metric"])
                    data.update(speedup=agg, per_case=per)
                    if missing:
                        status, data["problems"] = "incomplete", [f"missing cases: {', '.join(missing[:10])}"]
                    elif kind in ("full", "cases") and not ln.get("probe"):  # 用户 12-20: regressions against where
                        # the lane started, for mf digest (a probe lane is slower by design)
                        start = lane_reference(st, ln) or {"label": "冻结基线", "values": st.freeze["baseline"]}
                        slower = slower_cases(st, metrics, start["values"])
                        if slower:
                            data.update(slower=slower, slower_ref=start["label"])
                        if kind == "cases":  # 用户 12-21 (K2): every case against the lane's start
                            vs = {c: v for c, v in start["values"].items() if c in metrics}
                            data["vs_start"] = {"label": start["label"], "per_case": speedup(vs, metrics, t["metric"])[1]}
                    timed_now = set(b.get("cases") or metrics) - set(carried)
                    perf = render.perf_of(st, [b["log"]], kind != "quick" and render.fills_ref(st)) if b.get("log") else {}
                    j = render.judge(st, {c: d for c, d in perf.items() if c in timed_now})
                    if j:  # 用户 12-21 (K4): the share of the reachable peak and ÷参考 of the cases it timed
                        data["judge"] = j
        finally:
            append_event(tdir, "run.end", "", lane=a.lane, by="mf", run=run_dir.name)
        # the run used the live worktree, the record is the snapshot: an edit while it waited or ran breaks the link
        drift = pending_files(wt, t["scope"]["allow"], ignore, t["scope"]["protect"], also=tests)
        if drift:
            status, data["problems"] = "dirty_run", [f"工作区在运行期间被改动（{', '.join(drift[:5])}）：测的不是记录的提交 "
                                                     f"{commit[:10]}，本次无效；改完再 mf try"]
    ev = append_event(tdir, "attempt", a.idea[:200], lane=a.lane, by="mf", counter="attempt", status=status, **data)
    n = ev["data"]["n"]
    st = State(tdir)
    ok = status == PASS
    head = f"A{n} [{a.lane}] {render.STATUS_ZH.get(status, status)} {'✓' if ok else '✗'}"
    if ok and data.get("speedup") and kind == "cases":  # 用户 12-21 (K2)
        head += (f"  快测（--cases，只计时 {len(cases)} 个 case）自测 {render.fx(data['speedup'])}（对冻结基线、未配对；"
                 "不计入最佳与停滞计数，不进验收值）")
    elif ok and data.get("speedup"):
        best = st.best_self
        tag = "（新的自测最佳）" if best and best.get("n") == n else ""
        head += f"  自测 {render.fx(data['speedup'])}{tag}（对冻结基线、未配对；正式数字是 mf ms prep 的验收测量）"
    elif kind == "cases":
        head += f"  快测（--cases，{len(cases)} 个 case）"
    print(head)
    for key in ("correctness", "verify_extra", "forbid", "bench"):
        r = data.get(key)
        if r:
            g = r.get("gate_before")
            print(f"  {key}: rc={r['rc']} {r['dur']}s {render.gpu_txt(r.get('gpu'), r.get('gpus'))}"
                  + (f" 门禁 {render._gate_txt(g)}/{render._gate_txt(r.get('gate_after'))}" if g else "")
                  + f"  log: {r['log']}")
            if r["rc"] != 0 or r.get("timeout"):
                print("  ---- tail ----\n" + "\n".join("  " + x for x in tail(r["log"], 12).splitlines()))
    if data.get("golden"):
        g = data["golden"]
        print(f"  {golden.line(g)}")
        if g["n_missing"]:
            print(f"  ⚠ 金标里有、这次没输出的行 {g['n_missing']} 个：{'、'.join(g['missing'][:6])}"
                  f"{' …' if g['n_missing'] > 6 else ''}（只提醒）")
    if data.get("problems"):
        print("  问题: " + "; ".join(data["problems"][:8]))
    if data.get("resources"):
        print(f"  {render.res_line(data['resources'])}  log: {data['resources']['log']}")
    fpi = data.get("fp") or {}
    if fpi.get("note"):
        print(f"  路径指纹：{fpi['note']}" + (f"（{fpi['log']}）" if fpi.get("log") else ""))
    elif fpi:
        print(f"  路径指纹：{fpi['changed']} 个 case 变了、计时；{fpi['same']} 个未变（指纹相同，沿用{fpi['ref']}的数）"
              + (f"：{'、'.join(sorted(data.get('carried') or [])[:6])}{' …' if fpi['same'] > 6 else ''}"
                 if fpi["same"] else ""))
    if data.get("per_case"):
        print(f"  cases: {_cases_line(data['per_case'])}")
        if data.get("vs_start"):  # 用户 12-21 (K2)
            print(f"  逐 case 对 lane 起点（{data['vs_start']['label']}）：{_cases_line(data['vs_start']['per_case'])}")
        fill = kind != "quick" and render.fills_ref(st)  # 用户 12-21: the reference numbers come from the freeze
        line = render.perf_line(st, render.perf_of(st, [data["bench"]["log"]], fill)) if data.get("bench") else ""
        if line:
            print(f"  对照 / 吞吐: {line}")
        if data.get("judge"):  # 用户 12-21 (K4)
            print(f"  {render.judge_line(data['judge'])}")
    if data.get("slower"):
        print(f"  ⚠ 比{data['slower_ref']}慢超 {render.pctg(case_bar(st))} 的 case：{'、'.join(data['slower'][:8])}"
              f"{' …' if len(data['slower']) > 8 else ''}（自测未配对，仅供参考；会进 mf digest 的「回退」）")
    print(f"  commit {commit[:10]} +{diff['ins']}/-{diff['del']} {diff['files']} files · run {run_dir}")
    b = t["budget"]
    ln = st.lanes[a.lane]
    print(f"  预算: 尝试 {len(st.attempts)}/{b.get('max_attempts')} · 本线连续无提升 {ln['no_improve']}/{b.get('max_no_improve')}"
          f" · 本线连败 {ln['fail_streak']}/{b.get('max_fail_streak')}")
    _after(tdir, a.lane)


AB_ROUNDS = 24  # 用户 12-21 (A4): rounds per case of mf ab without --rounds (MF_AB_ROUNDS)
AB_HOWTO = ("commands.ab 没有设置。mf ab 跑任务自己写的同进程交替 A/B 脚本，只比受影响的 case（几十秒；有收益再 mf try）。"
            "写法：{mf} set {task} commands.ab='python3 {{task_dir}}/tools/ab.py'（不进度量契约，设了不用重新冻结）。"
            "脚本从 MF_AB_A（参照）与 MF_AB_B（候选）两个 worktree 各加载一份实现，在同一进程里对 MF_CASES 的每个 case "
            "交替计时 MF_AB_ROUNDS 轮，每轮每个 case 打印一行 MF_AB case=<名> a=<参照值> b=<候选值>（与 bench 的 MF_METRIC "
            "同一指标）；占卡，mf 按 bench 的方式租卡")


def cmd_ab(a):
    """用户 12-21 (A4): a quick A/B before a full mf try. The lane's current change is snapshotted as mf try does; the
    reference (--ref, default the lane's start) and that snapshot go into two clean worktrees; commands.ab, the
    task's own in-process alternating A/B script, runs on GPUs leased as for the bench with MF_AB_A / MF_AB_B (the two
    worktrees), MF_CASES and MF_AB_ROUNDS. Per case the median paired ratio, its IQR and 快 / 持平 / 慢 (case_call).
    Recorded as event ab: progress, never an attempt (budget, stall count, best self-test) nor an acceptance number."""
    tdir = task_dir_of(a.task)
    st = State(tdir)
    ln = _lane(st, a.lane)
    if not (st.task["commands"].get("ab") or "").strip():
        raise MfError(AB_HOWTO.format(mf=MF, task=st.id))
    why = guard.refusal(st, "ab", a.lane)
    if why:
        raise MfRefused(why)
    if ln["status"] != "active":
        raise MfRefused(f"lane {a.lane} is {ln['status']}; reactivate with mf lane set --status active")
    why = approach_refusal(st, ln)
    if why:
        raise MfRefused(why)
    if a.rounds < 1:
        raise MfError("--rounds must be at least 1")
    with _lane_lock(st, a.lane):
        return _ab_locked(a, st, ln)


def _ab_cases(st: State, a, wts: dict, ctx: dict, run_dir: Path, ref: str, commit: str) -> tuple:
    """(cases, why these, cases whose path fingerprint is known to be the same in both) of mf ab: --cases; else
    (commands.fingerprint) those whose fingerprint differs between the reference and the candidate; else every frozen
    case. With commands.fingerprint both versions' fingerprints are taken (cached by runtime tree): 用户 12-21 (B3) a
    case of the same fingerprint that measures faster or slower is a measurement problem."""
    given = [c.strip() for c in (a.cases or "").split(",") if c.strip()]
    frozen = render.case_order(st.freeze["baseline"])
    fa = fb = None
    if fp_cmd(st):
        fa, how = fp_of(st, ref, wt=wts["A"], ctx=ctx["A"], out_dir=run_dir / "fingerprint-A")
        if fa is not None:
            fb, how = fp_of(st, commit, wt=wts["B"], ctx=ctx["B"], out_dir=run_dir / "fingerprint-B")
    same = {c for c in set(frozen) | set(given) if fa and fb and fa.get(c) and fa[c] == fb.get(c)}
    if given:
        return list(dict.fromkeys(given)), "--cases", same
    if not fp_cmd(st):
        return frozen, "全部冻结的 case（没有 commands.fingerprint）", same
    if fa is None or fb is None:
        return frozen, f"全部冻结的 case（指纹算不出：{how}）", same
    changed = [c for c in frozen if c not in same]
    if not changed:
        raise MfError("参照与候选的路径指纹全部相同：没有受影响的 case（同样的 kernel、ISA 与 launch 参数不会变快或变慢）；"
                      "确实要比就用 --cases a,b 指定")
    return changed, f"路径指纹变了的 {len(changed)} 个 case（其余 {len(frozen) - len(changed)} 个两版相同）", same


def _ab_locked(a, st: State, ln: dict):
    tdir, t = st.dir, st.task
    wt = Path(ln["wt"])
    ignore = DEFAULT_IGNORE + list(t["scope"].get("ignore") or [])
    oracle, scope, tests = _oracle_check(st, ln, wt, _scope_base(st, ln), ignore)
    if oracle or scope:
        raise MfRefused(f"lane {a.lane} 的改动碰了受保护 / 范围外的文件（{'; '.join((oracle + scope)[:5])}）：mf ab 不比这样的代码，"
                        "先撤销")
    commit = snapshot(wt, t["scope"]["allow"], ignore, f"mf {st.id}/{a.lane}: ab {a.idea[:100]}", t["scope"]["protect"],
                      also=tests)
    ref = _resolve_commit(st, a.ref) if a.ref else ln["start"]
    ref_label = a.ref or "lane 起点"
    if ref == commit:
        raise MfError(f"参照与候选是同一个提交 {commit[:10]}：lane 还没有改动（或 --ref 指向了它）")
    repo, timeout = Path(t["repo"]), _timeout(st, a)
    run_dir = _run_dir(st, a.lane, "ab")
    wts = {k: tdir / "wt" / f"_ab-{a.lane}-{k.lower()}" for k in "AB"}
    for k, c in (("A", ref), ("B", commit)):  # git-ignored build output stays: the A/B reuses what was compiled
        ensure_worktree(repo, wts[k], c)
        if git(["rev-parse", "HEAD"], wts[k]) != c or git(["status", "--porcelain"], wts[k]):
            reset_detached(wts[k], c, "fd")
    ctx = {k: _ctx(st, f"_ab-{a.lane}", wts[k], run_dir) for k in "AB"}
    data = {"idea": a.idea, "ref": ref, "ref_label": ref_label, "commit": commit, "rounds": a.rounds,
            "run": str(run_dir)}
    append_event(tdir, "run.start", f"ab {a.lane}: {a.idea[:80]}", lane=a.lane, by="mf", run=run_dir.name,
                 timeout=timeout * 2 + (timeout if fp_cmd(st) else 0))
    try:
        if t["commands"].get("setup"):
            for k in "AB":
                r = run_cmd(expand(t["commands"]["setup"], ctx[k]), wts[k], build_env(t, ctx[k]),
                            run_dir / f"setup-{k}" / "out.log", timeout)
                if r["rc"] != 0:
                    raise MfError(f"setup 在 {wts[k].name} 失败（rc={r['rc']}）：{r['log']}\n{tail(r['log'])}")
        cases, data["selected"], same = _ab_cases(st, a, wts, ctx, run_dir, ref, commit)
        data["cases"] = cases
        with Lease(_pool(st), exclusive=True, who=_who(st, a.lane, "ab"), gpu_cfg=t["gpu"],
                   wait_s=t["gpu"].get("wait_s", 3600)) as L:
            r = _ab_run(st, dict(ctx["B"], **L.gpu_fields()), L, wts, cases, a.rounds, run_dir, timeout)
    finally:
        append_event(tdir, "run.end", "", lane=a.lane, by="mf", run=run_dir.name)
    data.update(_slim(r))
    per, missing = _ab_compare(st, parse_ab(Path(r["log"]).read_text(encoding="utf-8", errors="replace")), cases, same)
    status = "timeout" if r["timeout"] else "error" if r["rc"] != 0 else PASS
    if status == PASS and not per:
        status, data["problems"] = "error", ["没有解析到 MF_AB 行（每轮每个 case 一行 MF_AB case=<名> a=<参照值> b=<候选值>）"]
    elif status == PASS and not r["gate_ok"]:
        status = "gate_failed"
    elif status == PASS and missing:
        status = "incomplete"
    sp = {c: d["speedup"] for c, d in per.items()}
    data.update(per_case=per, missing=missing, geomean=round(geomean(sp.values()), 6) if sp else None,
                calls={k: sum(1 for d in per.values() if d["call"] == k) for k in CALL_ZH})
    if any(d["call"] == "fp" for d in per.values()):  # 用户 12-21 (B3)
        data["fp_problem"] = [c for c, d in per.items() if d["call"] == "fp"]
    ev = append_event(tdir, "ab", a.idea[:200], lane=a.lane, by="mf", counter="ab", status=status, **data)
    _ab_print(st, ev["data"], a.lane)
    _after(tdir, a.lane)
    return 0 if status == PASS else 1


def _ab_run(st: State, ctx: dict, lease: Lease, wts: dict, cases: list, rounds: int, out_dir: Path,
            timeout: int) -> dict:
    """commands.ab once, with the idle gates (and commands.gate) around it as for a bench run."""
    t = st.task
    env = build_env(t, ctx)
    env.update(MF_AB_A=str(wts["A"]), MF_AB_B=str(wts["B"]), MF_CASES=",".join(cases), MF_AB_ROUNDS=str(rounds))
    target = lease.gpus if len(lease.gpus) > 1 else lease.gpu
    before = gate_snapshot(target, t["gpu"], settle_s=float(t["gpu"].get("settle_s", 30)))
    hook_rc = None
    if t["commands"].get("gate"):
        hook_rc = run_cmd(expand(t["commands"]["gate"], ctx), ctx["wt"], env, out_dir / "gate.log", 120)["rc"]
    purge_pycache(wts["A"])  # the reference's stale bytecode too (run_cmd purges the candidate, its cwd)
    res = run_cmd(expand(t["commands"]["ab"], ctx), wts["B"], env, out_dir / "out.log", timeout, purge=True)
    after = gate_snapshot(target, t["gpu"], after=True)
    env_ = parse_env(Path(res["log"]).read_text(encoding="utf-8", errors="replace"))  # 用户 12-21 (B4)
    if env_:
        res["env"] = env_
    res.update(**lease.gpu_fields(), gate_before=before, gate_after=after, gate_hook_rc=hook_rc,
               gate_ok=gate_passes(before) and gate_passes(after) and hook_rc in (None, 0))
    return res


def _ab_compare(st: State, pairs: dict, cases: list, same=()) -> tuple:
    """Per case of mf ab: the median paired ratio (> 1 = the candidate is better, by metric.direction), its IQR (min–max
    under 4 values), the medians of both sides and 快 / 持平 / 慢 (case_call: at least metric.min_improve faster, more
    than verify.max_case_regress slower, and an IQR not across 1.0); "fp" (用户 12-21, B3) for a case whose path
    fingerprint is the same in both (same) and still came out faster or slower. ({case: entry}, missing cases)."""
    t = st.task
    d = t["metric"].get("direction", "min")
    up, down = float(t["metric"].get("min_improve", 0.02)), float(t["verify"].get("max_case_regress", 0.02))
    per = {}
    for c in cases:
        vals = pairs.get(c)
        if not vals:
            continue
        ratios = [x / y if d == "min" else y / x for x, y in vals]
        sp = statistics.median(ratios)
        lo, hi = iqr(ratios)
        per[c] = {"speedup": round(sp, 6), "iqr": [round(lo, 4), round(hi, 4)], "n": len(ratios),
                  "a": statistics.median(x for x, _ in vals), "b": statistics.median(y for _, y in vals),
                  "call": case_call(ratios, sp, up, down)}
        if per[c]["call"] != "flat" and c in same:
            per[c]["call"] = "fp"
    return per, [c for c in cases if c not in per]


def _ab_print(st: State, d: dict, lane: str) -> None:
    calls = d.get("calls") or {}
    head = " · ".join(f"{CALL_ZH[k]} {calls.get(k, 0)}" for k in CALL_ZH) + \
        (f" · 测量问题 {len(d['fp_problem'])}" if d.get("fp_problem") else "")
    lbl, ref = d["ref_label"], d["ref"]
    where = ref[:10] if ref.startswith(lbl) else f"{lbl} {ref[:10]}"
    print(f"AB{d['n']} [{lane}] {render.STATUS_ZH.get(d['status'], d['status'])} {head}（对 {where}，每个 case "
          f"{d['rounds']} 轮，{render.gpu_txt(d.get('gpu'), d.get('gpus'))}，{d.get('dur')}s；快速 A/B：不计尝试，不是验收测量）")
    print(f"  比哪些 case：{d.get('selected')}")
    w = max([render.dw(c) for c in d.get("per_case") or {}] + [8])
    for c, x in (d.get("per_case") or {}).items():
        print(f"  {render.pad(c, w)} {render.fx(x['speedup'])}  IQR {x['iqr'][0]:.3f}–{x['iqr'][1]:.3f}（{x['n']} 轮）  "
              + ("⚠ " + FP_PROBLEM + "：两版指纹相同，不算收益或回退" if x["call"] == "fp" else CALL_ZH.get(x["call"], x["call"])))
    if d.get("missing"):
        print(f"  ⚠ 没有 MF_AB 输出的 case：{'、'.join(d['missing'][:8])}{' …' if len(d['missing']) > 8 else ''}")
    if d.get("geomean"):
        print(f"  几何平均 {render.fx(d['geomean'])}（只供参考；有收益再 mf try 跑整套 bench）")
    if not d.get("gate_ok", True):
        print(f"  ⚠ 门禁没过（{render._gate_txt(d.get('gate_before'))}/{render._gate_txt(d.get('gate_after'))}）："
              "卡上有别的作业，结果只供参考")
    if d.get("problems"):
        print("  问题: " + "; ".join(d["problems"]))
    if d["status"] in ("timeout", "error"):
        print("  ---- tail ----\n" + "\n".join("  " + x for x in tail(d["log"], 12).splitlines()))
    print(f"  候选 {d['commit'][:10]} · run {d['run']}")


def _verify_locked(a, st: State, ln: dict, at: dict, commit: str, base: str, against=None, against_ms=None):
    tdir, t = st.dir, st.task
    pairs = a.pairs or int(t["verify"].get("pairs", 4))
    timeout = _timeout(st, a)
    run_dir = _run_dir(st, a.lane, "verify")
    repo = Path(t["repo"])
    vname = f"_verify-{a.lane}"  # one clean worktree per lane, so parallel verifies never share files
    wt_v = st.dir / "wt" / vname
    ensure_worktree(repo, wt_v, commit)
    reset_detached(wt_v, commit, t["verify"].get("clean", "fd"))
    if against:  # incremental: previous milestone (A) vs candidate (B), same GPU, same protocol
        aname = f"_against-{a.lane}"
        wt_a = st.dir / "wt" / aname
        ensure_worktree(repo, wt_a, against)
        reset_detached(wt_a, against, t["verify"].get("clean", "fd"))
        shutil.rmtree(st.dir / "lanes" / aname, ignore_errors=True)
    else:
        aname, wt_a = "_baseline", st.dir / "wt" / "_baseline"
        ensure_worktree(repo, wt_a, base)
        if git(["rev-parse", "HEAD"], wt_a) != base or git(["status", "--porcelain"], wt_a):
            reset_detached(wt_a, base, "fd")  # nobody edits the baseline; only repair it when it drifted
    shutil.rmtree(st.dir / "lanes" / vname, ignore_errors=True)
    seed = random.randint(1, 2 ** 31 - 1)
    ctx_b = _ctx(st, vname, wt_v, run_dir, seed=seed)
    ctx_a = _ctx(st, aname, wt_a, run_dir, seed=seed)
    ignore = DEFAULT_IGNORE + list(t["scope"].get("ignore") or [])
    data = {"attempt": at.get("n"), "commit": commit, "pairs": pairs, "seed": seed, "claim": at.get("speedup"),
            "run": str(run_dir), "base": base, "freeze_seq": st.freeze.get("seq")}
    if against:
        data.update(against=against, against_ms=against_ms)
    verdict, reason = None, ""
    problems, sc, tests = _oracle_check(st, ln, wt_v, _scope_base(st, ln), ignore)
    if tests:
        data["tests_changed"] = tests
    if problems:
        verdict, reason = "oracle_modified", "; ".join(problems[:5])
    elif sc:
        verdict, reason = "scope_violation", "; ".join(sc[:5])
    append_event(tdir, "run.start", f"verify {a.lane} A{at.get('n')}", lane=a.lane, by="mf", run=run_dir.name,
                 timeout=timeout * (2 * (pairs + 1) + 4))
    try:
        if verdict is None and t["commands"].get("setup"):
            for wt_s, ctx_s in ([(wt_v, ctx_b), (wt_a, ctx_a)] if against else [(wt_v, ctx_b)]):
                r = run_cmd(expand(t["commands"]["setup"], ctx_s), wt_s, build_env(t, ctx_s),
                            run_dir / f"setup-{ctx_s['lane']}" / "out.log", timeout)
                if r["rc"] != 0:
                    verdict, reason = "error", f"setup failed rc={r['rc']} in {wt_s.name}"
                    break
        if verdict is None:
            verdict, reason = _checked(st, a.lane, commit, ctx_b, wt_v, run_dir, timeout, seed, data)
        if verdict is None:
            # 用户 12-20: against the frozen base (the first milestone after the freeze: the previous milestone is the
            # frozen base) the cases whose path fingerprint is the base's are not timed; an explicit --pairs times all
            fixed = bool(getattr(a, "fixed", False))
            carry = {} if against else _base_carry(st, wt_v, ctx_b, run_dir, commit, fixed)
            if carry.get("note"):
                data["fp_note"] = carry["note"]
                print(f"[mf] 路径指纹：{carry['note']}", flush=True)
            elif carry:
                print(f"[mf] 路径指纹：{carry['changed']} 个 case 变了、计时；{carry['same']} 个与冻结基线相同、不计时"
                      "（累计 = 增量 = 1.000）", flush=True)
            with Lease(_pool(st), exclusive=True, who=_who(st, a.lane, "verify"), gpu_cfg=t["gpu"],
                       prefer=a.gpu if a.gpu is not None else st.freeze.get("gpu"), wait_s=t["gpu"].get("wait_s", 3600)) as L:
                data.update(L.gpu_fields())
                # an incremental run against a milestone keeps every case for every pair, as before
                verdict, reason, arms, info = _rounds(st, {"A": ctx_a, "B": ctx_b}, L, run_dir, timeout, pairs,
                                                      carry.get("cum") or {}, seed, fixed=fixed or bool(against))
            carried = info["carried"]
            if info["redone"]:
                data["redone"] = info["redone"]
            if carried:
                data["carried"] = sorted(carried)
            for key in ("sentinels", "fp_distrust", "refined", "weight0", "no_ref"):
                if info.get(key):
                    data[key] = info[key]
            if info.get("fp_distrust"):  # 用户 12-21 (B3)
                data["suspect"] = f"测量可疑：{info['fp_distrust']}"
            _env_record(arms, data)
            atomic_write(run_dir / "abba.json", json.dumps(
                {"order": [x["arm"] for x in arms], "arms": arms, "redone": info["redone"], "rounds": True,
                 "carried": sorted(carried), "sentinels": info.get("sentinels") or {},
                 "fp_distrust": info.get("fp_distrust") or ""}, indent=1))
            if verdict is None:
                res = analyze_rounds(arms, "A", "B", t["metric"],
                                     [c for c in st.freeze["baseline"] if c not in (info.get("weight0") or [])],
                                     {c: dict(e, carried=True) for c, e in carried.items()})
                n = [d["rounds"] for d in res["per_case"].values() if not d.get("carried")]
                data["rounds"] = {"min": min(n), "max": max(n)} if n else {"min": 0, "max": 0}
                verdict, reason = _judge(res, t, data, against, set(carry.get("same_a") or []))
    finally:
        append_event(tdir, "run.end", "", lane=a.lane, by="mf", run=run_dir.name)
    _record_verify(st, a.lane, at, data, verdict, reason, against, against_ms, run_dir)
    _after(tdir, a.lane)


def _checked(st: State, lane, commit: str, ctx: dict, wt, run_dir: Path, timeout: int, seed, data: dict):
    """Correctness (+ verify_extra) for a verify in its clean worktree, reused when the same code and tests already
    passed that way (user request 11-22). Returns (verdict, reason): (None, "") when it passed."""
    from myflow import ms
    hit = ms.reuse_check(st, commit)
    if hit:
        data["correctness"] = {"rc": 0, "log": hit.get("log"), "reused": hit.get("what")}
        return None, ""
    c = _correctness(st, ctx, wt, run_dir / "correctness", timeout)
    data["correctness"] = _slim(c)
    if c["rc"] != 0:
        return "fail_correctness", f"correctness rc={c['rc']} (fresh seed {seed})"
    gold = {"correctness": c.get("golden_out")}
    if st.task["commands"].get("verify_extra"):
        c = _correctness(st, ctx, wt, run_dir / "verify_extra", timeout, key="verify_extra")
        data["verify_extra"] = _slim(c)
        if c["rc"] != 0:
            return "fail_correctness", f"verify_extra rc={c['rc']}"
        gold["verify_extra"] = c.get("golden_out")
    ms.record_check(st, commit, f"verify {lane}", data["correctness"].get("log"),
                    gold=gold if golden.enabled(st.task) else None)
    return None, ""


def case_calls(res: dict, t: dict, fp_same=()) -> tuple:
    """用户 12-21 (B3): per case of a comparison, faster / flat / slower (case_call: beyond metric.min_improve or
    verify.max_case_regress, each at least 2 × the case's noise, with the paired ratios' IQR not across 1.0); "fp" for
    a timed case whose path fingerprint is known to be the compared code's (fp_same) and still came out faster or
    slower: a measurement problem, neither gain nor regression. Returns ({case: call}, [cases the IQR made flat])."""
    mi, mcr = float(t["metric"].get("min_improve", 0.02)), float(t["verify"].get("max_case_regress", 0.02))
    calls, iqr_flat = {}, []
    for c, d in res["per_case"].items():
        n2, sp = 2 * (d.get("noise") or 0.0), d["speedup"]
        call = case_call(d.get("ratios") or [], sp, max(mi, n2), max(mcr, n2))
        if call == "flat" and (sp >= 1 + max(mi, n2) or sp < 1 - max(mcr, n2)):
            iqr_flat.append(c)
        if call != "flat" and c in fp_same and not d.get("carried"):
            call = "fp"
        calls[c] = call
    return calls, iqr_flat


def _judge(res: dict, t: dict, data: dict, against, fp_same=()) -> tuple:
    """Verdict of one comparison from its paired runs; fills speedup, noise, per-case numbers into `data`. 用户 12-21
    (B3): the verdict is as before; the per-case lists (regressed, faster) leave out a case whose paired IQR crosses 1.0
    (iqr_flat: 持平) and one whose fingerprint is the compared code's yet measured a difference (fp_problem), unless the
    sentinels already showed the fingerprints wrong (fp_distrust): then the differences count as measured."""
    sp, noise = res["speedup"], res["noise"] or 0.0
    mi = float(t["metric"].get("min_improve", 0.02))
    data.update(speedup=sp, noise=noise, missing=res["missing"],
                per_case={c: {k: (round(v, 6) if isinstance(v, float) else v) for k, v in d.items()}
                          for c, d in res["per_case"].items()})
    verdict, reason = None, ""
    max_noise = float(t["verify"].get("max_noise", 0.03))
    if res["missing"] or sp is None:
        verdict, reason = "error", f"missing cases: {', '.join(res['missing'][:8])}"
    elif noise > max_noise:  # a disturbed window: its 2×noise band would call almost anything "no gain"
        data["regressed"] = []
        return "noisy", (f"噪声 ±{noise:.1%} 超过上限 ±{render.pctg(max_noise)}（verify.max_noise）：测量窗口受其他作业干扰，"
                         f"结果无效（不计入挑结果）；机器安静后重跑")
    elif sp >= 1 + max(mi, 2 * noise):
        verdict = "improved"
    elif sp <= 1 - max(0.01, 2 * noise):
        verdict = "regression"
    else:
        verdict, reason = "no_gain", f"|Δ| < max(min_improve {render.pctg(mi)}, 2×noise {2 * noise:.1%})"
    calls, iqr_flat = case_calls(res, t, () if data.get("fp_distrust") else fp_same)  # sentinels off: not trusted
    for c, x in calls.items():
        data["per_case"][c]["call"] = x
    data["regressed"] = [c for c, x in calls.items() if x == "slower"]
    data["faster"] = [c for c, x in calls.items() if x == "faster"]
    if iqr_flat:
        data["iqr_flat"] = iqr_flat
    if "fp" in calls.values():
        data["fp_problem"] = [c for c, x in calls.items() if x == "fp"]
    if data.get("claim") and sp and not against:  # the claim is vs the frozen base, not vs a milestone
        data["mismatch"] = data["claim"] > sp * (1 + max(0.05, 3 * noise))
    return verdict, reason


def _record_verify(st: State, lane, at: dict, data: dict, verdict, reason, against, against_ms, run_dir: Path):
    vs = f" vs {against_ms or against[:9]}" if against else ""
    ev = append_event(st.dir, "verify", f"A{at.get('n')}{vs} {verdict}", lane=lane, by="mf", counter="verify",
                      verdict=verdict, reason=reason, **data)
    what = f"增量（对 {against_ms or against[:9]}）" if against else "验收加速比"
    how = render.how_measured(data)
    print(f"V{ev['data']['n']} A{at.get('n')} [{lane}] {render.STATUS_ZH.get(verdict, verdict)}  "
          f"{what} {render.fx(data.get('speedup'))}（{how}，{render.gpu_txt(data.get('gpu'), data.get('gpus'))}，"
          f"噪声 {render.pct(data.get('noise'))}）"
          + ("" if against else f"  自测 {render.fx(data.get('claim'))}{'  ⚠ 自测未复现' if data.get('mismatch') else ''}"))
    if reason:
        print(f"  {reason}")
    if data.get("per_case"):
        print(f"  cases: {_cases_line({c: d['speedup'] for c, d in data['per_case'].items()})}")
        line = "" if against else render.perf_line(st, render.verify_perf(st, data)[1])
        if line:
            print(f"  对照 / 吞吐: {line}")
    if "faster" in data:  # 用户 12-21 (B3)
        calls = [d.get("call") for d in (data.get("per_case") or {}).values()]
        print(f"  逐 case：变快 {calls.count('faster')} · 持平 {calls.count('flat')} · 变慢 {calls.count('slower')}"
              + (f"（配对比值的 IQR 跨过 1.0、记持平：{'、'.join(data['iqr_flat'][:6])}"
                 f"{' …' if len(data['iqr_flat']) > 6 else ''}）" if data.get("iqr_flat") else ""))
    if data.get("fp_problem"):
        fp = data["fp_problem"]
        print(f"  ⚠ {FP_PROBLEM}：{'、'.join(fp[:8])}{' …' if len(fp) > 8 else ''}"
              "（路径指纹与比较对象相同，却测出超过门槛的差异：不算收益或回退）")
    if data.get("suspect"):
        print(f"  ⚠ {data['suspect']}")
    if data.get("env_mismatch"):  # 用户 12-21 (B4)
        print(f"  ⚠ {data['env_mismatch']}")
    if data.get("weight0"):  # 用户 12-21 (A5)
        w0 = data["weight0"]
        print(f"  {render.W0_CELL}：{len(w0)} 个 case（{'、'.join(w0[:6])}{' …' if len(w0) > 6 else ''}），只靠功能用例与路径指纹")
    if data.get("regressed"):
        print(f"  ⚠ 变慢超阈值的 case: {', '.join(data['regressed'][:8])}")
    if data.get("no_ref"):  # 用户 12-21
        print("  没有 MF_REF：不查机器状态")
    print(f"  run {run_dir}")


def _verify_carry(st: State, wts: dict, ctx: dict, run_dir: Path, commit: str, prev: str) -> dict:
    """用户 12-20: the cases whose path fingerprint (commands.fingerprint, CPU only) is the previous milestone's are not
    timed in the three-arm measurement: their increment is 1.000 and their cumulative number is the previous
    milestone's (its cumulative acceptance measurement under this freeze). {} without a fingerprint command; else
    {"cum": {case: that measurement's per-case entry}, "v", "same", "changed"} or {"note": why every case is timed}."""
    if not fp_cmd(st):
        return {}
    last = st.last_ms or {}
    prep = last.get("prep") or {}
    n = (prep.get("cum") or {}).get("v")
    pv = next((x for x in st.verifies if x.get("n") == n), None) if n is not None else None
    if ((last.get("close") or {}).get("commit") != prev or not pv or not st.same_epoch(pv)
            or prep.get("freeze_seq") != (st.freeze or {}).get("seq")):
        return {"note": "上一里程碑没有本冻结下的累计验收测量，没有可沿用的数：全部计时"}
    fp_p, how = fp_of(st, prev, wt=wts["P"], ctx=ctx["P"], out_dir=run_dir / "fingerprint-P")
    if fp_p is None:
        return {"note": f"{last.get('id')} 的指纹算不出（{how}）：全部计时"}
    fp_b, r = fp_run(st, ctx["B"], wts["B"], run_dir / "fingerprint-B")
    if fp_b is None:
        return {"note": f"指纹命令在候选上出错（rc={r['rc']}{'，超时' if r['timeout'] else ''}，{r['log']}）：全部计时"}
    fp_store(st, commit, fp_b, r["log"])
    pc, w0 = pv.get("per_case") or {}, weight0(st)
    cases = [c for c in st.freeze["baseline"] if c not in w0]
    cum = {c: dict(pc[c]) for c in cases
           if (pc.get(c) or {}).get("speedup") and fp_b.get(c) and fp_b[c] == fp_p.get(c)}
    fp_a = (st.freeze or {}).get("fp") or fp_cached(st, st.freeze["base"]) or {}
    return {"cum": cum, "v": n, "same": len(cum), "changed": len(cases) - len(cum),  # 用户 12-21 (B3): known equal
            "same_p": [c for c in cases if fp_b.get(c) and fp_b[c] == fp_p.get(c)],
            "same_a": [c for c in cases if fp_b.get(c) and fp_b[c] == fp_a.get(c)]}


def _base_carry(st: State, wt, ctx: dict, run_dir: Path, commit: str, fixed: bool) -> dict:
    """用户 12-20: the cases whose path fingerprint is the frozen base's are not timed in a two-arm measurement against
    it (the first milestone after the freeze): cumulative = incremental = 1.000. {} without a fingerprint command;
    else {"cum": {case: entry}, "same", "changed"} or {"note": why every case is timed}."""
    if not fp_cmd(st):
        return {}
    if fixed:
        return {"note": "显式 --pairs：全部 case 计时"}
    fz = st.freeze
    base_fp = fz.get("fp")
    if base_fp is None:
        base_fp, how = fp_of(st, fz["base"])
        if base_fp is None:
            return {"note": f"冻结基线的指纹算不出（{how}）：全部计时"}
    fps, r = fp_run(st, ctx, wt, run_dir / "fingerprint-B")
    if fps is None:
        return {"note": f"指纹命令在候选上出错（rc={r['rc']}{'，超时' if r['timeout'] else ''}，{r['log']}）：全部计时"}
    fp_store(st, commit, fps, r["log"])
    w0 = weight0(st)
    base = {c: v for c, v in fz["baseline"].items() if c not in w0}
    cum = {c: {"speedup": 1.0, "a": base[c], "b": base[c], "noise": 0.0} for c in base
           if fps.get(c) and fps[c] == base_fp.get(c)}
    return {"cum": cum, "same": len(cum), "changed": len(base) - len(cum), "same_a": sorted(cum)}


def _unclear(st: State, arms: list, carried: dict, cases: list, ref: str) -> list:
    """用户 12-20: after the first round trip, the cases a measurement cannot call yet: increment |Δ| (against `ref`:
    the previous milestone P, or in a two-arm run the frozen base A) between verify.decide_lo and verify.decide_hi
    (around the min_improve / max_case_regress bars); every timed case when the aggregate increment is within
    decide_lo of a verdict bar."""
    t = st.task
    lo, hi = float(t["verify"].get("decide_lo", 0.01)), float(t["verify"].get("decide_hi", 0.04))
    res = analyze_rounds(arms, ref, "B", t["metric"], cases, carried_entries(carried, True))
    timed = sorted(c for c, d in res["per_case"].items() if not d.get("carried"))
    sp, noise, mi = res["speedup"], res["noise"] or 0.0, float(t["metric"].get("min_improve", 0.02))
    if sp and min(abs(sp - 1 - max(mi, 2 * noise)), abs(sp - 1 + max(0.01, 2 * noise))) < lo:
        return timed
    return [c for c in timed if lo < abs(res["per_case"][c]["speedup"] - 1) < hi]


def _rounds(st: State, ctx: dict, lease, run_dir: Path, timeout: int, pairs: int, carried: dict, seed: int,
            fixed: bool = False) -> tuple:
    """The rounds of a three-arm measurement (ctx with A, P, B: A P B / B P A alternating) or of a two-arm one (A, B:
    A B / B A); a round times only the cases that still need one (MF_CASES when not all). 用户 12-20: every case one
    round trip first (two rounds), then only the unclear ones (_unclear) up to `pairs`; `fixed` (an explicit --pairs):
    every case `pairs` rounds. Carried cases (same path fingerprint as P, or as the frozen base in a two-arm run) are
    not timed, except verify.sentinels of them in the first round: when one's increment is off by more than
    case_bar() the fingerprints are not trusted and every case is timed. Returns (verdict, reason, arms, info)."""
    t = st.task
    three = "P" in ctx
    ref, unit = ("P", "轮") if three else ("A", "对")
    turns = (("A", "P", "B"), ("B", "P", "A")) if three else (("A", "B"), ("B", "A"))
    w0 = weight0(st)  # 用户 12-21 (A5): never timed, not even as sentinels
    cases = [c for c in st.freeze["baseline"] if c not in w0]
    carried = {c: e for c, e in carried.items() if c not in w0}
    k = int(t["verify"].get("sentinels", 2) or 0)
    sentinels = sorted(random.Random(seed).sample(sorted(carried), min(k, len(carried)))) if k > 0 else []
    coarse = pairs if fixed else min(2, pairs)
    need = {c: coarse for c in cases if c not in carried}
    have = {c: 0 for c in cases}
    arms, redone, info, ref0 = [], [], {}, _freeze_ref(st)
    r, verdict, reason = 0, None, ""
    while verdict is None:
        todo = [c for c in cases if have[c] < need.get(c, 0)]
        sent = sentinels if r == 0 else []
        if not todo and not sent:
            if "refined" in info or pairs <= coarse or not need:
                break
            info["refined"] = _unclear(st, arms, carried, cases, ref)
            if info["refined"]:
                print(f"[mf] 先粗后细：{coarse} {unit}后看不清的 {len(info['refined'])} 个 case 补到 {pairs} {unit}："
                      f"{'、'.join(info['refined'][:6])}{' …' if len(info['refined']) > 6 else ''}", flush=True)
            need.update({c: pairs for c in info["refined"]})
            continue
        r += 1
        want = set(todo) | set(sent)
        req = None if want >= set(st.freeze["baseline"]) else sorted(want)
        for arm in turns[(r - 1) % 2]:
            x = _bench_steady(st, ctx[arm], lease, run_dir / f"{len(arms) + 1:02d}{arm}", timeout, ref0, redone, cases=req)
            arms.append({"arm": arm, "round": r, "cases": req, "log": x["log"], "metrics": x["metrics"],
                         "gate_ok": x["gate_ok"], "gate_before": x["gate_before"], "gate_after": x["gate_after"],
                         "rc": x["rc"], "regime": x.get("regime"), **({"env": x["env"]} if x.get("env") else {}),
                         **({"kernels": x["kernels"]} if x.get("kernels") else {})})
            if x["rc"] != 0 or x["timeout"]:
                verdict, reason = ("timeout" if x["timeout"] else "error"), f"bench {arm} rc={x['rc']} ({x['log']})"
            elif not x["gate_ok"]:
                verdict, reason = "gate_failed", (f"{render.gpu_txt(lease.gpu, lease.gpus)} busy at run {len(arms)}{arm}: "
                                                  f"{x['gate_before']} / {x['gate_after']}")
            elif x.get("regime_failed"):
                verdict, reason = "noisy", _regime_reason(x, f"run {len(arms)}{arm}", st)
            if verdict:
                break
        if verdict:
            break
        got = {x["arm"]: x["metrics"] for x in arms if x["round"] == r}
        lost = sorted(c for c in want if not all(c in m for m in got.values()))
        if lost:
            verdict, reason = "error", f"missing cases: {', '.join(lost[:8])}"
            break
        for c in todo:
            have[c] += 1
        if sent:  # 用户 12-20: do the fingerprints hold? the same code must time the same
            bar, d = case_bar(st), t["metric"].get("direction", "min")
            ratio = {c: got[ref][c] / got["B"][c] if d == "min" else got["B"][c] / got[ref][c] for c in sent}
            info["sentinels"] = {c: round(v, 4) for c, v in ratio.items()}
            bad = [c for c in sent if abs(ratio[c] - 1) > bar]
            if bad:
                info["fp_distrust"] = (f"哨兵 {'、'.join(f'{c} {ratio[c]:.3f}×' for c in bad)} 的增量偏离超过 "
                                       f"{render.pctg(bar)}：不信指纹，全部计时")
                print(f"[mf] {info['fp_distrust']}", flush=True)
                need.update({c: coarse for c in carried})
                have.update({c: 1 for c in sent})
                carried = {}
    info.update(carried=carried, redone=redone, **({"weight0": w0} if w0 else {}))
    ran = [x for x in arms if x["rc"] == 0 and x["gate_ok"]]
    if ran and not any(isinstance(x.get("regime"), (int, float)) for x in ran):
        info["no_ref"] = True  # 用户 12-21: the reference is timed only at the freeze: no machine-state check
    return verdict, reason, arms, info


def _verify3_locked(a, st: State, ln: dict, at: dict, commit: str, base: str, prev: str, prev_ms):
    """One interleaved run when a milestone needs both numbers (user request 11-22): frozen base (A), previous
    milestone (P) and candidate (B) on the same GPU, A P B / B P A rounds; records the cumulative (vs base) and the
    incremental (vs previous) verify from the same runs. Costs ~1.5 ABBA instead of two. 用户 12-20: cases whose path
    fingerprint is P's are not timed (_verify_carry, _rounds)."""
    tdir, t = st.dir, st.task
    pairs = a.pairs or int(t["verify"].get("pairs", 4))
    timeout = _timeout(st, a)
    run_dir = _run_dir(st, a.lane, "verify3")
    repo, clean = Path(t["repo"]), t["verify"].get("clean", "fd")
    names = {"B": f"_verify-{a.lane}", "P": f"_against-{a.lane}", "A": "_baseline"}
    wts = {k: st.dir / "wt" / n for k, n in names.items()}
    for k, c in (("B", commit), ("P", prev)):
        ensure_worktree(repo, wts[k], c)
        reset_detached(wts[k], c, clean)
        shutil.rmtree(st.dir / "lanes" / names[k], ignore_errors=True)
    ensure_worktree(repo, wts["A"], base)
    if git(["rev-parse", "HEAD"], wts["A"]) != base or git(["status", "--porcelain"], wts["A"]):
        reset_detached(wts["A"], base, "fd")  # nobody edits the baseline; only repair it when it drifted
    seed = random.randint(1, 2 ** 31 - 1)
    ctx = {k: _ctx(st, names[k], wts[k], run_dir, seed=seed) for k in names}
    ignore = DEFAULT_IGNORE + list(t["scope"].get("ignore") or [])
    common = {"attempt": at.get("n"), "commit": commit, "pairs": pairs, "seed": seed, "claim": at.get("speedup"),
              "run": str(run_dir), "base": base, "freeze_seq": st.freeze.get("seq"), "arms": 3}
    verdict, reason = None, ""
    problems, sc, tests = _oracle_check(st, ln, wts["B"], _scope_base(st, ln), ignore)
    if tests:
        common["tests_changed"] = tests
    if problems:
        verdict, reason = "oracle_modified", "; ".join(problems[:5])
    elif sc:
        verdict, reason = "scope_violation", "; ".join(sc[:5])
    arms, carried, carry = [], {}, {}
    append_event(tdir, "run.start", f"verify3 {a.lane} A{at.get('n')}", lane=a.lane, by="mf", run=run_dir.name,
                 timeout=timeout * (3 * (pairs + 1) + 6))
    try:
        if verdict is None and t["commands"].get("setup"):
            for k in ("B", "P", "A"):
                r = run_cmd(expand(t["commands"]["setup"], ctx[k]), wts[k], build_env(t, ctx[k]),
                            run_dir / f"setup-{names[k]}" / "out.log", timeout)
                if r["rc"] != 0:
                    verdict, reason = "error", f"setup failed rc={r['rc']} in {names[k]}"
                    break
        if verdict is None:
            verdict, reason = _checked(st, a.lane, commit, ctx["B"], wts["B"], run_dir, timeout, seed, common)
        if verdict is None:
            fixed = bool(getattr(a, "fixed", False))
            carry = ({"note": "显式 --pairs：全部 case 计时"} if fp_cmd(st) else {}) if fixed else \
                _verify_carry(st, wts, ctx, run_dir, commit, prev)
            if carry.get("note"):
                common["fp_note"] = carry["note"]
                print(f"[mf] 路径指纹：{carry['note']}", flush=True)
            elif carry:
                print(f"[mf] 路径指纹：{carry['changed']} 个 case 变了、计时；{carry['same']} 个与 {prev_ms or prev[:10]} 相同、"
                      f"不计时（增量记 1.000，累计沿用 V{carry['v']}）", flush=True)
            with Lease(_pool(st), exclusive=True, who=_who(st, a.lane, "verify"), gpu_cfg=t["gpu"],
                       prefer=a.gpu if a.gpu is not None else st.freeze.get("gpu"), wait_s=t["gpu"].get("wait_s", 3600)) as L:
                common.update(L.gpu_fields())
                verdict, reason, arms, info = _rounds(st, ctx, L, run_dir, timeout, pairs, carry.get("cum") or {}, seed,
                                                      fixed=fixed)
            carried = info["carried"]
            if info["redone"]:
                common["redone"] = info["redone"]
            if carried:
                common.update(carried=sorted(carried), carried_v=carry["v"])
            for key in ("sentinels", "fp_distrust", "refined", "weight0", "no_ref"):
                if info.get(key):
                    common[key] = info[key]
            if info.get("fp_distrust"):  # 用户 12-21 (B3)
                common["suspect"] = f"测量可疑：{info['fp_distrust']}"
            _env_record(arms, common)
            atomic_write(run_dir / "abba.json", json.dumps(
                {"order": [x["arm"] for x in arms], "arms": arms, "redone": info["redone"], "rounds": True,
                 "carried": sorted(carried), "carried_v": carry.get("v") if carried else None,
                 "sentinels": info.get("sentinels") or {}, "fp_distrust": info.get("fp_distrust") or ""}, indent=1))
    finally:
        append_event(tdir, "run.end", "", lane=a.lane, by="mf", run=run_dir.name)
    for against, against_ms, ref in ((None, None, "A"), (prev, prev_ms, "P")):
        data = dict(common, **({"against": against, "against_ms": against_ms} if against else {}))
        v, why = verdict, reason
        if v is None:
            res = analyze_rounds(arms, ref, "B", t["metric"],
                                 [c for c in st.freeze["baseline"] if c not in (common.get("weight0") or [])],
                                 carried_entries(carried, against))
            n = [d["rounds"] for d in res["per_case"].values() if not d.get("carried")]
            data["rounds"] = {"min": min(n), "max": max(n)} if n else {"min": 0, "max": 0}
            v, why = _judge(res, t, data, against, set(carry.get("same_p" if against else "same_a") or []))
        _record_verify(st, a.lane, at, data, v, why, against, against_ms, run_dir)
    _after(tdir, a.lane)


def _env_record(arms: list, data: dict) -> None:
    """用户 12-21 (B4): the MF_ENV of each arm of an acceptance measurement (its first run that printed one) and, when
    its runs disagree, 测量环境不一致 with the keys that differ (shown in the output and the details, kept in the record);
    用户 12-21 (D1): each arm's MF_KERNEL rows (median over its runs)."""
    per = {}
    for x in arms:
        if x.get("env") and x["arm"] not in per:
            per[x["arm"]] = x["env"]
    if per:
        data["env"] = per
    bad = env_mismatch(arms)
    if bad:
        data["env_mismatch"] = f"测量环境不一致：{bad}"
    kernels = {k: combine_kernels([x.get("kernels") for x in arms if x["arm"] == k])
               for k in sorted({x["arm"] for x in arms})}
    if any(kernels.values()):  # 用户 12-21 (D1): every arm's, for the path→kernel table (base µs → now µs)
        data["kernels"] = {k: v for k, v in kernels.items() if v}


def carried_entries(carried: dict, against) -> dict:
    """Per-case entries of the cases a three-arm measurement did not time (用户 12-20): the cumulative record takes the
    previous milestone's cumulative entry, the incremental one 1.000."""
    if against:
        return {c: {"speedup": 1.0, "a": e.get("b"), "b": e.get("b"), "noise": 0.0, "carried": True}
                for c, e in carried.items()}
    return {c: dict(e, carried=True) for c, e in carried.items()}


def verify_commit(st: State, lane: str, at: dict, against=None, against_ms=None, both=False, pairs=None, gpu=None,
                  timeout=None, fixed=False) -> None:
    """Verify a candidate for `mf ms prep` (an attempt, or an integration lane's head that never ran `mf try`).
    fixed: the rounds were given (--pairs), so every case is timed that many rounds."""
    ln = _lane(st, lane)
    a = argparse.Namespace(lane=lane, pairs=pairs, gpu=gpu, timeout=timeout, fixed=fixed)
    with _lane_lock(st, f"_verify-{lane}"):
        if both:
            return _verify3_locked(a, st, ln, at, at["commit"], st.freeze["base"], against, against_ms)
        return _verify_locked(a, st, ln, at, at["commit"], st.freeze["base"], against=against, against_ms=against_ms)


def cmd_run(a):
    """Generic logged command (profiling, diagnostics) with the same env/templating/lease/timeout rules."""
    tdir = task_dir_of(a.task)
    st = State(tdir)
    parts = list(a.cmd or [])
    if parts and parts[0] == "--":
        parts = parts[1:]
    # one argument is a shell string ("cd x && make"); several are an argv whose boundaries must survive `bash -c`
    # (joining them with spaces turned `bash -lc "cd W && pytest"` into `bash -lc cd W && pytest`)
    cmd = (parts[0] if len(parts) == 1 else shlex.join(parts)).strip() if parts else ""
    if not cmd:
        raise MfError("usage: mf run <task> [--lane L] -- <command>")
    lane = a.lane or "_task"
    wt = Path(_lane(st, a.lane)["wt"]) if a.lane else Path(st.task["repo"])
    run_dir = _run_dir(st, lane, "run")
    timeout = _timeout(st, a)
    pool = None if a.gpu == "none" else ([int(a.gpu)] if a.gpu not in (None, "auto") else _pool(st))
    prefer = None
    if pool and a.gpu not in (None, "auto") and st.task["gpu"].get("count", 1) != 1:
        prefer = pool[0]  # multi-GPU task: --gpu N is the first choice, the other GPUs come from the pool
        pool = [prefer] + [g for g in (_pool(st) or []) if g != prefer]
    append_event(tdir, "run.start", f"run: {cmd[:80]}", lane=a.lane, by="mf", run=run_dir.name, timeout=timeout)
    try:
        with Lease(pool, exclusive=a.exclusive or a.machine_exclusive, machine="excl" if a.machine_exclusive else "shared",
                   who=_who(st, lane, "run"), gpu_cfg=st.task["gpu"], prefer=prefer,
                   wait_s=st.task["gpu"].get("wait_s", 3600)) as L:
            ctx = dict(_ctx(st, lane, wt, run_dir), **L.gpu_fields())
            r = run_cmd(expand(cmd, ctx), wt, build_env(st.task, ctx), run_dir / "out.log", timeout, purge=bool(a.lane))
    finally:
        append_event(tdir, "run.end", "", lane=a.lane, by="mf", run=run_dir.name)
    append_event(tdir, "note", a.title or f"run: {cmd[:100]}", lane=a.lane, by="mf", kind="run",
                 file=r["log"], rc=r["rc"], dur=r["dur"], **L.gpu_fields())
    print(f"rc={r['rc']} {r['dur']}s {render.gpu_txt(L.gpu, L.gpus)}{' TIMEOUT' if r['timeout'] else ''}  log: {r['log']}")
    print(tail(r["log"], a.tail))
    _after(tdir, a.lane)
    return 0 if r["rc"] == 0 else 1


# ---------------------------------------------------------------- ledger


def cmd_note(a):
    """Write it down. Default: what I am doing now (liveness, not progress); --kind finding|deadend|survey|plan|summary|
    lesson: progress; 用户 12-21 (K3/K4) --kind att (ATT against the expectation) | ref (the differences from the
    reference): activity only, like a ping (never an attempt, no counter reset), shown with the lane; --ack N: how the
    user's message #N was handled."""
    tdir = task_dir_of(a.task)
    text = " ".join(a.title)
    if a.ack is not None:
        st = State(tdir)
        if a.ack not in st.steers:
            raise MfError(f"no message #{a.ack}")
        append_event(tdir, "ack", text, lane=a.lane, by="agent", n=a.ack)
        print(f"message #{a.ack} acknowledged")
        return _after(tdir, a.lane)
    if a.kind == "ping" and not a.file:
        append_event(tdir, "ping", text[:200], lane=a.lane, by="agent")
        return _after(tdir, a.lane)
    f = None
    if a.file:
        src = Path(a.file).expanduser().resolve()
        if not src.is_file():
            raise MfError(f"{src} not found")
        if tdir.resolve() in src.parents:
            f = str(src)
        else:
            dst = tdir / "notes" / f"{time.strftime('%m%d-%H%M%S')}-{src.name}"
            shutil.copy2(src, dst)
            f = str(dst)
    append_event(tdir, "note", text[:300], lane=a.lane, by="agent", kind="info" if a.kind == "ping" else a.kind, file=f)
    miss = [x for x in ATT_PARTS if x not in text] if a.kind == "att" else []
    if miss:  # 用户 12-21 (K3): recorded anyway, the shape is a reminder
        print(f"[mf] ⚠ ATT 记录照「预期 …；实测 …；均衡 …；差距去向 …；结论：接受 / 继续」写，缺：{'、'.join(miss)}", file=sys.stderr)
    if a.kind == "survey":
        auto_phase(State(tdir), "survey", "调研")
    print("note recorded" + (f": {f}" if f else ""))
    _after(tdir, a.lane)


ATT_PARTS = ("预期", "实测", "均衡", "差距去向", "结论")  # 用户 12-21 (K3), 均衡 12-24: mf note --kind att
AWAIT_CODES = ("gate_unasked", "no_report", "spin", "stale", "run_lost")


def _needs_orchestrator(st: State) -> list:
    out = [f"{render.ICON[x['level']]} {x['msg']}" for x in guard.alerts(st)
           if x["level"] == "crit" or (x["code"] in AWAIT_CODES and x["level"] == "warn")
           or (x["code"] == "steer" and x["level"] == "warn")]  # a lane agent has not picked up its message
    out += [f"📨 用户留言 #{s['n']}：{s['text'][:200]}（处理后 {MF} note {st.id} --ack {s['n']} \"<如何处理>\"）"
            for s in st.unacked() if not s["lane"]]
    return out


def cmd_await(a):
    """Block until the orchestrator has to act, or --max-min passes. Records nothing (not agent activity) but the
    default answers whose time is up (用户 12-21, A1).

    Run it as a background command while sub-agents work: it returns when a gate needs relaying, the user left a
    message, recorded progress is due to be reported, an agent looks stuck / spinning, or a question took its default
    answer (by this loop, mf watch or any other command)."""
    tdir = task_dir_of(a.task)
    end = time.time() + a.max_min * 60
    seen = {x["seq"] for x in State(tdir).unconfirmed()}
    while True:
        asks.apply_due(tdir)
        st = State(tdir)
        if st.done():
            print(f"mf await {st.id}: 任务已完成")
            return 0
        new = [x for x in st.unconfirmed() if x["seq"] not in seen]
        if new:
            print(f"mf await {st.id}: 问题超时，已按默认答案继续（{len(new)} 项）——只做可撤回的部分，处理后再启动 mf await")
            print("\n".join(f"  {asks.notice(x['gate'], x.get('min') or asks.default_min(st), x['text'])}" for x in new))
            print(f"  推送、再冻结、改目标 / 度量契约 / 放宽验收、mf ms revoke、mf report --done 等不可撤回的操作仍等用户确认"
                  f"（{MF} decide {st.id} --gate <key> \"<用户原话>\"）")
            return 0
        why = _needs_orchestrator(st)
        if why:
            print(f"mf await {st.id}: 需要编排者处理（{len(why)} 项）——处理后再启动 mf await")
            print("\n".join(f"  {w}" for w in why))
            return 0
        if time.time() >= end:
            last = f"{render.age(time.time() - st.last_report_t)} 前" if st.last_report_t else "从未"
            print(f"mf await {st.id}: {a.max_min:g} 分钟内没有需要编排者处理的事（最后活动 "
                  f"{render.age(time.time() - st.last_agent_t)} 前，最后向用户汇报 {last}）")
            return 0
        time.sleep(max(0.05, min(a.poll_s, end - time.time())))


def cmd_digest(a):
    """用户 12-20: at most 5 lines on what happened since the user last heard from the task (read only)."""
    from myflow import digest
    st = State(task_dir_of(a.task))
    t0 = time.time() - a.since_h * 3600 if a.since_h is not None else digest.since(st)
    print("\n".join(digest.lines(st, t0)))


def cmd_steer(a):
    tdir = task_dir_of(a.task)
    ev = append_event(tdir, "steer", " ".join(a.text)[:2000], lane=a.lane, by=a.by, counter="steer")
    print(f"steer #{ev['data']['n']} queued: agents see it on their next mf call")
    if a.stop:
        append_event(tdir, "stop", " ".join(a.text), by=a.by)
        print("stop requested: mf try will refuse; the orchestrator closes up and reports")
    render.render_task(State(tdir))


# ---------------------------------------------------------------- views


def cmd_status(a):
    """Everything you look at: all tasks; one task (roadmap, direction, alerts, lanes); a milestone (M3) or an
    attempt (A7); a lane."""
    if a.task:
        st = _st(a.task)
        item = (a.item or "").strip()
        if a.json:
            print(render.dump_json(st))
            return
        if re.match(r"M\d{1,3}[a-z]?$", item):
            from myflow import ms
            print(ms.show_text(st, item))
        elif re.match(r"A?\d+$", item):
            print(render.text_attempt(st, int(item.lstrip("A"))))
        elif item:
            raise MfError(f"unknown item '{item}': M<k> (milestone) or A<n> (attempt)")
        elif a.lane:
            ln = _lane(st, a.lane)
            print(f"lane {ln['name']} · {ln['status']} {ln['reason']}\n  方向: {ln['direction']}\n  worktree: {ln['wt']}")
            print("\n".join(approach_lines(st, ln)))
            for kind, label in (("att", "ATT 对预期"), ("ref", "对照参考")):  # 用户 12-21 (K3/K4): the latest of each
                x = next((x for x in reversed(st.notes) if x["kind"] == kind and x["lane"] == ln["name"]), None)
                if x:
                    print(f"  {label}（{render.hm(x['t'])}，mf note --kind {kind}）：{x['title']}")
            for at in ln["attempts"]:
                print(f"  A{at.get('n')} {render.STATUS_ZH.get(at.get('status'), at.get('status'))} "
                      f"{render.fx(at.get('speedup'))} {at.get('idea', '')[:80]}")
            for x in ln.get("abs") or []:  # 用户 12-21 (A4)
                calls = x.get("calls") or {}
                print(f"  AB{x.get('n')} {render.STATUS_ZH.get(x.get('status'), x.get('status'))} "
                      + " ".join(f"{CALL_ZH[k]}{calls.get(k, 0)}" for k in CALL_ZH)
                      + f" 对 {str(x.get('ref_label'))[:12]} {x.get('idea', '')[:80]}")
        else:
            print(render.status_md(st))
            if st.milestones:
                print(render.roadmap_text(st))
        _after(st.dir, a.lane)  # re-render; and what the reader must react to (messages, alerts)
        return
    if not a.json:  # 用户 12-21 (A1): record what is due; --json only reads
        for d in _dirs():
            try:
                for x in asks.apply_due(d):
                    print(f"[mf] {d.name}：{asks.notice(x['gate'], x['min'], x['default'])}", file=sys.stderr)
            except Exception as e:  # one task must not keep the overview from the others
                print(f"[mf] ⚠ {d.name}：检查默认答案失败（{e!r}）", file=sys.stderr)
    states = [State(d) for d in _dirs()]
    if a.json:
        print(json.dumps([render.summary(s) for s in states], ensure_ascii=False, indent=1, default=str))
        return
    print(render.term_overview(states))
    print("\n".join(gpu_lines()))
    try:
        p = render.render_index()
        print(f"\ndashboard: {p}   (live: mf serve)")
    except OSError:
        pass


def _dirs():
    from myflow.core import all_task_dirs
    return all_task_dirs()


def cmd_serve(a):
    from myflow.serve import serve
    serve(a.host, a.port)


def audit_problems(st: State) -> list:
    """Re-derive every recorded number from raw logs; any mismatch means the record was edited. Each record is
    re-derived under the freeze it was measured against: a re-freeze changes the baseline (and maybe the parse /
    metric contract), never the numbers measured before it."""
    problems = audit_chain(st.dir)
    t = st.task
    freezes = [dict(e.get("data") or {}, seq=e["seq"]) for e in st.events if e.get("kind") == "freeze"]

    def epoch(seq, freeze_seq=None):
        if freeze_seq is not None:
            return next((f for f in freezes if f["seq"] == freeze_seq), None)
        return next((f for f in reversed(freezes) if f["seq"] < seq), None)

    def contract(fz):  # recorded with each freeze since 11-22; older freezes: the task's current contract
        return (fz or {}).get("parse") or t["parse"], dict(t["metric"], **((fz or {}).get("metric") or {}))

    def reparse(log, parse):
        try:
            text = Path(log).read_text(encoding="utf-8", errors="replace")
            return parse_metrics(text, parse, {"run": str(Path(log).parent)})[0]
        except (OSError, ValueError, KeyError, TypeError, MfError):
            return None

    def same(x, y):
        return set(x) == set(y) and all(abs(x[k] - y[k]) <= 1e-9 * max(1.0, abs(y[k])) for k in x)

    for fz in freezes:
        what = "freeze" if len(freezes) == 1 else f"freeze (seq {fz['seq']})"
        parse = contract(fz)[0]
        parsed = [reparse(p, parse) for p in sorted(Path(fz.get("run", "")).glob("bench*/out.log"))]
        if fz.get("cases") is not None:  # 用户 12-21 (A5): a freeze --add-cases timed only these
            parsed = [None if x is None else {c: y for c, y in x.items() if c in fz["cases"]} for x in parsed]
        added = fz.get("added") or {}
        kept = {c: fz.get("baseline", {}).get(c) for c in added.get("carried") or []}
        src = (next((f for f in freezes if f["seq"] == added.get("from_seq")), None) or {}).get("baseline") or {}
        if any(x is None for x in parsed):
            problems.append(f"{what}: a baseline raw log cannot be read")
        elif len(parsed) != len(fz.get("runs", [])) or not all(same(p, r) for p, r in zip(parsed, fz["runs"])):
            problems.append(f"{what}: baseline runs do not match raw logs")
        elif not same(dict(kept, **combine_runs(parsed)[0]), fz.get("baseline", {})):
            problems.append(f"{what}: baseline medians do not match raw logs")
        elif any(not isinstance(src.get(c), (int, float)) or not isinstance(v, (int, float)) or abs(v - src[c]) > 1e-9
                 for c, v in kept.items()):
            problems.append(f"{what}: carried cases do not match the freeze (seq {added.get('from_seq')}) they came "
                            "from")
    for at in st.attempts:
        b, carried = at.get("bench") or {}, at.get("carried") or {}
        if at.get("status") != PASS or not (b.get("log") or carried):
            continue
        fz = epoch(at["seq"])
        parse, metric = contract(fz)
        if b.get("log"):
            got = reparse(b["log"], parse)
            if got is not None and b.get("cases") is not None:  # 用户 12-20: a run that timed some cases (MF_CASES)
                got = {c: x for c, x in got.items() if c in b["cases"]}
            if not Path(b["log"]).exists():
                problems.append(f"A{at.get('n')}: raw log missing {b['log']}")
                continue
            if got is None:
                problems.append(f"A{at.get('n')}: raw log cannot be read {b['log']}")
                continue
            if not same(got, {c: x for c, x in at.get("metrics", {}).items() if c not in carried}):
                problems.append(f"A{at.get('n')}: metrics do not match raw log")
                continue
        if carried:  # 用户 12-20: cases not timed (same path fingerprint) took the lane start's numbers
            src = at.get("carried_from") or {}
            if src.get("verify") is not None:
                sv = next((x for x in st.verifies if x.get("n") == src["verify"]), None) or {}
                want = {c: d.get("b") for c, d in (sv.get("per_case") or {}).items()}
            else:
                want = (next((f for f in freezes if f["seq"] == src.get("freeze_seq")), None) or {}).get("baseline") or {}
            bad = [c for c, x in carried.items() if not isinstance(want.get(c), (int, float)) or abs(want[c] - x) > 1e-9]
            if bad:
                problems.append(f"A{at.get('n')}: carried cases do not match {src.get('label') or 'their source'}: "
                                f"{', '.join(sorted(bad)[:5])}")
                continue
        if at.get("kind", "full") == "full" and fz:
            sp = speedup(fz["baseline"], at["metrics"], metric)[0]
            if sp and at.get("speedup") and abs(sp - at["speedup"]) > 1e-9:
                problems.append(f"A{at.get('n')}: speedup {at['speedup']} != recomputed {sp}")
    for v in st.verifies:
        if v.get("verdict") not in ("improved", "no_gain", "regression"):
            continue
        p = Path(v["run"]) / "abba.json"
        if not p.exists():
            problems.append(f"V{v.get('n')}: abba.json missing")
            continue
        parse, metric = contract(epoch(v["seq"], v.get("freeze_seq")))
        ref = "P" if v.get("arms") == 3 and v.get("against") else "A"  # three-arm run: incremental = previous vs candidate
        try:
            doc = json.loads(p.read_text())
            arms = doc["arms"]
            logs = {k: [x["log"] for x in arms if x["arm"] == k] for k in (ref, "B")}
        except (OSError, ValueError, KeyError, TypeError):
            problems.append(f"V{v.get('n')}: abba.json cannot be read")
            continue
        if doc.get("rounds"):  # 用户 12-20: rounds that timed some cases; cases carried by their path fingerprint
            parsed = [reparse(x["log"], parse) for x in arms]
            if any(x is None for x in parsed):
                problems.append(f"V{v.get('n')}: a raw log is missing or cannot be read ({v['run']})")
                continue
            parsed = [dict(x, metrics={c: y for c, y in m.items() if x.get("cases") is None or c in x["cases"]})
                      for x, m in zip(arms, parsed)]
            carried = {c: d for c, d in (v.get("per_case") or {}).items() if d.get("carried")}
            sv = next((x for x in st.verifies if x.get("n") == v.get("carried_v")), None) or {}
            bad = [c for c, d in carried.items()  # two-arm (against the frozen base) and incremental: 1.000
                   if abs(d.get("speedup", 0) - (1.0 if v.get("against") or v.get("arms") != 3 else
                                                 ((sv.get("per_case") or {}).get(c) or {}).get("speedup", -1))) > 1e-9]
            if bad:
                problems.append(f"V{v.get('n')}: carried cases do not match V{v.get('carried_v')}: {', '.join(bad[:5])}")
                continue
            sp = analyze_rounds(parsed, ref, "B", metric, list(v.get("per_case") or {}), carried)["speedup"]
        else:
            A, B = ([reparse(x, parse) for x in logs[k]] for k in (ref, "B"))
            if any(x is None for x in A + B):
                problems.append(f"V{v.get('n')}: a raw log is missing or cannot be read ({v['run']})")
                continue
            sp = analyze_abba(A, B, metric)["speedup"]
        if sp is None or abs(sp - v["speedup"]) > 1e-6:
            problems.append(f"V{v.get('n')}: verified speedup {v.get('speedup')} != recomputed {sp}")
    return problems


def gpu_lines() -> list:
    """GPU use and myflow leases, for the overview."""
    snap = smi_snapshot() or {}
    holders = lease_holders()
    gpus = sorted(set(snap) | {h["gpu"] for h in holders})
    out = []
    for g in gpus:
        s = snap.get(g, {})
        hs = [h for h in holders if h["gpu"] == g]
        who = "; ".join(f"{'EXCL' if h['exclusive'] else 'shared'} {h['who']} pid{h['pid']} {render.age(time.time() - (h['since'] or time.time()))}"
                        + (f" [{len(h['gpus'])}-GPU lease {','.join(map(str, h['gpus']))}]" if h.get("gpus") else "")
                        for h in hs)
        out.append(f"GPU{g}: use {s.get('use', '?')}% vram {s.get('vram', '?')}%  {who or 'free'}")
    return out


def cmd_report(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    t = st.task
    why = asks.refusal(st, "mf report --done（结束任务）") if a.done else None
    if why:  # 用户 12-21 (A1)
        raise MfRefused(why)
    cands = [v for v in st.verifies if v.get("verdict") in ("improved", "no_gain", "regression") and not v.get("against")
             and st.same_epoch(v)]
    if a.lane:
        cands = [v for v in cands if v.get("lane") == a.lane]
    best = max(cands, key=lambda v: v["speedup"]) if cands else None
    # the result is the shipped code: the latest closed milestone's cumulative verify (a later milestone may trade
    # speed for something else with the user's approval); the best verify is only the fallback without milestones
    shipped, seq = None, (st.freeze or {}).get("seq")
    for m in ([] if a.lane else reversed(st.closed_ms)):
        c = (m.get("prep") or {}).get("cum") or {}
        v = next((x for x in st.verifies if c.get("v") and x.get("n") == c["v"]), None)
        if v and m["prep"].get("freeze_seq") in (None, seq):
            shipped = (m, v)
            break
    final = shipped[1] if shipped else best
    L = [f"# 报告：{st.id} — {t.get('title', '')}", "",
         f"- 目标：{t.get('goal', '')}（目标 {st.target:g}×，指标 {t['metric'].get('name')}，{t['metric'].get('direction')}）",
         f"- 基线：`{(st.freeze or {}).get('base', '')}` · 生成：{render.hm(time.time())} · 本报告所有数字来自 mf 记录（下面的审计从原始日志重算过）", ""]
    summ = [n for n in st.notes if n["kind"] == "summary"]
    if summ:  # a summary covers the whole task so far, so the latest one supersedes the earlier ones
        n, f = summ[-1], summ[-1].get("file")
        more = f"（详见 [{Path(f).name}]({os.path.relpath(f, st.dir)})）" if f else ""
        L += ["## 摘要（agent）", f"- {n['title']}{more}", ""]
    L.append("## 最终结果（验收测量）")
    if final:
        cs = render.case_order(final.get("per_case", {}))
        heads, extra, legend = render.perf_cols(st, cs, *render.verify_perf(st, final))
        who = (f"最后收尾的里程碑 {shipped[0]['id']}（推送的代码），" if shipped else "") + \
            (f"A{final.get('attempt')} " if final.get("attempt") is not None else "") + f"[{final.get('lane')}]"
        L += [f"**{render.fx(final['speedup'])}**（{who}，提交 `{final['commit'][:12]}`，V{final.get('n')}，"
              f"{render.how_measured(final)}，{render.gpu_txt(final.get('gpu'), final.get('gpus'))}，噪声 {render.pct(final.get('noise'))}，结论 {final.get('verdict')}）", ""]
        if best and best is not final:
            L += [f"最佳验收值：{render.fx(best['speedup'])}（V{best.get('n')}，[{best.get('lane')}]，提交 `{best['commit'][:12]}`）"
                  "——不是推送的代码，只作参考。", ""]
        L += ["| case | 基线 µs | 新 µs | 加速 | 噪声 |" + "".join(f" {h} |" for h in heads), "|---" * (5 + len(heads)) + "|"]
        for c in render.case_order(cs + list(final.get("weight0") or [])):
            if c not in final["per_case"]:  # 用户 12-21 (A5)
                L.append(f"| {c} | — | — | {render.W0_CELL} | — |" + " — |" * len(heads))
                continue
            d = final["per_case"][c]
            L.append(f"| {c} | {d.get('a'):g} | {d.get('b'):g} | {render.fx(d.get('speedup'))} | {render.pct(d.get('noise'))} |"
                     + "".join(f" {x} |" for x in extra[c]))
        if legend:
            L += ["", legend]
        patch = tdir / "final.patch"
        write_patch(Path(t["repo"]), st.freeze["base"], shipped[0]["close"]["commit"] if shipped else final["commit"], patch)
        L += ["", f"补丁：`{patch}`（git diff 基线..最终提交）", ""]
        krows, kw0 = render.kernel_history(st, final)
        kt = render.kernel_table(st, krows)
        if kt:  # 用户 12-21 (D1): only when the bench prints MF_KERNEL; every case from its latest timing
            n = final.get("n")
            L += [f"## 路径→kernel 表（mf 生成，V{n}：基线 µs → 现在 µs"
                  + (f"；V{n} 没计时的 case 取最近一次计时，括号里是来源" if any(r.get("src") for r in krows) else "") + "）",
                  "", *kt, *([f"{kw0} 个 case 权重 0，不进表"] if kw0 else []), ""]
    elif (st.freeze or {}).get("baseline"):
        # nothing verified against this freeze yet (e.g. just re-frozen on a finer bench): the frozen code per case
        fz = st.freeze
        cs = render.case_order(fz["baseline"])
        heads, extra, legend = render.perf_cols(st, cs, {}, render.freeze_perf(st), ("基线", "当前"))
        L += [f"本冻结轮次（`{fz['base'][:10]}`）还没有做过验收测量的候选；下表是冻结基线（当前代码）的逐 case 数据"
              f"（bench {render.runs_txt(fz.get('repeats'))}，{render.gpu_txt(fz.get('gpu'), fz.get('gpus'))}，噪声 {render.base_noise_txt(st)}）。", "",
              "| case | 当前 µs |" + "".join(f" {h} |" for h in heads), "|---" * (2 + len(heads)) + "|"]
        L += [f"| {c} | {fz['baseline'][c]:g} |" + "".join(f" {x} |" for x in extra[c]) for c in cs]
        L += (["", legend] if legend else []) + [""]
    else:
        L += ["还没有验收测量的结果。", ""]
    if st.milestones:
        L += ["## 里程碑", render.roadmap_md(st), ""]
        nums = []
        for m in st.closed_ms:  # 用户 12-18: one line of numeric changes per milestone
            pg, cg = (m.get("prep") or {}).get("golden"), (m.get("close") or {}).get("golden")
            if pg:
                nums.append(f"- {m['id']}：{golden.card_line(pg)}")
            elif cg:
                nums.append(f"- {m['id']}：没有新的金标，沿用 {golden.against_txt({'against': cg.get('carried')})} 的"
                            f"（{cg.get('rows')} 行）")
        if nums:
            L += ["## 数值（金标，mf 生成）", *nums, ""]
    if st.lanes:
        L += ["## Lanes", "| lane | 方向 | 结局 | 尝试 | 最佳验收值 |", "|---|---|---|---|---|"]
        for ln in st.lanes.values():
            L.append(f"| {ln['name']} | {ln['direction']} | {ln['status']} {ln['reason']} | {len(ln['attempts'])} | "
                     f"{render.fx(ln['best_verified'] and ln['best_verified']['speedup'])} |")
        L.append("")
    dead = [ln for ln in st.lanes.values() if ln["status"] in ("abandoned", "blocked")]
    dn = [n for n in st.notes if n["kind"] in ("deadend", "lesson")]
    if dead or dn:
        L += ["## 死路与经验", *[f"- lane {ln['name']}（{ln['status']}）：{ln['reason']}" for ln in dead],
              *[f"- [{n['kind']}] {n['title']}" for n in dn], ""]
    if st.decisions or st.changes:
        L += ["## 决策与目标变更", *[f"- {render.hm(d['t'])}（{d['by']}）{d['gate'] or ''} {d['text']}" for d in st.decisions],
              *[f"- {render.hm(c['t'])}（{c['by']}）{c['key']}: {c['old']} → {c['new']} {c['why']}" for c in st.changes], ""]
    b = t["budget"]
    L += ["## 预算", f"尝试 {len(st.attempts)}/{b.get('max_attempts')} · 验收测量 {len(st.verifies)} 次 · 用时 {st.hours:.1f}h", ""]
    al = [x for x in guard.alerts(st) if x["level"] in ("crit", "warn", "ask")]
    if al:
        L += ["## 未解决的预警", *[f"- {render.ICON[x['level']]} {x['msg']}" for x in al], ""]
    problems = audit_problems(st)
    L += ["## 审计（哈希链 + 从原始日志重算全部数字）",
          "- 通过：事件日志未被改动，所有数字与原始日志一致" if not problems else f"- ✖ {len(problems)} 个问题：",
          *[f"  - {x}" for x in problems], ""]
    L += ["## 复现", f"- 正确性：`{t['commands']['correctness']}`", f"- bench：`{t['commands']['bench']}`", ""]
    path = tdir / "REPORT.md"
    atomic_write(path, "\n".join(L))
    append_event(tdir, "note", "生成报告 REPORT.md", by="mf", kind="report", file=str(path))
    print(path)
    print("审计通过：哈希链完整，所有数字可从原始日志重算" if not problems else
          "\n".join([f"✖ 审计发现 {len(problems)} 个问题："] + [f"  {x}" for x in problems]))
    auto_phase(State(tdir), "report", "生成报告")
    if a.done:
        st = State(tdir)
        cur = PHASES.index(st.phase) if st.phase in PHASES else 0
        for p in PHASES[cur:PHASES.index("done")]:
            r = 1 if p == "spec" else st.round
            # a question still open blocks the end, except loop questions after the user asked to stop
            if st.gate_mode(p) == "ask" and not st.gate_ok(p, r) and not (st.stop and p in LOOP_PHASES):
                raise MfRefused(f"阶段 {p} 还在等用户确认（{gate_key(p, r)}）：先问用户，"
                                f"答复后 `mf decide {st.id} --gate {gate_key(p, r)} \"...\"`，再 mf report {st.id} --done")
        append_event(tdir, "phase", "完成", by="agent", phase="done", round=st.round)
        print(f"{st.id}: done")
    _after(tdir)
    return 1 if problems else 0


# ---------------------------------------------------------------- knowledge, tools, install


def cmd_kb(a):
    if a.action == "check":
        probs = kb.lint()
        print("\n".join(probs) or "kb ok")
        print(kb.index())
        return 1 if any("(warn)" not in p for p in probs) else 0
    elif a.action == "search":
        print("\n".join(kb.search(a.args)) or "no match")
    elif a.action == "new":
        if not a.args:
            raise MfError("usage: mf kb new <name> --kind technique|pitfall|dead-end|measurement")
        print(kb.new(a.args[0], a.kind))


def _doc_line(p: Path) -> str:
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if p.suffix == ".py":
        try:
            doc = ast.get_docstring(ast.parse(text))
            if doc:
                return doc.strip().splitlines()[0]
        except SyntaxError:
            pass
    for line in text.splitlines()[:10]:
        if line.startswith("#") and not line.startswith("#!"):
            return line.lstrip("# ").strip()
    return ""


def _tool_index(st: State) -> str:
    """The task's own scripts (<task>/tools/), listed in the lane brief."""
    d = st.dir / "tools"
    return "\n".join(f"- `{p}` — {_doc_line(p) or '（缺 docstring：第一行写用途+用法）'}" for p in sorted(d.rglob("*"))
                     if p.is_file() and p.suffix in (".py", ".sh")) if d.is_dir() else ""


def cmd_config(a):
    """Show or set where myflow keeps its data (persistent; an environment variable still wins)."""
    cfg, changed = load_config(), False
    before = {k: setting(k)[0] for k in CONFIG_KEYS}
    for item in a.items or []:
        key, sep, value = item.partition("=")
        if key not in CONFIG_KEYS or not sep:
            raise MfError(f"use key=value with key in {', '.join(CONFIG_KEYS)}")
        cfg[key] = str(Path(value).expanduser().resolve()) if value else None
        changed = True
    for key in a.unset or []:
        if key not in CONFIG_KEYS:
            raise MfError(f"unknown key {key}: {', '.join(CONFIG_KEYS)}")
        cfg.pop(key, None)
        changed = True
    if changed:
        cfg = {k: v for k, v in cfg.items() if v}
        atomic_write(config_path(), json.dumps(cfg, indent=1, ensure_ascii=False) + "\n")
        old_home, new_home = before["home"], setting("home")[0]
        if new_home != old_home and a.fresh:  # an isolated environment, e.g. redoing a task from scratch
            print(f"home 改到 {new_home}：不登记原有任务（--fresh）；原来的任务仍在 {old_home}，"
                  f"用 MYFLOW_HOME={old_home} mf status 查看")
        elif new_home != old_home:  # the task list moves with home; task directories stay where they are
            old = json.loads((old_home / "registry.json").read_text()) if (old_home / "registry.json").is_file() else {}
            moved = [tid for tid in old if tid not in registry()]
            for tid in moved:
                register(tid, Path(old[tid]["dir"]))
            print(f"home 改到 {new_home}：登记了原有的 {len(moved)} 个任务（任务目录不移动）；运行中的任务请先停下再改")
    for key, env in CONFIG_KEYS.items():
        value, source = setting(key)
        print(f"{key:<10} {value}  （{source}；环境变量 {env} 优先）")
    print(f"配置文件：{config_path()}（环境变量 MYFLOW_CONFIG 可指定别的位置）")
    print("tasks_dir 只影响之后 mf new 的任务；单个任务也可以 mf new <id> --dir <目录>；kb 是经验卡目录（cards/ + INDEX.md）")


def cmd_install_skills(a):
    targets = []
    if a.user:
        targets += [Path.home() / ".copilot" / "skills", Path.home() / ".claude" / "skills"]
    if a.project:
        proj = Path(a.project).expanduser().resolve()
        targets.append(proj / ".github" / "skills")
        if (proj / ".claude").is_dir():
            targets.append(proj / ".claude" / "skills")
    targets += [Path(x).expanduser() for x in (a.target or [])]
    if not targets:
        raise MfError("choose --user, --project PATH or --target DIR")
    for tgt in targets:
        tgt.mkdir(parents=True, exist_ok=True)
        for sk in sorted((PKG_ROOT / "skills").iterdir()):
            if not (sk / "SKILL.md").is_file():
                continue
            dst = tgt / sk.name
            if dst.is_symlink() and dst.resolve() == sk.resolve():
                print(f"= {dst}")
                continue
            if dst.exists() or dst.is_symlink():
                print(f"! {dst} exists, skipped")
                continue
            if a.copy:
                shutil.copytree(sk, dst)
            else:
                dst.symlink_to(sk)
            print(f"+ {dst}")
    if a.project:
        excl = Path(git(["rev-parse", "--git-common-dir"], proj)) / "info" / "exclude"
        if not excl.is_absolute():
            excl = proj / excl
        lines = excl.read_text().splitlines() if excl.exists() else []
        add = [f"/.github/skills/{sk.name}" for sk in (PKG_ROOT / "skills").iterdir() if f"/.github/skills/{sk.name}" not in lines]
        if add:
            excl.parent.mkdir(parents=True, exist_ok=True)
            excl.write_text("\n".join(lines + ["# myflow skills (symlinks)"] + add) + "\n")
            print(f"+ {excl}: ignore installed skill links")


def cmd_selftest(a):
    import unittest
    suite = unittest.defaultTestLoader.discover(str(PKG_ROOT / "tests"), pattern="test_*.py")
    res = unittest.TextTestRunner(verbosity=1 if not a.verbose else 2).run(suite)
    return 0 if res.wasSuccessful() else 1


def _ms_dispatch(a):
    from myflow import ms
    return getattr(ms, f"cmd_{a.ms_cmd}")(a)


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    """Only the commands used in practice (user request 11-22). Who uses what:
    you: status, serve, steer, revive, watch, notify ·
    orchestrator: new, set, brief, decide, freeze, ms, await, teachback, doc, report ·
    implementers: lane, try, ab, run, note · setup: config, install-skills, selftest · knowledge: kb"""
    p = argparse.ArgumentParser(prog="mf", description="myflow: visible, verifiable, budgeted kernel optimization")
    p.add_argument("--version", action="version", version=f"myflow {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")

    def cmd(name, fn, help_):
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(func=fn)
        return sp

    # -- you
    s = cmd("status", cmd_status, "overview of all tasks; with a task: roadmap, alerts, lanes; M3 / A7: one milestone / "
                                  "attempt. Also rewrites the task's STATUS.md and dashboard.html and the overview in the "
                                  "myflow home (index.html, STATUS.md); --json only reads")
    s.add_argument("task", nargs="?")
    s.add_argument("item", nargs="?", help="M3 (milestone) or A7 (attempt)")
    s.add_argument("--lane")
    s.add_argument("--json", action="store_true", help="print JSON; writes nothing")

    s = cmd("serve", cmd_serve, "local web dashboard: renders Markdown, approve questions, leave messages")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)

    s = cmd("steer", cmd_steer, "leave a message for the agents (they see it on their next mf call); --stop ends the work")
    s.add_argument("task")
    s.add_argument("text", nargs="+")
    s.add_argument("--lane")
    s.add_argument("--by", default="user", choices=["agent", "user"])
    s.add_argument("--stop", action="store_true", help="no more attempts: the orchestrator closes up and reports")

    # -- orchestrator
    s = cmd("new", cmd_new, "create a task (contract + SPEC.md + event log)")
    s.add_argument("id")
    s.add_argument("--repo", required=True)
    s.add_argument("--title")
    s.add_argument("--goal")
    s.add_argument("--target", type=float)
    s.add_argument("--dir")
    s.add_argument("--parent")
    s.add_argument("--from", dest="from_file", help="task.json template to start from")

    s = cmd("set", cmd_set, "change task.json fields, budgets included (logged; contract keys after freeze need a re-freeze)")
    s.add_argument("task")
    s.add_argument("pairs", nargs="+", metavar="key=value")
    s.add_argument("--why")
    s.add_argument("--by", default="agent", choices=["agent", "user"])

    s = cmd("brief", cmd_brief, "report to the user (<=600 chars); --ask asks a question (gate); --gate KEY: you relayed "
                                "mf's question; --digest: the report is mf digest (+ the text, if any)")
    s.add_argument("task")
    s.add_argument("text", nargs="*")
    s.add_argument("--digest", action="store_true", help="report what mf digest shows (printed for relaying to the user)")
    s.add_argument("--ask", action="store_true")
    s.add_argument("--default", metavar="ANSWER",
                   help="with --ask: the recommended answer (用户 12-21); after ask.default_min minutes (30) without the "
                        "user's answer mf takes it (decide by=timeout), only reversible work goes on")
    s.add_argument("--gate", action="append", metavar="KEY", help="a pending question opened by mf that you just asked the user")
    s.add_argument("--lane")

    s = cmd("decide", cmd_decide, "record the user's answer (--gate KEY|auto), a default under delegation, or a delegation")
    s.add_argument("task")
    s.add_argument("text", nargs="+", help="the decision; with --delegate: the user's exact words")
    s.add_argument("--gate")
    s.add_argument("--quote", help="the user's exact words")
    s.add_argument("--by", choices=["agent", "user"])
    s.add_argument("--default", action="store_true", help="decided by the recommended option under the user's delegation")
    s.add_argument("--delegate", type=float, metavar="HOURS",
                   help="the user lets you decide by the defaults for HOURS (text = the user's words); 0 ends it")

    s = cmd("freeze", cmd_freeze, "freeze the baseline: waits until the whole machine is idle, then base commit, "
                                  "protected-file hashes, the first golden (tests.golden), baseline metrics + noise")
    s.add_argument("task")
    s.add_argument("--repeats", type=int, default=None)
    s.add_argument("--base")
    s.add_argument("--gpu", type=int)
    s.add_argument("--timeout", type=int)
    s.add_argument("--add-cases", action="store_true",
                   help="incremental (用户 12-21): the new base runs the last freeze's code and commands.fingerprint "
                        "works; old cases with an unchanged path fingerprint keep their frozen values, only the new or "
                        "changed cases are timed (MF_CASES); refused otherwise")

    from myflow.ms import TYPES as MS_TYPES
    ms = cmd("ms", _ms_dispatch, "milestones: plan → prep → review → close (commit + tag + push); bootstrap · push · drop · revoke")
    msub = ms.add_subparsers(dest="ms_cmd", required=True)

    def ms_cmd(name, help_):
        return msub.add_parser(name, help=help_, description=help_)

    s = ms_cmd("plan", "plan card (≤10 lines); --ask asks the user (only needed off the pushed promise)")
    s.add_argument("task")
    s.add_argument("id", help="M1, M2, M5a ...")
    s.add_argument("--title")
    s.add_argument("--type", choices=MS_TYPES)
    s.add_argument("--goal", action="append", help="SPEC goal it serves (repeatable)")
    s.add_argument("--accept", help="acceptance criteria")
    s.add_argument("--expect", type=float, help="expected speedup vs the previous milestone, e.g. 1.10")
    s.add_argument("--basis", help="why we expect it: ceiling / ATT / Amdahl ...")
    s.add_argument("--ceiling", type=float, help="upper-bound speedup estimate vs the frozen base (with --basis)")
    s.add_argument("--scope", help="modules / files it will touch (shown on the plan card)")
    s.add_argument("--hours", type=float, help="estimated effort")
    s.add_argument("--tentative", action="store_true")
    s.add_argument("--why", help="why this differs from what the last push promised")
    s.add_argument("--final", action="store_true",
                   help="the task's last milestone: one independent review (the others: the implementer's card); 用户 "
                        "12-21 R1: a small task's — its only milestone, no approach card touching new-kernel, no --docs — "
                        "gets the implementer's card too")
    s.add_argument("--independent-review", action="store_true",
                   help="with --final: one independent review sub-agent even when the task is small (用户 12-21 R1)")
    s.add_argument("--docs", action="store_true",
                   help="with --final: the task has a new kernel, pipeline or dispatch structure, so the review also "
                        "writes the entry document and kernels.md (用户 12-20)")
    s.add_argument("--over-limit", metavar="QUOTE",
                   help="the user's words allowing a milestone beyond milestone.max_count (recorded)")
    s.add_argument("--ask", action="store_true")
    s.add_argument("--default", metavar="ANSWER",
                   help="with --ask: the recommended answer, taken after ask.default_min minutes without the user's")
    s = ms_cmd("bootstrap", "new operator: a worktree to build the functional milestones before the freeze")
    s.add_argument("task")
    s.add_argument("--from", dest="start")
    s = ms_cmd("prep", "pick the candidate, measure what is missing, integration worktree, review prompt")
    s.add_argument("task")
    s.add_argument("id")
    s.add_argument("--lane")
    s.add_argument("--attempt", type=int)
    s.add_argument("--bootstrap", action="store_true", help="candidate = the bootstrap worktree (functional milestones)")
    s.add_argument("--size-why", help="reason to exceed milestone.max_lines (shown on the card)")
    s.add_argument("--regress-why", help="reason to accept cases that got slower than the previous milestone")
    s.add_argument("--verify-why", help="user-approved reason to use the latest of disagreeing repeated measurements")
    s.add_argument("--golden-why", help="why golden rows whose error grew beyond tests.golden_growth are acceptable "
                                        "(goes on the card)")
    s.add_argument("--pairs", type=int, help="rounds of the acceptance measurement (ABBA pairs or three-arm rounds); "
                                             "default verify.pairs, maint milestones verify.pairs_maint, and a three-arm "
                                             "run times every case 2 rounds first and only the unclear ones up to that; "
                                             "--pairs N: every case N rounds")
    s.add_argument("--gpu", type=int)
    s.add_argument("--timeout", type=int)
    s = ms_cmd("review", "record the closing review (the implementer's self-check before the last milestone): missing "
                         "tests and the card; at the --final --docs milestone also the entry document (coverage table) "
                         "and kernels.md; never code")
    s.add_argument("task")
    s.add_argument("id")
    s.add_argument("--session", required=True, help="the session / name of who wrote the card (review sub-agent, or "
                                                      "the implementer before the last milestone)")
    s.add_argument("--card", help="milestone card file (default: milestones/<M>/card.md)")
    s.add_argument("--tests-why", help="why changing or deleting existing tests/bench keeps the test principle "
                                       "(required then; goes into the commit message)")
    s.add_argument("--independent", action="store_true",
                   help="用户 12-21 R1: an independent review sub-agent records it (needed when prep chose the "
                        "implementer's card for a small task and the conditions changed after it)")
    s.add_argument("-m", "--summary", default="", help="one-line conclusion of the review")
    s = ms_cmd("close", "final commit (code = accepted candidate), correctness on it, tag, push")
    s.add_argument("task")
    s.add_argument("id")
    s.add_argument("--next", action="append", required=True,
                   help="planned milestone id(s), first = committed; or done|report|stop|await-user")
    s.add_argument("--why", help="why the plan changed vs the last promise")
    s = ms_cmd("push", "push closed milestones again (after a question was answered or a failure)")
    s.add_argument("task")
    s = ms_cmd("drop", "abandon a planned or closing milestone")
    s.add_argument("task")
    s.add_argument("id")
    s.add_argument("reason", nargs="+")
    s = ms_cmd("revoke", "take back the latest closed milestone; the same id can be planned again")
    s.add_argument("task")
    s.add_argument("id")
    s.add_argument("--why", required=True, help="why it is taken back (shown on the dashboard)")
    s.add_argument("--discard", action="store_true", help="reset the bootstrap worktree even if it has uncommitted changes")

    s = cmd("digest", cmd_digest, "at most 5 lines since the last report (mf brief without --lane) or pushed digest: "
                                  "self-test changes, approach cards, rules broken, regressions, milestones, questions")
    s.add_argument("task")
    s.add_argument("--since-h", type=float, help="from this many hours ago instead")

    s = cmd("await", cmd_await, "block (in the background) until something needs the orchestrator, or --max-min passes")
    s.add_argument("task")
    s.add_argument("--max-min", type=float, default=180, help="return anyway after this many minutes")
    s.add_argument("--poll-s", type=float, default=60, help="seconds between checks")

    from myflow import docgen, notify, revive, teachback
    revive.add_parser(cmd)
    notify.add_parser(cmd)
    teachback.add_parser(cmd)
    docgen.add_parser(cmd)

    s = cmd("report", cmd_report, "REPORT.md + final.patch from verified records, with an audit of every number; --done ends")
    s.add_argument("task")
    s.add_argument("--lane")
    s.add_argument("--done", action="store_true", help="mark the task done (after the user agreed)")

    # -- implementers (lanes, bootstrap)
    lane = cmd("lane", lambda a: a.lane_func(a), "lanes: parallel implementation lines, one git worktree each")
    lsub = lane.add_subparsers(dest="lane_cmd", required=True)

    def lane_cmd(name, help_, fn):
        sp = lsub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(lane_func=fn)
        return sp

    s = lane_cmd("new", "worktree + branch + brief for a new lane (default start: the latest milestone)", cmd_lane_new)
    s.add_argument("task")
    s.add_argument("lane")
    s.add_argument("--direction", required=True)
    s.add_argument("--from", dest="start", help="base | <lane> (its best) | M<k> | <commit>")
    s.add_argument("--merge", help="integration: L1,L2@7 (best or given attempt of each lane)")
    s.add_argument("--tests", help="why this lane may change the tests of protected test files (expectations its "
                                   "change alters, e.g. literal dispatch paths; never what the bench runs)")
    s.add_argument("--probe", action="store_true", help="measurement lane, never merged (e.g. the cost of removing an "
                                                       "optimization): exempt from stall detection and the best self-test")
    s.add_argument("--over-limit", metavar="REASON",
                   help="why one more lane may be active beyond lanes.max_active (recorded)")
    s = lane_cmd("approach", "the lane's approach card (≤15 lines, templates/APPROACH.md) before it changes code; a "
                             "later card replaces it; touching a category of lanes.approach_gate (access, layout, comm, "
                             "api) makes the lane's mf try wait for the user (gate approach:<lane>)", cmd_lane_approach)
    s.add_argument("task")
    s.add_argument("lane")
    s.add_argument("--file", required=True, help="the card (Markdown, ≤15 non-empty lines; the first line is its title; "
                                                 "参考, 瓶颈类型, 上限, 做法 and 怎么验证 lines required)")
    s.add_argument("--touches", metavar="CATEGORIES",
                   help="required: what it touches, comma-separated: access (access width / mode), layout, comm "
                        "(communication), api (external interface), new-kernel, numerics (determinism / numerics); "
                        "none = nothing of these (用户 12-21)")
    s.add_argument("--new-kernel", action="store_true", help="alias of --touches new-kernel (only notified since 12-21)")
    s = lane_cmd("set", "set lane status (at the end: done / abandoned / blocked with the reason)", cmd_lane_set)
    s.add_argument("task")
    s.add_argument("lane")
    s.add_argument("--status", required=True, choices=["active", "paused", "done", "abandoned", "blocked"])
    s.add_argument("--reason", nargs="+")
    s.add_argument("--probe", action="store_true", help="mark the lane as a measurement lane (see lane new --probe)")

    s = cmd("try", cmd_try, "snapshot the lane worktree, run the frozen correctness + bench, record the attempt")
    s.add_argument("task")
    s.add_argument("--lane", required=True)
    s.add_argument("--idea", required=True)
    s.add_argument("--note")
    s.add_argument("--quick", action="store_true", help="use commands.bench_quick (not counted toward best)")
    s.add_argument("--cases", help="用户 12-21 (K2): a quick test: the frozen bench times only these cases (a,b; MF_CASES, "
                                   "no fingerprint skipping); kind cases, not counted toward best nor the stall count, "
                                   "never an acceptance number; each case against the lane's start")
    s.add_argument("--no-bench", action="store_true", help="correctness only")
    s.add_argument("--extra", action="store_true", help="also run commands.verify_extra (the other coverage tests) after "
                                                       "correctness, e.g. once before handing the lane in")
    s.add_argument("--golden-why", help="why rows whose error grew beyond tests.golden_growth are acceptable (recorded)")
    s.add_argument("--force", action="store_true", help="override budget guard (logged and shown to the user)")
    s.add_argument("--timeout", type=int)

    s = cmd("ab", cmd_ab, "quick A/B (用户 12-21): snapshot the lane's change as mf try does, put it and --ref (default: "
                          "the lane's start) in two clean worktrees and run the task's in-process A/B script "
                          "(commands.ab) on GPUs leased as for the bench; per case the median paired ratio, its IQR "
                          "and 快 / 持平 / 慢. Progress only: not an attempt, never an acceptance number")
    s.add_argument("task")
    s.add_argument("--lane", required=True)
    s.add_argument("--idea", required=True, help="what changed and what you expect (recorded)")
    s.add_argument("--ref", help="the reference: a commit or M<k> (default: the lane's start)")
    s.add_argument("--cases", help="a,b,... (MF_CASES; default: the cases whose path fingerprint differs between the "
                                   "two, or every frozen case without commands.fingerprint)")
    s.add_argument("--rounds", type=int, default=AB_ROUNDS, help=f"rounds per case (MF_AB_ROUNDS, default {AB_ROUNDS})")
    s.add_argument("--timeout", type=int)

    s = cmd("run", cmd_run, "run any command logged into the task, with a GPU lease (profiling: --machine-exclusive)")
    s.add_argument("task")
    s.add_argument("--lane")
    s.add_argument("--gpu", help="auto | none | N")
    s.add_argument("--exclusive", action="store_true")
    s.add_argument("--machine-exclusive", action="store_true", help="for PMC etc. that perturb every GPU")
    s.add_argument("--timeout", type=int)
    s.add_argument("--title")
    s.add_argument("--tail", type=int, default=20)
    s.add_argument("cmd", nargs="*", help="the command, after --")

    s = cmd("note", cmd_note, "write it down: what you are doing (default), --kind finding|deadend|..., --ack N for a message")
    s.add_argument("task")
    s.add_argument("title", nargs="+")
    s.add_argument("--lane")
    s.add_argument("--kind", default="ping",
                   choices=["ping", "finding", "deadend", "lesson", "survey", "plan", "summary", "info", "att", "ref"],
                   help="ping (default) = what I am doing now; finding / deadend / survey / plan / summary / lesson = "
                        "progress; att = ATT against the expectation (预期 …；实测 …；均衡 …；差距去向 …；结论：接受 / 继续), ref = "
                        "the differences from the reference (用户 12-21: activity only, shown with the lane)")
    s.add_argument("--file")
    s.add_argument("--ack", type=int, metavar="N", help="the user's message #N was handled like this")

    # -- knowledge, setup
    s = cmd("kb", cmd_kb, "knowledge cards: search WORDS | new NAME --kind K | check (lint + index)")
    s.add_argument("action", choices=["search", "new", "check"])
    s.add_argument("args", nargs="*")
    s.add_argument("--kind", default="technique")

    s = cmd("config", cmd_config, "show / set data locations: home (registry, overview), tasks_dir (new tasks), lock_dir, "
                                    "kb (experience cards)")
    s.add_argument("items", nargs="*", metavar="key=value")
    s.add_argument("--unset", action="append", metavar="key")
    s.add_argument("--fresh", action="store_true", help="a new home starts empty: earlier tasks are not registered there")

    s = cmd("install-skills", cmd_install_skills, "symlink myflow skills into agent skill folders")
    s.add_argument("--user", action="store_true", help="~/.copilot/skills and ~/.claude/skills")
    s.add_argument("--project", help="<repo>/.github/skills (+ .claude/skills if present)")
    s.add_argument("--target", action="append")
    s.add_argument("--copy", action="store_true")

    s = cmd("selftest", cmd_selftest, "run myflow's own tests (CPU only)")
    s.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv=None) -> int:
    install_signal_handlers()
    argv = list(sys.argv[1:] if argv is None else argv)
    tail = None
    if argv and argv[0] == "run" and "--" in argv:  # `mf run <task> [opts] -- <cmd...>`: options stay options
        i = argv.index("--")
        argv, tail = argv[:i], argv[i + 1:]
    parser = build_parser()
    if argv and argv[0] == "brief":  # text is optional with --digest; nargs="*" alone would drop it after an option
        args, extra = parser.parse_known_args(argv)
        bad = [x for x in extra if x.startswith("-")]
        if bad:
            parser.error(f"unrecognized arguments: {' '.join(bad)}")
        args.text = list(args.text or []) + extra
    else:
        args = parser.parse_args(argv)
    if tail is not None:
        args.cmd = tail
    if getattr(args, "cmd", None) == "freeze" and args.repeats is None:
        args.repeats = int(State(task_dir_of(args.task)).task["freeze"].get("repeats", 1))
    if getattr(args, "task", None) and args.func not in (cmd_await, cmd_decide) and \
            not (args.func is cmd_status and args.json):
        try:  # 用户 12-21 (A1): what is due is recorded first (mf await does it in its loop; --json only reads)
            for x in asks.apply_due(task_dir_of(args.task)):
                print(f"[mf] {asks.notice(x['gate'], x['min'], x['default'])}", file=sys.stderr)
        except MfError:
            pass
        except Exception as e:  # never in the way of the command itself
            print(f"[mf] ⚠ 检查默认答案失败（{e!r}），照常执行", file=sys.stderr)
    try:
        return args.func(args) or 0
    except BrokenPipeError:  # e.g. `mf status | head`
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 0
    except MfRefused as e:
        print(f"[mf] REFUSED: {e}", file=sys.stderr)
        if getattr(args, "task", None):
            try:
                _after(task_dir_of(args.task), getattr(args, "lane", None))
            except MfError:
                pass
        return 3
    except MfError as e:
        print(f"[mf] error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
