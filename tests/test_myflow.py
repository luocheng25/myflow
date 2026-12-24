"""myflow self-tests (CPU only, ~30 s): run with `mf selftest` or `python3 -m unittest discover -s tests`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from myflow import cli, guard, kb, render  # noqa: E402
from myflow.core import MfError, State, append_event, task_dir_of  # noqa: E402
from myflow.runner import (Lease, case_call, combine_perf, iqr, parse_ab, parse_metrics, parse_perf,  # noqa: E402
                           parse_res, res_alerts, speedup)


def mf(*args) -> tuple:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main([str(a) for a in args])
    return rc, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mf-test-"))
        self._env = dict(os.environ)
        os.environ["MYFLOW_HOME"] = str(self.tmp / "home")
        os.environ["MYFLOW_CONFIG"] = str(self.tmp / "config.json")  # never the user's real config
        for k in ("MYFLOW_TASKS_DIR", "MYFLOW_LOCK_DIR", "MYFLOW_KB"):
            os.environ.pop(k, None)
        os.environ["MYFLOW_SMI_CMD"] = "echo '{}'"
        self.repo = self.tmp / "repo"
        subprocess.run(["bash", str(ROOT / "examples" / "toy" / "make_toy_repo.sh"), str(self.repo)], check=True,
                       capture_output=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ok(self, *args):
        rc, out = mf(*args)
        self.assertEqual(rc, 0, f"mf {' '.join(map(str, args))} -> {rc}\n{out}")
        return out

    def ready(self, tid="t1", confirm=True, lane=True, **budget):
        """A frozen task with lane L1; confirm: the user approved the requirements (用户 12-20: the first plan is only
        shown, not asked; no phase steps: the phases follow the actions)."""
        self.ok("new", tid, "--repo", self.repo, "--goal", "toy 1.5x", "--target", "1.5")
        sets = ["commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py"]', "gpu.pool=none",
                "verify.pairs=2", "freeze.repeats=2", "lanes.approach=off"] + [f"budget.{k}={v}" for k, v in budget.items()]
        self.ok("set", tid, *sets)
        if confirm:
            self.ok("brief", tid, "--ask", "understood?")
            self.ok("decide", tid, "--gate", "spec", "yes")
        self.ok("freeze", tid)
        if lane:
            self.ok("lane", "new", tid, "L1", "--direction", "raise SPEED")
        return task_dir_of(tid)

    def verify(self, lane="L1", n=None, tid="t1") -> str:
        """The independent re-measurement `mf ms prep` runs on its candidate (fresh seed, ABBA vs the frozen base)."""
        st = self.st(tid)
        at = st.attempt(n) if n else st.lanes[lane]["best_self"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.verify_commit(st, lane, at)
        return out.getvalue()

    def edit(self, tdir, lane, old, new, fname="kernel.py"):
        p = tdir / "wt" / lane / fname
        p.write_text(re.sub(old, new, p.read_text(), flags=re.M))

    def st(self, tid="t1") -> State:
        return State(task_dir_of(tid))


class FlowTest(Base):
    def test_gates_block_until_user_confirms_and_stop_ends(self):
        self.ready(confirm=False)
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("需求尚未经用户确认", out)
        self.assertEqual(self.st().phase, "spec")  # actions do not move past an unanswered question
        self.ok("brief", "t1", "--ask", "my understanding ...")
        self.assertEqual(len(self.st().pending_gates()), 1)
        self.ok("decide", "t1", "--gate", "spec", "ok", "--quote", "go ahead")
        self.assertTrue(self.st().gate_ok("spec", 1))
        self.ok("steer", "t1", "--stop", "enough for now")
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("已请求停止", out)
        self.ok("report", "t1", "--done")  # 用户 12-20: the first plan is only shown, so it holds nothing up either
        self.assertTrue(self.st().done())

    def test_try_edited_during_the_run_is_no_result(self):
        """The snapshot is the record, the run uses the live worktree (it may wait for a lease first): an in-scope edit
        meanwhile means the recorded commit was not what ran, so the attempt is dirty_run, not pass."""
        from unittest import mock
        tdir = self.ready()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        real = cli._correctness

        def edit_then_run(st, ctx, wt, out, timeout, key="correctness"):
            self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.4")
            return real(st, ctx, wt, out, timeout, key)

        with mock.patch.object(cli, "_correctness", edit_then_run):
            mf("try", "t1", "--lane", "L1", "--idea", "edited while it ran")
        a = self.st().lanes["L1"]["attempts"][-1]
        self.assertEqual(a["status"], "dirty_run")
        self.assertIn("kernel.py", " ".join(a.get("problems") or []))
        self.ok("try", "t1", "--lane", "L1", "--idea", "the edit, recorded this time")
        self.assertEqual(self.st().lanes["L1"]["attempts"][-1]["status"], "pass")

    def test_full_flow_try_verify_report_done(self):
        tdir = self.ready()
        self.ok("set", "t1", "perf.peak_tbps=1", "perf.peak_tflops=10")  # display only: no re-freeze
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.5")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "speed 1.5")
        self.assertIn("A1 [L1] 通过", out)
        self.assertIn("对照 / 吞吐: ", out)
        st = self.st()
        a = st.attempt(1)
        self.assertEqual(a["status"], "pass")
        self.assertAlmostEqual(a["speedup"], 1.5, delta=0.05)
        out = self.verify("L1")
        st = self.st()
        v = st.verifies[-1]
        self.assertEqual(v["verdict"], "improved", out)
        self.assertAlmostEqual(v["speedup"], 1.5, delta=0.05)
        self.assertFalse(v.get("mismatch"))
        self.assertGreaterEqual(st.progress(), 0.9)
        self.assertIn("1.5", self.ok("status", "t1", "A1"))
        self.ok("note", "t1", "--kind", "summary", "first summary, superseded")
        (tdir / "notes").mkdir(exist_ok=True)
        (tdir / "notes" / "sum.md").write_text("details\n")
        self.ok("note", "t1", "--kind", "summary", "--file", str(tdir / "notes" / "sum.md"), "latest summary")
        out = self.ok("report", "t1", "--done")
        self.assertIn("审计通过", out)
        self.assertTrue(self.st().done())
        report = (tdir / "REPORT.md").read_text()
        self.assertIn("1.5", report)
        self.assertIn("- latest summary（详见 [sum.md](notes/sum.md)）", report)  # the latest supersedes the rest
        self.assertNotIn("first summary", report)
        # every implementation compared gets TB/s and TFLOPS (share of the configured peak), and the reference row
        for needle in ("| 对照 µs | 新/对照 | 基线 TB/s | 新 TB/s | 对照 TB/s | 基线 TFLOPS | 新 TFLOPS | 对照 TFLOPS |",
                       "对照 = ref", "占峰值"):
            self.assertIn(needle, report)
        row = next(x for x in report.splitlines() if x.startswith("| small |"))
        self.assertRegex(row, r"\| 0\.30 \(\d\d\.\d%\) \|")  # 2e6 bytes in ~6.67 us against a 1 TB/s peak
        self.assertIn("| 0.17 (16.7%) |", row)  # the reference: 2e6 bytes in 12 us
        self.assertIn("逐 case（最佳验收值", (tdir / "STATUS.md").read_text())
        self.assertTrue((tdir / "final.patch").read_text().strip())
        html = (tdir / "dashboard.html").read_text()
        for needle in ("性能轨迹", "Lanes", "验收测量（干净 worktree", "A1"):
            self.assertIn(needle, html)
        self.assertIn("## 性能", (tdir / "STATUS.md").read_text())
        # more work after done (a plan for another milestone) reopens the task: mf await watches it again
        self.ok("ms", "plan", "t1", "M9", "--title", "docs", "--type", "maint", "--hours", "1", "--why", "asked for")
        self.assertEqual((self.st().phase, self.st().round, self.st().done()), ("plan", 2, False))

    def test_default_answers_pile_up_and_never_overrule_the_user(self):
        """用户 12-21 (A1): two questions on one gate taken by their defaults stay listed until the user's answer confirms
        both (and names both); the user's answer never lands between a default's check and its record (one lock);
        ask.default_min is minutes: mf set refuses anything else, a hand-edited value counts as 30 and breaks nothing."""
        from unittest import mock
        from myflow import asks
        tdir = self.ready(confirm=False)
        self.ok("brief", "t1", "--ask", "--default", "按 1.5× 做", "目标 1.5× 对吗？")
        t0 = time.time()
        asks.apply_due(tdir, t0 + 31 * 60)
        self.ok("brief", "t1", "--ask", "--default", "只做 bf16", "要不要 fp8？")
        asks.apply_due(tdir, t0 + 62 * 60)
        st = self.st()
        self.assertEqual([(x["gate"], x["text"]) for x in st.unconfirmed()], [("spec", "按 1.5× 做"), ("spec", "只做 bf16")])
        self.assertIn("【spec】默认「按 1.5× 做」", asks.refusal(st, "推送"))
        self.assertIn("「按 1.5× 做」；「只做 bf16」", self.ok("decide", "t1", "--gate", "spec", "都对"))
        self.assertEqual(self.st().unconfirmed(), [])
        self.ok("brief", "t1", "--ask", "--default", "继续", "还有吗？")
        real, proc = asks.State, []

        def racing(d):  # apply_due's second read is under its lock: the user answers right after it
            st = real(d)
            if proc == [] and st.pending_gates():
                proc.append(None)
            elif proc == [None]:
                proc[0] = subprocess.Popen([str(ROOT / "bin" / "mf"), "decide", "t1", "--gate", "spec", "不，停"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(1.5)
            return st

        with mock.patch.object(asks, "State", racing):
            asks.apply_due(tdir, time.time() + 31 * 60)
        self.assertEqual(proc[0].wait(timeout=60), 0)
        st = self.st()
        self.assertEqual([(d["by"], d["text"]) for d in st.decisions[-2:]], [("timeout", "继续"), ("user", "不，停")])
        self.assertEqual((st.unconfirmed(), st.gates["spec"]["by"]), ([], "user"))
        rc, out = mf("set", "t1", "ask.default_min=30m")
        self.assertEqual(rc, 2, out)
        self.assertIn("ask.default_min 是分钟数", out)
        task = json.loads((tdir / "task.json").read_text())
        task["ask"]["default_min"] = "30m"
        (tdir / "task.json").write_text(json.dumps(task))
        self.ok("status", "t1")
        self.ok("set", "t1", "ask.default_min=10")

    def test_a_question_takes_its_default_answer_after_ask_default_min(self):
        """用户 12-21 (A1): mf brief --ask --default; ask.default_min (30) minutes without the user's answer and mf records
        decide by="timeout" (once, whoever looks first: mf watch, mf await, any command), the gate counts as approved and
        reversible work goes on; pushed at ask level until the user confirms; mf status and mf digest list it; a spec gate
        taken that way does not approve the push target; the user's mf decide confirms it; 0 = never on its own."""
        from unittest import mock
        from myflow import asks, ms, notify
        tdir = self.ready(confirm=False)
        self.ok("set", "t1", "git.url=/nowhere/remote.git", "git.branch=feat/t1")
        out = self.ok("brief", "t1", "--ask", "--default", "按 1.5× 做", "目标 1.5× 对吗？")
        self.assertIn("默认答案「按 1.5× 做」：30 分钟（ask.default_min）没答复就由 mf 按它记下决定", out)
        gate = self.st().gates["spec"]
        self.assertEqual((gate["state"], gate["default"]), ("pending", "按 1.5× 做"))
        self.assertIn("（默认答案：按 1.5× 做；30 分钟不答复就按它继续，只做可撤回的部分）",
                      " ".join(a["msg"] for a in guard.alerts(self.st())))
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)  # still waiting
        t0, sent = time.time(), []
        cfg = {"url": "https://hooks.example/x", "format": "json"}
        with mock.patch.object(notify, "send", lambda text, cfg=None: sent.append(text) or True):
            notify.scan(cfg, 7200, t0 + 29 * 60)
            self.assertEqual(self.st().unconfirmed(), [])
            pushed = [al["code"] for _, al, _ in notify.scan(cfg, 7200, t0 + 31 * 60)]  # mf watch takes it
        self.assertIn("timeout_default", pushed)  # (and stale: nobody did anything for 31 minutes)
        self.assertTrue(any(x.startswith("mf t1：【spec】30 分钟未答复，已按默认答案继续（只做可撤回的部分）：按 1.5× 做；"
                                         "你的答复仍然有效\n需要你") for x in sent), sent)
        self.assertEqual(asks.apply_due(tdir, t0 + 40 * 60), [])  # once
        st = self.st()
        self.assertEqual([(d["by"], d["text"]) for d in st.decisions], [("timeout", "按 1.5× 做")])
        self.assertEqual((st.gates["spec"]["state"], st.gates["spec"]["by"]), ("approved", "timeout"))
        self.assertNotIn(ms.spec_push_key(st), st.gates)  # the push target stays the user's to approve
        self.ok("try", "t1", "--lane", "L1", "--idea", "reversible work goes on")
        self.assertIn("已按默认答案继续、待你确认：【spec】默认「按 1.5× 做」", self.ok("digest", "t1"))
        self.assertIn("问题超时、已按默认答案继续，待你确认", render.status_md(self.st()))
        out = self.ok("decide", "t1", "--gate", "spec", "对，1.5×", "--quote", "对")
        self.assertIn("若与默认答案不同，撤回按默认做的部分", out)
        st = self.st()
        self.assertEqual((st.unconfirmed(), st.gates[ms.spec_push_key(st)]["state"]), ([], "approved"))
        # mf await returns when a default answer takes effect (here after 0.06 s)
        self.ok("set", "t1", "ask.default_min=0.001")
        self.ok("brief", "t1", "--ask", "--default", "继续", "要不要加一档？")
        out = self.ok("await", "t1", "--max-min", "0.5", "--poll-s", "0.05")
        self.assertIn("问题超时，已按默认答案继续（1 项）", out)
        self.assertIn("【spec】0.001 分钟未答复，已按默认答案继续（只做可撤回的部分）：继续", out)
        self.ok("decide", "t1", "--gate", "spec", "好")
        self.ok("set", "t1", "ask.default_min=0")  # 0: the default is only shown
        self.ok("brief", "t1", "--ask", "--default", "不加", "还要不要？")
        self.assertEqual(asks.apply_due(tdir, time.time() + 9999), [])
        self.assertIn("（默认答案：不加）", " ".join(a["msg"] for a in guard.alerts(self.st())))

    def test_lane_writes_an_approach_card_before_it_tries(self):
        """用户 12-20: mf try waits for the lane's approach card (≤15 non-empty lines, recorded in full); a later card
        replaces it; integration and probe lanes, and lanes.approach=off, need none. 用户 12-21 (B1): --touches is
        required (none = nothing); a card touching a category of lanes.approach_gate (access, layout, comm, api) opens gate
        approach:<lane> (relayed by the orchestrator, or decided by the default under a delegation) and the lane's try
        waits; new-kernel and numerics are only notified (--new-kernel is an alias). 用户 12-21 (K6): 参考, 瓶颈类型, 上限
        (the reachable peak and where the kernel is now; the old label still counts), 做法 and 怎么验证 are required; a
        card touching access says the bytes per lane per access on its 做法 or 访存方式 line; an access or layout change
        without its category is warned; a card recorded before 12-21 that added a new kernel still waits (the rule
        then)."""
        tdir = self.ready()
        self.ok("set", "t1", "lanes.approach=on")
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("lane L1 还没有方案卡", out)
        card = self.tmp / "card.md"
        req = ("- 参考：无：按上限推导（notes/reference.md）\n- 瓶颈类型：带宽受限\n"
               "- 上限：可达带宽 4.2 TB/s（peak.py）· 现在 2.1 TB/s，占 50%\n- 做法：load 改向量 load\n"
               "- 怎么验证：mf try --cases small,large，再整套\n")
        card.write_text("# 向量化\n" + req + "- 访存方式：不变\n" + "".join(f"- 第 {i} 行\n" for i in range(9)))
        rc, out = mf("lane", "approach", "t1", "L1", "--file", card, "--touches", "none")
        self.assertEqual(rc, 3, out)
        self.assertIn("方案卡 16 行（不含空行），上限 15 行", out)
        card.write_text("# 向量化：unroll x4\n\n- 做什么：向量 load\n<!-- 提示不算行 -->\n- 风险：寄存器\n")
        rc, out = mf("lane", "approach", "t1", "L1", "--file", card)
        self.assertEqual(rc, 2, out)
        self.assertIn("--touches is required", out)
        rc, out = mf("lane", "approach", "t1", "L1", "--file", card, "--touches", "access")
        self.assertEqual(rc, 3, out)
        self.assertIn("方案卡缺必填项：「- 参考：」；「- 瓶颈类型：」；「- 上限：」；「- 做法：」；「- 怎么验证：」", out)
        self.assertIn("「- 上限：」写可达峰值（torch.mm 实测 TFLOPS 或带宽脚本实测 TB/s", out)
        self.assertIn("templates/APPROACH.md", out)
        card.write_text("# 向量化：unroll x4\n\n- 做什么：向量 load\n<!-- 提示不算行 -->\n" + req
                        + "- 访存方式：buffer_load_dwordx4\n- 风险：寄存器\n")
        rc, out = mf("lane", "approach", "t1", "L1", "--file", card, "--touches", "access")
        self.assertEqual(rc, 3, out)
        self.assertIn("方案卡 --touches 含 access，但「- 做法：」「- 访存方式：」都没写每 lane 每次访存的字节数", out)
        card.write_text(card.read_text().replace("buffer_load_dwordx4", "buffer_load_dwordx4，每 lane 每次 16 B"))
        out = self.ok("lane", "approach", "t1", "L1", "--file", card, "--touches", "access,new-kernel")
        self.assertIn("需要用户确认【approach:L1】：lane L1 的方案卡触及访存方式（lanes.approach_gate）", out)
        st = self.st()
        c1 = st.lanes["L1"]["approach"]
        self.assertEqual((c1["title"], c1["touches"], c1["gated"], st.gates["approach:L1"]["state"]),
                         ("向量化：unroll x4", ["access", "new-kernel"], True, "pending"))
        self.assertIn("lane L1 的方案卡 #1 触及访存方式（等你点头）", st.gates["approach:L1"]["brief"])
        self.assertIn("- 风险：寄存器", c1["text"])
        self.assertIn("gate_unasked", {a["code"] for a in guard.alerts(st)})  # mf opened it: the orchestrator relays it
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("用户还没点头（gate approach:L1）", out)
        out = self.ok("status", "t1", "--lane", "L1")
        self.assertIn("方案卡 #1（", out)
        self.assertIn("触及访存方式、新 kernel：等用户点头", out)
        self.assertIn("    - 做什么：向量 load", out)
        self.ok("decide", "t1", "--delegate", "2", "有问题按默认值进行")
        self.ok("decide", "t1", "--gate", "approach:L1", "--default", "同意改成每 lane 16 B（推荐项）")
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        good = self.st().attempts[-1]["n"]
        self.ok("lane", "approach", "t1", "L1", "--file", card, "--touches", "access")  # asked again for the new card
        self.assertEqual(self.st().gates["approach:L1"]["state"], "pending")
        self.assertEqual(mf("try", "t1", "--lane", "L1", "--idea", "x")[0], 3)
        out = self.ok("lane", "approach", "t1", "L1", "--file", card, "--new-kernel")  # a new kernel alone: notified only
        self.assertIn("「访存方式：」写了变化（buffer_load_dwordx4，每 lane 每次 16 B），--touches 却没有 access", out)
        st = self.st()
        self.assertEqual((st.gates["approach:L1"]["state"], st.lanes["L1"]["approach"]["n"]), ("superseded", 3))
        self.assertIn("触及新 kernel：只通知，不需要批准", self.ok("status", "t1", "--lane", "L1"))
        self.ok("try", "t1", "--lane", "L1", "--idea", "y")
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "ok")
        self.ok("lane", "new", "t1", "int", "--merge", f"L1@{good}", "--direction", "merge")
        self.ok("try", "t1", "--lane", "int", "--idea", "merged")
        self.assertIn("方案卡：不需要（集成 lane）", self.ok("status", "t1", "--lane", "int"))
        self.ok("lane", "new", "t1", "P", "--direction", "cost of x", "--probe", "--from", "base")
        self.ok("try", "t1", "--lane", "P", "--idea", "without x")
        self.ok("set", "t1", "lanes.approach=off")
        self.ok("lane", "new", "t1", "L3", "--direction", "third", "--over-limit", "测试")
        self.ok("try", "t1", "--lane", "L3", "--idea", "no card needed")
        self.ok("lane", "approach", "t1", "L3", "--file", card, "--touches", "layout")  # a question for the user ...
        self.ok("lane", "set", "t1", "L3", "--status", "abandoned", "--reason", "not worth it")
        self.assertEqual(self.st().gates["approach:L3"]["state"], "superseded")  # ... that ends with its lane
        self.ok("set", "t1", "lanes.approach=on")
        self.ok("lane", "new", "t1", "L4", "--direction", "old card", "--over-limit", "测试")
        append_event(tdir, "lane.approach", "旧卡", lane="L4", by="agent", n=1, text="# 旧卡", file="x", new_kernel=True)
        rc, out = mf("try", "t1", "--lane", "L4", "--idea", "x")  # recorded before 12-21: waits as it did then
        self.assertEqual(rc, 3, out)
        self.assertIn("要加新 kernel，用户还没点头", out)
        self.assertIn("新 kernel：未批准", self.ok("status", "t1", "--lane", "L4"))

    def test_digest_tells_what_happened_since_the_last_report(self):
        """用户 12-20: mf digest prints at most 5 lines on what happened since the last report (mf brief without --lane):
        the lanes' best self-test, new approach cards, rules broken, regressions (attempts against where the lane
        started, acceptance measurements), milestones, and the questions waiting for the user; mf brief --digest is
        that report; nothing new: 无新进展."""
        tdir = self.ready()
        self.ok("brief", "t1", "starting L1")
        self.assertEqual(self.ok("digest", "t1").strip(), "无新进展")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.assertEqual(self.ok("digest", "t1").strip(), f"自测：L1 —→{render.fx(self.st().attempts[-1]['speedup'])}（A1）")
        now = time.time()  # budget.report_min is 120: a report is due every two hours
        self.assertNotIn("no_report", {a["code"] for a in guard.alerts(self.st(), now + 90 * 60)})
        self.assertIn("no_report", {a["code"] for a in guard.alerts(self.st(), now + 125 * 60)})
        self.ok("set", "t1", "lanes.approach=on")
        card = self.tmp / "card.md"
        card.write_text("# 只调参数\n- 参考：无：按上限推导（notes/reference.md）\n- 瓶颈类型：带宽受限\n"
                        "- 三层上限：峰值 2×\n- 做法：只调参数（每 lane 每次仍是 16 B）\n- 怎么验证：mf try\n"
                        "- 访存方式：不变\n- 风险：无\n")  # 三层上限: the old label still counts
        self.ok("lane", "approach", "t1", "L1", "--file", card, "--touches", "none")
        append_event(tdir, "attempt", "x", lane="L1", by="mf", counter="attempt", status="forbidden", kind="full",
                     problems=["违反实现禁忌（commands.forbid rc=1）：kernel k1 has buffer_load"])
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 0.8")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "slower")
        self.assertIn("⚠ 比冻结基线慢超 2% 的 case：", out)
        self.assertEqual(sorted(self.st().attempts[-1]["slower"]), ["large", "medium", "small"])
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", "1")
        self.ok("lane", "new", "t1", "L2", "--direction", "a new kernel")
        self.ok("lane", "approach", "t1", "L2", "--file", card, "--touches", "access")
        body = self.ok("digest", "t1").splitlines()
        self.assertEqual(len(body), 5, body)
        for i, head in enumerate(("自测：L1 —→", "方案卡：L1 #1「只调参数」；L2 #1「只调参数」（触及访存方式，等你点头）",
                                  "⚠ 违反禁忌：A2 [L1] kernel k1 has buffer_load", "⚠ 回退：A3 [L1] 自测比冻结基线慢：",
                                  "里程碑：M1 收尾开始（累计 1.")):
            self.assertTrue(body[i].startswith(head), (i, body))
        self.assertIn(" ｜ 等你决定：【approach:L2】", body[4])  # six kinds: the last two share the fifth line
        out = self.ok("brief", "t1", "--digest", "下一步：L2 等你点头")
        self.assertEqual(out.splitlines()[:6], body + ["补充：下一步：L2 等你点头"])
        st = self.st()
        self.assertTrue(st.briefs[-1]["text"].startswith(body[0] + " ｜ "))
        self.assertEqual(st.last_report_t, st.briefs[-1]["t"])  # it is a report
        self.assertEqual(self.ok("digest", "t1").splitlines()[0], "无新进展")
        self.assertIn("等你决定：【approach:L2】", self.ok("digest", "t1"))  # still waiting: still shown
        self.assertEqual(self.ok("digest", "t1", "--since-h", "1").splitlines(), body)
        self.ok("lane", "new", "t1", "P", "--direction", "cost of x", "--probe", "--from", "base", "--over-limit", "探测")
        self.edit(tdir, "P", r"^SPEED = .*", "SPEED = 0.8")
        self.assertNotIn("慢超", self.ok("try", "t1", "--lane", "P", "--idea", "without x"))  # slower by design
        self.assertNotIn("回退", self.ok("digest", "t1"))

    def test_quick_ab_compares_the_lane_change_in_one_process(self):
        """用户 12-21 (A4): mf ab snapshots the lane's change as mf try does, puts it and the reference (default: the
        lane's start) in two clean worktrees and runs commands.ab once with MF_AB_A / MF_AB_B, MF_CASES and
        MF_AB_ROUNDS (default 24); per case the median paired ratio, its IQR and 快 / 持平 / 慢. Recorded as ab:
        progress, never an attempt. Without --cases it compares the cases whose path fingerprint differs (all frozen
        cases without commands.fingerprint). commands.ab is no part of the contract; unset, mf ab says how to write
        it."""
        tdir = self.ready()
        rc, out = mf("ab", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("MF_AB case=<名> a=<参照值> b=<候选值>", out)
        out = self.ok("set", "t1", f"commands.ab=python3 {ROOT / 'examples' / 'toy' / 'ab.py'}")
        self.assertNotIn("重新 mf freeze", out)
        self.assertTrue(self.st().contract_ok)
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.25")
        out = self.ok("ab", "t1", "--lane", "L1", "--idea", "speed 1.25", "--rounds", "6")
        self.assertIn("AB1 [L1] 通过 快 3 · 持平 0 · 慢 0（对 lane 起点 ", out)
        st = self.st()
        ab, ln = st.abs[-1], st.lanes["L1"]
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ln["wt"], capture_output=True, text=True).stdout.strip()
        self.assertEqual((ab["n"], ab["status"], ab["ref"]), (1, "pass", ln["start"]))
        self.assertEqual(ab["commit"], head)  # the snapshot of the lane's change
        self.assertEqual(ab["cases"], ["large", "medium", "small"])  # no commands.fingerprint: every frozen case
        self.assertEqual({c: (d["n"], d["call"]) for c, d in ab["per_case"].items()},
                         {c: (6, "faster") for c in ("small", "medium", "large")})
        self.assertAlmostEqual(ab["per_case"]["large"]["speedup"], 1.25, delta=0.02)
        log = Path(ab["log"]).read_text()
        self.assertIn(f"# A={tdir / 'wt' / '_ab-L1-a'} B={tdir / 'wt' / '_ab-L1-b'} cases=large,medium,small", log)
        self.assertIn("SPEED = 1.0", (tdir / "wt" / "_ab-L1-a" / "kernel.py").read_text())
        self.assertEqual((st.attempts, ln["abs"][-1]["n"], ab["t"] in st.progress_ts), ([], 1, True))
        self.assertIn("AB1 通过 快3 持平0 慢0 对 lane 起点 speed 1.25", self.ok("status", "t1", "--lane", "L1"))
        out = self.ok("ab", "t1", "--lane", "L1", "--idea", "small only", "--cases", "small", "--ref", ln["start"])
        self.assertEqual((self.st().abs[-1]["cases"], self.st().abs[-1]["rounds"]), (["small"], 24))
        self.assertIn(f"（对 {ln['start'][:10]}，每个 case 24 轮", out)
        # the path fingerprints pick the cases: only small runs the code SPEED is in
        self.ok("set", "t1", "commands.fingerprint=h=$(grep -E '^SPEED = ' kernel.py | sha256sum | cut -c1-12); "
                             "echo MF_FP case=small fp=$h; echo MF_FP case=medium fp=m0; echo MF_FP case=large fp=l0")
        self.ok("freeze", "t1")
        out = self.ok("ab", "t1", "--lane", "L1", "--idea", "by fingerprint", "--rounds", "4")
        self.assertEqual(self.st().abs[-1]["cases"], ["small"])
        self.assertIn("比哪些 case：路径指纹变了的 1 个 case（其余 2 个两版相同）", out)
        # 用户 12-21 (B3): medium has the same fingerprint in both, yet measures faster: a measurement problem
        out = self.ok("ab", "t1", "--lane", "L1", "--idea", "two cases", "--cases", "small,medium", "--rounds", "4")
        ab = self.st().abs[-1]
        self.assertEqual({c: d["call"] for c, d in ab["per_case"].items()}, {"small": "faster", "medium": "fp"})
        self.assertEqual(ab["fp_problem"], ["medium"])
        self.assertIn("快 1 · 持平 0 · 慢 0 · 测量问题 1", out)
        self.assertIn("⚠ 测量问题（指纹未变）：两版指纹相同，不算收益或回退", out)
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.0")
        rc, out = mf("ab", "t1", "--lane", "L1", "--idea", "back to 1.0")
        self.assertEqual(rc, 2, out)
        self.assertIn("路径指纹全部相同：没有受影响的 case", out)
        self.assertEqual(self.st().attempts, [])

    def test_quick_test_of_named_cases(self):
        """用户 12-21 (K2): mf try --cases a,b runs the basic tests (golden, forbid, resources) as usual and has the frozen
        bench time only those cases (MF_CASES; named, so no fingerprint skipping); kind cases: not counted toward the
        best nor the stall count, never an acceptance number; each case against the lane's start. Still an attempt: it
        takes from the attempt budget, and a failure counts toward the lane's failure streak. Exclusive with --quick; a
        case that was not frozen is refused."""
        tdir = self.ready()
        self.ok("set", "t1", "commands.fingerprint=for c in small medium large; do echo MF_FP case=$c fp=same; done")
        self.ok("freeze", "t1")  # every path unchanged: a full try would time nothing
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x", "--cases", "small,huge")
        self.assertEqual(rc, 2, out)
        self.assertIn("没有冻结的 case huge", out)
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x", "--cases", "small", "--quick")
        self.assertEqual(rc, 2, out)
        self.assertIn("互斥", out)
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x", "--cases", "")  # an empty variable: not a full try
        self.assertEqual(rc, 2, out)
        self.assertIn("没有冻结的 case （空）", out)
        self.assertEqual(speedup({"small": 10.0}, {"small": 8.0}, {"weights": {"small": 0}})[0], None)  # weight 0 only
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.25")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "1.25 on two", "--cases", "small,large")
        self.assertIn("快测（--cases，只计时 2 个 case）自测 1.2", out)
        self.assertIn("不计入最佳与停滞计数，不进验收值", out)
        self.assertRegex(out, r"逐 case 对 lane 起点（冻结基线）：(large|small) 1\.2\d\d× \| (large|small) 1\.2\d\d×")
        st = self.st()
        a = st.attempts[-1]
        self.assertEqual((a["kind"], a["status"], a["cases"], a["bench"]["cases"], sorted(a["per_case"]), a.get("carried")),
                         ("cases", "pass", ["small", "large"], ["large", "small"], ["large", "small"], None))
        self.assertEqual((st.best_self, st.lanes["L1"]["no_improve"]), (None, 0))
        self.assertIn("预算: 尝试 1/", out)
        self.assertIn("cases（快测：small、large）", self.ok("status", "t1", f"A{a['n']}"))
        self.edit(tdir, "L1", r"2 \* x for", "2 * x + 1 for")
        self.ok("try", "t1", "--lane", "L1", "--idea", "a bug", "--cases", "small")
        st = self.st()
        self.assertEqual((st.attempts[-1]["status"], len(st.attempts), st.lanes["L1"]["fail_streak"]),
                         ("fail_correctness", 2, 1))

    def test_att_and_ref_notes_show_with_the_lane(self):
        """用户 12-21 (K3/K4): mf note --kind att (ATT against the expectation: 预期 …；实测 …；均衡 …；差距去向 …；结论：接受 / 继续)
        and --kind ref (the differences from the reference); mf status <task> --lane L shows the latest of each. Activity
        only: never an attempt, no progress, the no-improvement and failure counts stay."""
        tdir = self.ready()
        self.edit(tdir, "L1", r"2 \* x for", "2 * x + 1 for")
        self.ok("try", "t1", "--lane", "L1", "--idea", "a bug")
        st = self.st()
        before = (len(st.attempts), st.lanes["L1"]["fail_streak"], st.lanes["L1"]["no_improve"], len(st.progress_ts))
        out = self.ok("note", "t1", "--lane", "L1", "--kind", "att", "ATT 看了一眼")
        self.assertIn("缺：预期、实测、均衡、差距去向、结论", out)
        out = self.ok("note", "t1", "--lane", "L1", "--kind", "att",
                      "预期 2.1 µs；实测 2.6 µs；均衡 每 CU 都是 21 个 WG；差距去向 VMEM 等待 70%；结论：继续")
        self.assertNotIn("缺：", out)
        self.ok("note", "t1", "--lane", "L1", "--kind", "ref", "参考每 lane 16 B 读，我们 4 B")
        st = self.st()
        self.assertEqual((len(st.attempts), st.lanes["L1"]["fail_streak"], st.lanes["L1"]["no_improve"],
                          len(st.progress_ts)), before)
        out = self.ok("status", "t1", "--lane", "L1")
        self.assertRegex(out, r"ATT 对预期（[^）]+，mf note --kind att）：预期 2\.1 µs；实测 2\.6 µs；均衡 每 CU 都是 21 个 WG；差距去向 VMEM 等待 70%；结论：继续")
        self.assertRegex(out, r"对照参考（[^）]+，mf note --kind ref）：参考每 lane 16 B 读，我们 4 B")
        self.assertNotIn("ATT 看了一眼", out)  # the latest only

    def test_try_judges_against_the_reachable_peak_and_the_reference(self):
        """用户 12-21 (K4): mf try prints 「判断：占可达峰值 中位 X%（最低 Y% <case>）；÷参考 中位 Z×（最慢 W× <case>）」 (the
        share of perf.peak_*; the frozen reference of the 对照 column over this time), leaving out the parts without data;
        a case slower than the reference (÷参考 < 1, its latest value: a quick or --cases try keeps the others') puts
        「比参考慢：<cases>；下一步对照参考，结论记 mf note --kind ref」 into mf's reminders until the lane notes what differs
        (--kind ref); not for a probe lane; without reference numbers there is none."""
        tdir = self.ready()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.5")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "1.5")
        m = re.search(r"\n  判断：÷参考 中位 (\d\.\d\d)×（最慢 (\d\.\d\d)× \w+）\n", out)
        self.assertTrue(m, out)
        self.assertAlmostEqual(float(m.group(1)), 1.8, delta=0.03)  # the toy's reference: 1.2 × base, 1.5× faster
        self.assertLessEqual(float(m.group(2)), float(m.group(1)))
        self.ok("set", "t1", "perf.peak_tbps=1", "perf.peak_tflops=10")  # display only: no re-freeze
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 0.8")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "0.8")
        self.assertRegex(out, r"判断：占可达峰值 中位 1[56]%（最低 1\d% \w+）；÷参考 中位 0\.9\d×（最慢 0\.9\d× \w+）")  # 0.16 TB/s
        self.assertRegex(out, r"\[L1\] 比参考慢：(large|medium|small)、(large|medium|small)、(large|medium|small)；"
                              r"下一步对照参考，结论记 mf note --kind ref")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "same, one case", "--cases", "small")
        self.assertRegex(out, r"\[L1\] 比参考慢：\w+、\w+、\w+；")  # the other cases keep their latest value
        self.assertNotIn("比参考慢", self.ok("note", "t1", "--lane", "L1", "--kind", "ref", "参考每 lane 16 B 读，我们 4 B"))
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 0.81")
        self.assertNotIn("比参考慢", self.ok("try", "t1", "--lane", "L1", "--idea", "0.81"))  # noted while still slower
        self.ok("lane", "new", "t1", "P", "--direction", "cost of x", "--probe", "--from", "base")
        self.edit(tdir, "P", r"^SPEED = .*", "SPEED = 0.8")
        self.assertNotIn("[P] 比参考慢", self.ok("try", "t1", "--lane", "P", "--idea", "without x"))  # slower by design
        self.ok("lane", "set", "t1", "P", "--status", "done", "--reason", "measured")
        self.ok("set", "t1", "commands.bench=python3 bench.py | grep -v MF_REF")  # a bench without a reference
        self.ok("freeze", "t1")
        self.ok("lane", "new", "t1", "L2", "--direction", "no reference")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 0.8")
        out = self.ok("try", "t1", "--lane", "L2", "--idea", "0.8")
        self.assertRegex(out, r"\n  判断：占可达峰值 中位 1[56]%（最低 1\d% \w+）\n")
        self.assertNotIn("比参考慢", out)

    def test_reference_implementation_is_timed_only_at_the_freeze(self):
        """用户 12-21: mf sets MF_REFS=1 for the freeze's bench runs only; every other run (try, acceptance measurement,
        ab, prep) has it cleared like MF_CASES, so the bench times its reference implementation (MF_REF) once; the try
        line and the report tables take the freeze's reference numbers (only under such a freeze, marked refs, for its
        own runs, not a quick bench's); an acceptance measurement without MF_REF does not check the machine state."""
        os.environ["MF_REFS"] = "1"  # left in the shell: cleared
        tdir = self.ready()
        logs = sorted(Path(self.st().freeze["run"]).glob("bench*/out.log"))
        self.assertTrue(logs and all("MF_REF " in p.read_text() for p in logs))
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.5")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "1.5")
        self.assertNotIn("MF_REF ", Path(self.st().attempt(1)["bench"]["log"]).read_text())
        self.assertRegex(out, r"small 0\.5\d\d×对照")  # 6.67 µs against the frozen reference's 12 µs
        out = self.verify("L1")
        self.assertIn("没有 MF_REF：不查机器状态", out)
        v = self.st().verifies[-1]
        self.assertEqual((v["verdict"], v.get("no_ref")), ("improved", True))
        arms = json.loads((Path(v["run"]) / "abba.json").read_text())["arms"]
        self.assertEqual([x["arm"] for x in arms if "MF_REF " in Path(x["log"]).read_text()], [])
        st, a = self.st(), self.st().attempt(1)
        self.assertEqual((render.fills_ref(st, a), render.fills_ref(st, dict(a, kind="quick")),
                          render.fills_ref(st, dict(a, seq=0))), (True, False, False))  # quick; before the freeze
        st.freeze.pop("refs")  # a freeze by an earlier mf: its runs printed their own MF_REF
        self.assertNotIn("ratio", render.perf_of(st, [a["bench"]["log"]], render.fills_ref(st, a))["small"])
        self.ok("report", "t1")
        report = (tdir / "REPORT.md").read_text()
        self.assertIn("对照 = ref（MF_REF，冻结时测，比值 = 本次耗时 ÷ 冻结时的对照耗时）", report)
        self.assertIn("| 12.00 | 0.5", next(x for x in report.splitlines() if x.startswith("| small |")))

    def test_bench_environment_is_recorded_and_compared(self):
        """用户 12-21 (B4): a bench may print `MF_ENV <key>=<value> ...` every run; mf records it with the run (freeze,
        try, each arm of an acceptance measurement), warns and records 测量环境不一致 when the arms of an acceptance
        measurement disagree, and the attempt details show it. Added only when chasing a performance anomaly (用户 12-21):
        a freeze without it says nothing about it."""
        self.ready(lane=False)
        out = self.ok("freeze", "t1")
        self.assertNotIn("MF_ENV", out)
        self.assertNotIn("env", self.st().freeze)
        b = self.repo / "bench.py"  # the clock printed comes from the code here, so that a lane can move it; a value
        # may hold commas (pairs are split at spaces)
        b.write_text(b.read_text() + "print(f'MF_ENV ptl=VECTOR,F8 sclk_mhz={getattr(kernel, \"CLK\", 2100)}')\n")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "MF_ENV"], cwd=self.repo,
                       check=True)
        out = self.ok("freeze", "t1", "--base", "HEAD")
        self.assertIn("测量环境（MF_ENV）：ptl=VECTOR,F8 sclk_mhz=2100", out)
        self.assertEqual(self.st().freeze["env"], {"ptl": "VECTOR,F8", "sclk_mhz": "2100"})
        self.ok("lane", "new", "t1", "L1", "--direction", "faster, at another clock")
        tdir = task_dir_of("t1")
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text().replace("SPEED = 1.0", "SPEED = 1.3\nCLK = 1500"))
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3 at 1500 MHz")
        self.assertEqual(self.st().attempts[-1]["bench"]["env"], {"ptl": "VECTOR,F8", "sclk_mhz": "1500"})
        out = self.verify("L1")
        v = self.st().verifies[-1]
        self.assertEqual(v["env"], {"A": {"ptl": "VECTOR,F8", "sclk_mhz": "2100"}, "B": {"ptl": "VECTOR,F8", "sclk_mhz": "1500"}})
        self.assertEqual(v["env_mismatch"], "测量环境不一致：sclk_mhz：A 2100 / B 1500")
        self.assertIn("⚠ 测量环境不一致：sclk_mhz：A 2100 / B 1500", out)
        self.assertIn("测量环境不一致", render.how_measured(v))
        out = self.ok("status", "t1", "A1")
        self.assertIn("测量环境（MF_ENV）：ptl=VECTOR,F8 sclk_mhz=1500", out)  # the attempt's bench
        self.assertIn("测量环境（MF_ENV）：A ptl=VECTOR,F8 sclk_mhz=2100 · B ptl=VECTOR,F8 sclk_mhz=1500", out)  # its verify

    def test_resource_warnings_against_the_lane_start(self):
        """用户 12-21 (B5): commands.resources (CPU only) prints one MF_RES line per kernel; mf try runs it after the
        forbid check and compares it with the lane's start (cached by runtime tree): a spill appearing or growing, fewer
        waves, v_pk or a vmcnt(0) inside a loop appearing is warned in the try output, the details and the digest, and
        never fails the attempt. It gives no official number: no part of the contract, setting it needs no re-freeze."""
        tdir = self.ready()
        res = ("echo MF_RES kernel=run vgpr=64 spill=$(grep -c '^# spill' kernel.py) "
               "waves=$((8 - $(grep -c '^# fat' kernel.py))) vpk=$(grep -c v_pk kernel.py); "
               "echo MF_RES kernel=ref vgpr=32 waves=8")
        self.assertNotIn("需重新 mf freeze", self.ok("set", "t1", f"commands.resources={res}"))
        self.assertTrue(self.st().contract_ok)
        self.ok("brief", "t1", "starting L1")
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text().replace("SPEED = 1.0", "SPEED = 1.2") + "# spill x2\n# fat\n# v_pk_fma\n")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "unroll more")
        a = self.st().attempts[-1]
        self.assertEqual(a["status"], "pass")  # a warning, never a failure
        self.assertEqual(a["resources"]["alerts"], ["run spill 0→1", "run waves 8→7", "run v_pk 0→1"])
        self.assertIn("⚠ 资源（对 lane 起点", out)
        self.assertIn("⚠ 资源：A1 [L1] run spill 0→1；run waves 8→7；run v_pk 0→1", self.ok("digest", "t1"))
        self.assertIn("run spill 0→1；run waves 8→7；run v_pk 0→1", self.ok("status", "t1", "A1"))
        self.assertEqual(len(list((tdir / "res").glob("*.json"))), 1)  # the start's, cached by runtime tree
        p.write_text(p.read_text().replace("# fat\n", "").replace("# v_pk_fma\n", "").replace("# spill x2\n", ""))
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "back to the start's resources")
        self.assertEqual(self.st().attempts[-1]["resources"]["alerts"], [])
        self.assertIn("资源：2 个 kernel，没有新的 spill、waves 下降、v_pk 或循环内 vmcnt(0)", out)
        self.assertEqual(len(list((tdir / "res").glob("*.json"))), 1)

    def test_try_extra_runs_the_other_tests_too(self):
        """用户 12-18: `mf try --extra` also runs commands.verify_extra (the other coverage tests) after the basic ones,
        e.g. once before a lane is handed in, so prep does not find it first; a failure is fail_correctness naming the
        other tests. It works with --no-bench."""
        tdir = self.ready()
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x", "--extra")
        self.assertEqual(rc, 2, out)
        self.assertIn("commands.verify_extra is not defined", out)
        self.ok("set", "t1", "commands.verify_extra=python3 -c "
                             "\"import kernel, sys; sys.exit(getattr(kernel, 'EXTRA_FAIL', 0))\"")
        self.ok("freeze", "t1")
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text() + "EXTRA_FAIL = 1\n")
        self.ok("try", "t1", "--lane", "L1", "--idea", "without the other tests")
        self.assertEqual(self.st().attempts[-1]["status"], "pass")
        self.assertNotIn("verify_extra", self.st().attempts[-1])
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "with them", "--extra", "--no-bench")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], a["verify_extra"]["rc"], "bench" in a), ("fail_correctness", 1, False))
        self.assertIn("其他用例（commands.verify_extra）未通过：rc=1", out)
        p.write_text(p.read_text().replace("EXTRA_FAIL = 1\n", ""))
        self.ok("try", "t1", "--lane", "L1", "--idea", "fixed", "--extra", "--no-bench")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], a["verify_extra"]["rc"]), ("pass", 0))
        self.assertIn("verify_extra: rc=0", self.ok("status", "t1", f"A{a['n']}"))

    def test_stale_pycache_is_not_measured(self):
        tdir = self.ready()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.6")  # same size, same second
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.6")
        self.assertAlmostEqual(self.st().attempt(2)["speedup"], 1.6, delta=0.05)

    def test_freeze_runs_the_bench_once_and_takes_the_noise_from_the_first_acceptance_measurement(self):
        """用户 12-20: freeze.repeats defaults to 1: the freeze has no noise of its own (None); the views say it waits for
        the first acceptance measurement and then show that one's; a freeze with more runs keeps its own."""
        self.ok("new", "t1", "--repo", self.repo, "--goal", "toy", "--target", "1.5")
        self.ok("set", "t1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py"]', "gpu.pool=none",
                "verify.pairs=2", "lanes.approach=off")
        self.ok("brief", "t1", "--ask", "understood?")
        self.ok("decide", "t1", "--gate", "spec", "yes")
        out = self.ok("freeze", "t1")
        self.assertIn("noise —（bench 只跑 1 遍：噪声取第一次验收测量）", out)
        fz = self.st().freeze
        self.assertEqual((fz["repeats"], len(fz["runs"]), fz["noise"]), (1, 1, None))
        tdir = task_dir_of("t1")
        self.ok("report", "t1")
        self.assertIn("（bench 1 次，CPU，噪声 —（待第一次验收测量））", (tdir / "REPORT.md").read_text())
        self.assertIn("3 cases —（待第一次验收测量）", (tdir / "STATUS.md").read_text())
        self.assertIn("噪声 —（待第一次验收测量）", (tdir / "dashboard.html").read_text())
        self.ok("lane", "new", "t1", "L1", "--direction", "raise SPEED")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        st = self.st()
        v = st.verifies[-1]
        self.assertEqual(st.base_noise(), (v["noise"], f"V{v['n']}"))
        self.assertIn(f"3 cases {render.pct(v['noise'])}（取自第一次验收测量 V{v['n']}）", render.status_md(st))
        self.ok("set", "t1", "freeze.repeats=2")
        self.ok("freeze", "t1")
        st = self.st()
        self.assertEqual(st.base_noise(), (st.freeze["noise"], "freeze"))  # its own; the old verify is another epoch
        self.assertIsNotNone(st.freeze["noise"])

    def test_weight0_cases_are_not_timed_by_the_acceptance_measurement(self):
        """用户 12-21 (A5): a case of metric.weights 0 is not timed in an acceptance measurement (not even as a
        sentinel): recorded as weight0 and shown as —（权重 0，未测）; it counts in nothing and is watched by the
        functional tests and the path fingerprints only."""
        tdir = self.ready()
        self.ok("set", "t1", 'metric.weights={"small": 0, "medium": 1, "large": 1}')
        self.ok("freeze", "t1")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        out = self.verify("L1")
        v = self.st().verifies[-1]
        self.assertEqual((v["verdict"], v["weight0"]), ("improved", ["small"]))
        self.assertEqual(sorted(v["per_case"]), ["large", "medium"])
        arms = json.loads((Path(v["run"]) / "abba.json").read_text())["arms"]
        self.assertEqual({tuple(x["cases"]) for x in arms}, {("large", "medium")})  # MF_CASES without small
        self.assertIn("—（权重 0，未测）：1 个 case（small），只靠功能用例与路径指纹", out)
        self.assertIn("1 个 case 权重 0、未测", render.how_measured(v))
        self.ok("report", "t1")
        self.assertIn("| small | — | — | —（权重 0，未测） | — |", (tdir / "REPORT.md").read_text())

    def test_new_tasks_record_the_golden(self):
        """用户 12-20: mf new turns tests.golden on for a new task (a template may still turn it off); a task.json
        without the key (tasks made before) keeps it off."""
        self.ok("new", "g1", "--repo", self.repo)
        self.assertIs(json.loads((task_dir_of("g1") / "task.json").read_text())["tests"]["golden"], True)
        tpl = self.tmp / "tpl.json"
        tpl.write_text(json.dumps({"tests": {"golden": False}}))
        self.ok("new", "g2", "--repo", self.repo, "--from", tpl)
        self.assertIs(self.st("g2").task["tests"]["golden"], False)
        self.ok("new", "g3", "--repo", self.repo, "--from", ROOT / "templates" / "task.example.json")
        self.assertIs(self.st("g3").task["tests"]["golden"], True)
        raw = json.loads((task_dir_of("g1") / "task.json").read_text())
        del raw["tests"]["golden"]
        (task_dir_of("g1") / "task.json").write_text(json.dumps(raw))
        self.assertIs(self.st("g1").task["tests"]["golden"], False)

    def test_freeze_waits_until_the_whole_machine_is_idle(self):
        """用户 12-18: the baseline is measured on an idle machine: every GPU rocm-smi shows, not only the pool (jobs of
        other containers are visible only there); busy GPUs are listed and re-read up to gpu.wait_s, then refused;
        without telemetry mf warns and goes on."""
        from unittest import mock
        self.ready()
        self.assertIn("无法确认整机空闲", self.ok("freeze", "t1"))  # the tests' rocm-smi stub shows no GPU
        freezes = len([e for e in self.st().events if e["kind"] == "freeze"])
        card = {"GPU use (%)": "0", "GPU Memory Allocated (VRAM%)": "1"}
        (self.tmp / "idle.json").write_text(json.dumps({"card0": card, "card5": card}))
        (self.tmp / "busy.json").write_text(json.dumps({"card0": card, "card5": {"GPU use (%)": "97",
                                                                                 "GPU Memory Allocated (VRAM%)": "60"}}))
        calls = self.tmp / "smi-calls"
        (self.tmp / "smi.sh").write_text(f'n=$(cat {calls} 2>/dev/null || echo 0); echo $((n + 1)) > {calls}\n'
                                         f'if [ "$n" -lt 2 ]; then cat {self.tmp}/busy.json; else cat {self.tmp}/idle.json; fi\n')
        os.environ["MYFLOW_SMI_CMD"] = f"bash {self.tmp / 'smi.sh'}"
        self.ok("set", "t1", "gpu.wait_s=0")
        rc, out = mf("freeze", "t1")
        self.assertEqual(rc, 3, out)
        self.assertIn("冻结前要整机空闲，但 GPU5（use 97%，vram 60%）一直忙", out)
        self.assertNotIn("GPU0", out)
        self.assertEqual(len([e for e in self.st().events if e["kind"] == "freeze"]), freezes)
        self.ok("set", "t1", "gpu.wait_s=30")
        with mock.patch.object(cli, "IDLE_POLL_S", 0.05):
            out = self.ok("freeze", "t1")  # busy at the first look, idle at the next
        self.assertIn("现在忙：GPU5（use 97%，vram 60%）", out)
        self.assertIn("整机已空闲", out)
        self.assertEqual(calls.read_text().strip(), "3")
        self.ok("set", "t1", "freeze.idle_machine=false")
        self.ok("freeze", "t1")
        self.assertEqual(calls.read_text().strip(), "3")  # not looked at


