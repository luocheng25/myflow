"""Milestone self-tests, CPU only: plan -> prep -> review -> close -> push, bootstrap, direction."""

from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from test_myflow import ROOT, Base, mf

from myflow import cli, golden, guard, ms, render
from myflow.core import DEFAULTS, State, append_event, contract_hash, sha16, task_dir_of


def git(*args, cwd=None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def knob_repo(repo) -> None:
    """The toy repo plus LARGE, a knob only the large case feels; the bench (noise 0.1%) prints the MF_CASES it got;
    fp.py prints path fingerprints from the first SPEED line (not a later one) and LARGE."""
    k, b = repo / "kernel.py", repo / "bench.py"
    k.write_text(k.read_text() + "LARGE = 1.0\n")
    b.write_text(b.read_text().replace("base_us / kernel.SPEED", "base_us / kernel.SPEED / (kernel.LARGE if case == "
                                       "'large' else 1)").replace("for case,", "print('# MF_CASES=' + "
                                                                  "os.environ.get('MF_CASES', ''))\nfor case,")
                 .replace("rng.gauss(0, 0.005)", "rng.gauss(0, 0.001)"))
    (repo / "fp.py").write_text(
        "import hashlib, re\nsrc = open('kernel.py').read()\n"
        "h = lambda *n: hashlib.sha256('|'.join(re.search('^%s = .*$' % x, src, re.M).group(0) for x in n).encode())"
        ".hexdigest()[:12]\nprint('MF_FP case=small fp=' + h('SPEED'))\nprint('MF_FP case=medium fp=' + h('SPEED'))\n"
        "print('MF_FP case=large fp=' + h('SPEED', 'LARGE'))\n")
    git("add", "-A", cwd=repo)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "knob + fingerprint tool", cwd=repo)


def entry_doc(repo, path="docs/ENTRY.md", title="t1") -> None:
    """Commit an entry document (the template, as prep would have written it) to the toy repo. 用户 12-20: prep writes
    the skeleton only for the --final --docs milestone; an entry document that exists gets mf's blocks at every one."""
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text((ROOT / "templates" / "ENTRY.md").read_text(encoding="utf-8").replace("{{title}}", title), encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "entry document", cwd=repo)


class MilestoneBase(Base):
    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        entry_doc(self.repo)

    def configure(self, tid="t1", entry="docs/ENTRY.md"):
        self.ok("set", tid, f"doc.entry={entry}", 'tests.paths=["test_kernel.py","tests/**"]',
                f"git.url={self.remote}", "git.branch=feat/t1")

    def review(self, tid, mid, tdir, wt, doc_line="设计说明", entry="docs/ENTRY.md"):
        """The closing review, recorded the way an independent sub-agent would: the card, and the entry document only at
        the milestone planned with --final (用户 12-18)."""
        d = tdir / "milestones" / mid
        if self.st(tid).milestones[mid].get("final"):
            p = wt / entry
            p.write_text(p.read_text() + f"\n{doc_line}\n")
        (d / "card.md").write_text(f"### {mid}\n**What**: raise SPEED\n**Why**: toy\n")
        self.ok("ms", "review", tid, mid, "--session", f"review-{mid}", "--card", d / "card.md", "-m", "doc updated")

    def milestone1(self):
        """M1 = lane L1 at SPEED 1.3, closed and pushed. Returns (tdir, integration worktree, M1 commit)."""
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--basis", "toy",
                "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        wt = tdir / "wt" / "_ms"
        self.review("t1", "M1", tdir, wt)
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        key = next(g["key"] for g in self.st().pending_gates() if g["key"].startswith("push:"))
        self.ok("decide", "t1", "--gate", key, "推吧", "--quote", "推吧")
        self.ok("ms", "push", "t1")
        return tdir, wt, self.st().milestones["M1"]["close"]["commit"]

    def remote_head(self):
        return git("--git-dir", str(self.remote), "rev-parse", "feat/t1")