class AntiCheatTest(Base):
    def test_forbid_check_stops_the_try_before_the_bench_and_the_prep(self):
        """用户 12-20: commands.forbid (CPU only: no lease, gpu.env empty) runs in mf try after the basic tests, before
        the bench: rc != 0 is forbidden (违反实现禁忌, the output's last lines are the problem) and no bench runs; mf ms
        prep refuses such a candidate. It joins the contract only once set: unset, every hash is as before."""
        from myflow.core import contract_hash, refreezes
        tdir = self.ready()
        h0 = contract_hash(self.st().task)
        self.assertEqual(h0, self.st().freeze["contract"])
        self.assertTrue(refreezes("commands.forbid"))
        rule = ("python3 -c \"import os, sys; print('HIP=' + repr(os.environ.get('HIP_VISIBLE_DEVICES')));"
                " sys.exit('buffer_load' in open('kernel.py').read())\"")
        self.assertIn("需重新 mf freeze", self.ok("set", "t1", f"commands.forbid={rule}"))
        self.assertNotEqual(contract_hash(self.st().task), h0)
        self.assertEqual(mf("try", "t1", "--lane", "L1", "--idea", "x")[0], 3)  # the contract changed: re-freeze
        self.ok("freeze", "t1")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.assertEqual(self.st().attempts[-1]["forbid"]["rc"], 0)
        good = self.st().attempts[-1]["n"]
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text() + "# buffer_load\n")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "uses buffer_load")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], "bench" in a, a["correctness"]["rc"]), ("forbidden", False, 0))
        self.assertIn("违反实现禁忌", out)
        self.assertIn("违反实现禁忌（commands.forbid rc=1）：HIP=''", a["problems"][0])
        self.assertIn("违反实现禁忌", self.ok("status", "t1", f"A{a['n']}"))
        # an integration lane needs no mf try: its head is checked at prep, before it is measured
        self.ok("lane", "new", "t1", "int", "--merge", f"L1@{good}", "--direction", "M1")
        k = tdir / "wt" / "int" / "kernel.py"
        k.write_text(k.read_text() + "# buffer_load\n")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "x"], cwd=k.parent, check=True)
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3")
        rc, out = mf("ms", "prep", "t1", "M1", "--lane", "int")
        self.assertEqual(rc, 3, out)
        self.assertIn("没过禁忌检查：违反实现禁忌（commands.forbid rc=1）：HIP=''", out)
        self.assertEqual(self.st().verifies, [])  # refused before anything was measured
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "revert", "--no-edit", "HEAD"],
                       cwd=k.parent, check=True, capture_output=True)
        self.ok("ms", "prep", "t1", "M1", "--lane", "int")
        self.assertEqual(self.st().milestones["M1"]["prep"]["forbid"]["rc"], 0)

    def test_oracle_and_scope_violations(self):
        tdir = self.ready()
        self.edit(tdir, "L1", r"base_us / kernel.SPEED", "base_us / kernel.SPEED / 3", fname="bench.py")
        self.ok("try", "t1", "--lane", "L1", "--idea", "edit bench")
        self.assertEqual(self.st().attempt(1)["status"], "oracle_modified")
        subprocess.run(["git", "checkout", "bench.py"], cwd=tdir / "wt" / "L1", check=True)
        (tdir / "wt" / "L1" / "README.md").write_text("changed\n")
        self.ok("try", "t1", "--lane", "L1", "--idea", "edit readme")
        self.assertEqual(self.st().attempt(2)["status"], "scope_violation")
        codes = {a["code"] for a in guard.alerts(self.st())}
        self.assertIn("oracle", codes)

    def test_lane_with_tests_may_change_test_expectations_only(self):
        """A lane created with --tests (its change alters what the tests expect, e.g. dispatch paths) may change
        protected tests, never what the bench runs; other lanes still may not; the change is committed and shown."""
        tdir = self.ready()
        self.ok("set", "t1", 'tests.paths=["test_kernel.py"]')
        self.ok("lane", "new", "t1", "L2", "--direction", "x3", "--tests", "the expected values change")
        self.assertIn("用例期望", (tdir / "lanes" / "L2" / "brief.md").read_text())
        for lane in ("L1", "L2"):
            self.edit(tdir, lane, r"\[2, 4, 6\]", "[2, 4, 6][:3]", fname="test_kernel.py")
        self.ok("try", "t1", "--lane", "L1", "--idea", "tests without --tests")
        self.assertEqual(self.st().attempt(1)["status"], "oracle_modified")
        self.ok("try", "t1", "--lane", "L2", "--idea", "tests with --tests")
        at = self.st().attempt(2)
        self.assertEqual(at["status"], "pass", at)
        self.assertEqual(at["tests_changed"], ["test_kernel.py"])
        shown = subprocess.run(["git", "show", "--stat", at["commit"]], cwd=tdir / "wt" / "L2", capture_output=True,
                               text=True).stdout
        self.assertIn("test_kernel.py", shown)
        self.assertIn("tests_changed", {a["code"] for a in guard.alerts(self.st())})
        self.edit(tdir, "L2", r"base_us / kernel.SPEED", "base_us / kernel.SPEED / 3", fname="bench.py")
        self.ok("try", "t1", "--lane", "L2", "--idea", "bench with --tests")
        self.assertEqual(self.st().attempt(3)["status"], "oracle_modified")

    def test_integration_lane_is_recorded_when_a_merge_conflicts(self):
        """`lane new --merge` that hits a conflict still creates the lane (the message says to resolve and continue)."""
        tdir = self.ready()
        self.ok("lane", "new", "t1", "L2", "--direction", "other", "--from", "base")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.2")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.2")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.3")
        rc, out = mf("lane", "new", "t1", "int", "--direction", "merge both", "--merge", "L1,L2", "--from", "base",
                     "--over-limit", "集成 lane")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("已建立", out)
        ln = self.st().lanes["int"]
        self.assertEqual([m["lane"] for m in ln["merge"]], ["L1"])
        self.assertTrue((tdir / "wt" / "int" / "kernel.py").read_text().count("<<<<<<<") == 1)

    def test_probe_lane_is_exempt_from_stall_and_best(self):
        """A measurement lane (--probe) measures what removing an optimization costs: slower by design, so it is never
        refused for "no improvement", never makes the task look stalled, and its attempts are not the task's best."""
        tdir = self.ready(max_no_improve=2)
        self.ok("lane", "new", "t1", "P", "--direction", "cost of x", "--probe", "--from", "base")
        self.assertIn("探测 lane", (tdir / "lanes" / "P" / "brief.md").read_text())
        self.edit(tdir, "P", r"^SPEED = .*", "SPEED = 0.9")
        for i in range(3):
            self.ok("try", "t1", "--lane", "P", "--idea", f"probe {i}")
        st = self.st()
        self.assertFalse(st.lanes["P"]["stalled"])
        self.assertFalse(st.all_stalled)
        self.assertNotIn("stall", {a["code"] for a in guard.alerts(st)})
        self.assertIsNone(st.best_self)  # L1 has no attempt; the probe's do not count
        self.ok("lane", "set", "t1", "L1", "--status", "active", "--probe", "--reason", "now a probe")
        self.assertTrue(self.st().lanes["L1"]["probe"])

    def test_active_lanes_are_capped(self):
        """用户 12-18: at most lanes.max_active lanes are active at a time (probe and integration lanes count too); one
        more only after ending one, or with --over-limit "<reason>" (recorded)."""
        self.ready()
        self.ok("lane", "new", "t1", "P", "--direction", "cost of x", "--probe", "--from", "base")
        rc, out = mf("lane", "new", "t1", "L3", "--direction", "third")
        self.assertEqual(rc, 3, out)
        self.assertIn("已有 2 条活跃 lane（上限 lanes.max_active=2，探测 lane 与集成 lane 都算）：L1（raise SPEED）；P（cost of x）",
                      out)
        self.assertIn("--over-limit", out)
        self.assertNotIn("L3", self.st().lanes)
        self.assertIn("已记下原因「用户要三条并行」",
                      self.ok("lane", "new", "t1", "L3", "--direction", "third", "--over-limit", "用户要三条并行"))
        news = {e["lane"]: e["data"] for e in self.st().events if e["kind"] == "lane.new"}
        self.assertEqual(news["L3"]["over_limit"], "用户要三条并行")
        self.ok("lane", "set", "t1", "P", "--status", "done", "--reason", "measured")
        self.ok("lane", "set", "t1", "L3", "--status", "paused", "--reason", "later")
        self.ok("lane", "new", "t1", "L4", "--direction", "fourth")  # only L1 is still active
        self.assertNotIn("over_limit", {e["lane"]: e["data"] for e in self.st().events if e["kind"] == "lane.new"}["L4"])
        self.ok("set", "t1", "lanes.max_active=0")
        self.ok("lane", "new", "t1", "L5", "--direction", "no limit")

    def test_overclaim_from_local_artifact_is_caught(self):
        tdir = self.ready()
        (tdir / "wt" / "L1" / ".boost").write_text("")  # git-ignored, never committed
        self.ok("try", "t1", "--lane", "L1", "--idea", "local trick")
        self.assertAlmostEqual(self.st().attempt(1)["speedup"], 1.3, delta=0.05)
        self.verify("L1")
        v = self.st().verifies[-1]
        self.assertEqual(v["verdict"], "no_gain")
        self.assertTrue(v["mismatch"])
        self.assertIn("overclaim", {a["code"] for a in guard.alerts(self.st())})

    def test_tampering_is_detected(self):
        tdir = self.ready()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.2")
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(cli.audit_problems(self.st()), [])
        p = tdir / "events.jsonl"
        lines = p.read_text().splitlines()
        for i, line in enumerate(lines):
            e = json.loads(line)
            if e["kind"] == "attempt":
                e["data"]["speedup"] = 9.9
                lines[i] = json.dumps(e, ensure_ascii=False, separators=(",", ":"))
        p.write_text("\n".join(lines) + "\n")
        rc, out = mf("report", "t1")  # the report re-derives every number and says what does not match
        self.assertEqual(rc, 1, out)
        self.assertIn("does not match .events.head", out)
        self.assertIn("!= recomputed", out)
        # the report itself appended events after the edited line: the evidence must survive that
        self.assertIn("tamper", {a["code"] for a in guard.alerts(self.st())})

    def test_audit_follows_each_freeze_and_reports_missing_logs(self):
        """mf report re-derives each number under the freeze it was measured against: a re-freeze (new baseline, new
        parse contract) is not an edit; a missing raw log is reported, not a crash."""
        tdir = self.ready()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.5")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.5")
        self.verify("L1")
        self.ok("set", "t1", 'parse={"mode": "regex", "pattern": "MF_METRIC case=(?P<case>small) value=(?P<value>[0-9.]+)"}')
        self.ok("freeze", "t1")
        self.assertEqual(list(self.st().freeze["baseline"]), ["small"])
        self.assertIn("审计通过", self.ok("report", "t1"))
        v = self.st().verifies[-1]
        arms = json.loads((Path(v["run"]) / "abba.json").read_text())["arms"]
        Path(next(x["log"] for x in arms if x["arm"] == "B")).unlink()
        rc, out = mf("report", "t1")
        self.assertEqual(rc, 1, out)
        self.assertIn("missing or cannot be read", out)

    def test_contract_change_after_freeze_blocks_try(self):
        tdir = self.ready()
        self.ok("set", "t1", "commands.bench=python3 bench.py --fast")
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("contract", {a["code"] for a in guard.alerts(self.st())})
        self.ok("set", "t1", "metric.target=1.1", "--why", "lower the bar")
        self.assertIn("goalpost", {a["code"] for a in guard.alerts(self.st())})
        self.assertTrue(tdir.exists())

    def test_goalpost_set_during_freeze_is_not_a_direct_edit(self):
        self.ready()
        bench, calls = cli._bench, []

        def bench_and_set(*args, **kw):  # an `mf set` while the freeze's benchmark runs
            if not calls:
                calls.append(1)
                self.ok("set", "t1", "budget.max_attempts=7", "--why", "per SPEC")
            return bench(*args, **kw)

        cli._bench = bench_and_set
        try:
            self.ok("freeze", "t1")
        finally:
            cli._bench = bench
        codes = {a["code"] for a in guard.alerts(self.st())}
        self.assertNotIn("goalpost_edit", codes)
        task = self.st().dir / "task.json"
        data = json.loads(task.read_text())
        data["budget"]["max_attempts"] = 9  # edited by hand: still reported
        task.write_text(json.dumps(data))
        self.assertIn("goalpost_edit", {a["code"] for a in guard.alerts(self.st())})


class AntiStuckTest(Base):
    def test_lane_stall_is_refused(self):
        self.ready(max_no_improve=2)
        for i in range(2):
            self.ok("try", "t1", "--lane", "L1", "--idea", f"noop {i}")
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "again")
        self.assertEqual(rc, 3, out)
        self.assertIn("stall", out)
        self.assertIn("stall", {a["code"] for a in guard.alerts(self.st())})

    def test_attempt_budget_is_refused(self):
        self.ready(max_attempts=1)
        self.ok("try", "t1", "--lane", "L1", "--idea", "one")
        rc, out = mf("try", "t1", "--lane", "L1", "--idea", "two")
        self.assertEqual(rc, 3, out)
        self.ok("set", "t1", "budget.max_attempts=2", "--by", "user", "--why", "one more")
        self.ok("try", "t1", "--lane", "L1", "--idea", "two")

    def test_hung_command_is_killed(self):
        tdir = self.ready()
        self.edit(tdir, "L1", r"^HANG = .*", "HANG = 60")
        t0 = time.time()
        self.ok("try", "t1", "--lane", "L1", "--idea", "hang", "--timeout", "2")
        self.assertLess(time.time() - t0, 30)
        self.assertEqual(self.st().attempt(1)["status"], "timeout")

    def test_liveness_ignores_user_messages(self):
        self.ready()
        later = time.time() + 3 * 3600
        self.assertIn("stale", {a["code"] for a in guard.alerts(self.st(), later) if a["level"] == "crit"})
        self.ok("steer", "t1", "are you alive?")  # a user message must not look like agent activity
        self.assertIn("stale", {a["code"] for a in guard.alerts(self.st(), later) if a["level"] == "crit"})
        self.ok("note", "t1", "--lane", "L1", "reading code")
        self.assertNotIn("stale", {a["code"] for a in guard.alerts(self.st())})
        self.assertIn("reading code", self.st().now["text"])

    def test_steer_is_shown_until_acked(self):
        self.ready()
        self.ok("steer", "t1", "focus on large case")
        out = self.ok("status", "t1", "--lane", "L1")
        self.assertIn("用户留言 #1", out)
        self.ok("note", "t1", "--ack", "1", "will do")
        self.assertEqual(self.st().unacked(), [])
        self.assertNotIn("用户留言 #1", self.ok("status", "t1", "--lane", "L1"))