class MilestoneTest(MilestoneBase):
    def test_milestone_flow_push_and_incremental_acceptance(self):
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--basis", "toy",
                "--goal", "G1", "--ceiling", "2")
        self.assertEqual(self.st().ceiling["value"], 2.0)
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertIn("中间里程碑不派独立复核", out)  # 用户 12-20: the implementer writes the card
        wt = tdir / "wt" / "_ms"
        entry = (wt / "docs" / "ENTRY.md").read_text()
        self.assertIn("由 mf 生成", entry)
        self.assertIn("- M1 ✅ 本提交 · 性能 · speed 1.3", entry)  # one line per milestone: the commit has the details
        rc, out = mf("ms", "review", "t1", "M1", "--session", "w0")
        self.assertEqual(rc, 3, out)  # the card skeleton still has placeholders
        self.assertIn("占位符", out)
        self.review("t1", "M1", tdir, wt)
        rc, out = mf("ms", "close", "t1", "M1", "--next", "M9")
        self.assertEqual(rc, 3, out)
        rc, out = mf("ms", "close", "t1", "M1", "--next", "")
        self.assertEqual(rc, 2, out)
        card = tdir / "milestones" / "M1" / "card.md"
        good = card.read_text()
        card.write_text(good + "9.99x faster!\n")
        rc, out = mf("ms", "close", "t1", "M1", "--next", "M2")
        self.assertEqual(rc, 3, out)  # the pushed card must be the one the writer recorded
        self.assertIn("卡片在复核记录之后被改过", out)
        card.write_text(good)
        out = self.ok("ms", "close", "t1", "M1", "--next", "M2")
        self.assertIn("需要用户确认推送目标", out)
        self.assertIn("mf 不会自己问用户", out)  # mf records the gate; the orchestrator must relay it
        st = self.st()
        m1 = st.milestones["M1"]
        self.assertEqual(m1["status"], "done")
        self.assertFalse(m1["pushed"])
        self.assertIn("unpushed", {d["code"] for d in guard.direction(st) if d["level"] != "ok"})
        key = next(g["key"] for g in st.pending_gates() if g["key"].startswith("push:"))
        self.ok("decide", "t1", "--gate", key, "推吧", "--quote", "推吧")
        self.assertIn("已推送 M1", self.ok("ms", "push", "t1"))
        c1 = m1["close"]["commit"]
        self.assertEqual(self.remote_head(), c1)
        self.assertEqual(git("--git-dir", str(self.remote), "rev-parse", "t1-M1^{commit}"), c1)
        msg = git("log", "-1", "--format=%B", c1, cwd=self.repo)
        for needle in ("[M1] speed 1.3", "Perf: vs frozen base", "runtime-tree=", "Next: M2"):
            self.assertIn(needle, msg)
        self.assertNotIn("Entry document", msg)  # prep's skeleton is not linked as the design document
        doc1 = git("show", f"{c1}:docs/ENTRY.md", cwd=self.repo)
        self.assertNotIn("设计说明", doc1)
        self.assertIn("基线来源（mf 记录）", doc1)  # user rule 11-22: where the baseline numbers come from
        self.assertIn("最近的性能里程碑 M1：相对冻结基线 1.", doc1)  # the conclusion first, the per-case table folded
        self.assertIn("<details><summary>逐 case（3 个，mf 生成）</summary>", doc1)
        for f in ("STATUS.md", "dashboard.html"):
            self.assertIn("路线图", (tdir / f).read_text())

        # a lane named "ms" cannot move the integration branch or get its commits published
        self.ok("lane", "new", "t1", "ms", "--direction", "name clash")
        self.edit(tdir, "ms", r"^SPEED = .*", "SPEED = 9.9")
        self.ok("try", "t1", "--lane", "ms", "--idea", "unaccepted")
        self.ok("ms", "push", "t1")
        self.assertEqual(self.remote_head(), c1)
        self.assertEqual(git("rev-parse", "mf/t1/_ms", cwd=self.repo), c1)

        # the next round builds on M1; docs added by M1 do not count as scope violations
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed", "--over-limit", "L1 与 ms 仍活跃")
        self.assertEqual(self.st().lanes["L2"]["start"], c1)
        self.ok("try", "t1", "--lane", "L2", "--idea", "no-op: inherits M1's gain")
        n_noop = self.st().attempts[-1]["n"]
        self.assertEqual(self.st().attempt(n_noop)["status"], "pass")
        self.verify("L2", n_noop)
        self.assertEqual(self.st().verifies[-1]["verdict"], "improved")  # vs the frozen base it looks like a gain ...
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", n_noop)
        self.assertEqual(rc, 3, out)  # ... but vs M1 it is nothing
        self.assertIn("增量验收未通过", out)
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        n = self.st().attempts[-1]["n"]
        self.verify("L2", n)
        self.ok("set", "t1", 'tests.paths=["**"]', 'doc.paths=["**"]')  # broad globs must stay harmless
        self.ok("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", n)
        inc = self.st().milestones["M2"]["prep"]["inc"]
        self.assertEqual(inc["verdict"], "improved")
        self.assertAlmostEqual(inc["speedup"], 1.6 / 1.3, delta=0.05)

        # the review may only touch documents and protected tests, never runtime code
        d = tdir / "milestones" / "M2"
        (d / "card.md").write_text("### M2\n**What**: 1.6\n")
        k = wt / "kernel.py"
        orig = k.read_text()
        k.write_text(orig + "SPEED = 0.5\n")
        rc, out = mf("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        self.assertIn("只能改", out)
        k.write_text(orig)
        (wt / "tuning.txt").write_text("0.3\n")  # .txt may be runtime data, never "documentation"
        rc, out = mf("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        (wt / "tuning.txt").unlink()
        tk = wt / "test_kernel.py"
        base_tk = tk.read_text()
        tk.write_text(base_tk + "assert kernel.run([1]) == [2]\n")
        rc, out = mf("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)  # user rule 11-22: no approval needed, but the reason has to be written down
        self.assertIn("--tests-why", out)
        self.ok("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md", "--tests-why", "加 run([1])")
        tk.write_text(base_tk + "assert kernel.run([0]) == [0]\n")  # changed again: a new reason for the new content
        rc, out = mf("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        e = wt / "docs" / "ENTRY.md"
        e.write_text(e.read_text() + "第二轮\n")
        out = self.ok("ms", "review", "t1", "M2", "--session", "r2", "--card", d / "card.md",
                      "--tests-why", "只加断言 run([0])，没有放宽容差")
        self.assertIn("已说明", out)
        e.write_text(e.read_text() + "late edit\n")
        rc, out = mf("ms", "close", "t1", "M2", "--next", "done")
        self.assertEqual(rc, 3, out)
        self.assertIn("复核记录之后 worktree 又有改动", out)  # edited after the review recorded
        e.write_text(e.read_text().replace("late edit\n", ""))
        out = self.ok("ms", "close", "t1", "M2", "--next", "done")
        self.assertIn("已推送 M2", out)  # same approved target: no second question
        self.assertIn("Changed existing tests: test_kernel.py; why (review): 只加断言 run([0])，没有放宽容差",
                      git("log", "-1", "--format=%B", self.st().milestones["M2"]["close"]["commit"], cwd=self.repo))
        st = self.st()
        c2 = st.milestones["M2"]["close"]["commit"]
        self.assertEqual(self.remote_head(), c2)
        self.assertEqual(git("rev-parse", f"{c2}^", cwd=self.repo), c1)
        self.assertEqual(st.milestones["M2"]["close"]["oracle"], ["test_kernel.py"])
        self.assertNotIn("promise", {d["code"] for d in guard.direction(st) if d["level"] != "ok"})

        # a lane started from another lane (which started from a milestone) is checked against that milestone
        self.ok("lane", "new", "t1", "L3", "--from", "L2", "--direction", "from L2", "--over-limit", "第四条")
        self.ok("try", "t1", "--lane", "L3", "--idea", "x")
        self.assertEqual(self.st().attempts[-1]["status"], "pass")
        self.assertIn("M2", self.ok("status", "t1"))
        self.assertIn("审计通过", self.ok("report", "t1"))
        self.assertIn("## 里程碑", (tdir / "REPORT.md").read_text())

    def test_integration_lane_needs_no_try_and_prep_measures_both_in_one_run(self):
        """User request 11-22: no `mf try` on an integration lane; one three-arm run (frozen base / previous milestone /
        candidate) gives both numbers; the same code and tests are checked once."""
        tdir, wt, c1 = self.milestone1()
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        n = self.st().attempts[-1]["n"]
        self.ok("lane", "new", "t1", "int", "--from", "M1", "--merge", f"L2@{n}", "--direction", "M2 = L2 on M1",
                "--over-limit", "集成 lane")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "int")
        self.assertIn("三方交替", out)
        vs = [v for v in self.st().verifies if v.get("arms") == 3]
        self.assertEqual(sorted(bool(v.get("against")) for v in vs), [False, True])  # cumulative + incremental
        self.assertEqual(len({v["run"] for v in vs}), 1)  # from one run
        prep = self.st().milestones["M2"]["prep"]
        self.assertIsNone(prep["attempt"])
        self.assertAlmostEqual(prep["inc"]["speedup"], 1.6 / 1.3, delta=0.06)
        self.assertAlmostEqual(prep["cum"]["speedup"], 1.6, delta=0.08)
        self.assertEqual((prep["inc"]["arms"], prep["cum"]["arms"]), (3, 3))
        self.assertIn("三方交替 2 轮", render.ms_text(self.st(), self.st().milestones["M2"]))  # not "ABBA 2 对"
        self.review("t1", "M2", tdir, wt)
        out = self.ok("ms", "close", "t1", "M2", "--next", "done")
        self.assertIn("复用", out)  # only documents changed since the verify: correctness is not run again
        msg = git("log", "-1", "--format=%B", self.st().milestones["M2"]["close"]["commit"], cwd=self.repo)
        self.assertIn("three-arm, 2 rounds", msg)
        self.assertNotIn("ABBA", msg)
        self.ok("report", "t1")
        self.assertIn("三方交替 2 轮", (tdir / "REPORT.md").read_text())

    def test_docs_only_commit_reuses_the_verify_of_its_runtime_tree(self):
        """User request 12-09: a new commit that changed only documents (e.g. the previous milestone's closing documents
        merged into the lane) reuses the verify of a commit with the same runtime tree instead of a new 1-3 h ABBA; the
        candidate's own tests still run (reused here, as only documents changed)."""
        tdir, wt, c1 = self.milestone1()
        self.ok("set", "t1", 'scope.allow=["kernel.py","docs/**"]', "--why", "lanes keep the design documents current")
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        measured = self.st().attempts[-1]
        with contextlib.redirect_stdout(io.StringIO()):  # what prep's three-arm run records
            cli.verify_commit(self.st(), "L2", measured, against=c1, against_ms="M1", both=True)
        n_verifies = len(self.st().verifies)
        entry = tdir / "wt" / "L2" / "docs" / "ENTRY.md"
        entry.write_text(entry.read_text() + "\nL2 的设计说明\n")
        self.ok("try", "t1", "--lane", "L2", "--idea", "documents only")
        docs = self.st().attempts[-1]
        self.assertNotEqual(docs["commit"], measured["commit"])
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", docs["n"])
        self.assertIn(f"测的是提交 {measured['commit'][:10]}，与候选 {docs['commit'][:10]} 的运行时代码相同（只差文档 / 用例）", out)
        self.assertIn("功能用例：同一份代码与用例已在", out)  # the candidate's tests: the verify's run counts
        self.assertNotIn("三方交替", out)
        st = self.st()
        self.assertEqual(len(st.verifies), n_verifies)  # nothing measured again
        prep = st.milestones["M2"]["prep"]
        self.assertEqual(prep["candidate"], docs["commit"])
        self.assertEqual({prep["cum"]["v"], prep["inc"]["v"]}, {v["n"] for v in st.verifies[-2:]})
        self.assertEqual(prep["func"]["rc"], 0)
        self.review("t1", "M2", tdir, wt)
        self.ok("ms", "close", "t1", "M2", "--next", "done")  # what was measured is what is pushed

    def test_reuse_for_an_integration_head_still_checks_protected_files(self):
        """An integration lane's head never ran `mf try`: when prep reuses a verify for it, the protected-file and scope
        check that a verify does on its own commit runs on the head."""
        tdir, wt, c1 = self.milestone1()
        self.ok("set", "t1", 'scope.allow=["kernel.py","docs/**"]', "--why", "lanes keep the design documents current")
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        n = self.st().attempts[-1]["n"]
        self.ok("lane", "new", "t1", "int", "--from", "M1", "--merge", f"L2@{n}", "--direction", "M2 = L2 on M1",
                "--over-limit", "集成 lane")
        iwt = tdir / "wt" / "int"
        head = {"n": None, "commit": git("rev-parse", "HEAD", cwd=iwt)}
        with contextlib.redirect_stdout(io.StringIO()):
            cli.verify_commit(self.st(), "int", head, against=c1, against_ms="M1", both=True)
        (iwt / "docs" / "ENTRY.md").write_text("int 的设计说明\n")
        (iwt / "test_kernel.py").write_text((iwt / "test_kernel.py").read_text() + "# looser\n")
        git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qam", "docs and a test", cwd=iwt)
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "int")
        self.assertEqual(rc, 3, out)
        self.assertIn("test_kernel.py: modified", out)
        git("checkout", "HEAD~1", "--", "test_kernel.py", cwd=iwt)
        git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "keep the test", cwd=iwt)
        self.assertIn("复用验收测量", self.ok("ms", "prep", "t1", "M2", "--lane", "int"))

    def test_closing_conflict_is_resolved_in_an_integration_lane(self):
        """The lane started from the closing candidate and the review wrote the same document: prep cannot bring the
        close commit in. Merging it by hand in that lane would bring the review's test change into a lane whose tests are
        checked against the candidate before it (oracle_modified); an integration lane from the closed milestone has it
        in its start, and the hint says so."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", 'scope.allow=["kernel.py","docs/**"]', "--why", "lanes keep the design documents current")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "in M1")
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")  # from M1's candidate while M1 is reviewed
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        (tdir / "wt" / "L2" / "docs" / "ENTRY.md").write_text("# L2 的说明\n")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        n = self.st().attempts[-1]["n"]
        wt, d = tdir / "wt" / "_ms", tdir / "milestones" / "M1"
        (wt / "test_kernel.py").write_text((wt / "test_kernel.py").read_text() + "assert kernel.run([1]) == [2]\n")
        (d / "card.md").write_text("### M1\n**What**: raise SPEED\n")
        self.ok("ms", "review", "t1", "M1", "--session", "rv", "--card", d / "card.md", "--tests-why", "加 run([1])")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "L2")
        self.assertEqual(rc, 3, out)
        self.assertIn(f"lane new t1 <名字> --from M1 --merge L2@{n} --direction", out)
        rc, out = mf("lane", "new", "t1", "int", "--from", "M1", "--merge", f"L2@{n}", "--direction", "M2 on M1")
        self.assertEqual(rc, 2, out)  # recorded with the conflict to resolve
        iwt = tdir / "wt" / "int"
        git("checkout", "--theirs", "kernel.py", cwd=iwt)  # the candidate's code (M1's is in it)
        git("checkout", "--ours", "docs/ENTRY.md", cwd=iwt)  # M1's document
        git("add", "kernel.py", "docs/ENTRY.md", cwd=iwt)
        git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "merge L2 onto M1", cwd=iwt)
        (tdir / "notes" / "L2-report.md").write_text("prefetch\n")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "int")  # the review's test is in the trusted start
        self.assertIn("复用", out)  # the candidate's runtime tree: measured by the refused prep already
        self.assertIn(f"实现报告 {tdir / 'notes' / 'L2-report.md'}，", out)  # the lane merged by hand is a source
        self.assertIn("提交卡片由编排者按各条线的实现报告写", out)  # 用户 12-20: an integration lane has no single implementer
        self.assertEqual(self.st().milestones["M2"]["prep"]["inc"]["verdict"], "improved")

    def test_verify_counts_only_for_the_same_runtime_tree(self):
        """_pick_verify matches the runtime tree, not the commit: other code is measured again (even a comment), a
        commit that cannot be hashed matches nothing, and disagreeing repeats on one runtime tree are refused."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", 'scope.allow=["kernel.py","docs/**"]', "--why", "lanes keep the design documents current")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        v = self.st().verifies[-1]
        (tdir / "wt" / "L1" / "docs" / "ENTRY.md").write_text("# 设计\n")
        self.ok("try", "t1", "--lane", "L1", "--idea", "documents only")
        docs = self.st().attempts[-1]
        self.assertEqual(ms._pick_verify(self.st(), docs["n"])[0]["n"], v["n"])
        seq = self.st().freeze["seq"]
        append_event(tdir, "verify", "", lane="L1", by="mf", counter="verify", attempt=None, commit="0" * 40,
                     verdict="regression", speedup=0.9, noise=0.004, freeze_seq=seq)
        picked, problem = ms._pick_verify(self.st(), docs["n"])
        self.assertEqual((picked["n"], problem), (v["n"], None))  # a commit that is gone matches nothing
        self.edit(tdir, "L1", r"^HANG = .*", "HANG = 0  # same speed, other code")
        self.ok("try", "t1", "--lane", "L1", "--idea", "a comment")
        code = self.st().attempts[-1]
        self.assertEqual(ms._pick_verify(self.st(), code["n"]), (None, None))
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", code["n"])
        self.assertIn("候选对冻结基线做同卡 ABBA", out)  # measured again
        self.assertNotIn("复用验收测量", out)
        self.assertEqual(self.st().verifies[-1]["commit"], code["commit"])
        append_event(tdir, "verify", "", lane="L1", by="mf", counter="verify", attempt=docs["n"], commit=docs["commit"],
                     verdict="no_gain", speedup=1.01, noise=0.004, freeze_seq=seq)
        _, problem = ms._pick_verify(self.st(), docs["n"])  # the same code measured twice, two verdicts
        self.assertIn("及运行时代码相同的 1 个提交的 2 次验收测量结论不一致", problem or "")

    def test_refreeze_invalidates_old_verifies_and_contract_breaks_milestones(self):
        tdir, wt, c1 = self.milestone1()
        self.ok("lane", "new", "t1", "L2", "--direction", "no-op")
        self.ok("try", "t1", "--lane", "L2", "--idea", "no-op")
        n = self.st().attempts[-1]["n"]
        self.verify("L2", n)
        self.ok("freeze", "t1", "--base", "M1")  # new epoch: the 1.3x above was measured against the old base
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", n)
        self.assertEqual(rc, 3, out)  # prep re-measured against the new base itself (user request 11-22) ...
        self.assertIn("对冻结基线做同卡 ABBA", out)
        self.assertIn("增量验收未通过", out)  # ... and the old 1.3x did not count
        self.assertIn("复用", out)  # the same code and tests already passed in a clean worktree: not run again
        self.ok("set", "t1", "commands.correctness=python3 -c pass")
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", n)
        self.assertEqual(rc, 3, out)
        self.assertIn("契约", out)

    def test_finer_bench_is_refrozen_and_published_by_a_maint_milestone(self):
        """User request 11-23: performance data is the main deliverable. An approved finer bench is committed after
        the last milestone and frozen there; a maint milestone without lane publishes it, the entry document shows
        the new freeze per case, sparse size series are flagged and the perf section needs TB/s and a data block."""
        tdir, wt, c1 = self.milestone1()
        side = self.tmp / "side"
        git("worktree", "add", "-q", "--detach", str(side), c1, cwd=self.repo)
        (side / "bench.py").write_text((side / "bench.py").read_text() + "\n# finer sweep\n")
        git("commit", "-qam", "finer bench", cwd=side)
        x = git("rev-parse", "HEAD", cwd=side)
        self.ok("freeze", "t1", "--base", x)
        self.assertEqual(cli._scope_base(self.st(), {"start": x}), x)  # lanes from it: the new freeze is the oracle
        self.ok("ms", "plan", "t1", "M3", "--title", "finer bench", "--type", "maint")
        out = self.ok("ms", "prep", "t1", "M3")
        self.assertIn("重新冻结", out)
        self.assertEqual(self.st().milestones["M3"]["prep"]["candidate"], x)
        d = tdir / "milestones" / "M3"
        (d / "card.md").write_text("### M3\n**What**: finer bench\n")
        self.ok("ms", "review", "t1", "M3", "--session", "rv3", "--card", d / "card.md", "--tests-why", "用户要求细扫")
        self.ok("ms", "close", "t1", "M3", "--next", "await-user")
        c3 = self.st().milestones["M3"]["close"]["commit"]
        self.assertIn("bench.py", git("diff", "--stat", c1, c3, cwd=self.repo))
        self.assertIn(f"重新冻结于 `{x[:10]}`", git("show", f"{c3}:docs/ENTRY.md", cwd=self.repo))
        self.assertIn("累计 —", git("show", f"{c3}:docs/ENTRY.md", cwd=self.repo))  # M1's 1.3x was another base
        self.ok("report", "t1")
        self.assertIn(f"本冻结轮次（`{x[:10]}`）还没有做过验收测量的候选", (tdir / "REPORT.md").read_text())
        self.assertEqual(render.sweep_gaps(["tp2_m1", "tp2_m16", "tp4_m1", "tp4_m2", "tp4_m4", "x"]),
                         ["tp2_m* 缺 2, 4, 8"])
        self.assertEqual(render.sweep_gaps([f"tp2_m{1 << k}" for k in range(16)]), [])
        self.ok("set", "t1", "perf.peak_tbps=5.3")
        bad = " ".join(ms.doc_problems(self.st(), "## 性能\n快一倍\n"))
        self.assertIn("TB/s", bad)
        self.assertIn("详细数据", bad)
        self.assertEqual(ms.doc_problems(self.st(), "## 性能\n1.9 TB/s\n<!-- mf:perf -->\n<!-- /mf:perf -->\n"), [])
        self.assertIn("渲染：第 6 行「## 5」", " ".join(ms.doc_problems(
            self.st(), "## 性能\n1.9 TB/s\n<!-- mf:perf -->\n</details>\n<!-- /mf:perf -->\n## 5\n")))

    def test_refreeze_after_the_last_milestone_needs_no_publishing_milestone(self):
        """用户 12-18: re-frozen on a commit X after the last milestone that only changed the bench: new lanes start from
        X (an explicit --from does not), and prep uses X as the previous-milestone arm (same code), so one measurement
        gives both numbers; the milestone's parent, size and test-change check stay relative to the last milestone."""
        tdir, wt, c1 = self.milestone1()
        side = self.tmp / "side"
        git("worktree", "add", "-q", "--detach", str(side), c1, cwd=self.repo)
        (side / "bench.py").write_text((side / "bench.py").read_text() + "\n# finer sweep\n")
        git("commit", "-qam", "finer bench", cwd=side)
        x = git("rev-parse", "HEAD", cwd=side)
        self.assertIn("不需要单独发布它的维护里程碑", self.ok("freeze", "t1", "--base", x))
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "in M1")
        self.assertIn("新 lane 默认从这里出发", self.ok("lane", "new", "t1", "L2", "--direction", "more speed"))
        self.ok("lane", "new", "t1", "L0", "--from", "M1", "--direction", "explicit start")
        st = self.st()
        self.assertEqual((st.lanes["L2"]["start"], st.lanes["L0"]["start"]), (x, c1))
        self.edit(tdir, "L0", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L0", "--idea", "1.6 on M1")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "L0")
        self.assertIn("三方交替", out)  # it runs M1's bench, not X's: X cannot stand for M1 against it
        self.ok("ms", "drop", "t1", "M2", "prep it from X")
        self.ok("ms", "plan", "t1", "M3", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        cand = self.st().attempts[-1]["commit"]
        out = self.ok("ms", "prep", "t1", "M3", "--lane", "L2")
        self.assertIn(f"冻结基线 {x[:10]} 与 M1 的运行时代码相同（只差用例 / bench / 文档）", out)
        self.assertNotIn("三方交替", out)
        st = self.st()
        prep = st.milestones["M3"]["prep"]
        self.assertEqual(len([v for v in st.verifies if v.get("commit") == cand]), 1)
        self.assertEqual((prep["inc"]["v"], prep["inc"]["against_ms"], prep["inc"]["note"]),
                         (prep["cum"]["v"], "M1", "冻结基线与上一里程碑运行时代码相同"))
        self.assertAlmostEqual(prep["inc"]["speedup"], 1.6 / 1.3, delta=0.06)
        self.assertIn("the frozen base runs M1's code: incremental vs M1 = cumulative", ms.perf_line(st, prep))
        self.assertEqual(prep["parent"], c1)
        self.assertIn("bench.py", prep["size"]["names"])  # what M2 publishes on top of M1
        d = tdir / "milestones" / "M3"
        (d / "card.md").write_text("### M3\n**What**: 1.6\n")
        rc, out = mf("ms", "review", "t1", "M3", "--session", "rv3", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)  # the bench change since M1 is explained like any change of an existing test
        self.assertIn("bench.py", out)
        self.ok("ms", "review", "t1", "M3", "--session", "rv3", "--card", d / "card.md", "--tests-why", "用户要求细扫")
        self.ok("ms", "close", "t1", "M3", "--next", "done")
        c2 = self.st().milestones["M3"]["close"]["commit"]
        self.assertEqual(git("rev-parse", f"{c2}^", cwd=self.repo), c1)
        self.assertIn("finer sweep", git("show", f"{c2}:bench.py", cwd=self.repo))
        self.assertIn("对 M1（同冻结基线）", render.roadmap_text(self.st()))

    def test_static_check_runs_at_prep_without_a_gpu_and_is_no_contract(self):
        """用户 12-18: commands.static_check runs on the candidate in the integration worktree at prep without a GPU (the
        gpu.env variable emptied); its log goes to the review; rc != 0 means the tool failed; reused for the same runtime
        tree. It measures nothing: setting it after the freeze needs no re-freeze, and a task without it hashes exactly
        as before the key existed (frozen tasks must not turn crit)."""
        self.assertEqual(contract_hash(copy.deepcopy(DEFAULTS)), "aa8f8b23088e5766")  # the hash before the key existed
        tdir = self.ready()
        self.configure()
        os.environ["HIP_VISIBLE_DEVICES"] = "3"
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.assertNotIn("重新 mf freeze", self.ok("set", "t1", "commands.static_check=exit 3"))
        st = self.st()
        self.assertTrue(st.contract_ok)
        self.assertFalse(st.changes[-1]["refreeze"])
        rc, out = mf("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertEqual(rc, 3, out)
        self.assertIn("静态核对出错（commands.static_check rc=3：工具本身出了错", out)
        self.ok("set", "t1", 'commands.static_check=test -z "$HIP_VISIBLE_DEVICES" && echo changed: k1 && touch isa.txt')
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        static = self.st().milestones["M1"]["prep"]["static"]
        self.assertEqual(static["rc"], 0)
        self.assertIn("changed: k1", Path(static["log"]).read_text())
        self.assertIn("-_ms-prep-", static["log"])
        self.assertIn(f"静态核对（日志 {static['log']}：与参考相比变了哪些 kernel）", out)  # in the review's prompt
        self.assertFalse((tdir / "wt" / "_ms" / "isa.txt").exists())  # what the tool wrote is not committed
        self.ok("ms", "drop", "t1", "M1", "again")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.assertIn("同一运行时树已在 M1 的 prep 跑过", self.ok("ms", "prep", "t1", "M2", "--lane", "L1"))
        self.assertEqual(self.st().milestones["M2"]["prep"]["static"]["log"], static["log"])

    def test_review_writes_the_documents_only_at_the_last_milestone(self):
        """用户 12-20 (8.4): before the last milestone no independent review: the implementer writes the card by a
        self-check list and adds the missing tests (the orchestrator, from the lanes' reports, when the candidate is an
        integration lane); the last one (--final) gets one independent review, which writes the entry document and
        kernels.md only with --docs, and only then does prep put the entry skeleton in place. The card always gets
        prep's three results (functional with the golden summary, performance, static check)."""
        tdir = self.ready()
        self.configure(entry="ops/README.md")  # no entry document in the repo yet
        readme = tdir / "wt" / "_ms" / "ops" / "README.md"
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        n = self.st().attempts[-1]["n"]
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        v = self.st().verifies[-1]
        self.assertIn(f"读 prep 的三份结果并写进卡片 {tdir / 'milestones' / 'M1' / 'card.md'}：功能（日志 "
                      f"{v['correctness']['log']}；金标（对 冻结基线）", out)  # 用户 12-20: new tasks record the golden
        self.assertIn("）、性能（vs frozen base", out)
        self.assertIn("、静态核对（未设置 commands.static_check）。", out)
        self.assertIn("中间里程碑不派独立复核（用户 12-20）：提交卡片由实现者（lane L1）在自己的会话里写并记录", out)
        self.assertIn("逐条写明：每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因；"
                      "按测试原则补上本里程碑新增或改动的逻辑缺的用例（能改 ", out)
        for needle in ("myflow-review", "更新入口文档", "teachback"):
            self.assertNotIn(needle, out)
        self.assertIn("the full table is written at the last milestone»", (tdir / "milestones" / "M1" / "card.md").read_text())
        self.assertFalse(readme.exists())  # no skeleton that nobody fills in
        self.ok("ms", "drop", "t1", "M1", "planned as the last one")
        (tdir / "notes" / "L1-report.md").write_text("did: SPEED\n")
        self.ok("lane", "new", "t1", "int", "--merge", f"L1@{n}", "--direction", "M2 = L1")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "int")
        self.assertIn("提交卡片由编排者按各条线的实现报告写（候选是集成 lane，实现者分散在多条线）", out)
        self.assertIn(f"实现报告 {tdir / 'notes' / 'L1-report.md'}，", out)
        self.ok("ms", "drop", "t1", "M2", "planned as the last one")
        rc, out = mf("ms", "plan", "t1", "M3", "--title", "x", "--type", "perf", "--docs")
        self.assertEqual(rc, 2, out)
        self.assertIn("--docs goes with --final", out)
        self.ok("ms", "plan", "t1", "M3", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1",
                "--final", "--independent-review")  # 用户 12-21 (R1): a small task's would be self-reviewed
        out = self.ok("ms", "prep", "t1", "M3", "--lane", "L1")
        self.assertIn("最后一个里程碑派独立复核（计划时标了 --independent-review）：派 1 个独立的复核子 agent", out)
        self.assertIn("使用 skill myflow-review", out)
        self.assertIn("本里程碑是任务的最后一个，没有新 kernel、流水线或派发结构变化（计划时没标 --docs）：只写卡片和用例", out)
        self.assertNotIn("teachback", out)
        self.assertIn("(basic / performance / other)»", (tdir / "milestones" / "M3" / "card.md").read_text())
        self.assertFalse(readme.exists())
        self.ok("ms", "drop", "t1", "M3", "a new kernel after all")
        self.ok("ms", "plan", "t1", "M4", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1",
                "--final", "--docs")
        out = self.ok("ms", "prep", "t1", "M4", "--lane", "L1")
        self.assertIn("且有新 kernel、流水线或派发结构变化（--docs）：更新入口文档", out)
        self.assertIn("the full table is in the entry doc»", (tdir / "milestones" / "M4" / "card.md").read_text())
        self.assertIn("按现在的设计写入口文档与 kernels.md。", out)
        self.assertNotIn("听讲", out)  # 用户 12-20: optional, doc.teachback=false by default
        self.ok("set", "t1", "doc.teachback=true")
        out = ms.role_prompts(self.st(), self.st().milestones["M4"])
        self.assertIn("按现在的设计写入口文档与 kernels.md；复核记录之后、ms close 之前由编排者做一次听讲（mf teachback prep / "
                      "check）；没过按修订单补写一轮、重新 ms review，不重测。", out)
        self.assertIn("最后（听讲之后）：", out)
        self.assertIn("这是最后一个里程碑：复核记录之后、ms close 之前做一次听讲", out)  # the orchestrator's line
        self.assertTrue(readme.is_file())  # the skeleton, for the review to write
        self.assertFalse(ms.entry_written(self.st(), tdir / "wt" / "_ms"))
        self.assertIn("最后一个里程碑（写入口文档与 kernels.md）", self.ok("status", "t1", "M4"))

    def test_small_task_last_milestone_is_self_reviewed(self):
        """用户 12-21 (R1): the last milestone (--final) of a small task — the task's only milestone, no approach card of its
        lanes touching new-kernel, planned without --docs — is reviewed like the others: the implementer writes and
        records the card, the prep output and mf status say so; a closed milestone keeps the review it had."""
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1", "--final")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertIn("小任务（只有 1 个里程碑、没有新 kernel、不写文档）：不派独立复核，提交卡片由实现者按自检清单写（用户 12-21 R1）", out)
        self.assertIn("本里程碑是任务唯一、也是最后一个里程碑，计划时没标 --docs：只写卡片和用例", out)
        self.assertNotIn("myflow-review", out)
        self.assertEqual(self.st().milestones["M1"]["prep"]["review"], "self")
        mine = "复核方式：实现者按自检清单写卡片（小任务（只有 1 个里程碑、没有新 kernel、不写文档），用户 12-21 R1）"
        self.assertIn(mine, self.ok("status", "t1", "M1"))
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")  # the implementer's record
        self.ok("ms", "close", "t1", "M1", "--next", "done")
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.assertIn(mine, self.ok("status", "t1", "M1"))  # as it was closed, not as a second milestone would make it

    def test_review_switches_when_a_new_kernel_card_comes_after_prep(self):
        """用户 12-21 (R1): prep chose the implementer's card for a small task; a new-kernel card after it calls for one
        independent review: mf reminds at every call and close waits until a review is recorded with --independent
        (the implementer's own record does not count, whenever it was made)."""
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1", "--final")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        card = self.tmp / "approach.md"
        card.write_text("# 新 kernel\n- 参考：无：按上限推导（notes/reference.md）\n- 瓶颈类型：带宽受限\n- 上限：可达带宽 1 TB/s，现在 30%\n"
                        "- 做法：另写一个 kernel\n- 怎么验证：mf try --cases large\n")
        out = self.ok("lane", "approach", "t1", "L1", "--file", card, "--touches", "new-kernel")
        self.assertIn("M1 改派独立复核（lane L1 的方案卡 #1 触及 new-kernel）：prep 时是小任务、由实现者自检", out)
        self.assertIn("mf ms review t1 M1 --independent", out)
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")  # the implementer records as prep told it
        rc, out = mf("ms", "close", "t1", "M1", "--next", "done")
        self.assertEqual(rc, 3, out)
        self.assertIn("复核方式改成了独立复核（lane L1 的方案卡 #1 触及 new-kernel）", out)
        self.assertIn("review_mode", {a["code"] for a in guard.alerts(self.st())})
        self.assertIn("复核方式：独立复核子 agent（lane L1 的方案卡 #1 触及 new-kernel）", self.ok("status", "t1", "M1"))
        self.ok("ms", "review", "t1", "M1", "--session", "review-M1", "--independent", "-m", "独立复核")
        self.assertNotIn("review_mode", {a["code"] for a in guard.alerts(self.st())})
        self.ok("ms", "close", "t1", "M1", "--next", "done")

    def test_last_milestone_reviewed_independently_and_why(self):
        """用户 12-21 (R1): the last milestone gets one independent review when the task has another milestone, a lane's
        approach card touches new-kernel, it was planned with --docs, or with --final --independent-review (whatever
        the rest); the prep output and the plan card say why; --independent-review goes with --final."""
        tdir = self.ready()
        self.configure()
        rc, out = mf("ms", "plan", "t1", "M1", "--title", "x", "--type", "perf", "--expect", "1.3", "--independent-review")
        self.assertEqual(rc, 2, out)
        self.assertIn("--independent-review goes with --final", out)
        out = self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1",
                      "--final", "--independent-review")
        self.assertIn("最后一个里程碑 · 派独立复核（--independent-review）", out)
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertIn("最后一个里程碑派独立复核（计划时标了 --independent-review）：派 1 个独立的复核子 agent", out)
        st = self.st()
        m = st.milestones["M1"]
        self.assertEqual(m["prep"]["review"], "independent")
        self.assertTrue(ms.self_review(st, dict(m, independent_review=None)))  # small otherwise
        self.assertTrue(ms.self_review(st, dict(m, final=None)))  # not the last one: the implementer's
        self.assertEqual(ms.review_why(st, dict(m, independent_review=None, docs=True)),
                         ["计划时标了 --docs（写入口文档与 kernels.md）"])
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.assertEqual(ms.review_why(self.st(), dict(self.st().milestones["M1"], independent_review=None)),
                         ["任务还有其他里程碑 M2"])

    def test_a_new_kernel_in_any_lane_the_candidate_contains(self):
        """用户 12-21 (R1): the lanes of the milestone are those whose attempts its candidate contains (a lane started
        --from another counts): a new-kernel card in any of them means one independent review."""
        tdir = self.ready()
        self.configure()
        card = self.tmp / "approach.md"
        card.write_text("# 新 kernel\n- 参考：无：按上限推导（notes/reference.md）\n- 瓶颈类型：带宽受限\n- 上限：可达带宽 1 TB/s，现在 30%\n"
                        "- 做法：另写一个 kernel\n- 怎么验证：mf try --cases large\n")
        self.ok("lane", "approach", "t1", "L1", "--file", card, "--touches", "new-kernel")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "continued in L2")
        self.ok("lane", "new", "t1", "L2", "--direction", "on top of L1", "--from", "L1")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.35")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.35")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1", "--final")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L2")
        self.assertIn("最后一个里程碑派独立复核（lane L1 的方案卡 #1 触及 new-kernel）：派 1 个独立的复核子 agent", out)
        self.assertEqual(self.st().milestones["M1"]["prep"]["lanes"], ["L1", "L2"])

    def test_bench_part_follows_what_the_script_entry_runs(self):
        src = ("import json\nimport os\n\nA = 1\nB = 2\n\n\ndef f():\n    return A\n\n\ndef test_x():\n    assert f() == 1\n"
               "\n\ndef g():\n    return B\n\n\nif __name__ == '__main__':\n    print(json.dumps(g()))\n")
        p = ms.bench_part(src)
        self.assertIsNotNone(p)
        self.assertEqual(ms.bench_part(src.replace("A = 1", "A = 5").replace("== 1", "== 5")), p)  # test-only constant
        self.assertEqual(ms.bench_part(src.replace("import os\n", "import os\nimport re\n")), p)  # unused import
        self.assertEqual(ms.bench_part(src.replace("return B", "return B  # note")), p)  # comments do not count
        self.assertNotEqual(ms.bench_part(src.replace("B = 2", "B = 3")), p)  # used by the bench
        self.assertNotEqual(ms.bench_part(src.replace("import os\n", "import os\nos.environ['X'] = '1'\n")), p)
        self.assertIsNone(ms.bench_part(src.replace("if __name__ == '__main__':\n    print(json.dumps(g()))\n", "")))
        self.assertIsNone(ms.bench_part(src + "\n\ndef test_late():\n    pass\n"))  # the bench region must come last

    def test_bench_part_ignores_comprehension_variables(self):
        """A test-only table built with comprehensions is not pulled into the bench by loop variables whose names the
        bench reuses as locals (the TP test's PATHS: `for s, m, p, q in BASIC` vs the bench's `s = SHAPES[...]`)."""
        src = ('ROWS = "a 1"\nTABLE = [line.split() for line in ROWS.splitlines()]\nOF = {s: m for s, m in TABLE}\n'
               "\n\ndef test_x():\n    assert OF['a'] == '1'\n\n\ndef bench():\n    s, m, line = 1, 2, 3\n"
               "    return s + m + line\n\n\nif __name__ == '__main__':\n    bench()\n")
        p = ms.bench_part(src)
        self.assertNotIn("ROWS", p)
        self.assertEqual(ms.bench_part(src.replace("a 1", "a 2").replace("'1'", "'2'")), p)
        self.assertEqual(ms._top_names(ast.parse("X = [s for s in Y]").body[0]), {"X"})
        self.assertEqual(ms._top_names(ast.parse("X = [(z := s) for s in Y]").body[0]), {"X", "z"})
        self.assertEqual(ms._top_names(ast.parse("F = lambda q: q").body[0]), {"F"})

    def test_review_edits_the_tests_of_a_file_that_also_holds_the_bench(self):
        """User request 11-23: one test file per operator, its performance test being the file's script entry (the
        bench). The review may change its tests and what only they use; the bench region, the top-level definitions it
        uses and module-level statements stay part of the runtime. A bench file without tests stays protected whole."""
        self.ok("new", "b2", "--repo", self.repo, "--goal", "new op")
        self.ok("set", "b2", "commands.correctness=python3 test_kernel.py",
                "commands.bench=python3 tests/test_op.py && python3 tests/sweep.py", 'scope.allow=["kernel.py"]',
                'scope.protect=["bench.py","test_kernel.py","tests/**"]', "gpu.pool=none", "doc.entry=docs/ENTRY.md",
                'tests.paths=["test_kernel.py","tests/**"]')
        tdir = self.tmp / "home" / "tasks" / "b2"
        self.ok("brief", "b2", "--ask", "ok?")
        self.ok("decide", "b2", "--gate", "spec", "yes")
        self.ok("ms", "bootstrap", "b2")
        bwt, wt = tdir / "wt" / "_bootstrap", tdir / "wt" / "_ms"
        src = ("import json\n\nBASE = 10\nSMALL = 2\n\n\ndef helper():\n    return SMALL\n\n\n"
               "def test_one():\n    assert helper() == 2\n\n\n# bench region\nN = 3\n\n\n"
               "def bench():\n    print(json.dumps({'x': BASE * N}))\n\n\nif __name__ == '__main__':\n    bench()\n")
        (bwt / "tests").mkdir(exist_ok=True)
        (bwt / "tests" / "test_op.py").write_text(src)
        (bwt / "tests" / "sweep.py").write_text("print('{}')\n")
        self.ok("ms", "plan", "b2", "M0", "--type", "feature", "--title", "op")
        out = self.ok("ms", "prep", "b2", "M0", "--bootstrap")
        self.assertIn("tests/test_op.py 兼作 bench", out)
        self.assertEqual(self.st("b2").milestones["M0"]["prep"]["pins"]["bench_split"], ["tests/test_op.py"])
        d, f = tdir / "milestones" / "M0", wt / "tests" / "test_op.py"
        (d / "card.md").write_text("### M0\n**What**: op\n")

        def review(text, name="test_op.py"):
            (wt / "tests" / name).write_text(text)
            return mf("ms", "review", "b2", "M0", "--session", "rv", "--card", d / "card.md")

        for bad in (src.replace("N = 3", "N = 4"), src.replace("BASE = 10", "BASE = 11"),
                    src + "\n\ndef test_late():\n    pass\n"):
            rc, out = review(bad)
            self.assertEqual(rc, 3, out)
            self.assertIn("性能测试区域", out)
        f.write_text(src)
        rc, out = review("print('[]')\n", "sweep.py")
        self.assertEqual(rc, 3, out)
        self.assertIn("改到了 bench", out)
        self.assertNotIn("性能测试区域", out)
        (wt / "tests" / "sweep.py").write_text("print('{}')\n")
        good = src.replace("SMALL = 2", "SMALL = 3").replace("== 2", "== 3").replace(
            "# bench region", "def test_two():\n    assert helper() > 0\n\n\n# bench region (timed)")
        rc, out = review(good)
        self.assertEqual(rc, 0, out)
        self.assertIn("可以收尾", out)
        self.ok("ms", "close", "b2", "M0", "--next", "await-user")
        c = self.st("b2").milestones["M0"]["close"]["commit"]
        self.assertIn("def test_two", git("show", f"{c}:tests/test_op.py", cwd=self.repo))

    def test_signing_failure_leaves_no_partial_state(self):
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "git.sign=true")
        git("config", "tag.gpgSign", "true", cwd=self.repo)
        git("config", "gpg.program", "/bin/false", cwd=self.repo)
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        base = self.st().freeze["base"]
        rc, out = mf("ms", "close", "t1", "M1", "--next", "done")
        self.assertEqual(rc, 2, out)
        self.assertEqual(git("rev-parse", "mf/t1/_ms", cwd=self.repo), base)
        self.assertEqual(self.st().milestones["M1"]["status"], "closing")
        self.ok("set", "t1", "git.sign=false", "git.branch=bad..name")
        out = self.ok("ms", "close", "t1", "M1", "--next", "done")  # closed; the push problem is only reported
        self.assertIn("没有推送", out)
        self.assertEqual(self.st().milestones["M1"]["status"], "done")
        self.ok("set", "t1", "git.branch=feat/t1")
        self.assertIn("需要用户确认推送目标", self.ok("ms", "push", "t1"))

    def test_close_publishes_the_plan_as_of_close(self):
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "old plan", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        wt, d = tdir / "wt" / "_ms", tdir / "milestones" / "M1"
        self.assertIn("old plan", (wt / "docs" / "ENTRY.md").read_text())
        p = wt / "docs" / "ENTRY.md"
        p.write_text(p.read_text() + "\n设计说明\n")
        (d / "card.md").write_text("### M1\n**What**: raise SPEED\n**Next**: M2 old plan, then freeze\n**Notes**: kept\n")
        self.ok("ms", "review", "t1", "M1", "--session", "w", "--card", d / "card.md")
        # the plan changes after the review: what gets pushed must say so
        self.ok("ms", "plan", "t1", "M2", "--title", "split M2a", "--why", "split in two")
        self.ok("ms", "plan", "t1", "M3", "--title", "then M3", "--type", "perf", "--expect", "1.1", "--tentative")
        # e.g. a re-render after the plan changed: only mf's blocks differ, the review need not record again
        ms._fill_entry(self.st(), p, current=self.st().open_ms)
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        c = self.st().milestones["M1"]["close"]["commit"]
        msg = git("log", "-1", "--format=%B", c, cwd=self.repo)
        for needle in ("split M2a", "then M3", "Notes: kept", "Next: M2 split M2a", "Entry document (rendered"):
            self.assertIn(needle, msg)
        self.assertNotIn("**", msg)  # GitHub shows commit messages as plain text
        self.assertNotIn("old plan", msg)
        doc = git("show", f"{c}:docs/ENTRY.md", cwd=self.repo)
        self.assertIn("下一步（本提交的承诺）：M2 split M2a", doc)
        self.assertIn("设计说明", doc)
        self.assertNotIn("old plan", doc)
        self.assertIn("split M2a", self.ok("status", "t1", "M1"))  # shows the committed text
        tv = self.st().milestones["M1"]["roles"]["review"]["tree"]
        self.assertTrue(ms._blocks_only(self.st(), tv, git("rev-parse", f"{c}^{{tree}}", cwd=self.repo)))
        p.write_text(p.read_text() + "more prose\n")  # prose after the review is a real change
        ms.stage_worktree(wt, ms._ignore(self.st()))
        self.assertFalse(ms._blocks_only(self.st(), tv, ms.write_tree(wt)))

    def test_milestone_count_is_capped_and_the_last_one_is_marked(self):
        """用户 12-18: at most milestone.max_count milestones (dropped / revoked ones do not count), more only with the
        user's words in --over-limit (recorded); --final marks the task's last milestone."""
        self.ready()
        for mid in ("M1", "M2"):
            self.ok("ms", "plan", "t1", mid, "--title", mid, "--type", "maint")
        out = self.ok("ms", "plan", "t1", "M3", "--title", "docs", "--type", "maint", "--final")
        self.assertIn("最后一个里程碑", out)
        self.assertTrue(self.st().milestones["M3"]["final"])
        rc, out = mf("ms", "plan", "t1", "M4", "--title", "one more", "--type", "maint")
        self.assertEqual(rc, 3, out)
        self.assertIn("任务已有 3 个里程碑（M1、M2、M3），上限 milestone.max_count=3：并进已有里程碑", out)
        self.assertIn("--over-limit", out)
        self.ok("ms", "plan", "t1", "M2", "--title", "M2 updated")  # changing a card is not a new milestone
        self.ok("ms", "drop", "t1", "M2", "merged into M1")
        self.ok("ms", "plan", "t1", "M4", "--title", "instead of M2", "--type", "maint")
        self.assertTrue(self.st().milestones["M3"]["final"])  # a later plan of another card keeps it
        rc, out = mf("ms", "plan", "t1", "M5", "--title", "fifth", "--type", "maint")
        self.assertEqual(rc, 3, out)
        out = self.ok("ms", "plan", "t1", "M5", "--title", "fifth", "--type", "maint", "--over-limit", "用户：再加一个")
        self.assertIn("已记下用户原话「用户：再加一个」", out)
        ev = [e for e in self.st().events if e["kind"] == "ms.plan"][-1]
        self.assertEqual(ev["data"]["over_limit"], "用户：再加一个")
        self.ok("set", "t1", "milestone.max_count=0")
        self.ok("ms", "plan", "t1", "M6", "--title", "no limit", "--type", "maint")

    def test_pyhip_publishes_in_chinese(self):
        self.repo = self.tmp / "pyhip"  # the language rule keys on the repository name
        subprocess.run(["bash", str(ROOT / "examples" / "toy" / "make_toy_repo.sh"), str(self.repo)], check=True,
                       capture_output=True)
        entry_doc(self.repo)
        tdir = self.ready()
        t = self.st().task
        self.assertEqual((t["git"]["lang"], t["doc"]["lang"]), ("zh", "zh"))
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "提速到 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "预取", "--type", "perf", "--expect", "1.2", "--basis", "带宽")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        wt, d = tdir / "wt" / "_ms", tdir / "milestones" / "M1"
        self.assertIn("**做了什么**", (d / "card.md").read_text())
        p = wt / "docs" / "ENTRY.md"
        p.write_text(p.read_text() + "\n设计说明：把 SPEED 提到 1.3，toy kernel 的三个 case 都更快。\n")
        (d / "card.md").write_text("### M1\n**What**: raise SPEED to 1.3\n**Why**: toy\n")
        rc, out = mf("ms", "review", "t1", "M1", "--session", "w", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        self.assertIn("不是中文", out)
        (d / "card.md").write_text("### M1 · 提速到 1.3\n**做了什么**：把 `SPEED` 从 1.0 提到 1.3。\n"
                                   "**原理**：toy kernel 的耗时与 SPEED 成反比。\n")
        self.ok("ms", "review", "t1", "M1", "--session", "w", "--card", d / "card.md")
        self.ok("set", "t1", "git.lang=en")
        self.assertIn("lang_rule", {a["code"] for a in guard.alerts(self.st())})
        rc, out = mf("ms", "close", "t1", "M1", "--next", "M2")
        self.assertEqual(rc, 3, out)
        self.ok("set", "t1", "git.lang=zh")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        msg = git("log", "-1", "--format=%B", self.st().milestones["M1"]["close"]["commit"], cwd=self.repo)
        for needle in ("下一步（mf 收尾时按计划卡生成）", "M2（承诺，性能）：预取；预期相对 M1 1.2×；依据：带宽", "入口文档（渲染版",
                       "性能：相对冻结基线", "规模：", "复核：w", "下一步：M2 预取（承诺）"):
            self.assertIn(needle, msg)
        for english in ("Perf:", "Size:", "Review:", "Next:"):
            self.assertNotIn(english, msg)

    def test_revoke_redo_and_replace_on_remote(self):
        self.ok("new", "b1", "--repo", self.repo, "--goal", "new op")
        self.ok("set", "b1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py"]', "gpu.pool=none",
                "freeze.repeats=2", "doc.entry=docs/ENTRY.md", 'tests.paths=["test_kernel.py"]',
                f"git.url={self.remote}", "git.branch=feat/b1")
        tdir = self.tmp / "home" / "tasks" / "b1"
        self.ok("brief", "b1", "--ask", "understood?")
        brief = self.st("b1").gates["spec"]["brief"]
        self.assertIn(f"推送目标：{self.remote} 分支 feat/b1", brief)  # user rule 11-22: one question, not two
        self.ok("decide", "b1", "--gate", "spec", "yes")
        self.ok("ms", "bootstrap", "b1")
        bwt = tdir / "wt" / "_bootstrap"
        (bwt / "newop.py").write_text("def newop(x):\n    return x  # wrong layout\n")
        self.ok("ms", "plan", "b1", "M0", "--type", "feature", "--title", "first try")
        self.ok("ms", "prep", "b1", "M0", "--bootstrap")
        self.review("b1", "M0", tdir, tdir / "wt" / "_ms")
        self.assertIn("已推送 M0", self.ok("ms", "close", "b1", "M0", "--next", "await-user"))
        self.assertEqual([g for g in self.st("b1").pending_gates() if g["key"].startswith("push")], [])
        old = self.st("b1").milestones["M0"]["close"]["commit"]
        self.assertEqual(git("--git-dir", str(self.remote), "rev-parse", "feat/b1"), old)
        # taken back: integration branch, tag and bootstrap worktree go back to the base; the id is free again
        (bwt / "scratch.py").write_text("x = 1\n")
        rc, out = mf("ms", "revoke", "b1", "M0", "--why", "wrong layout")
        self.assertEqual(rc, 3, out)  # uncommitted work in the bootstrap worktree is not thrown away silently
        self.ok("ms", "revoke", "b1", "M0", "--why", "wrong layout", "--discard")
        st = self.st("b1")
        base = st.bootstrap["start"]
        self.assertEqual(git("rev-parse", "mf/b1/_ms", cwd=self.repo), base)
        self.assertEqual(git("rev-parse", "HEAD", cwd=bwt), base)
        self.assertEqual(git("tag", "-l", "b1-M0", cwd=self.repo), "")
        self.assertEqual((st.milestones["M0"]["status"], st.closed_ms), ("revoked", []))
        self.assertFalse((tdir / "milestones" / "M0" / "card.md").exists())  # archived under revoked-*
        # redo under the same id
        (bwt / "newop.py").write_text("def newop(x):\n    return x  # right layout\n")
        self.ok("ms", "plan", "b1", "M0", "--type", "feature", "--title", "second try")
        self.assertEqual(self.st("b1").milestones["M0"]["roles"], {})
        self.ok("ms", "prep", "b1", "M0", "--bootstrap")
        self.review("b1", "M0", tdir, tdir / "wt" / "_ms")
        self.assertIn("覆盖远端需要用户批准", self.ok("ms", "close", "b1", "M0", "--next", "await-user"))
        new = self.st("b1").milestones["M0"]["close"]["commit"]
        self.assertEqual(git("--git-dir", str(self.remote), "rev-parse", "feat/b1"), old)  # nothing overwritten yet
        rkey = next(g["key"] for g in self.st("b1").pending_gates() if g["key"].startswith("push-replace:"))
        self.ok("brief", "b1", "--gate", rkey, "覆盖远端上已撤销的 M0 吗？")
        self.ok("decide", "b1", "--gate", rkey, "覆盖")
        self.assertIn("覆盖了已撤销的内容", self.ok("ms", "push", "b1"))
        self.assertEqual(git("--git-dir", str(self.remote), "rev-parse", "feat/b1"), new)
        self.assertEqual(git("--git-dir", str(self.remote), "rev-parse", "b1-M0^{commit}"), new)
        self.assertEqual(self.st("b1").pending_gates(), [])
        self.assertIn("已撤销 M0", self.ok("status", "b1"))

    def test_lean_closing_is_one_review_recorded_once(self):
        """User rule 11-21 (lean process, the default): closing = one independent review that fixes docs and adds
        missing tests itself, recorded once; anything changed after it blocks the close."""
        self.ok("new", "b1", "--repo", self.repo, "--goal", "new op")
        self.ok("set", "b1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py","tests/**"]', "gpu.pool=none",
                "doc.entry=docs/ENTRY.md", 'tests.paths=["test_kernel.py","tests/**"]')
        tdir = self.tmp / "home" / "tasks" / "b1"
        self.ok("brief", "b1", "--ask", "ok?")
        self.ok("decide", "b1", "--gate", "spec", "yes")
        self.ok("ms", "bootstrap", "b1")
        bwt, wt = tdir / "wt" / "_bootstrap", tdir / "wt" / "_ms"
        (bwt / "newop.py").write_text("def newop(x):\n    return x\n")
        (tdir / "notes").mkdir(exist_ok=True)
        (tdir / "notes" / "M0-report.md").write_text("did: newop\n")
        self.ok("ms", "plan", "b1", "M0", "--type", "feature", "--title", "newop")
        out = self.ok("ms", "prep", "b1", "M0", "--bootstrap")
        self.assertIn("提交卡片由实现者（bootstrap 实现者）在自己的会话里写并记录", out)
        self.assertIn("实现报告 " + str(tdir / "notes" / "M0-report.md") + "，", out)
        d = tdir / "milestones" / "M0"
        for k in ("**Deviation from plan**", "**Coverage**", "**Known issues**"):
            self.assertIn(k, (d / "card.md").read_text())
        rc, out = mf("ms", "review", "b1", "M0", "--session", "rv", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        self.assertIn("占位符", out)
        (d / "card.md").write_text("### M0\n**What**: newop\n**Coverage**: tests/test_newop.py\n")
        (wt / "kernel.py").write_text((wt / "kernel.py").read_text() + "# tweak\n")
        rc, out = mf("ms", "review", "b1", "M0", "--session", "rv", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)  # the review fixes docs and tests, never runtime code
        self.assertIn("kernel.py", out)
        git("checkout", "HEAD", "--", "kernel.py", cwd=wt)
        (wt / "tests").mkdir(exist_ok=True)
        (wt / "tests" / "test_newop.py").write_text("from newop import newop\nassert newop(2) == 2\n")
        entry = wt / "docs" / "ENTRY.md"
        entry.write_text(entry.read_text() + "\n| newop(2) | tests/test_newop.py | 功能 | ✓ |\n")
        out = self.ok("ms", "review", "b1", "M0", "--session", "rv", "--card",
                      d / "card.md", "-m", "doc + 1 test")
        self.assertIn("可以收尾", out)
        good = (d / "card.md").read_text()
        (d / "card.md").write_text(good + "9.99x\n")
        rc, out = mf("ms", "close", "b1", "M0", "--next", "await-user")
        self.assertEqual(rc, 3, out)
        self.assertIn("卡片在复核记录之后被改过", out)
        (d / "card.md").write_text(good)
        entry.write_text(entry.read_text() + "late edit\n")
        rc, out = mf("ms", "close", "b1", "M0", "--next", "await-user")
        self.assertEqual(rc, 3, out)
        self.assertIn("复核记录之后 worktree 又有改动", out)
        self.ok("ms", "review", "b1", "M0", "--session", "rv", "--card", d / "card.md")
        self.ok("ms", "close", "b1", "M0", "--next", "await-user")
        c = self.st("b1").milestones["M0"]["close"]["commit"]
        self.assertIn("Review: rv", git("log", "-1", "--format=%B", c, cwd=self.repo))
        self.assertIn("tests/test_newop.py", git("show", "--stat", "--format=", c, cwd=self.repo))
        self.assertIn("- M0 ✅ 本提交 · 功能 · newop", git("show", f"{c}:docs/ENTRY.md", cwd=self.repo))
        # changing an existing protected test needs a stated reason (user rule 11-22), not the user's approval
        (bwt / "newop.py").write_text("def newop(x):\n    return 2 * x\n")
        self.ok("ms", "plan", "b1", "M1", "--type", "feature", "--title", "newop v2")
        self.ok("ms", "prep", "b1", "M1", "--bootstrap")
        d = tdir / "milestones" / "M1"
        tk = wt / "test_kernel.py"
        tk.write_text(tk.read_text() + "assert True\n")
        (d / "card.md").write_text("### M1\n**What**: v2\n")
        rc, out = mf("ms", "review", "b1", "M1", "--session", "rv1", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)
        self.assertIn("--tests-why", out)
        self.ok("ms", "review", "b1", "M1", "--session", "rv1", "--card", d / "card.md",
                "--tests-why", "只加一条断言，覆盖新行为")
        self.assertEqual(self.st("b1").pending_gates(), [])
        self.ok("ms", "close", "b1", "M1", "--next", "await-user")
        msg = git("log", "-1", "--format=%B", self.st("b1").milestones["M1"]["close"]["commit"], cwd=self.repo)
        self.assertIn("Changed existing tests: test_kernel.py; why (review): 只加一条断言，覆盖新行为", msg)

    def test_bootstrap_pipeline_next_milestone_starts_during_review(self):
        """User request 11-22: the next milestone starts right after prep; close keeps its work; the next prep merges the
        review's documents and tests in automatically."""
        self.ok("new", "b1", "--repo", self.repo, "--goal", "new op")
        self.ok("set", "b1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py","tests/**"]', "gpu.pool=none",
                "doc.entry=docs/ENTRY.md", 'tests.paths=["test_kernel.py","tests/**"]')
        tdir = self.tmp / "home" / "tasks" / "b1"
        self.ok("brief", "b1", "--ask", "ok?")
        self.ok("decide", "b1", "--gate", "spec", "yes")
        self.ok("ms", "bootstrap", "b1")
        bwt, wt = tdir / "wt" / "_bootstrap", tdir / "wt" / "_ms"
        (bwt / "newop.py").write_text("def newop(x):\n    return x\n")
        self.ok("ms", "plan", "b1", "M0", "--type", "feature", "--title", "newop")
        self.ok("ms", "plan", "b1", "M1", "--type", "feature", "--title", "newop v2")
        self.ok("ms", "prep", "b1", "M0", "--bootstrap")
        (bwt / "newop2.py").write_text("def newop2(x):\n    return 2 * x\n")  # M1 starts while M0 is reviewed
        d = tdir / "milestones" / "M0"
        (wt / "tests").mkdir(exist_ok=True)
        (wt / "tests" / "test_newop.py").write_text("from newop import newop\nassert newop(2) == 2\n")
        entry = wt / "docs" / "ENTRY.md"
        entry.write_text(entry.read_text() + "\nM0 一节\n")
        (d / "card.md").write_text("### M0\n**What**: newop\n")
        self.ok("ms", "review", "b1", "M0", "--session", "rv0", "--card", d / "card.md")
        self.assertIn("不重置", self.ok("ms", "close", "b1", "M0", "--next", "M1"))
        self.assertTrue((bwt / "newop2.py").is_file())  # the next milestone's work is untouched
        self.assertIn("流水线", self.ok("ms", "prep", "b1", "M1", "--bootstrap"))
        cand = self.st("b1").milestones["M1"]["prep"]["candidate"]
        files = git("ls-tree", "-r", "--name-only", cand, cwd=self.repo).splitlines()
        self.assertIn("tests/test_newop.py", files)  # the review's new test came along ...
        self.assertIn("newop2.py", files)  # ... with M1's code
        self.assertIn("M0 一节", git("show", f"{cand}:docs/ENTRY.md", cwd=self.repo))
        self.assertEqual(git("rev-parse", "HEAD", cwd=bwt), cand)  # the milestone after M1 continues from here

    def test_lane_pipeline_starts_from_the_closing_candidate(self):
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")  # measures the candidate itself: no separate mf verify
        cand1 = self.st().milestones["M1"]["prep"]["candidate"]
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")  # while M1 is being reviewed
        self.assertEqual(self.st().lanes["L2"]["start"], cand1)
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "L2")
        self.assertIn("流水线", out)
        self.assertIn("三方交替", out)
        st = self.st()
        prep, c1 = st.milestones["M2"]["prep"], st.milestones["M1"]["close"]["commit"]
        self.assertTrue(ms.is_ancestor(self.repo, c1, prep["candidate"]))  # M1's documents are in
        self.assertAlmostEqual(prep["inc"]["speedup"], 1.6 / 1.3, delta=0.06)

    def test_pipeline_after_a_lane_that_changed_test_expectations(self):
        """A --tests lane changed a protected test in M1; the next lane started from M1's candidate while M1 was being
        reviewed. While M1 is closing and once it is closed, that change is part of the trusted start: the next lane's
        attempts and M2's verification must not report it as an oracle change."""
        tdir = self.ready()
        self.configure()
        self.ok("lane", "new", "t1", "T1", "--direction", "x1.3", "--tests", "the expected value changes")
        self.edit(tdir, "T1", r"^SPEED = .*", "SPEED = 1.3")
        self.edit(tdir, "T1", r"\[2, 4, 6\]", "[2, 4, 6][:3]", fname="test_kernel.py")
        self.ok("try", "t1", "--lane", "T1", "--idea", "1.3 with its test expectation")
        self.assertEqual(self.st().lanes["T1"]["attempts"][-1]["status"], "pass")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "T1")
        cand1 = self.st().milestones["M1"]["prep"]["candidate"]
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed", "--over-limit", "L1 与 T1 仍活跃")  # M1 in review
        self.assertEqual(self.st().lanes["L2"]["start"], cand1)
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6 while M1 is reviewed")  # the closing candidate is trusted
        self.assertEqual(self.st().lanes["L2"]["attempts"][-1]["status"], "pass")
        d, wt = tdir / "milestones" / "M1", tdir / "wt" / "_ms"
        entry = wt / "docs" / "ENTRY.md"
        entry.write_text(entry.read_text() + "\n设计说明\n")
        (d / "card.md").write_text("### M1\n**What**: raise SPEED\n**Why**: toy\n")
        self.ok("ms", "review", "t1", "M1", "--session", "review-M1", "--card", d / "card.md", "-m", "doc updated",
                "--tests-why", "the expected value follows the change")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        self.assertEqual(self.st().lanes["L2"]["attempts"][-1]["status"], "pass")
        self.assertIn("流水线", self.ok("ms", "prep", "t1", "M2", "--lane", "L2"))

    def test_maint_lane_that_changed_only_tests_is_not_timed(self):
        """A maintenance lane that added test cases only (runtime tree = the previous milestone's) runs the same code:
        prep does not wait for exclusive GPUs to time it (mega-tp-a8w4-trim M28 was refused while a tenant held them)."""
        tdir = self.ready()
        self.configure()
        self.ok("lane", "new", "t1", "T1", "--direction", "a new case", "--tests", "adds a case")
        self.edit(tdir, "T1", r"\[2, 4, 6\]", "[2, 4, 6][:3]", fname="test_kernel.py")
        self.ok("try", "t1", "--lane", "T1", "--idea", "one more case", "--no-bench")
        self.ok("ms", "plan", "t1", "M1", "--title", "cases", "--type", "maint", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "T1")
        self.assertIn("运行时树相同", out)
        self.assertNotIn("三方交替", out)
        self.assertIsNone(self.st().milestones["M1"]["prep"]["inc"])

    def test_maint_milestone_is_timed_with_fewer_pairs(self):
        """用户 12-18: prep times a maint milestone with verify.pairs_maint rounds (it only has to show it is not slower);
        perf milestones keep verify.pairs."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "verify.pairs_maint=1")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "tidy", "--type", "maint", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertEqual(self.st().verifies[-1]["pairs"], 1)
        self.ok("ms", "drop", "t1", "M1", "as perf instead")
        self.edit(tdir, "L1", r"^HANG = .*", "HANG = 0  # other code")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3, other code")
        n = self.st().attempts[-1]["n"]
        self.ok("ms", "plan", "t1", "M2", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M2", "--lane", "L1", "--attempt", n)
        self.assertEqual(self.st().verifies[-1]["pairs"], 2)  # verify.pairs (set by ready())

    def test_freeze_add_cases_times_only_new_or_changed_cases(self):
        """用户 12-21 (A5): mf freeze --add-cases, allowed only when the new base runs the last freeze's code and the
        fingerprint tool works: old cases whose path fingerprint stayed keep that freeze's values, only the new or
        changed ones are timed (MF_CASES); refused otherwise, saying why. The audit re-derives both parts."""
        knob_repo(self.repo)
        tdir = self.ready()
        rc, out = mf("freeze", "t1", "--add-cases")
        self.assertEqual(rc, 3, out)
        self.assertIn("commands.fingerprint 没设", out)
        fp = tdir / "tools" / "fp.py"  # the task's own tool: the cases come from the bench, the paths from the kernel
        fp.write_text("import hashlib, re, sys\nsrc, bench = open('kernel.py').read(), open('bench.py').read()\n"
                      "h = lambda *n: hashlib.sha256('|'.join(re.search('^%s = .*$' % x, src, re.M).group(0) "
                      "for x in n).encode()).hexdigest()[:12]\nfor c in re.findall(r'\\(\"(\\w+)\", [\\d.]+\\)', bench):\n"
                      "    print(f'MF_FP case={c} fp=' + (h('SPEED', 'LARGE') if c == 'large' else h('SPEED'))"
                      " + sys.argv[1:].count(c) * 'x')\n")
        self.ok("set", "t1", f"commands.fingerprint=python3 {fp}")
        self.ok("freeze", "t1")
        fz0 = self.st().freeze
        b = self.repo / "bench.py"  # a new case; the bench is not runtime code
        b.write_text(b.read_text().replace('("large", 1000.0)', '("large", 1000.0), ("huge", 3000.0)'))
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "huge case", cwd=self.repo)
        out = self.ok("freeze", "t1", "--add-cases", "--base", "HEAD")
        self.assertIn("增量冻结（--add-cases", out)
        self.assertNotIn("没有发现新 case", out)
        self.assertIn("沿用 3 个 case（指纹未变），计时 1 个（新增 1、指纹变了 0）", out)
        fz = self.st().freeze
        self.assertEqual((fz["cases"], fz["added"]["carried"], fz["added"]["new"], list(fz["runs"][0])),
                         (["huge"], ["large", "medium", "small"], ["huge"], ["huge"]))
        self.assertEqual({c: fz["baseline"][c] for c in fz0["baseline"]}, fz0["baseline"])
        self.assertAlmostEqual(fz["baseline"]["huge"], 3000, delta=30)
        self.assertIn("# MF_CASES=huge", (Path(fz["run"]) / "bench1" / "out.log").read_text())
        self.assertEqual(sorted(render.frozen_refs(self.st())), ["huge", "large", "medium", "small"])  # carried: earlier
        self.ok("set", "t1", f"commands.fingerprint=python3 {fp} medium")  # the fingerprint of medium changed
        out = self.ok("freeze", "t1", "--add-cases")
        self.assertIn("沿用 3 个 case（指纹未变），计时 1 个（新增 0、指纹变了 1）", out)
        self.assertIn("没有发现新 case：--add-cases 只从 commands.fingerprint 的输出认识新 case", out)
        self.assertEqual(self.st().freeze["cases"], ["medium"])
        self.ok("report", "t1")
        self.assertIn("- 通过：事件日志未被改动", (tdir / "REPORT.md").read_text())  # the audit re-derives both parts
        k = self.repo / "kernel.py"
        k.write_text(k.read_text().replace("SPEED = 1.0", "SPEED = 1.1"))
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "code", cwd=self.repo)
        rc, out = mf("freeze", "t1", "--add-cases", "--base", "HEAD")
        self.assertEqual(rc, 3, out)
        self.assertIn("运行时代码不同", out)

    def test_card_has_the_attempt_log_of_its_milestone(self):
        """用户 12-21 (D3): mf writes a 尝试记录 section into the card: one line per attempt of the milestone's lanes
        (after the previous milestone's prep, up to its own), failed ones too, "A<n> <idea, 60 chars> → <status or
        self-test speedup>", at most 15 lines then "…另有 N 次"; mf's own version goes into the commit, never into the
        entry document."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "git.lang=zh")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        idea = "unroll x4：假设访存受发射限制 → 改向量 load，" + "很长" * 40
        self.ok("try", "t1", "--lane", "L1", "--idea", idea)
        self.edit(tdir, "L1", r"2 \* x for", "2 * x + 1 for")
        self.ok("try", "t1", "--lane", "L1", "--idea", "激进重排")
        self.edit(tdir, "L1", r"2 \* x \+ 1 for", "2 * x for")
        for i in range(15):
            self.ok("try", "t1", "--lane", "L1", "--idea", f"小改 {i}", "--no-bench")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", "1")
        card = (tdir / "milestones" / "M1" / "card.md").read_text()
        log = card.split("**尝试记录**（mf 生成", 1)[1].split("**下一步**", 1)[0]
        a1 = render.fx(self.st().attempt(1)["speedup"])
        self.assertIn(f"\n- A1 {idea[:60]} → {a1}\n", log)  # the idea's first 60 characters
        self.assertIn("\n- A2 激进重排 → 正确性失败\n- A3 小改 0 → 通过\n", log)
        self.assertEqual((log.count("\n- A"), log.rstrip().splitlines()[-1]), (15, "- …另有 2 次"))
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")  # a card written from scratch: mf adds its own log
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        c1 = self.st().milestones["M1"]["close"]["commit"]
        msg = git("log", "-1", "--format=%B", c1, cwd=self.repo)
        self.assertIn("尝试记录（mf 生成", msg)
        self.assertIn("- A2 激进重排 → 正确性失败", msg)
        self.assertLess(msg.index("尝试记录"), msg.index("下一步"))
        self.assertNotIn("尝试记录", git("show", f"{c1}:docs/ENTRY.md", cwd=self.repo))
        self.ok("lane", "new", "t1", "L2", "--direction", "more")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        self.ok("ms", "prep", "t1", "M2", "--lane", "L2")
        log = (tdir / "milestones" / "M2" / "card.md").read_text().split("**尝试记录**", 1)[1].split("**下一步**", 1)[0]
        self.assertEqual(log.count("\n- A"), 1)  # only what came after M1's prep
        self.assertIn("- A18 1.6 → 1.", log)

    def test_path_kernel_table_in_the_card_and_the_report(self):
        """用户 12-21 (D1): a bench may print MF_KERNEL case= path= kernel= us= [tflops=] [tbps=] [peak_pct=]; mf keeps
        every arm's rows of an acceptance measurement and renders the 路径→kernel 表 (grouped by path, base µs → now µs,
        TFLOPS or TB/s, peak share; at most 12 rows, then "…另有 N 行") into the milestone's commit card and mf report.
        Without MF_KERNEL there is no table, and no freeze asks for it (用户 12-21: only when chasing an anomaly)."""
        self.ok("new", "t0", "--repo", self.repo, "--goal", "g", "--target", "1.5")
        self.ok("set", "t0", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', "gpu.pool=none", "freeze.repeats=2")
        self.assertNotIn("MF_KERNEL", self.ok("freeze", "t0"))
        b = self.repo / "bench.py"
        b.write_text(b.read_text() + (
            "for case, base_us in (('small', 10.0), ('medium', 100.0), ('large', 1000.0)):\n"
            "    print(f'MF_KERNEL case={case} path=moe kernel=gate_up us={base_us / 2 / kernel.SPEED:.4f} "
            "tflops={base_us * kernel.SPEED / 10:.2f}')\n"
            "    print(f'MF_KERNEL case={case} path=moe kernel=down us={base_us / 4 / kernel.SPEED:.4f} peak_pct=40')\n"
            "    for k in ('ar_read', 'ar_write', 'ar_sync'):\n"
            "        print(f'MF_KERNEL case={case} path=allreduce kernel={k} us={base_us / 20:.4f} "
            "tbps={kernel.SPEED:.2f}')\n"))
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "MF_KERNEL"],
                       cwd=self.repo, check=True)
        tdir = self.ready()
        self.assertEqual(len(self.st().freeze["kernels"]), 15)
        self.configure()
        self.ok("set", "t1", "git.lang=zh", "perf.peak_tbps=5")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.25")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.25")
        self.verify("L1")
        v = self.st().verifies[-1]
        self.assertEqual(sorted(v["kernels"]), ["A", "B"])
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.25", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        card = (tdir / "milestones" / "M1" / "card.md").read_text()
        table = card.split("**路径→kernel 表**（mf 生成", 1)[1].split("**", 1)[0]
        rows = [x for x in table.splitlines() if x.startswith("| ")][1:]
        self.assertEqual(len(rows), 12)
        self.assertIn("| 路径 | kernel | case | µs | TFLOPS 或 TB/s | 峰值占比 |", table)
        self.assertEqual([rows[i] for i in (0, 1, 5, 6)], [  # paths and kernels in the bench's order, the path once
            "| moe | gate_up | large | 500 → 400 | 125 TFLOPS | — |",
            "|  | gate_up | medium | 50 → 40 | 12.5 TFLOPS | — |",
            "|  | down | small | 2.5 → 2 | — | 40.0% |",
            "| allreduce | ar_read | large | 50 → 50 | 1.25 TB/s | 25.0% |"])  # the share from perf.peak_tbps
        self.assertEqual(table.rstrip().splitlines()[-1], "…另有 3 行")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")  # a card written from scratch: mf puts its table back
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        msg = git("log", "-1", "--format=%B", self.st().milestones["M1"]["close"]["commit"], cwd=self.repo)
        self.assertIn("路径→kernel 表（mf 生成", msg)
        self.assertIn("| gate_up | small | 5 → 4 |", msg)
        self.ok("report", "t1")
        rep = (tdir / "REPORT.md").read_text()
        self.assertIn("## 路径→kernel 表（mf 生成", rep)
        self.assertIn("…另有 3 行", rep)

    def test_path_kernel_table_names_what_it_did_not_time(self):
        """用户 12-21: a card's path→kernel table lists only the cases its acceptance measurement timed (what the
        milestone changed) and says how many it did not (same path fingerprint, carried; weight 0, not timed); mf report
        takes every case from its latest timing: the final measurement, the milestone it was carried from (沿用 M1) or
        the freeze (冻结), and only counts the weight-0 cases."""
        (self.repo / "bench.py").write_text(
            "import os\nimport random\n\nimport kernel\n\n"
            "rng = random.Random(int(os.environ.get('MF_SEED', '0')) ^ os.getpid())\n"
            "want = set(filter(None, os.environ.get('MF_CASES', '').split(',')))\n"
            "for case, base_us in (('small', 10.0), ('medium', 100.0), ('large', 1000.0), ('xl', 5000.0)):\n"
            "    if want and case not in want:\n"
            "        continue\n"
            "    s = kernel.SPEED * getattr(kernel, 'SPEED_' + case.upper(), 1.0)\n"
            "    for _ in range(5):\n"
            "        print(f'MF_METRIC case={case} value={base_us / s * (1 + rng.gauss(0, 0.002)):.4f} unit=us')\n"
            "    print(f'MF_KERNEL case={case} path=p_{case} kernel=k us={base_us / s:.4f}')\n")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "per-case speeds", cwd=self.repo)
        fp = 'for c in small medium large xl; do echo "MF_FP case=$c fp=$(grep "^SPEED_${c^^} = " kernel.py | sha1sum)"; done'
        self.ok("new", "t1", "--repo", self.repo, "--goal", "toy", "--target", "1.5")
        self.ok("set", "t1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                f"commands.fingerprint={fp}", 'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py"]',
                "gpu.pool=none", "verify.pairs=2", "freeze.repeats=2", "lanes.approach=off", 'metric.weights={"medium": 0}')
        self.ok("brief", "t1", "--ask", "understood?")
        self.ok("decide", "t1", "--gate", "spec", "yes")
        self.ok("freeze", "t1")
        tdir = task_dir_of("t1")
        self.configure()
        self.ok("set", "t1", "git.lang=zh")
        for lane, mid, line in (("L1", "M1", "SPEED_SMALL = 1.25"), ("L2", "M2", "SPEED_LARGE = 1.6")):
            self.ok("lane", "new", "t1", lane, "--direction", line)
            k = tdir / "wt" / lane / "kernel.py"
            k.write_text(k.read_text() + line + "\n")
            self.ok("try", "t1", "--lane", lane, "--idea", line)
            if mid == "M1":
                for m in ("M1", "M2"):
                    self.ok("ms", "plan", "t1", m, "--title", m, "--type", "perf", "--expect", "1.1", "--goal", "G1")
            self.ok("ms", "prep", "t1", mid, "--lane", lane)
            card = (tdir / "milestones" / mid / "card.md").read_text()
            table = card.split("**路径→kernel 表**（mf 生成", 1)[1].split("\n**", 1)[0]
            self.assertEqual([x for x in table.splitlines() if x.startswith("| p_")],
                             ["| p_small | k | small | 10 → 8 | — | — |"] if mid == "M1" else
                             ["| p_large | k | large | 1000 → 625 | — | — |"])  # not the carried sentinels either
            self.assertEqual(table.rstrip().splitlines()[-1], "其余 2 个 case 指纹未变、沿用；1 个权重 0 未测")
            self.review("t1", mid, tdir, tdir / "wt" / "_ms")
            self.ok("ms", "close", "t1", mid, "--next", "M2" if mid == "M1" else "done")
        msg = git("log", "-1", "--format=%B", self.st().milestones["M1"]["close"]["commit"], cwd=self.repo)
        self.assertIn("| p_small | k | small | 10 → 8 | — | — |\n其余 2 个 case 指纹未变、沿用；1 个权重 0 未测", msg)
        self.ok("report", "t1")
        rep = (tdir / "REPORT.md").read_text().split("## 路径→kernel 表（mf 生成", 1)[1].split("\n## ", 1)[0]
        self.assertIn("没计时的 case 取最近一次计时，括号里是来源）", rep)
        self.assertEqual([x for x in rep.splitlines() if x.startswith("| p_")],
                         ["| p_small | k | small | 10 → 8（沿用 M1） | — | — |",
                          "| p_large | k | large | 1000 → 625 | — | — |",
                          "| p_xl | k | xl | 5000（冻结） | — | — |"])
        self.assertIn("\n1 个 case 权重 0，不进表\n", rep)

    def test_card_starts_with_the_judgement(self):
        """用户 12-21 (K5): the card skeleton opens with 「## 判断卡」: 瓶颈类型 «…»; 占可达峰值 and ÷参考 filled by mf from the
        candidate arm of the milestone's acceptance measurement (median, lowest / slowest); ATT from the latest mf note
        --kind att of each lane of the milestone (else «…»); 下一步 / 结论 «…». The commit message opens with it."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "git.lang=zh", "perf.peak_tbps=1")
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("note", "t1", "--lane", "L1", "--kind", "att", "预期 0.2 TB/s；实测 0.26 TB/s；差距去向 无；结论：继续")
        self.ok("note", "t1", "--lane", "L1", "--kind", "att", "预期 0.3 TB/s；实测 0.26 TB/s；差距去向 VMEM 等待；结论：接受")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        card = (tdir / "milestones" / "M1" / "card.md").read_text()
        head = card.split("\n\n### M1 · ", 1)[0].splitlines()
        self.assertEqual(head[0], "## 判断卡")
        self.assertEqual(len(head), 6)
        self.assertEqual(head[1], "- 瓶颈类型：«算力 / 带宽 / 延迟受限，依据»")
        self.assertRegex(head[2], r"^- 占可达峰值：中位 2[5-7]%（最低 2\d% \w+）$")  # 0.26 TB/s of 1 TB/s
        self.assertRegex(head[3], r"^- ÷参考：中位 1\.5\d×（最慢 1\.5\d× \w+）$")  # the reference 1.2 × base, 1.3× faster
        self.assertEqual(head[4], "- ATT：L1：预期 0.3 TB/s；实测 0.26 TB/s；差距去向 VMEM 等待；结论：接受")  # the latest
        self.assertEqual(head[5], "- 下一步 / 结论：«…»")
        p = tdir / "milestones" / "M1" / "card.md"
        p.write_text(card.replace("«算力 / 带宽 / 延迟受限，依据»", "带宽受限").replace("- 下一步 / 结论：«…»", "- 下一步 / 结论：接受")
                     .replace("**做了什么**: «", "**做了什么**: x«").split("**做了什么**")[0] + "**做了什么**: 向量 load\n")
        self.ok("ms", "review", "t1", "M1", "--session", "w1", "--card", p, "-m", "x")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        msg = git("log", "-1", "--format=%B", self.st().milestones["M1"]["close"]["commit"], cwd=self.repo)
        self.assertTrue(msg.split("\n\n", 1)[1].startswith("判断卡\n- 瓶颈类型：带宽受限\n- 占可达峰值：中位 2"), msg)

    def test_card_length_counts_what_the_writer_wrote(self):
        """12-21: the card's 60-line reminder counts what a person wrote, not the 判断卡 nor mf's 尝试记录 and 路径→kernel 表; the
        self-check prompt of a milestone that is not the last one points to the approach card template and the common
        mistakes."""
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "more", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertIn("按自检清单（对照方案卡：模板 templates/APPROACH.md，常见错误 skills/myflow-kernel-opt/common-mistakes.md）",
                      out)
        card = tdir / "milestones" / "M1" / "card.md"
        self.assertIn("\n- Share of the reachable peak: — (no reference / perf.peak_* not set)\n", card.read_text())  # K5
        self.assertIn("\n- ATT: «", card.read_text())  # no mf note --kind att yet
        judged = "## 判断卡\n- 瓶颈类型：带宽\n- 占可达峰值：—\n- ÷参考：—\n- ATT：—\n- 下一步 / 结论：接受\n\n"
        mine = judged + "### M1\n**What**: raise SPEED\n" + "detail\n" * 56
        theirs = ("**尝试记录**（mf 生成）：\n" + "- A1 x → 1.3×\n" * 15 + "**路径→kernel 表**（mf 生成）：\n\n"
                  + "| p | k | c | 1 → 1 | — | — |\n" * 13 + "…另有 2 行\n")
        card.write_text(mine + theirs)
        out = self.ok("ms", "review", "t1", "M1", "--session", "w1", "--card", card, "-m", "x")
        self.assertNotIn("卡片人写的部分", out)  # 58 lines of 91
        card.write_text(mine + "more\n" * 3 + theirs)
        out = self.ok("ms", "review", "t1", "M1", "--session", "w1", "--card", card, "-m", "x")
        self.assertIn("卡片人写的部分 61 行 > 60（不算判断卡与 mf 生成的尝试记录、路径→kernel 表）", out)

    def test_irreversible_steps_wait_for_the_user_to_confirm_a_default(self):
        """用户 12-21 (A1): while a decision taken by a default answer is unconfirmed, the irreversible steps wait: any push
        (mf ms push; mf ms close keeps the milestone and leaves its push), a re-freeze (--add-cases too), mf ms revoke,
        mf report --done, mf set of goal / contract / tolerance keys (the user's own mf set --by user goes); reversible
        work goes on; the user's mf decide confirms it."""
        from myflow import asks
        tdir, wt, c1 = self.milestone1()  # M1 closed and pushed, M2 planned
        self.ok("brief", "t1", "--ask", "--default", "M2 做 prefetch", "M2 做 prefetch 还是 tile？")
        key = self.st().pending_gates()[0]["key"]
        self.assertEqual([x["gate"] for x in asks.apply_due(tdir, time.time() + 31 * 60)], [key])
        self.ok("lane", "new", "t1", "L2", "--direction", "prefetch")  # reversible work goes on
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        self.ok("ms", "prep", "t1", "M2", "--lane", "L2")
        self.review("t1", "M2", tdir, wt)
        out = self.ok("ms", "close", "t1", "M2", "--next", "done")
        self.assertIn(f"⏸ 没有推送：推送不可撤回，要等用户确认按默认答案超时生效的决定：【{key}】默认「M2 做 prefetch」", out)
        self.assertEqual((self.st().milestones["M2"]["status"], self.st().milestones["M2"]["pushed"]), ("done", False))
        for args, what in ((("ms", "push", "t1"), "推送"), (("freeze", "t1"), "冻结后再冻结"),
                           (("freeze", "t1", "--add-cases"), "冻结后再冻结（--add-cases）"),
                           (("ms", "revoke", "t1", "M2", "--why", "x"), "撤销 M2（集成分支回退、删 tag）"),
                           (("report", "t1", "--done"), "mf report --done（结束任务）"),
                           (("set", "t1", "metric.target=1.3"), "mf set metric.target（改目标、度量契约或放宽验收）"),
                           (("set", "t1", "tests.golden_growth=5"), "mf set tests.golden_growth（改目标、度量契约或放宽验收）"),
                           (("set", "t1", "commands.bench=python3 bench.py --all"),
                            "mf set commands.bench（改目标、度量契约或放宽验收）")):
            rc, out = mf(*args)
            self.assertEqual(rc, 3, (args, out))
            self.assertIn(f"{what}不可撤回，要等用户确认", out)
            self.assertIn("mf decide t1 --gate <key>", out)
        self.ok("set", "t1", "doc.max_lines=200")  # nothing irreversible
        self.ok("set", "t1", "metric.min_improve=0.03", "--by", "user")  # the user's own word
        self.assertIn("若与默认答案不同，撤回按默认做的部分", self.ok("decide", "t1", "--gate", key, "做 prefetch"))
        self.assertIn("已推送 M2", self.ok("ms", "push", "t1"))
        self.ok("report", "t1", "--done")

    def test_report_states_the_shipped_milestone_not_the_best_verify(self):
        """The final result is the latest closed milestone's cumulative verify (the code that was pushed); a faster
        verify that never closed (or a later milestone traded speed away with approval) is only mentioned."""
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "await-user")
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")
        self.verify("L2")  # faster, but never shipped
        self.ok("report", "t1")
        report = (tdir / "REPORT.md").read_text()
        final = report.split("## 最终结果（验收测量）", 1)[1].split("\n\n", 2)
        self.assertIn("最后收尾的里程碑 M1（推送的代码）", final[0] + final[1])
        self.assertRegex(final[0] + final[1], r"\*\*1\.[23]\d*×\*\*")
        self.assertIn("最佳验收值：1.", report)
        self.assertIn("不是推送的代码", report)
        c1 = self.st().milestones["M1"]["close"]["commit"]
        self.assertIn("累计 1.", git("show", f"{c1}:docs/ENTRY.md", cwd=self.repo))

    def test_unchanged_paths_are_not_timed_again(self):
        """用户 12-20: commands.fingerprint prints a path fingerprint per case (CPU only); the freeze records the base's.
        mf try times only the cases whose fingerprint left the lane start's (MF_CASES) and carries the others' numbers
        (the frozen values, or the start milestone's candidate arm); the three-arm acceptance measurement does not time
        the cases whose fingerprint is the previous milestone's (increment 1.000, cumulative carried), except
        verify.sentinels of them in the first round: one off by more than the bar and every case is timed."""
        knob_repo(self.repo)
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "commands.fingerprint=python3 fp.py")
        self.assertIn("路径指纹：3/3 个 case", self.ok("freeze", "t1"))
        fz = self.st().freeze
        self.assertEqual(sorted(fz["fp"]), ["large", "medium", "small"])
        self.edit(tdir, "L1", r"^LARGE = .*", "LARGE = 1.5")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "large only")
        a = self.st().attempts[-1]
        self.assertIn("2 个未变（指纹相同，沿用冻结基线的数）", out)
        self.assertEqual(a["carried"], {c: fz["baseline"][c] for c in ("small", "medium")})
        self.assertEqual(a["bench"]["cases"], ["large"])
        self.assertIn("# MF_CASES=large", Path(a["bench"]["log"]).read_text())
        self.assertEqual((a["per_case"]["small"], round(a["per_case"]["large"], 1)), (1.0, 1.5))
        self.ok("ms", "plan", "t1", "M1", "--title", "large", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "await-user")
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "M1")
        m1v = self.st().milestones["M1"]["prep"]["cum"]["v"]
        # a lane whose change the fingerprints miss (a later SPEED line): mf try carries every case ...
        self.ok("lane", "new", "t1", "L2", "--direction", "speed, missed by the fingerprints")
        p = tdir / "wt" / "L2" / "kernel.py"
        p.write_text(p.read_text() + "SPEED = SPEED * 1.2\n")
        self.ok("try", "t1", "--lane", "L2", "--idea", "all faster")
        a = self.st().attempts[-1]
        self.assertEqual((sorted(a["carried"]), "bench" in a, a["carried_from"]["label"]),
                         (["large", "medium", "small"], False, "M1"))
        # ... the acceptance measurement's sentinels catch it and time every case
        self.ok("ms", "plan", "t1", "M2", "--title", "speed", "--type", "perf", "--expect", "1.2", "--goal", "G1")
        self.ok("decide", "t1", "--gate", "plan@R2", "go")
        out = self.ok("ms", "prep", "t1", "M2", "--lane", "L2")
        self.assertIn("不信指纹，全部计时", out)
        cum, inc = self.st().verifies[-2:]
        self.assertIn("哨兵", inc["fp_distrust"])
        self.assertNotIn("carried", inc)
        self.assertAlmostEqual(inc["speedup"], 1.2, delta=0.05)
        self.assertIn("哨兵偏离：全部计时（测量可疑）", render.how_measured(inc))
        # 用户 12-21 (B3): the measurement is suspect; the fingerprints just proved wrong, so the differences count as
        # measured (no measurement problems: a slower case still gates the prep); the verdict is as before
        self.assertTrue(inc["suspect"].startswith("测量可疑：哨兵"))
        self.assertEqual((inc.get("fp_problem"), inc["faster"], cum.get("fp_problem")),
                         (None, ["large", "medium", "small"], None))
        self.assertIn("⚠ 测量可疑：哨兵", out)
        self.assertNotIn("测量问题", out)
        self.ok("ms", "drop", "t1", "M2", "measured; redo the honest way")
        self.ok("lane", "set", "t1", "L2", "--status", "abandoned", "--reason", "fingerprints missed it")
        # an honest change: only the large case is timed, the others are carried from M1 (sentinels agree)
        self.ok("lane", "new", "t1", "L3", "--direction", "large more")
        self.edit(tdir, "L3", r"^LARGE = .*", "LARGE = 2.0")
        self.ok("try", "t1", "--lane", "L3", "--idea", "large 2.0")
        a = self.st().attempts[-1]
        m1 = next(v for v in self.st().verifies if v["n"] == m1v)
        self.assertEqual(a["carried"], {c: m1["per_case"][c]["b"] for c in ("small", "medium")})
        self.ok("ms", "plan", "t1", "M3", "--title", "large 2.0", "--type", "perf", "--expect", "1.1", "--goal", "G1",
                "--over-limit", "测试")
        out = self.ok("ms", "prep", "t1", "M3", "--lane", "L3")
        self.assertIn("2 个与 M1 相同、不计时（增量记 1.000，累计沿用 V", out)
        cum, inc = [v for v in self.st().verifies if v.get("arms") == 3][-2:]
        self.assertEqual((cum["carried"], inc["carried"], inc["carried_v"]), (["medium", "small"], ["medium", "small"], m1v))
        self.assertEqual(inc["per_case"]["small"]["speedup"], 1.0)
        self.assertEqual(cum["per_case"]["small"]["speedup"], m1["per_case"]["small"]["speedup"])
        self.assertAlmostEqual(inc["per_case"]["large"]["speedup"], 2.0 / 1.5, delta=0.05)
        self.assertEqual(sorted(inc["sentinels"]), ["medium", "small"])
        arms = json.loads((Path(inc["run"]) / "abba.json").read_text())["arms"]
        self.assertEqual([(x["round"], x["cases"]) for x in arms][3:], [(2, ["large"])] * 3)  # round 1 had everything
        self.assertIn("2 个 case 指纹未变、沿用 V", render.how_measured(inc))
        self.assertIn("审计通过", self.ok("report", "t1"))

    def test_acceptance_measurement_refines_only_the_unclear_cases(self):
        """用户 12-20: the three-arm measurement times every case 2 rounds (one A P B, one B P A), then only the cases it
        cannot call yet (increment |Δ| between verify.decide_lo and decide_hi, MF_CASES) up to verify.pairs; each case
        keeps its own rounds; an explicit --pairs N times every case N rounds."""
        knob_repo(self.repo)
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "verify.pairs=4")
        self.edit(tdir, "L1", r"^LARGE = .*", "LARGE = 1.5")
        self.ok("try", "t1", "--lane", "L1", "--idea", "large 1.5")
        self.ok("ms", "plan", "t1", "M1", "--title", "large", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "large a bit", "--type", "perf", "--expect", "1.01", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        self.ok("lane", "set", "t1", "L1", "--status", "done", "--reason", "M1")
        self.ok("lane", "new", "t1", "L2", "--direction", "large +2.5%")
        self.edit(tdir, "L2", r"^LARGE = .*", "LARGE = 1.5375")
        self.ok("try", "t1", "--lane", "L2", "--idea", "large +2.5%")
        rc, out = mf("ms", "prep", "t1", "M2", "--lane", "L2")
        self.assertEqual(rc, 3, out)  # +0.8% overall is no gain for a perf milestone; the measurement is what we look at
        self.assertIn("先粗后细：2 轮后看不清的 1 个 case 补到 4 轮：large", out)
        cum, inc = self.st().verifies[-2:]
        self.assertEqual((inc["refined"], inc["rounds"], inc["pairs"]), (["large"], {"min": 2, "max": 4}, 4))
        self.assertEqual({c: d["rounds"] for c, d in inc["per_case"].items()}, {"large": 4, "medium": 2, "small": 2})
        self.assertEqual(len(cum["per_case"]["large"]["ratios"]), 4)
        arms = json.loads((Path(inc["run"]) / "abba.json").read_text())["arms"]
        self.assertEqual([x["cases"] for x in arms], [None] * 6 + [["large"]] * 6)
        self.assertIn("三方交替 2–4 轮（先粗后细）", render.how_measured(inc))
        p = tdir / "wt" / "L2" / "kernel.py"
        p.write_text(p.read_text() + "# again\n")
        self.ok("try", "t1", "--lane", "L2", "--idea", "same, other code")
        mf("ms", "prep", "t1", "M2", "--lane", "L2", "--attempt", self.st().attempts[-1]["n"], "--pairs", "3")
        inc = self.st().verifies[-1]
        self.assertEqual((inc["rounds"], inc.get("refined")), ({"min": 3, "max": 3}, None))
        self.assertIn("审计通过", self.ok("report", "t1"))

    def test_first_milestone_measurement_skips_and_refines_too(self):
        """用户 12-20: the two-arm measurement against the frozen base (the first milestone after the freeze: its previous
        milestone is the frozen base) does not time the cases whose path fingerprint is the base's either (cumulative =
        incremental = 1.000, carried; verify.sentinels of them timed in the first pair), times the others one round
        trip (A B, B A) and only the unclear ones up to verify.pairs; an explicit --pairs N times every case N pairs."""
        knob_repo(self.repo)
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "commands.fingerprint=python3 fp.py", "verify.pairs=4")
        self.ok("freeze", "t1")
        self.edit(tdir, "L1", r"^LARGE = .*", "LARGE = 1.025")  # +2.5% on the large case only: unclear after a trip
        self.ok("try", "t1", "--lane", "L1", "--idea", "large +2.5%")
        self.ok("ms", "plan", "t1", "M1", "--title", "large", "--type", "perf", "--expect", "1.01", "--goal", "G1")
        rc, out = mf("ms", "prep", "t1", "M1", "--lane", "L1")
        self.assertEqual(rc, 3, out)  # +0.8% overall is no gain for a perf milestone; the measurement is what we look at
        self.assertIn("2 个与冻结基线相同、不计时（累计 = 增量 = 1.000）", out)
        self.assertIn("先粗后细：2 对后看不清的 1 个 case 补到 4 对：large", out)
        v = self.st().verifies[-1]
        self.assertEqual((v["carried"], sorted(v["sentinels"]), v["refined"], v["rounds"]),
                         (["medium", "small"], ["medium", "small"], ["large"], {"min": 4, "max": 4}))
        self.assertEqual((v["per_case"]["small"]["speedup"], v["per_case"]["small"]["carried"]), (1.0, True))
        self.assertAlmostEqual(v["per_case"]["large"]["speedup"], 1.025, delta=0.01)
        arms = json.loads((Path(v["run"]) / "abba.json").read_text())["arms"]
        self.assertEqual([(x["round"], x["arm"], x["cases"]) for x in arms],
                         [(1, "A", None), (1, "B", None)] + [(r, arm, ["large"]) for r in (2, 3, 4)
                                                             for arm in (("B", "A") if r % 2 == 0 else ("A", "B"))])
        self.assertIn("ABBA 4 对，2 个 case 与冻结基线指纹相同（记 1.000）", render.how_measured(v))
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text() + "# again\n")
        self.ok("try", "t1", "--lane", "L1", "--idea", "same, other code")
        mf("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", self.st().attempts[-1]["n"], "--pairs", "3")
        v = self.st().verifies[-1]
        self.assertEqual((v["rounds"], v.get("carried"), v.get("refined"), v["fp_note"]),
                         ({"min": 3, "max": 3}, None, None, "显式 --pairs：全部 case 计时"))
        self.assertIn("审计通过", self.ok("report", "t1"))

    def test_bootstrap_new_operator_then_freeze_at_m0(self):
        entry = "docs/设计.md"  # non-ASCII paths must survive git's path quoting
        entry_doc(self.repo, entry, "b1")
        self.ok("new", "b1", "--repo", self.repo, "--goal", "new op")
        self.ok("set", "b1", "commands.correctness=python3 test_kernel.py", "commands.bench=python3 bench.py",
                'scope.allow=["kernel.py"]', 'scope.protect=["bench.py","test_kernel.py"]', "gpu.pool=none",
                "freeze.repeats=2", f"doc.entry={entry}", 'tests.paths=["test_kernel.py"]')
        tdir = self.tmp / "home" / "tasks" / "b1"
        rc, out = mf("ms", "bootstrap", "b1")
        self.assertEqual(rc, 3, out)  # build the functional version only after the requirements are confirmed
        self.ok("brief", "b1", "--ask", "understood?")
        self.ok("decide", "b1", "--gate", "spec", "yes")
        self.ok("ms", "bootstrap", "b1")
        self.assertEqual(self.st("b1").phase, "bootstrap")  # not "still aligning requirements" for hours
        (tdir / "wt" / "_bootstrap" / "newop.py").write_text("def newop(x):\n    return x\n")
        out = self.ok("ms", "plan", "b1", "M0", "--type", "feature", "--title", "functional newop", "--ask")
        self.assertIn("gate【bootstrap】", out)  # a functional-version plan, not the R1 performance plan
        self.ok("decide", "b1", "--gate", "bootstrap", "ok")
        self.ok("ms", "prep", "b1", "M0", "--bootstrap")
        self.review("b1", "M0", tdir, tdir / "wt" / "_ms", entry=entry)
        out = self.ok("ms", "close", "b1", "M0", "--next", "await-user")
        self.assertIn("未配置 git.url", out)
        m0 = self.st("b1").milestones["M0"]["close"]["commit"]
        self.assertEqual(git("show", f"{m0}:newop.py", cwd=self.repo).splitlines()[0], "def newop(x):")
        self.assertIn("由 mf 生成", git("show", f"{m0}:{entry}", cwd=self.repo))  # at its non-ASCII path
        # a second pre-freeze feature milestone builds on M0 (the bootstrap worktree was aligned to it)
        bwt = tdir / "wt" / "_bootstrap"
        self.assertEqual(git("rev-parse", "HEAD", cwd=bwt), m0)
        (bwt / "newop.py").write_text("def newop(x):\n    return 2 * x\n")
        self.ok("ms", "plan", "b1", "M1", "--type", "feature", "--title", "newop v2")
        self.ok("ms", "prep", "b1", "M1", "--bootstrap")
        self.review("b1", "M1", tdir, tdir / "wt" / "_ms", entry=entry)
        self.ok("ms", "close", "b1", "M1", "--next", "await-user")
        m1 = self.st("b1").milestones["M1"]["close"]["commit"]
        self.assertEqual(git("rev-parse", f"{m1}^", cwd=self.repo), m0)
        self.ok("freeze", "b1")
        self.assertEqual(self.st("b1").freeze["base"], m1)
        self.assertEqual(self.st("b1").phase, "freeze")
        self.assertFalse(self.st("b1").gate_ok("plan", 1))  # still has to ask the user for the performance plan
        self.ok("lane", "new", "b1", "L1", "--direction", "speed")
        self.assertEqual(self.st("b1").lanes["L1"]["start"], m1)


class RelayAndProgressTest(MilestoneBase):
    """The user must actually be asked, and silence must be explained by evidence (not by the agent's prose)."""

    def test_gate_opened_by_mf_must_be_relayed(self):
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "await-user")
        st = self.st()
        key = next(g["key"] for g in st.pending_gates() if g["key"].startswith("push:"))
        self.assertIsNone(st.gates[key]["asked_t"])  # mf opened it: recorded, but nobody asked the user yet
        now = time.time()
        self.assertEqual({a["code"]: a["level"] for a in guard.alerts(st, now)}.get("gate_unasked"), "warn")
        self.assertEqual({a["code"]: a["level"] for a in guard.alerts(st, now + 31 * 60)}.get("gate_unasked"), "crit")
        self.assertIn("还没问用户", self.ok("note", "t1", "waiting for the review"))
        self.assertNotIn("还没问用户", self.ok("note", "t1", "--lane", "L1", "x"))  # a lane agent cannot ask the user
        rc, out = mf("brief", "t1", "--gate", "push:nope", "推送？")
        self.assertEqual(rc, 2, out)
        self.ok("brief", "t1", "--gate", key, "M1 推送到 feat/t1？")
        st = self.st()
        self.assertEqual(st.gates[key]["asked_via"], "chat")
        al = guard.alerts(st, now + 3 * 3600)
        codes = {a["code"] for a in al}
        self.assertNotIn("gate_unasked", codes)
        self.assertIn("问过你", next(a["msg"] for a in al if a["code"] == "gate"))
        self.assertIn("await_user", codes)  # silent because it waits for the user, not because it is stuck
        self.assertNotIn("stale", codes)
        self.ok("decide", "t1", "--gate", key, "推吧")
        rc, out = mf("brief", "t1", "--gate", key, "推送？")
        self.assertEqual(rc, 2, out)  # no longer pending

    def test_unreported_progress_spin_and_silent_work_are_told_apart(self):
        tdir = self.ready(spin_min=0.02)  # 1.2 s so the test can wait it out
        self.ok("brief", "t1", "plan approved; starting L1")
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        later = time.time() + 2 * 3600
        al = {a["code"]: a for a in guard.alerts(self.st(), later)}
        self.assertEqual(al["no_report"]["level"], "warn")
        self.assertIn("不是空转", al["no_report"]["msg"])
        self.ok("brief", "t1", "--lane", "L1", "lane note")  # a lane brief is not the orchestrator telling the user
        self.assertIn("no_report", {a["code"] for a in guard.alerts(self.st(), later)})
        self.ok("brief", "t1", "A1 measured; next: tile 256")
        self.assertNotIn("no_report", {a["code"] for a in guard.alerts(self.st(), later)})
        self.assertIn("最后向你汇报：", render.status_md(self.st()))
        # alive (still calling mf) but no recorded progress and no file changes for longer than spin_min
        time.sleep(1.5)
        self.ok("note", "t1", "--lane", "L1", "still thinking")
        self.assertEqual({a["code"]: a["level"] for a in guard.alerts(self.st())}.get("spin"), "warn")
        # files changing in a worktree: working, the step is just not recorded yet
        p = tdir / "wt" / "L1" / "kernel.py"
        p.write_text(p.read_text() + "# wip\n")
        guard._EVIDENCE.clear()  # same events, new files: drop the per-process scan cache
        codes = {a["code"]: a["level"] for a in guard.alerts(self.st())}
        self.assertNotIn("spin", codes)
        self.assertEqual(codes.get("no_record"), "info")
        # no mf call for 2 h, but the worktree changed a minute ago: silent, not stuck
        t2 = time.time() + 2 * 3600
        os.utime(p, (t2 - 60, t2 - 60))
        guard._EVIDENCE.clear()
        codes = {a["code"]: a["level"] for a in guard.alerts(self.st(), t2)}
        self.assertEqual(codes.get("no_record"), "warn")
        self.assertNotIn("stale", codes)
        os.utime(p, (time.time() - 10, time.time() - 10))
        (tdir / "wt" / "_baseline" / "scratch.txt").write_text("mf-managed worktrees are no evidence\n")
        guard._EVIDENCE.clear()
        self.assertEqual({a["code"]: a["level"] for a in guard.alerts(self.st(), t2)}.get("stale"), "crit")

    def test_phases_follow_actions_and_plan_is_asked_only_off_promise(self):
        """User request 11-22: no manual phase steps; the plan is shown, and asked only when it leaves the promise."""
        tdir, wt, c1 = self.milestone1()  # M1 closed and pushed with the promise "next: M2"
        self.assertEqual(self.st().phase, "integrate")  # prep moved it
        self.assertNotIn("verify", render.shown_phases(self.st()))  # no action enters it: not drawn as a skipped step
        self.ok("ms", "plan", "t1", "M2", "--title", "speed 1.6", "--hours", "2")  # an update in the same direction
        self.assertEqual((self.st().phase, self.st().round), ("plan", 2))  # a new round starts
        self.ok("lane", "new", "t1", "L2", "--direction", "more speed")
        st = self.st()
        self.assertEqual(st.phase, "implement")
        self.assertEqual(st.gates["plan@R2"]["state"], "approved")
        self.assertIn("只通知", st.decisions[-1]["text"])
        self.assertEqual(st.pending_gates(), [])
        self.edit(tdir, "L2", r"^SPEED = .*", "SPEED = 1.6")
        self.ok("try", "t1", "--lane", "L2", "--idea", "1.6")

    def test_first_plan_is_only_shown_not_asked(self):
        """用户 12-20: while no milestone has been pushed, mf ms plan opens no plan gate: the plan is recorded as shown
        (已通知，未等批准) and lanes start right away, also with --ask; later plans that leave the pushed promise are still
        asked (test_plan_that_leaves_the_promise_is_asked)."""
        self.ready(lane=False)
        self.configure()
        out = self.ok("ms", "plan", "t1", "M1", "--title", "speed", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.assertIn("第一次计划只通知、不等批准（用户 12-20）：已记为「已通知，未等批准」", out)
        st = self.st()
        self.assertEqual((st.gates["plan@R1"]["state"], st.pending_gates()), ("approved", []))
        self.assertEqual((st.decisions[-1]["by"], st.decisions[-1]["text"]), ("mf", ms.FIRST_PLAN))
        self.assertIn("不需要问用户：第一次计划只通知", self.ok("ms", "plan", "t1", "M1", "--ask"))
        self.assertEqual(self.st().pending_gates(), [])
        self.ok("lane", "new", "t1", "L1", "--direction", "speed")
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        self.assertEqual(self.st().phase, "implement")

    def test_plan_that_leaves_the_promise_is_asked(self):
        tdir, wt, c1 = self.milestone1()
        self.ok("ms", "plan", "t1", "M2", "--title", "analysis first", "--why", "换方向：先做分析")
        self.ok("lane", "new", "t1", "L2", "--direction", "analysis")
        self.assertEqual(self.st().phase, "plan")  # the gate holds the phase
        rc, out = mf("try", "t1", "--lane", "L2", "--idea", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("改过计划", out)
        out = self.ok("ms", "plan", "t1", "M2", "--ask")
        self.assertIn("gate【plan@R2】已挂起", out)
        self.ok("decide", "t1", "--gate", "plan@R2", "同意先做分析")
        self.ok("try", "t1", "--lane", "L2", "--idea", "x")

    def test_await_returns_when_the_orchestrator_must_act(self):
        tdir = self.ready()
        out = self.ok("await", "t1", "--max-min", "0.003", "--poll-s", "0.05")  # ~0.2 s with nothing to do
        self.assertIn("没有需要编排者处理的事", out)
        self.ok("steer", "t1", "please also check T=48")  # a user message for the orchestrator
        self.assertIn("用户留言 #1", self.ok("await", "t1", "--max-min", "5", "--poll-s", "0.05"))
        self.ok("note", "t1", "--ack", "1", "will do")
        append_event(tdir, "brief", "confirm the push target", by="mf", phase="push:x", round=1, ask=True)
        self.assertIn("还没问用户", self.ok("await", "t1", "--max-min", "5", "--poll-s", "0.05"))
        n = len(self.st().events)  # await itself records nothing (it is not agent activity)
        self.ok("await", "t1", "--max-min", "5", "--poll-s", "0.05")
        self.assertEqual(len(self.st().events), n)

    def test_delegation_decides_by_default_and_lists_it(self):
        """User 11-21: "for the next 10 hours, decide questions by the defaults" -- such decisions stay listed."""
        tdir = self.ready()
        rc, out = mf("decide", "t1", "--default", "按推荐项")
        self.assertEqual(rc, 3, out)  # no delegation in force: the user must be asked
        words = "接下来的10个小时中如有问题要确认按照默认值进行"
        self.ok("decide", "t1", "--delegate", "10", words)
        ms._open_gate(self.st(), "push:abcd1234", "推送到 X？")
        al = {a["code"]: a for a in guard.alerts(self.st())}
        self.assertIn("--default", al["gate_unasked"]["msg"])  # await still wakes the orchestrator to decide it
        self.assertIn("delegated", al)
        self.ok("decide", "t1", "--gate", "push:abcd1234", "--default", "推送到已批准的目标（推荐项）")
        st = self.st()
        self.assertEqual(st.gates["push:abcd1234"]["state"], "approved")
        self.assertEqual([(d["text"], d["quote"]) for d in st.default_decisions()], [("推送到已批准的目标（推荐项）", words)])
        self.assertIn("按默认值代你决定", (tdir / "STATUS.md").read_text())
        self.assertIn("决策（按默认值·用户授权）", (tdir / "STATUS.md").read_text())
        self.ok("decide", "t1", "--delegate", "0", "回来了")
        rc, out = mf("decide", "t1", "--default", "x")
        self.assertEqual(rc, 3, out)
        self.assertIn("推送到已批准的目标", render.status_md(self.st()))  # still listed for the user after it ended
        self.assertNotIn("delegated", {a["code"] for a in guard.alerts(self.st())})

    def test_long_spec_phase_is_pace_not_spin(self):
        self.ok("new", "s1", "--repo", self.repo)
        later = time.time() + 5 * 3600
        self.assertNotIn("no_report", {a["code"] for a in guard.alerts(self.st("s1"), later)})  # creating it is not progress
        self.ok("note", "s1", "--kind", "survey", "read the upstream kernels")
        al = {a["code"]: a for a in guard.alerts(self.st("s1"), later)}
        self.assertEqual(al["phase_long"]["level"], "info")
        self.assertNotIn("打转", al["phase_long"]["msg"])
        self.assertIn("还从没汇报过", al["no_report"]["msg"])

    def test_stale_push_gates_and_test_reasons_follow_the_content(self):
        tdir = self.ready()
        self.configure()
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "prep", "t1", "M1", "--lane", "L1")
        wt = tdir / "wt" / "_ms"
        tk = wt / "test_kernel.py"
        base_tk = tk.read_text()
        d = tdir / "milestones" / "M1"
        (d / "card.md").write_text("### M1\n**What**: raise SPEED\n")
        tk.write_text(base_tk + "assert kernel.run([1]) == [2]\n")
        self.ok("ms", "review", "t1", "M1", "--session", "rv", "--card", d / "card.md", "--tests-why", "加 [1]")
        first = self.st().milestones["M1"]["roles"]["review"]["tests_key"]
        tk.write_text(base_tk + "assert kernel.run([1]) == [2]\nassert kernel.run([0]) == [0]\n")
        rc, out = mf("ms", "review", "t1", "M1", "--session", "rv", "--card", d / "card.md")
        self.assertEqual(rc, 3, out)  # the reason given for the old content does not carry over
        self.ok("ms", "review", "t1", "M1", "--session", "rv", "--card", d / "card.md", "--tests-why", "加 [0]")
        self.assertNotEqual(self.st().milestones["M1"]["roles"]["review"]["tests_key"], first)
        self.assertEqual(self.st().pending_gates(), [])  # no question for the user
        self.ok("ms", "close", "t1", "M1", "--next", "await-user")
        old = next(g["key"] for g in self.st().pending_gates() if g["key"].startswith("push:"))
        self.ok("set", "t1", "git.branch=feat/other")  # the user picked another target before approving
        self.assertIn("需要用户确认推送目标", self.ok("ms", "push", "t1"))
        st = self.st()
        self.assertEqual(st.gates[old]["state"], "superseded")  # the old question stops asking
        new = next(g["key"] for g in st.pending_gates() if g["key"].startswith("push:"))
        self.ok("brief", "t1", "--gate", new, "改推到 feat/other？")
        self.ok("decide", "t1", "--gate", new, "推到 feat/other")
        self.assertIn("已推送 M1", self.ok("ms", "push", "t1"))
        self.assertEqual(self.st().pending_gates(), [])


class SettingsAndRenderingTest(Base):
    """User requests 11-22: configurable data locations; plain-text commit messages that link the rendered entry
    document; Markdown rendered in mf serve."""

    def test_entry_blocks_keep_the_next_section_rendered_on_github(self):
        """GitHub (cmark-gfm) keeps a raw-HTML block open until a blank line. The perf block ends with </details>: with no
        blank line before the end marker the document's next heading showed as literal text (slim M8 README section 5)."""
        body = "<details><summary>x</summary>\n\n| a |\n|---|\n| 1 |\n\n</details>"
        new = render.fill_blocks("## 4\n<!-- mf:perf -->\nold\n<!-- /mf:perf -->\n## 5. 测试\n", {"perf": body})
        self.assertIn("</details>\n\n<!-- /mf:perf -->\n## 5.", new)
        self.assertEqual(render.fill_blocks(new, {"perf": body}), new)
        self.assertEqual(ms.render_problems(new), [])
        bad = ms.render_problems(new.replace("</details>\n\n", "</details>\n"))
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("第 11 行「## 5. 测试」在第 9 行 `</details>` 开始的 HTML 块里", bad[0])
        # fenced code and comments are not HTML blocks; a blank line closes one; one report per block
        ok = "```\n<div>\n## code\n```\n<!--\n<details>\n-->\n## h\n<div>\n\n## h2\n"
        self.assertEqual(ms.render_problems(ok), [])
        self.assertEqual(len(ms.render_problems("<div>\n# a\n| b |\n\n<p>\n- c\n")), 2)
        # a table glued to a list item is the item's text; cells split at every unescaped |, code spans included
        self.assertIn("紧接在第 1 行的列表项后", ms.render_problems("- x\n| a | b |\n|---|---|\n")[0])
        self.assertEqual(ms.render_problems("- x\n\n| a | b |\n|---|---|\n- y\n  | a |\n  |---|\n"), [])
        self.assertIn("表头有 3 列、分隔行有 2 列", ms.render_problems("| `a|b` | c |\n|---|---|\n")[0])
        self.assertEqual(ms.render_problems("| `a\\|b` | c |\n|---|---|\ntext\n---\n"), [])

    def test_config_sets_where_task_data_lives(self):
        other = self.tmp / "elsewhere"
        out = self.ok("config", f"tasks_dir={other}")
        self.assertIn(f"tasks_dir  {other}", out)
        self.assertIn("配置文件", out)
        self.ok("new", "c1", "--repo", self.repo, "--goal", "g")
        self.assertTrue((other / "c1" / "task.json").is_file())
        self.assertEqual(task_dir_of("c1"), other / "c1")
        os.environ["MYFLOW_TASKS_DIR"] = str(self.tmp / "env-wins")
        self.assertIn("环境变量 MYFLOW_TASKS_DIR", self.ok("config"))
        del os.environ["MYFLOW_TASKS_DIR"]
        # moving home takes the task list along; task directories stay where they are
        h1, h2 = self.tmp / "home", self.tmp / "home2"
        self.ok("config", f"home={h1}")
        del os.environ["MYFLOW_HOME"]
        self.assertIn("登记了原有的 1 个任务", self.ok("config", f"home={h2}"))
        self.assertTrue((h2 / "registry.json").is_file())
        self.assertEqual(task_dir_of("c1"), other / "c1")
        # --fresh: an isolated new environment (e.g. redoing a task from scratch): nothing carried over
        h3, kb = self.tmp / "home3", self.tmp / "kb"
        self.assertIn("不登记原有任务", self.ok("config", f"home={h3}", f"kb={kb}", "--fresh"))
        self.assertIn("0 task(s)", self.ok("status"))
        self.ok("kb", "new", "fresh-card", "--kind", "pitfall")
        self.assertTrue((kb / "cards" / "fresh-card.md").is_file())  # cards go to the configured kb, not myflow's own
        self.ok("config", "--unset", "home", "--unset", "tasks_dir", "--unset", "kb")
        os.environ["MYFLOW_HOME"] = str(h1)

    def test_entry_link_and_markdown_rendering(self):
        self.ok("new", "c2", "--repo", self.repo, "--goal", "g")
        self.ok("set", "c2", "doc.entry=docs/设计.md", "git.url=https://github.com/o/r.git")
        st = State(task_dir_of("c2"))
        self.assertEqual(ms.entry_url(st, "M3"), "https://github.com/o/r/blob/c2-M3/docs/%E8%AE%BE%E8%AE%A1.md")
        card = ("### M1 · 标题\n**做了什么**: 见 [代码](src/a.py#L3)\n```diff\n- a\n+ b\n```\n"
                "| a | b |\n|---|---|\n| 1 | 2 |\n- x\n  - y\n<script>alert(1)</script> [j](javascript:alert(1))\n"
                "> - [`fused_moe`](moe.py#L66) 与 __init__.py，[`x`](javascript:1)\n"
                "<details><summary>逐 case（2 个）</summary>\n\n| c | v |\n|---|---|\n| a | 1 |\n\n</details>\n<details x=1>\n")
        text = render.md_text(card)
        self.assertNotIn("**", text)
        self.assertIn("做了什么: 见 代码（src/a.py#L3）", text)
        self.assertIn("    - a", text)  # code stays readable, indented
        page = render.md_html(card)
        for needle in ("<h3 id=", "<b>做了什么</b>", "<a href='src/a.py#L3'>代码</a>", "<pre><code>- a\n+ b</code></pre>",
                       "<th>a</th>", "<td>2</td>", "<ul>", "&lt;script&gt;"):
            self.assertIn(needle, page)
        self.assertIn("<a href='moe.py#L66'><code>fused_moe</code></a> 与 __init__.py", page)  # code inside link text
        self.assertIn("[<code>x</code>](javascript:1)", page)
        self.assertNotIn("\x00", page)
        self.assertIn("__init__.py", text)
        self.assertNotIn("<script>", page)
        self.assertIn("<details><summary>逐 case（2 个）</summary>\n<table>", page)  # a fold is the one HTML let through
        self.assertIn("</details>", page)
        self.assertIn("&lt;details x=1&gt;", page)
        self.assertNotIn("href='javascript", page)

    def test_serve_renders_markdown(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        from myflow import serve

        self.ok("new", "c3", "--repo", self.repo, "--goal", "g")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{httpd.server_address[1]}/t/c3/SPEC.md"
            with urllib.request.urlopen(base) as r:
                self.assertIn("text/html", r.headers["Content-Type"])
                self.assertIn("<h1 id=", r.read().decode("utf-8"))
            with urllib.request.urlopen(base + "?raw=1") as r:
                self.assertIn("text/plain", r.headers["Content-Type"])
                self.assertTrue(r.read().decode("utf-8").startswith("#"))
        finally:
            httpd.shutdown()
            httpd.server_close()


GOLD_PY = '''"""Golden rows of the toy tests (the test side of tests.golden): one JSONL row per case, written to MF_GOLDEN_OUT."""
import hashlib
import json
import os
import sys

import kernel

print(f"MF_GOLDEN_OUT={os.environ.get('MF_GOLDEN_OUT', '')}")
print(f"MF_GOLDEN_IN={os.environ.get('MF_GOLDEN_IN', '')}")
out = os.environ.get("MF_GOLDEN_OUT")
if out:
    pre = "extra/" if sys.argv[1:] == ["extra"] else ""
    rows = []
    for case in ("small", "large"):
        y = kernel.run([1, 2, 3]) + [getattr(kernel, "NOISE", 0)]
        rows.append({"key": f"{pre}{case}/card0", "hash": hashlib.sha256(repr(y).encode()).hexdigest(),
                     "err": {"calc_diff": getattr(kernel, "ERR", {}).get(case, 0.001)}})
    rows += rows[:getattr(kernel, "DUP", 0)]
    with open(os.path.join(out, f"{pre.strip('/') or 'basic'}-{os.getpid()}.jsonl"), "w") as f:
        f.write("".join(json.dumps(r) + "\\n" for r in rows))
'''


class GoldenTest(MilestoneBase):
    """用户 12-18: golden numerics, the default rule for judging the functional side: the tests report a hash and error
    metrics per row, mf compares them with the current golden and stops a grown error until someone says why."""

    def test_compare_rules(self):
        old = {k: {"key": k, "hash": "h", "err": {"m": 0.1, "z": 0.0}, "src": src}
               for k, src in (("same", "correctness"), ("chg", "correctness"), ("bad", "correctness"),
                              ("zero", "correctness"), ("nan", "correctness"), ("gone", "correctness"),
                              ("xgone", "verify_extra"))}
        new = {"same": {"hash": "h", "err": {"m": 9.0}}, "chg": {"hash": "2", "err": {"m": 0.2, "z": 0.0}},
               "bad": {"hash": "2", "err": {"m": 0.21}}, "zero": {"hash": "2", "err": {"z": 1e-6}},
               "nan": {"hash": "2", "err": {"m": float("nan")}}, "fresh": {"hash": "2", "err": {}}}
        c = golden.compare(new, old, 2.0, {"correctness"})
        self.assertEqual({k: sorted(v) for k, v in c.items() if k != "why"},
                         {"same": ["same"], "changed": ["chg", "zero"], "suspicious": ["bad", "nan"],
                          "from_zero": ["zero"], "new": ["fresh"], "missing": ["gone"]})  # xgone: verify_extra did not run
        self.assertIn("bad（m 0.1 → 0.21）", c["why"])
        s = golden.summary(c, 2.0, "M1")
        self.assertEqual((s["same"], s["n_changed"], s["n_suspicious"], s["n_new"], s["n_missing"]), (1, 2, 2, 1, 1))
        self.assertIn("金标（对 M1）：逐位不变 1 行；数值有变化 2 行（chg、zero），其中 1 行原误差为 0；可疑 2 行", golden.line(s))
        d = self.tmp / "out"
        d.mkdir()
        (d / "a.jsonl").write_text('{"key": "k", "hash": "1", "err": {}}\n')
        (d / "b.jsonl").write_text('{"key": "k", "hash": "2", "err": {}}\n')
        with self.assertRaisesRegex(Exception, "key 'k' 重复"):
            golden.merge([("correctness", d)])
        (d / "b.jsonl").write_text('{"key": "j"}\n')
        with self.assertRaisesRegex(Exception, "不是约定的格式"):
            golden.merge([("correctness", d)])
        mg, fg = {"of": "M1"}, {"of": "base"}  # the current golden: the later record, by seq, else by time
        self.assertEqual(golden.current(NS(last_ms={"close": {"golden": mg, "t": 2.0}}, freeze={"golden": fg, "t": 1.0})),
                         mg)
        self.assertEqual(golden.current(NS(last_ms={"close": {"golden": mg, "t": 2.0, "seq": 5}},
                                           freeze={"golden": fg, "t": 1.0, "seq": 9})), fg)

    def test_golden_numbers_from_freeze_to_close(self):
        (self.repo / "gold.py").write_text(GOLD_PY)
        git("add", "gold.py", cwd=self.repo)
        git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "golden rows", cwd=self.repo)
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", "commands.correctness=python3 test_kernel.py && python3 gold.py",
                "commands.verify_extra=python3 gold.py extra", "tests.golden=false")  # 用户 12-20: mf new turns it on
        self.ok("freeze", "t1")
        self.assertIn("MF_GOLDEN_OUT=\n", Path(self.st().freeze["correctness_log"]).read_text())  # off: nothing set
        self.ok("set", "t1", "tests.golden=true")  # not part of the contract
        self.assertIn("金标：2 行", self.ok("freeze", "t1"))
        fz = self.st().freeze
        self.assertEqual((fz["golden"]["rows"], fz["golden"]["of"], fz["golden"]["path"]),
                         (2, "base", str(tdir / "golden" / "base.jsonl")))
        self.assertIn("MF_GOLDEN_IN=\n", Path(fz["correctness_log"]).read_text())  # the freeze sets OUT only
        k = tdir / "wt" / "L1" / "kernel.py"
        k.write_text(k.read_text().replace("SPEED = 1.0", "SPEED = 1.3") + "NOISE = 1\n")
        out = self.ok("try", "t1", "--lane", "L1", "--idea", "other bytes, same error")
        a = self.st().attempts[-1]
        self.assertEqual(a["status"], "pass")
        self.assertEqual((a["golden"]["same"], a["golden"]["changed"], a["golden"]["n_missing"]),
                         (0, ["large/card0", "small/card0"], 0))
        self.assertIn("金标（对 冻结基线）：逐位不变 0 行；数值有变化 2 行", out)
        self.assertIn(f"MF_GOLDEN_IN={tdir / 'golden' / 'base.jsonl'}", Path(a["correctness"]["log"]).read_text())
        k.write_text(k.read_text() + "DUP = 1\n")
        self.ok("try", "t1", "--lane", "L1", "--idea", "a row twice")
        self.assertIn("重复", self.st().attempts[-1]["problems"][0])
        k.write_text(k.read_text().replace("DUP = 1\n", 'ERR = {"large": 0.01}\n'))
        self.ok("try", "t1", "--lane", "L1", "--idea", "a larger error")
        a = self.st().attempts[-1]
        self.assertEqual(a["status"], "fail_correctness")
        self.assertEqual(a["problems"], ["金标：1 行误差比上一版大 >2 倍：large/card0（calc_diff 0.001 → 0.01）"])
        self.assertIn("可疑 1 行", self.ok("status", "t1", f"A{a['n']}"))
        self.ok("try", "t1", "--lane", "L1", "--idea", "accepted", "--golden-why", "近似算法，用户认可")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], a["golden_why"]), ("pass", "近似算法，用户认可"))
        self.ok("ms", "plan", "t1", "M1", "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1")
        self.ok("ms", "plan", "t1", "M2", "--title", "next", "--type", "perf", "--expect", "1.1", "--goal", "G1")
        rc, out = mf("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", a["n"])
        self.assertEqual(rc, 3, out)
        self.assertIn("--golden-why", out)
        out = self.ok("ms", "prep", "t1", "M1", "--lane", "L1", "--attempt", a["n"], "--golden-why", "近似算法，用户认可")
        st = self.st()
        g = st.milestones["M1"]["prep"]["golden"]
        self.assertEqual((g["rows"], g["n_suspicious"], g["why_ok"], g["new"]),
                         (4, 1, "近似算法，用户认可", ["extra/large/card0", "extra/small/card0"]))
        self.assertIn("**Numerics (by mf)**: bit-identical 0 rows; changed 1 rows (small/card0); suspicious, accepted 1 rows "
                      "(近似算法，用户认可); new 2 rows", (tdir / "milestones" / "M1" / "card.md").read_text())
        cand = st.milestones["M1"]["prep"]["candidate"]
        self.review("t1", "M1", tdir, tdir / "wt" / "_ms")
        self.ok("ms", "close", "t1", "M1", "--next", "M2")
        st = self.st()
        cg = st.milestones["M1"]["close"]["golden"]
        self.assertEqual((cg["path"], cg["rows"], cg["of"], cg["changed"]),
                         (str(tdir / "golden" / "M1.jsonl"), 4, "M1", ["small/card0"]))
        self.assertIn("Numerics: bit-identical 0 rows", git("log", "-1", "--format=%B", st.milestones["M1"]["close"]["commit"],
                                                            cwd=self.repo))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(ms.reuse_check(st, cand))  # the golden moved on: results checked against M1's from now on
        self.ok("try", "t1", "--lane", "L1", "--idea", "same code")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], a["golden"]["same"], a["golden"]["n_missing"], a["golden"]["against"]),
                         ("pass", 2, 0, "M1"))  # the verify_extra rows are not missing: --extra did not run
        self.assertIn(f"MF_GOLDEN_IN={tdir / 'golden' / 'M1.jsonl'}", Path(a["correctness"]["log"]).read_text())
        self.ok("report", "t1")
        self.assertIn("- M1：逐位不变 0 行；数值有变化 1 行（small/card0）；可疑已认可 1 行（近似算法，用户认可）；新增 2 行",
                      (tdir / "REPORT.md").read_text())
        # re-frozen after M1 on a commit whose tests feed other inputs and report a larger error: the freeze's golden is
        # the most recent record, so a lane from the frozen commit is compared with it (against M1's: small 0.001 → 0.004)
        side = self.tmp / "side"
        git("worktree", "add", "-q", "--detach", str(side), st.milestones["M1"]["close"]["commit"], cwd=self.repo)
        (side / "gold.py").write_text(GOLD_PY.replace("[1, 2, 3]", "[4, 5, 6]").replace("0.001", "0.004"))
        git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qam", "other test inputs", cwd=side)
        out = self.ok("freeze", "t1", "--base", git("rev-parse", "HEAD", cwd=side))
        self.assertIn("冻结基线上的用例输出与 M1 的金标有 2 行不同（large/card0、small/card0）：之后以冻结基线的金标为准", out)
        self.assertNotIn("--golden-why", out)
        self.assertEqual(golden.current(self.st())["of"], "base")
        self.ok("lane", "new", "t1", "L2", "--direction", "after the re-freeze")
        self.ok("try", "t1", "--lane", "L2", "--idea", "unchanged code")
        a = self.st().attempts[-1]
        self.assertEqual((a["status"], a["golden"]["against"], a["golden"]["same"], a["golden"]["n_changed"],
                          a["golden"]["n_suspicious"]), ("pass", "base", 2, 0, 0))
        self.assertIn(f"MF_GOLDEN_IN={tdir / 'golden' / 'base.jsonl'}", Path(a["correctness"]["log"]).read_text())
        (tdir / "golden" / "base.jsonl").write_text("{}\n")
        rc, out = mf("try", "t1", "--lane", "L2", "--idea", "edited golden")
        self.assertEqual(rc, 2, out)
        self.assertIn("与记录的 sha 不符", out)