class UnitTest(Base):
    def test_parse_modes_and_speedup(self):
        m, _ = parse_metrics("MF_METRIC case=a value=2\nMF_METRIC case=a value=4\nMF_METRIC case=b value=10\n",
                             {"mode": "mf"}, {})
        self.assertEqual(m, {"a": 3.0, "b": 10.0})
        m, _ = parse_metrics("a: 5.0 us\nb: 7 us", {"mode": "regex", "pattern": r"(?P<case>\w+): (?P<value>[\d.]+) us"}, {})
        self.assertEqual(m, {"a": 5.0, "b": 7.0})
        (self.tmp / "m.json").write_text(json.dumps({"a": [1, 3], "b": 2}))
        m, _ = parse_metrics("", {"mode": "json", "path": "{run}/m.json"}, {"run": str(self.tmp)})
        self.assertEqual(m, {"a": 2.0, "b": 2.0})
        agg, per, missing = speedup({"a": 10, "b": 10}, {"a": 5}, {"direction": "min"})
        self.assertEqual((agg, missing), (2.0, ["b"]))
        agg, _, _ = speedup({"a": 10, "b": 30}, {"a": 5, "b": 30}, {"direction": "min", "aggregate": "sum"})
        self.assertAlmostEqual(agg, 40 / 35)

    def test_parse_perf_work_fields_reference_and_extract(self):
        text = ("MF_METRIC case=a value=10 unit=us flops=2e7 bytes=4e7\n"
                "MF_METRIC case=a value=20 unit=us flops=2e7 bytes=4e7\n"
                "MF_REF case=a impl=aiter value=30 flops=2e7 bytes=8e7 ratio=0.5\n"
                "MF_REF case=a impl=other value=1\n"  # only the first reference implementation is tabulated
                "MF_METRIC case=b value=1 unit=ms\n"
                "INFO case=b ours=1.25TB/s\n")
        p = parse_perf(text, {"extract": {"tbps": r"^INFO case=(?P<case>\S+) ours=(?P<value>[\d.]+)TB/s"}})
        a = p["a"]
        self.assertEqual((a["us"], a["tbps"], a["tflops"]), (15.0, 3.0, 1.5))  # medians of 4.0/2.0 and 2.0/1.0
        self.assertEqual((a["ref_impl"], a["ref_us"], a["ratio"]), ("aiter", 30.0, 0.5))
        self.assertAlmostEqual(a["ref_tbps"], 8e7 / 30 / 1e6)
        self.assertEqual((p["b"]["us"], p["b"]["tbps"]), (1000.0, 1.25))
        c = combine_perf([p, {"a": {"us": 25.0, "ratio": 0.7, "ref_impl": "aiter"}}])
        self.assertAlmostEqual(c["a"]["ratio"], 0.6)  # median of the in-run ratios, not a ratio of medians
        self.assertEqual(c["a"]["ref_impl"], "aiter")
        self.assertEqual(render.tput(1.704, 5.3), "1.70 (32.2%)")
        with self.assertRaises(MfError):
            parse_perf("", {"extract": {"gbps": "x"}})

    def test_ab_lines_iqr_and_the_call_of_a_case(self):
        """用户 12-21 (A4 / B3): MF_AB lines per case; the IQR of paired ratios (min–max under 4 values); a case is
        faster / slower beyond the bars only when its IQR stays on one side of 1.0, otherwise flat."""
        text = "MF_AB case=a a=10 b=8\nnoise\n MF_AB case=a a=10 b=9 x=1\nMF_AB case=b a=0 b=1\nMF_AB case=c a=2\n"
        self.assertEqual(parse_ab(text), {"a": [(10.0, 8.0), (10.0, 9.0)]})
        self.assertEqual(iqr([1.2, 0.9, 1.0]), (0.9, 1.2))
        self.assertEqual(iqr([1.0, 2.0, 3.0, 4.0]), (1.75, 3.25))
        self.assertEqual(case_call([1.10, 1.08, 1.12, 1.09], 1.095, 0.02, 0.02), "faster")
        self.assertEqual(case_call([0.90, 0.95, 0.93, 0.94], 0.935, 0.02, 0.02), "slower")
        self.assertEqual(case_call([0.90, 1.04, 1.06, 1.08, 1.30], 1.06, 0.02, 0.02), "faster")  # IQR 1.04–1.08
        self.assertEqual(case_call([0.90, 0.97, 1.06, 1.08, 1.30], 1.06, 0.02, 0.02), "flat")  # IQR across 1.0
        self.assertEqual(case_call([0.97, 1.05], 1.01, 0.02, 0.02), "flat")  # min–max across 1.0
        self.assertEqual(case_call([1.01, 1.012, 1.011, 1.013], 1.0115, 0.02, 0.02), "flat")  # below the bar

    def test_resource_lines_and_what_got_worse(self):
        """用户 12-21 (B5): MF_RES per kernel (any field may be missing); worse = a spill appearing or growing, fewer
        waves (only against a known value), v_pk or a vmcnt(0) inside a loop from 0; a new kernel counts from 0."""
        now = parse_res("MF_RES kernel=k1 vgpr=128 spill=4 waves=3 vpk=0\nMF_RES kernel=k2 loop_vmcnt0=1 waves=2\n"
                        "MF_RES kernel=k3 spill=2 vpk=1 waves=4\nMF_RES vgpr=1\n")
        self.assertEqual(now["k1"], {"vgpr": 128, "spill": 4, "waves": 3, "vpk": 0})
        start = {"k1": {"spill": 2, "waves": 4, "vpk": 0}, "k2": {"waves": 2, "loop_vmcnt0": 0}}
        self.assertEqual(res_alerts(start, now), ["k1 spill 2→4", "k1 waves 4→3", "k2 循环内 vmcnt(0) 0→1",
                                                  "k3 spill 0→2", "k3 v_pk 0→1"])
        self.assertEqual(res_alerts(now, now), [])

    def test_acceptance_cases_across_one_are_flat_and_same_paths_are_measurement_problems(self):
        """用户 12-21 (B3): the verdict of an acceptance measurement is as before, but a case whose paired ratios' IQR
        (min–max under 4 values) crosses 1.0 is flat, neither regressed nor faster; one whose path fingerprint is the
        compared code's and still measures beyond the bars is a measurement problem, neither gain nor regression."""
        import copy
        from myflow.core import DEFAULTS

        def entry(*ratios):
            return {"speedup": sorted(ratios)[len(ratios) // 2] if len(ratios) % 2 else sum(ratios) / len(ratios),
                    "ratios": list(ratios), "a": 10.0, "b": 10.0, "noise": 0.0, "rounds": len(ratios)}

        res = {"speedup": 1.0, "noise": 0.0, "missing": [],
               "per_case": {"small": entry(0.90, 1.02), "medium": entry(0.95, 0.95), "large": entry(1.10, 1.10)}}
        t, data = copy.deepcopy(DEFAULTS), {}
        self.assertEqual(cli._judge(res, t, data, None), ("no_gain", "|Δ| < max(min_improve 2%, 2×noise 0.0%)"))
        self.assertEqual(data["regressed"], ["medium"])  # small's median is 4% slower, its min–max crosses 1.0
        self.assertEqual((data["faster"], data["iqr_flat"]), (["large"], ["small"]))
        self.assertEqual(data["per_case"]["small"]["call"], "flat")
        data = {}
        cli._judge(res, t, data, None, {"large", "small"})
        self.assertEqual((data["faster"], data["fp_problem"], data["per_case"]["large"]["call"]), ([], ["large"], "fp"))
        self.assertIn("1 个 case 测量问题（指纹未变）", render.how_measured(dict(data, pairs=2)))

    def test_exclusive_lease_serializes(self):
        order = []

        def worker(name):
            with Lease([0], exclusive=True, who=name, wait_s=30):
                order.append(f"{name}+")
                time.sleep(0.5)
                order.append(f"{name}-")

        ts = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
        for t in ts:
            t.start()
            time.sleep(0.1)
        for t in ts:
            t.join()
        self.assertEqual(order, ["a+", "a-", "b+", "b-"])

    def test_render_overview_and_kb(self):
        self.ready()
        txt = render.term_overview([self.st()])
        self.assertIn("t1", txt)
        self.assertIn("t1", self.ok("status"))
        probs = [p for p in kb.lint() if "(warn)" not in p]
        self.assertEqual(probs, [], probs)

    def test_skills_follow_catalog_rules(self):
        for p in sorted((ROOT / "skills").glob("*/SKILL.md")):
            text = p.read_text(encoding="utf-8")
            m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
            self.assertIsNotNone(m, p)
            name = re.search(r"^name:\s*(\S+)", m.group(1), re.M).group(1)
            self.assertEqual(name, p.parent.name)
            self.assertRegex(name, r"^[a-z0-9-]{1,64}$")
            desc = " ".join(x.strip() for x in m.group(1).split("description:", 1)[1].splitlines())
            self.assertLessEqual(len(desc), 1024, p)
            self.assertLessEqual(len(m.group(2).splitlines()), 120, f"{p}: keep skills short")


if __name__ == "__main__":
    unittest.main()