class CliAndDirectionTest(Base):
    def test_parser_and_run_still_work(self):
        p = cli.build_parser()
        self.assertEqual(p.parse_args(["status", "t1", "M3"]).item, "M3")
        self.assertEqual(p.parse_args(["run", "t1", "echo", "x"]).cmd, ["echo", "x"])
        self.assertEqual(p.parse_args(["ms", "review", "t1", "M1", "--session", "s", "-m", "ok"]).summary, "ok")
        self.ready()
        out = self.ok("run", "t1", "--lane", "L1", "--gpu", "none", "--", "echo", "hi")
        self.assertIn("hi", out)
        self.assertEqual(self.st().notes[-1]["lane"], "L1")  # options before -- are options, not the command
        # several arguments keep their boundaries; one argument is a shell string
        self.assertIn("/", self.ok("run", "t1", "--gpu", "none", "--", "bash", "-lc", "cd / && pwd").splitlines())
        self.assertIn("/", self.ok("run", "t1", "--gpu", "none", "--", "cd / && pwd").splitlines())

    def test_disagreeing_repeated_verifies_are_not_picked(self):
        tdir = self.ready()
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        st = self.st()
        commit, seq = st.attempt(1)["commit"], st.freeze["seq"]
        for verdict in ("no_gain", "improved", "improved"):
            append_event(tdir, "verify", "", lane="L1", by="mf", counter="verify", attempt=1, commit=commit,
                         verdict=verdict, speedup=1.05, against="abc", against_ms="M1", freeze_seq=seq)
        self.ok("try", "t1", "--lane", "L1", "--idea", "same code again")  # a fresh attempt number, same commit
        self.assertEqual(self.st().attempt(2)["commit"], commit)
        _, problem = ms._pick_verify(self.st(), 2, against="abc")
        self.assertIn("不一致", problem or "")
        self.assertIn("verify_shopping", {a["code"] for a in guard.alerts(self.st())})

    def test_noisy_verify_is_no_result(self):
        """A window disturbed by other jobs (noise over verify.max_noise) gives no verdict: its 2×noise band would pass
        a 5% regression as "no gain". It is not picked, not counted as shopping, and a quiet re-run is used."""
        tdir = self.ready()
        t = self.st().task
        res = {"speedup": 0.95, "noise": 0.09, "missing": [],
               "per_case": {"c1": {"speedup": 0.95, "noise": 0.09}}}
        verdict, reason = cli._judge(res, t, {}, None)
        self.assertEqual(verdict, "noisy")
        self.assertIn("verify.max_noise", reason)
        self.assertEqual(cli._judge(dict(res, noise=0.004), t, {}, None)[0], "regression")
        self.ok("try", "t1", "--lane", "L1", "--idea", "x")
        st = self.st()
        commit, seq = st.attempt(1)["commit"], st.freeze["seq"]
        for verdict, sp, noise in (("no_gain", 0.95, 0.095), ("noisy", 0.94, 0.12), ("regression", 0.985, 0.003)):
            append_event(tdir, "verify", "", lane="L1", by="mf", counter="verify", attempt=1, commit=commit,
                         verdict=verdict, speedup=sp, noise=noise, freeze_seq=seq)
        v, problem = ms._pick_verify(self.st(), 1)
        self.assertIsNone(problem)  # the old no_gain at ±9.5% predates the limit and is ignored on read as well
        self.assertEqual(v["speedup"], 0.985)
        self.assertNotIn("verify_shopping", {a["code"] for a in guard.alerts(self.st())})
        self.ok("set", "t1", "verify.max_noise=0.2")  # a task may loosen the limit; then the repeats disagree again
        self.assertIn("不一致", ms._pick_verify(self.st(), 1)[1] or "")

    def test_run_in_another_machine_state_is_redone(self):
        """A host-level clock cap slowed whole runs by 15-22% with every GPU idle around them. The bench's reference
        implementation (fixed code, same process) shows it: a run whose reference is off its freeze time by more than
        verify.max_regime is kept aside and redone; still off after verify.regime_retries -> no result."""
        from unittest import mock
        self.ready()
        st = self.st()
        fz = self.tmp / "freeze-run"
        for b in ("bench1", "bench2", "bench3"):
            (fz / b).mkdir(parents=True)
            (fz / b / "out.log").write_text("".join(f"MF_REF case=c{i} impl=r value={10 + i} unit=us\n" for i in range(4)))
        st.freeze["run"] = str(fz)
        ref0 = cli._freeze_ref(st)
        self.assertEqual(ref0["c2"], 12.0)
        regimes = iter([1.2, 1.18, 1.0])

        def fake_bench(st_, ctx, key, lease, out_dir, timeout, cases=None):
            out_dir.mkdir(parents=True, exist_ok=True)
            g = next(regimes)
            (out_dir / "out.log").write_text("".join(f"MF_REF case=c{i} impl=r value={(10 + i) * g} unit=us\n"
                                                     for i in range(4)))
            return {"rc": 0, "timeout": False, "gate_ok": True, "log": str(out_dir / "out.log"), "metrics": {"c0": g}}

        redone = []
        with mock.patch.object(cli, "_bench", fake_bench), mock.patch.object(cli.time, "sleep") as slept:
            r = cli._bench_steady(st, {}, None, self.tmp / "v" / "03B", 60, ref0, redone)
        self.assertAlmostEqual(r["regime"], 1.0)
        self.assertNotIn("regime_failed", r)
        self.assertEqual([x["run"] for x in redone], ["03B", "03B"])
        self.assertTrue((self.tmp / "v" / "03B~1" / "out.log").exists() and (self.tmp / "v" / "03B~2").exists())
        self.assertEqual(slept.call_count, 2)
        st.task["verify"]["regime_retries"] = 1
        regimes = iter([1.2, 1.2])
        with mock.patch.object(cli, "_bench", fake_bench), mock.patch.object(cli.time, "sleep"):
            r = cli._bench_steady(st, {}, None, self.tmp / "v" / "05P", 60, ref0, [])
        self.assertTrue(r["regime_failed"])
        self.assertIn("机器状态没有恢复", cli._regime_reason(r, "run 5P", st))
        regimes = iter([1.3])
        with mock.patch.object(cli, "_bench", fake_bench), mock.patch.object(cli.time, "sleep"):
            r = cli._bench_steady(st, {}, None, self.tmp / "v" / "06A", 60, {}, [])  # no MF_REF at freeze: no check
        self.assertNotIn("regime", r)

        def no_ref_bench(st_, ctx, key, lease, out_dir, timeout, cases=None):  # 用户 12-21: MF_REF at the freeze only
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "out.log").write_text("MF_METRIC case=c0 value=1 unit=us\n")
            return {"rc": 0, "timeout": False, "gate_ok": True, "log": str(out_dir / "out.log"), "metrics": {"c0": 1.0}}

        redone = []
        with mock.patch.object(cli, "_bench", no_ref_bench), mock.patch.object(cli.time, "sleep") as slept:
            r = cli._bench_steady(st, {}, None, self.tmp / "v" / "07B", 60, ref0, redone)
        self.assertEqual((r.get("regime"), r.get("regime_failed"), redone, slept.call_count), (None, None, [], 0))

    def test_quality_signal_is_the_entry_document_budget(self):
        """User request 11-22: the entry document is a design document a tech lead reads in 10 minutes: within its line
        budget, one thing per line, no process traces. mf's blocks and the template's comment hints are not read.
        用户 12-18: it is written by the review of the --final milestone; nothing asks for it before."""
        tdir = self.ready()
        self.ok("set", "t1", "doc.entry=docs/ENTRY.md", "doc.max_lines=5")
        append_event(tdir, "ms.plan", "title M1", id="M1", type="perf", expect=1.1, commitment="committed")
        doc = tdir / "wt" / "_ms" / "docs" / "ENTRY.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("# x\n" + "<一句话：这是什么。>\n" * 9)  # prep's skeleton: not written yet

        def quality():
            return next(d for d in guard.direction(self.st()) if d["code"] == "quality")

        self.assertEqual((quality()["level"], quality()["msg"]), ("ok", "设计文档只在最后一个里程碑、且有新 kernel / 流水线 / 派发结构变化时写（ms plan --final --docs），之前不查"))
        self.assertNotIn("ms_quality", {a["code"] for a in guard.alerts(self.st())})
        append_event(tdir, "ms.plan", "", id="M1", final=True, docs=False)  # 用户 12-20: the last one, no new structure
        append_event(tdir, "ms.prep", "", by="mf", id="M1", size={"lines": 10}, tree="x", parent="p", candidate="c",
                     runtime_tree="r", wt=str(tdir / "wt" / "_ms"))  # the last milestone is being closed
        self.assertEqual(quality()["level"], "ok")  # it writes no documents: nothing to check
        append_event(tdir, "ms.plan", "", id="M1", docs=True)
        self.assertEqual(quality()["level"], "warn")
        doc.write_text("# x\n<!-- mf:perf -->\n" + "generated\n" * 50 + "<!-- /mf:perf -->\n"
                       "<!-- a hint\n  for the writer -->\n[link](" + "y" * 200 + ") prose\n")
        self.assertEqual(quality()["level"], "ok", quality())  # 2 lines a reader sees; a link target is not read
        doc.write_text(doc.read_text() + "\n\n" * 5 + "more\n" * 2 + "| " + "y" * 200 + " |\n" + "x" * 130
                       + "\nsee runs/abc/out.log and V3\n")  # a long table row is not prose
        q = quality()
        self.assertEqual(q["level"], "warn")
        for needle in ("7 行（不含 mf 生成块与空行）> 预算 5", "1 行超过 120 字（最长 130", "runs/ 日志路径 ×1", "（A7、V3） ×1"):
            self.assertIn(needle, q["msg"])
        self.assertEqual({a["code"]: a["level"] for a in guard.alerts(self.st())}.get("ms_quality"), "warn")

    def test_promise_prediction_and_plateau_signals(self):
        tdir = self.ready()
        for mid in ("M1", "M2", "M3"):
            append_event(tdir, "ms.plan", f"title {mid}", id=mid, type="perf", expect=1.2, commitment="committed")
        for mid, nxt in (("M1", ["M2"]), ("M3", ["done"])):
            v = {"v": 1, "speedup": 1.03, "verdict": "improved", "noise": 0.001, "pairs": 2}
            append_event(tdir, "ms.prep", "", by="mf", id=mid, inc=v, cum=v, size={"lines": 10}, tree="x",
                         parent="p", candidate="c", runtime_tree="r", wt=str(tdir))
            append_event(tdir, "ms.close", "", by="mf", id=mid, commit=f"c{mid}", tag=f"t1-{mid}", next=nxt)
        codes = {a["code"]: a["level"] for a in guard.alerts(self.st())}
        self.assertEqual(codes.get("ms_promise"), "warn")   # M1 promised M2, M3 was done instead, no reason
        self.assertEqual(codes.get("ms_predict"), "warn")   # 15% of the expected gain, twice
        self.assertEqual(codes.get("ms_plateau"), "ask")    # two marginal perf milestones, target not met
        self.assertEqual(codes.get("ms_goal"), "warn")      # neither says which goal it serves
        plateau = next(a["msg"] for a in guard.alerts(self.st()) if a["code"] == "ms_plateau")
        self.assertIn("说到顶先给证据（ATT 能否解释离可达峰值的差距、memory-bound.md / compute-bound.md 还有哪些没试）", plateau)


class ToyDemoTest(Base):
    def test_demo_walks_the_current_flow(self):
        """examples/toy/demo.sh (about 20 s) runs a whole task the current way; it must keep working as mf changes."""
        w = self.tmp / "demo"
        r = subprocess.run(["bash", str(ROOT / "examples" / "toy" / "demo.sh"), str(w)], capture_output=True, text=True,
                           timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        os.environ["MYFLOW_HOME"] = str(w / "home")
        st = self.st("demo")
        self.assertEqual([(m["id"], m["pushed"], bool(m.get("final"))) for m in st.closed_ms],
                         [("M1", True, False), ("M2", True, True)])
        self.assertEqual(st.phase, "report")
        self.assertEqual([e["lane"] for e in st.events if e["kind"] == "lane.new" and e["data"].get("over_limit")], [])
        msg = {m["id"]: git("log", "-1", "--format=%B", m["close"]["commit"], cwd=w / "repo") for m in st.closed_ms}
        self.assertNotIn("入口文档", msg["M1"])  # the card only: the entry document is written at the last milestone
        self.assertIn("入口文档（渲染版", msg["M2"])
        self.assertIn("三方交替 2 轮", msg["M2"])  # 用户 12-20: a clear +10% needs no more than the first two rounds
        self.assertEqual(st.milestones["M2"]["close"]["golden"]["rows"], 2)
        self.assertEqual((st.milestones["M2"]["prep"]["static"]["rc"], st.milestones["M2"]["prep"]["forbid"]["rc"]), (0, 0))
        self.assertIn("- 通过：事件日志未被改动", (st.dir / "REPORT.md").read_text())
        # 用户 12-20: bench once at the freeze, with path fingerprints; the first plan only shown; every lane's card first
        # (the new kernel after the user's nod); a broken implementation rule; the digest as a report; M1's card by
        # its implementer
        self.assertEqual((st.freeze["repeats"], sorted(st.freeze["fp"])), (1, ["large", "medium", "small"]))
        self.assertIn(ms.FIRST_PLAN, [d["text"] for d in st.decisions])
        self.assertEqual({n: bool(ln["approach"]) for n, ln in st.lanes.items()},
                         {"vec": True, "tile": True, "boost": True, "pf": True})
        self.assertEqual((st.gates["approach:vec"]["state"], "approach:pf" in st.gates), ("approved", False))  # 12-21
        self.assertEqual([a["lane"] for a in st.attempts if a["status"] == "forbidden"], ["vec"])
        self.assertTrue(any(b["text"].startswith("自测：") and "补充：下一步 M2 prefetch" in b["text"] for b in st.briefs))
        self.assertEqual(st.milestones["M1"]["roles"]["review"]["session"], "demo-lane-vec")
        # 用户 12-21: a quick A/B before a full try (progress, not an attempt); a resource warning that fails nothing;
        # mf's attempt log in the card
        self.assertEqual([(x["lane"], x["status"], x["calls"]["faster"]) for x in st.abs], [("vec", "pass", 3)])
        warned = [(a["n"], a["status"], a["resources"]["alerts"]) for a in st.attempts
                  if (a.get("resources") or {}).get("alerts")]
        self.assertEqual(warned, [(4, "pass", ["run spill 0→24", "run waves 5→3"])])
        self.assertTrue(any("⚠ 资源：A4 [vec] run spill 0→24" in b["text"] for b in st.briefs))
        self.assertIn("尝试记录（mf 生成", msg["M1"])
        self.assertIn("- A5 buffer_load 快路径 → 违反实现禁忌", msg["M1"])
        self.assertIn("| vector | scale_x2 | large | 1000 → ", msg["M1"])  # MF_KERNEL: the path→kernel table
        # 用户 12-21 (K2, K3, K5): a quick test of one case; the card opens with its 判断卡, ATT from the lane's note
        self.assertEqual([a["kind"] for a in st.attempts].count("cases"), 1)
        self.assertTrue(msg["M1"].split("\n\n", 1)[1].startswith("判断卡\n- 瓶颈类型：带宽受限"), msg["M1"])
        self.assertIn("\n- 占可达峰值：中位 ", msg["M1"])  # perf.peak_tbps
        self.assertIn("\n- ÷参考：中位 ", msg["M1"])
        self.assertIn("\n- ATT：vec：预期 large 受带宽限制", msg["M1"])
        self.assertIn("## 路径→kernel 表（mf 生成", (st.dir / "REPORT.md").read_text())

class OldLogReplayTest(MilestoneBase):
    """Records only an older mf wrote: what reads them for numbers keeps working (freeze_seq, the freeze's parse /
    metric, the verify phase, the ms.role event name), what only showed them is gone without errors (hypotheses, the
    three closing roles, oracle@ gates)."""

    def test_old_records_fold_render_and_audit(self):
        tdir, wt, c1 = self.milestone1()
        self.ok("report", "t1")
        before = self.st()
        final = (tdir / "REPORT.md").read_text().split("## 最终结果", 1)[1].split("\n## ", 1)[0]
        old = []
        for ev in before.events:
            ev, d = copy.deepcopy(ev), ev.get("data") or {}
            if ev["kind"] in ("verify", "ms.prep"):
                ev["data"].pop("freeze_seq")  # recorded before re-freezes started epochs
            elif ev["kind"] == "freeze":
                ev["data"].pop("parse"), ev["data"].pop("metric")  # before 11-22: the task's contract applies
            elif ev["kind"] in ("lane.new", "attempt"):
                ev["data"]["hyp"] = "H1"
            elif ev["kind"] == "ms.role":  # the three closing roles before 11-21
                old += [dict(ev, data=dict(d, role=r, result=x, minutes=12)) for r, x in
                        (("tests", "pass"), ("writer", "done"), ("verifier", "pass"))]
                continue
            elif ev["kind"] == "ms.close":
                gate = "oracle@M1:1a2b3c4d"
                old += [dict(ev, kind="brief", by="mf", title="改了受保护的用例", data={"phase": gate, "round": 1, "ask": True}),
                        dict(ev, kind="decide", by="user", title="同意", data={"gate": gate, "quote": "同意"}),
                        dict(ev, kind="oracle.accept", by="mf", title="M1", data={"id": "M1", "gate": gate,
                                                                                  "paths": ["test_kernel.py"]})]
            old.append(ev)
            if ev["kind"] == "lane.new":
                old.append(dict(ev, kind="hyp.add", title="SPEED 越大越快", data={"n": 1, "predict": "1.3×", "test": "A1"}))
            elif ev["kind"] == "verify":
                old += [dict(ev, kind="hyp.set", title="V1 1.3×", data={"id": "H1", "status": "confirmed"}),
                        dict(ev, kind="phase", by="mf", title="复核", data={"phase": "verify", "round": 1})]
        lines, prev = [], None  # an older mf wrote these: the hash chain holds
        for i, ev in enumerate(old, 1):
            ev.update(seq=i, prev=sha16(prev) if prev else "0" * 16)
            prev = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
            lines.append(prev)
        (tdir / "events.jsonl").write_text("\n".join(lines) + "\n")
        (tdir / ".events.head").write_text(f"{len(lines)} {sha16(prev)}\n")
        st = self.st()
        self.assertEqual(st.best_verified["speedup"], before.best_verified["speedup"])
        m1, m0 = st.milestones["M1"], before.milestones["M1"]
        self.assertEqual((m1["status"], m1["prep"]["cum"], m1["prep"]["inc"]), ("done", m0["prep"]["cum"], m0["prep"]["inc"]))
        self.assertEqual(st.pending_gates(), [])
        self.assertIn("verify", render.shown_phases(st))  # entered once: drawn
        self.assertIn("M1", self.ok("status", "t1"))
        self.assertIn("M1 · speed 1.3", self.ok("status", "t1", "M1"))
        self.assertIn("M1", (tdir / "dashboard.html").read_text())
        out = self.ok("report", "t1")
        self.assertIn("审计通过", out)
        self.assertEqual((tdir / "REPORT.md").read_text().split("## 最终结果", 1)[1].split("\n## ", 1)[0], final)


if __name__ == "__main__":
    unittest.main()
