"""python3 tests/test_mf.py: the method, then every command on the toy, no GPU needed; every test in a process of its own, several at once. One of them:
python3 -m unittest tests.test_mf.Toy.test_lines"""
import concurrent.futures, json, os, re, shutil, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
from myflow import cards, cli, gpus, inside, method  # noqa: E402

CARD = """权重只读一遍
改前  gemm(读 2 遍权重); sum
改后  gemm(读 1 遍权重); sum
先读  kernel.py:4
注意  无
"""


class Method(unittest.TestCase):
    MI325X = {"tbps": 4.67, "tflops": 1415}

    def test_roofline(self):
        """The formula against what a MI325X measured, FLOP/B: TFLOPS."""
        for ratio, got in {64: 286, 128: 562, 256: 951, 384: 1149, 512: 1278, 1024: 1415}.items():
            self.assertLess(abs(method.attainable(ratio, self.MI325X) / got - 1), 0.05, ratio)

    def test_reference(self):
        """V4-Pro's MoE layer at 64, 512 and 4096 rows a GPU."""
        for read, flops, us, limit in ((1.767e9, 59.2e9, 395, "带宽"), (1.865e9, 474e9, 501, "两者"), (2.651e9, 3788e9, 2677, "算力")):
            got = method.reference({"bytes": read, "flops": flops}, self.MI325X)
            self.assertEqual(got[1], limit); self.assertLess(abs(got[0] / us - 1), 0.05)
        self.assertEqual(method.reference({"bytes": 1e6, "flops": 0, "link_us": 50}, self.MI325X), (50, "带宽"))

    def test_gap_adds_up(self):
        work = [("sort", 0, 0), ("shared", 2e9, 1e12), ("gemm", 4e9, 3e12), ("sum", 1e8, 0)]
        times = [[(False, 0, 100 + 20 * g), (True, 50, 1000), (False, 100 + 20 * g, 3400), (False, 3400, 3600)] for g in range(2)]
        g = method.gap(3650, {"bytes": 2.5e9, "flops": 3.8e12}, work, times, self.MI325X)
        self.assertAlmostEqual(sum(g["parts"].values()), 3650 - g["ref"], places=6)
        self.assertGreater(g["parts"]["extra"], 0); self.assertAlmostEqual(g["parts"]["outside"], 300)
        one = method.gap(500, {"bytes": 1.5e9}, [("call", 3e9, 0)], [[(False, 0, 480)]], self.MI325X)
        self.assertAlmostEqual(sum(one["parts"].values()), 500 - one["ref"], places=6); self.assertAlmostEqual(one["bytes"], 2)

    def test_gap_of_overlapping_gemms(self):
        """Down starts on a side stream while Gate/Up is still at work: both are main GEMMs, the time they share counts once."""
        work, times = [("up", 1e9, 1e12), ("down", 1e9, 1e12), ("sum", 0, 0)], [[(False, 0, 1000), (True, 800, 1900), (False, 1900, 2000)]]
        g = method.gap(2000, {"bytes": 2e9, "flops": 2e12}, work, times, self.MI325X)["parts"]
        self.assertAlmostEqual(g["outside"], 100); self.assertAlmostEqual(g["slow"], 1900 - 2 * method.full_speed(1e9, 1e12, self.MI325X))

    def test_verdict(self):
        v = method.verdict
        self.assertIsNone(v([-50, -50], 1000)); self.assertEqual(v([-50, -48, -52], 1000), "快"); self.assertEqual(v([12, 13, 12], 1000), "慢")
        self.assertEqual(v([2, 1, 0], 1000), "平"); self.assertIsNone(v([-80, -50, -40, -70], 1000))  # scatters: a GPU between two clock states
        self.assertEqual(v([-80, -50, -40, -70], 1000, last=True), "快")
        self.assertEqual(v([4, 10, 4], 1000), "平"); self.assertIsNone(v([4, 10, 4], 1000, ship=True))  # exploring, no gain is enough; a commit has to rule out a loss


class Share(unittest.TestCase):
    def test_gpus(self):
        """Two commands that need half of the GPUs run side by side; a third one waits."""
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(gpus, LOCK=f"{d}/gpu", _gpu_ids=lambda: list("abcdefgh"), _users=dict, Meter=mock.Mock()):
            with gpus.Lease(4) as a, gpus.Lease(4) as b:
                self.assertEqual((a.gpus, b.gpus), ([4, 5, 6, 7], [0, 1, 2, 3]))
                with self.assertRaises(SystemExit):
                    gpus.Lease(1, patience=-1).__enter__()
            with gpus.Lease(4, parts=99) as c:
                self.assertEqual(c.gpus, list(range(8)))
            with gpus.Lease(3, parts=2) as whole:  # a command that measures in two groups: each goes back on its own, the two GPUs left over at once
                first, second = whole.split()
                with first:
                    with second:
                        self.assertEqual((first.gpus, second.gpus), ([5, 6, 7], [2, 3, 4]))
                        with gpus.Lease(2, patience=-1) as rest:
                            self.assertEqual(rest.gpus, [0, 1])
                    with gpus.Lease(3, patience=-1) as again:
                        self.assertEqual(again.gpus, [2, 3, 4])


class Look(unittest.TestCase):
    def test_instruction_trace(self):
        """Two waves that take turns on one SIMD, as the profiler writes them: [time, kind, stall, duration, line of the code]."""
        with tempfile.TemporaryDirectory() as d:
            ui = Path(d) / "out/ui_output_agent_1_dispatch_30"; ui.mkdir(parents=True); mfma = "v_mfma_f32_16x16x32_fp8_fp8 v[0:3], v[4:5], v[6:7], v[0:3]"
            (ui / "code.json").write_text(json.dumps({"code": [["; kernel"], [mfma], ["s_barrier"], ["buffer_load_dwordx4 v[0:3]"]]}))
            for k, at in enumerate((0, 100)):
                steps = [[at, 1, 0, 4, 1], [at + 20, 1, 12, 16, 1], [at + 40, 1, 36, 40, 2], [at + 80, 1, 0, 4, 3]]
                (ui / f"se0_sm0_sl{k}_wv0.json").write_text(json.dumps({"wave": {"simd": 0, "slot": k, "begin": at, "end": at + 100, "instructions": steps}}))
            said = inside.traced(d); self.assertIn("2 个 wave，平均 80 拍", said); self.assertRegex(said, r"barrier +1 +5\.0% +45\.0%"); self.assertRegex(said, r"s_barrier +2 +50\.0% +40")
            self.assertIn("忙 43%", said)  # 4 x 16 cycles from 0 to 148
        self.assertIn("没有抓到", inside.traced("/nowhere"))


class Pages(unittest.TestCase):
    def test_cards(self):
        """Every card has its head, and the index is the one that cards.py writes."""
        have = {p: cards.head(p) for p in sorted((HOME / "knowledge/cards").glob("*.md"))}; self.assertEqual(list(cards.problems(have)), [])
        self.assertEqual((HOME / "knowledge/INDEX.md").read_text(), cards.index(have))

    def test_links(self):
        """An agent reads page after page by their links."""
        for page in [HOME / "README.md", *HOME.glob("skills/*/SKILL.md"), *HOME.glob("docs/*.md")]:
            for link in re.findall(r"\]\(([^)#\s]+)", page.read_text()):
                self.assertTrue(link.startswith("http") or (page.parent / link).exists(), f"{page}: {link}")


class Bed(unittest.TestCase):
    """The toy in a repository of its own."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="mf-toy-")); self.repo = self.dir / "repo"; self.repo.mkdir()
        for f in ("adapter.py", "task.json"):
            shutil.copy(HOME / "examples/toy" / f, self.dir)
        shutil.copy(HOME / "examples/toy/kernel.py", self.repo)
        self.git("init", "-q", "-b", "main"); self.git("config", "user.name", "t"); self.git("config", "user.email", "t@t"); self.git("add", "-A"); self.git("commit", "-qm", "first")
        (self.dir / "card.md").write_text(CARD); os.environ["MF_COPILOT"] = "/bin/echo"  # stands for a command line that is there and answers
        os.environ.pop("COPILOT_AGENT_SESSION_ID", None)  # the chat that runs these tests has nothing to do with them

    def tearDown(self):
        shutil.rmtree(self.dir)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), *a], capture_output=True, text=True, check=True).stdout.strip()

    def mf(self, *a, ok=True):
        r = subprocess.run([str(HOME / "bin/mf"), "-C", str(self.dir), *a], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0 if ok else 1, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def edit(self, old, new, line=1):
        f = (self.repo if line == 1 else self.dir / f"line{line}") / "kernel.py"; s = f.read_text(); self.assertIn(old, s); f.write_text(s.replace(old, new))


class Toy(Bed):
    def test_whole_flow(self):
        self.assertIn("参考 us", self.mf("start", "--plan"))
        out = self.mf("start"); self.assertIn("多做的功", out); self.assertIn("先看", out)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), f"mf/{self.dir.name}")
        table = json.loads((self.dir / ".mf/state.json").read_text())["table"]
        self.assertAlmostEqual(table["16"]["bytes"], 2); self.assertGreater(table["16"]["parts"]["extra"], 250)
        self.edit('launch("sum", 100)', 'if os.environ.get("MF_ARM") != "nosum": launch("sum", 100)'); self.edit("import time", "import os, time")
        out = self.mf("run", "求和值多少", "--remove", "nosum", "--cases", "400"); self.assertRegex(out, r"nosum：.*快"); self.assertNotIn("输出对", out)
        self.assertIn("MF_ARM", self.mf("ship", str(self.dir / "card.md"), ok=False))
        self.git("checkout", "-q", "kernel.py"); self.edit("TIMES_READ = 2", "TIMES_READ = 1")
        self.assertRegex(self.mf("run", "权重只读一遍"), r"new：.*快.*输出对、与原版逐位相同")
        began = time.time(); self.assertIn("已提交", self.mf("ship", str(self.dir / "card.md"))); self.assertLess(time.time() - began, 5)  # nothing is measured again
        said = self.git("log", "-1", "--format=%B"); self.assertTrue(said.startswith("权重只读一遍")); self.assertRegex(said, r"16：\d+ → \d+ us（-\d"); self.assertIn("多做的功", said)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertRegex(self.mf("final"), r"16 +\d+ +\d+ +-4\d\.\d%"); self.assertIn("gemm", next((self.dir / ".mf/runs").glob("*run*/launches.txt")).read_text())
        out = self.mf("status"); self.assertIn("mf 运行", out); self.assertRegex(self.mf("look", "--cases", "16"), r"gemm 用时 +3\d\d")
        page = (self.dir / "opt.md").read_text(); self.assertIn("提交 1：权重只读一遍", page); self.assertIn("开工：差距分析", page)
        self.assertRegex(page.split("差距的变化")[1], r"\| 16 \| 7\d\d → 4\d\d \| 300 \| 4\d% → 7\d%（78%） \| \d+ → 0 \|")  # what has become of the first gap, with the final code
        self.assertIn("去掉 nosum", (self.dir / "history.md").read_text())

    def test_scan(self):
        self.mf("start"); out = self.mf("scan", "1", "3", "x", "--cases", "16"); self.assertRegex(out, r"16 +\d+ +-4\d\.\d%\* +\+4\d\.\d% +失败"); self.assertIn("x 在 16 上失败", out)

    def test_seen_before_it_costs_anything(self):
        """A name that is nowhere, and a line that Python does not understand: no process is started for them."""
        self.mf("start"); self.edit("TIMES_READ = 2", "TIMES_READ = 1 + nowhere"); began = time.time(); self.assertIn("没有定义的名字：nowhere", self.mf("run", "写错", ok=False))
        self.edit("1 + nowhere", "1 +"); self.assertIn("语法错", self.mf("scan", "1", ok=False)); self.assertLess(time.time() - began, 5)

    def test_left_over(self):
        """A call that is wrong only behind one of another size: measuring calls the same size again and again and does not see it. Two groups of GPUs with a
        size each do."""
        os.environ["MF_GROUPS"] = "2"; self.addCleanup(os.environ.pop, "MF_GROUPS")
        self.mf("start"); self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.edit("def layer(rows):", "last = [0]\n\n\ndef layer(rows):\n    other, last[0] = last[0] not in (0, rows), rows")
        self.edit("    return [rows * k for k", "    return [rows * k + other for k"); self.assertIn("输出对", self.mf("run", "换尺寸就错", "--cases", "16")); self.mf("ship", str(self.dir / "card.md"))
        self.assertIn("换着尺寸跑", self.mf("final", ok=False))

    def test_two_at_once(self):
        """Each has its own copy of the code, and neither undoes what the other saves."""
        self.mf("start"); self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.mf("run", "读一遍", "--cases", "16"); slow = threading.Thread(target=self.mf, args=("scan", *"1345678")); slow.start(); time.sleep(2)
        self.mf("ship", str(self.dir / "card.md")); self.edit("launch(\"sum\", 100)", "launch(\"sum\", 50)"); self.assertRegex(self.mf("run", "求和减半", "--cases", "16"), r"new：.*快"); self.assertTrue(slow.is_alive()); slow.join()
        self.assertEqual(json.loads((self.dir / ".mf/state.json").read_text())["base"], self.git("rev-parse", "HEAD"))

    def test_lines(self):
        """Two directions at the same time. Their commits go one on top of the other, and none that was not measured as it is."""
        card = str(self.dir / "card.md"); self.mf("start"); self.assertIn("最多 2 条线", self.mf("line", "3", ok=False)); self.assertIn("先 mf line 2", self.mf("run", "x", "--line", "2", ok=False))
        self.assertIn("手上没有改动", self.mf("line", "2")); self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.edit('"sum", 100', '"sum", 50', line=2)
        other = threading.Thread(target=self.mf, args=("run", "求和减半", "--cases", "16", "--line", "2")); other.start(); self.assertIn("第 1 条线，改了 kernel.py", self.mf("run", "读一遍", "--cases", "16")); other.join()
        self.mf("ship", card); self.assertIn("别的线先提交了", self.mf("ship", card, "--line", "2", ok=False))  # measured, but not on top of the other one
        self.edit("import time", "import time  # by hand"); self.assertRegex(self.mf("run", "求和减半", "--cases", "16", "--line", "2"), r"new：3\d\d us.*快"); self.mf("note", "--line", "2", "在提交")
        self.assertRegex(self.mf("status"), r"现在，第 2 条线.*在提交[\s\S]*第 2 条线：.*line2，最新的代码 \w+，手上改了 kernel.py"); self.mf("ship", card, "--line", "2")
        code = (self.repo / "kernel.py").read_text(); self.assertEqual(self.git("rev-list", "--count", "HEAD"), "3"); self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), f"mf/{self.dir.name}")
        [self.assertIn(x, code) for x in ("TIMES_READ = 1", '"sum", 50', "# by hand")]; self.assertEqual(self.git("diff", "--stat").count("|"), 1)  # what the first line had at hand is still at hand
        # both change the same line
        self.edit("  # by hand", ""); self.edit('"sum", 50', '"sum", 40'); self.edit('"sum", 50', '"sum", 30', line=2); self.mf("run", "再减", "--cases", "16"); self.mf("ship", card)
        self.assertIn("有冲突：kernel.py", self.mf("run", "也减", "--line", "2", ok=False)); self.assertIn("<<<<<<<", (self.dir / "line2/kernel.py").read_text()); self.assertIn("语法错", self.mf("run", "也减", "--line", "2", ok=False))
        self.assertIn("line2-1.patch", self.mf("line", "2", "--new")); self.assertIn('"sum", 40', (self.dir / "line2/kernel.py").read_text()); self.assertIn('"sum", 30', (self.dir / "line2-1.patch").read_text())
        self.edit('"sum", 40', '"sum", 20', line=2); self.edit('"sum", 40', '"sum", 10'); self.mf("run", "线 2 先提交", "--cases", "16", "--line", "2"); self.assertIn("第 1 条线手上的改动和它冲突", self.mf("ship", card, "--line", "2"))
        self.assertIn("先提交，或者", self.mf("final", ok=False)); self.mf("line", "1", "--new"); self.assertEqual(self.git("status", "--porcelain"), "")
        self.edit('"sum", 20', '"sum", 5', line=2); subprocess.run(["git", "-C", str(self.dir / "line2"), "commit", "-qam", "by hand"], check=True); self.assertRegex(self.mf("status"), r"第 2 条线：.*手上改了 kernel.py")
        self.assertIn("没有算进来：第 2 条线", self.mf("final")); self.mf("line", "2", "--new"); self.assertIn('"sum", 5', (self.dir / "line2-2.patch").read_text()); self.mf("final"); self.assertFalse((self.dir / "line2").exists())  # nothing at hand: it goes

    def test_start_while_another_line_commits(self):
        """The baseline is not put back behind what was committed meanwhile."""
        self.mf("start"); self.mf("line", "2"); self.edit("TIMES_READ = 2", "TIMES_READ = 1", line=2); self.mf("run", "读一遍", "--cases", "16", "--line", "2")
        seen = []; slow = threading.Thread(target=lambda: seen.append(self.mf("start", ok=False))); slow.start(); time.sleep(1.5); self.mf("ship", str(self.dir / "card.md"), "--line", "2"); slow.join()
        self.assertIn("有了新的提交", seen[0]); self.assertEqual(json.loads((self.dir / ".mf/state.json").read_text())["base"], self.git("rev-parse", "HEAD"))

    def test_groups(self):
        """Two groups of GPUs share the cases of a command; the table keeps their order. Once one group has failed the other does not go on."""
        with mock.patch.dict(os.environ, MF_GROUPS="2"):
            d = json.loads((self.dir / "task.json").read_text()); (self.dir / "task.json").write_text(json.dumps({**d, "cases": ["16", "400", "17", "401"]})); self.assertIn("同时能测 2 条线", self.mf("start"))
            self.assertEqual(list(json.loads((self.dir / ".mf/state.json").read_text())["table"]), ["16", "400", "17", "401"]); self.assertTrue(list((self.dir / ".mf/runs").glob("*start/group2/old.log")))
            self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.mf("run", "读一遍", "--cases", "16,400,17"); self.assertTrue(list((self.dir / ".mf/runs").glob("*run/group2/new.log"))); self.mf("ship", str(self.dir / "card.md"))
            self.assertRegex(self.mf("final"), r"401 +\d+ +\d+ +-2\d\.\d%"); self.mf("line", "2"); self.edit("TIMES_READ = 1", "TIMES_READ = 2"); self.edit("import time", "import time  # 2", line=2)
            self.mf("run", "两条线各占一组", "--cases", "16,400", "--line", "2"); self.assertFalse(list(sorted((self.dir / ".mf/runs").glob("*run"))[-1].glob("group2")))
            self.edit("    return [rows", "    if rows == 17: raise ValueError('boom')\n    return [rows"); self.git("commit", "-qam", "坏的"); self.mf("line", "2", "--new"); began = time.time()
            self.assertIn("boom", self.mf("start", ok=False)); self.assertLess(time.time() - began, 15)

    def test_refusals(self):
        self.mf("start")
        self.assertIn("没有差别", self.mf("run", "空的", ok=False))
        self.edit("TIMES_READ = 2", "TIMES_READ = 1"); (self.repo / "other.py").write_text("x = 1\n")
        self.assertIn("超出范围", self.mf("ship", str(self.dir / "card.md"), ok=False)); (self.repo / "other.py").unlink()
        self.assertIn("没有 typo 这个名字", self.mf("run", "拼错", "--remove", "typo", ok=False))
        (self.dir / "bad.md").write_text("只有标题\n"); self.assertIn("卡片缺", self.mf("ship", str(self.dir / "bad.md"), ok=False))
        self.assertIn("还没测过", self.mf("ship", str(self.dir / "card.md"), ok=False))
        with open(self.dir / ".mf/log.jsonl", "a") as log:  # as a run leaves it that failed late: it does not stop a commit
            log.write(json.dumps({"do": "run", "idea": "没有这个尺寸", "began": 0, "ended": 9, "found": "失败"}) + "\n")
        self.edit("rows * k", "rows * k + 1"); self.assertIn("输出错", self.mf("run", "算错", ok=False)); self.assertIn("输出错", self.mf("ship", str(self.dir / "card.md"), ok=False))
        self.edit("rows * k + 1", "rows * k"); self.edit("+ rows", "+ rows * (2 if rows > 100 else 1)"); self.mf("run", "16 快、400 慢")
        self.assertIn("变慢的 case：400", self.mf("ship", str(self.dir / "card.md"), ok=False))
        self.assertEqual(self.git("log", "--format=%s"), "first")

    def test_fails_when_measured_again(self):
        """A version that crashes only in the second start of the last check does not pass it."""
        self.mf("start"); self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.edit("import time", "import os, time")
        self.edit("def layer(rows):", f"if os.path.exists('{self.dir}/seen') and len(open('{self.dir}/seen').read()) > 2:\n    raise ValueError('second start')\nopen('{self.dir}/seen', 'a').write('x')\n\n\ndef layer(rows):")
        self.mf("run", "第四次启动才崩", "--cases", "16"); self.mf("ship", str(self.dir / "card.md")); self.assertIn("new 在 setup 失败：GPU 0: ValueError: second start", self.mf("final", ok=False))

    def test_tests_that_hang(self):
        """The repository's tests wait for each other for ever: they are stopped, and what they said is shown."""
        d = json.loads((self.dir / "task.json").read_text()); (self.dir / "task.json").write_text(json.dumps({**d, "tests": "echo one failed; sleep 99"})); began = time.time()
        with mock.patch.object(cli, "TESTS", 1), self.assertRaises(cli.Stop) as got:
            cli.tested(cli.Task(str(self.dir)))
        self.assertIn("one failed", str(got.exception)); self.assertIn("没跑完", str(got.exception)); self.assertLess(time.time() - began, 20)

    def test_guarded_case(self):
        """Another model that shares the code: no row in the table, but it must not get slower."""
        for name, old, new in (("adapter.py", "        rows = int(case)\n", '        if ":" in case:\n            return {}\n        rows = int(case)\n'), ("adapter.py", "self.rows = int(case)", 'self.rows = int(case.split(":")[-1])'),
                               ("task.json", '"400"]', '"400", "flash:50"]')):
            f = self.dir / name; s = f.read_text(); self.assertIn(old, s); f.write_text(s.replace(old, new))
        self.assertIn("flash:50", self.mf("start")); self.assertNotIn("flash:50", json.loads((self.dir / ".mf/state.json").read_text())["table"])
        self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.edit("+ rows", "+ (400 if rows == 50 else rows)")
        self.mf("run", "只测了自己的", "--cases", "16"); self.mf("ship", str(self.dir / "card.md")); self.assertIn("比最初慢的 case：flash:50", self.mf("final", ok=False))

    def test_failures_end_at_once(self):
        self.mf("start")
        for code, says in (("raise ValueError('boom')", "boom"), ("import os; os._exit(3)", "进程退出")):
            self.git("checkout", "-q", "kernel.py"); self.edit('    launch("sum", 100)', f"    {code}")
            began = time.time(); self.assertIn(says, self.mf("run", "坏的", "--cases", "16", ok=False)); self.assertLess(time.time() - began, 20)

    def test_race(self):
        """Right most of the time is not right."""
        self.mf("start"); self.edit("    return [rows * k for k in range(4)]", "    launch.n = getattr(launch, 'n', 0) + 1\n    return [rows * k + (launch.n % 50 == 49) for k in range(4)]")
        self.edit("def layer(rows):", "count = [0]\n\n\ndef layer(rows):\n    count[0] += 1"); self.edit("launch.n = getattr(launch, 'n', 0) + 1\n    ", ""); self.edit("launch.n % 50 == 49", "count[0] % 50 == 49")
        self.assertIn("输出和第一次不同", self.mf("run", "偶尔错", "--cases", "16", ok=False))

    def test_hang(self):
        self.mf("start"); f = self.dir / ".mf/state.json"; s = json.loads(f.read_text()); s["took"] = {k: 0.1 for k in s["took"]}; f.write_text(json.dumps(s))
        self.edit('    launch("sum", 100)', "    time.sleep(1000)"); env = os.environ.get("MF_LEAST"); os.environ["MF_LEAST"] = "3"
        try:
            out = self.mf("run", "卡死", "--cases", "16", ok=False); self.assertIn("没有回答", out); self.assertRegex(out, r"kernel\.py\", line \d+ in layer")
        finally:
            os.environ.pop("MF_LEAST") if env is None else os.environ.update(MF_LEAST=env)


FAKE = """#!{python}
# Stands for the Copilot command line: what it does on launch n is line n of the file `plan`.
import os, subprocess, sys, time
from pathlib import Path
here = Path({here!r}); a = sys.argv[1:]
if "只回复 ok" in a: print("ok"); sys.exit()
night = a[a.index("--session-id") + 1] if "--session-id" in a else next(x for x in a if x.startswith("--resume=")).split("=")[1]
n = here / "launches"; k = len(n.read_text().splitlines()) if n.exists() else 0; n.open("a").write(" ".join(a[:3])[:60].replace(chr(10), " ") + chr(10))
do = (here / "plan").read_text().splitlines()[k]
d = here / "session-state" / night; d.mkdir(parents=True, exist_ok=True); time.sleep(1.2); say = lambda t: (d / "events.jsonl").open("a").write('{{"type": "%s"}}' % t + chr(10))
say("session.resume")
if do == "offline": sys.exit(1)
say("assistant.message")
mf = lambda *w: subprocess.run([{mf!r}, "-C", {here!r}, *w], env=dict(os.environ, COPILOT_AGENT_SESSION_ID=night))
if do == "hang": time.sleep(600)
if do == "work": mf("note", "接着做第", str(k), "项")
if do == "done": mf("note", "晨报：都做完了"); mf("keep", "--stop")
"""


class Keep(Bed):
    """Who goes on when the chat falls silent."""

    def night(self, *plan, until):
        (self.dir / "session-state/chat").mkdir(parents=True); (self.dir / "session-state/chat/events.jsonl").write_text('{"data": {"selectedModel": "m", "reasoningEffort": "max"}}\n')
        fake = self.dir / "copilot"; fake.write_text(FAKE.format(python=sys.executable, here=str(self.dir), mf=str(HOME / "bin/mf"))); fake.chmod(0o755); (self.dir / "plan").write_text("\n".join(plan) + "\n")
        self.env = {"COPILOT_HOME": str(self.dir), "COPILOT_AGENT_SESSION_ID": "chat", "MF_COPILOT": str(fake), "MF_SILENT": "3"}; os.environ.update(self.env); self.addCleanup(lambda: [os.environ.pop(k, None) for k in self.env if k != "MF_COPILOT"])
        self.assertIn("没有动静", self.mf("keep")); end = time.time() + 60; page = self.dir / "history.md"
        while time.time() < end and not (page.exists() and until in page.read_text()):
            time.sleep(0.3)
        text = page.read_text(); self.assertIn(until, text); return text, (self.dir / "launches").read_text().splitlines()

    def test_told_or_only_thought(self):
        """The plan, a card, a question: told when a message of the chat has their first line, not when a command has printed it."""
        f = self.dir / "session-state/chat/events.jsonl"; f.parent.mkdir(parents=True); f.write_text("")
        env = {"COPILOT_HOME": str(self.dir), "COPILOT_AGENT_SESSION_ID": "chat"}; os.environ.update(env); self.addCleanup(lambda: [os.environ.pop(k, None) for k in env])

        def say(text):
            with open(f, "a") as out:
                out.write(json.dumps({"type": "assistant.message", "data": {"content": text}}) + "\n")
        self.mf("start"); self.assertIn("mf note --plan", self.mf("status")); self.mf("note", "--plan", "权重读了两遍，先改它\n1. 读一遍：-40%")
        out = self.mf("status"); self.assertIn("权重读了两遍，先改它", out); self.assertNotIn("1. 读一遍", out.split("还没告诉用户")[1]); say("【打算】**权重读了两遍**，先改它"); self.assertNotIn("还没告诉用户", self.mf("status"))
        self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.mf("run", "读一遍", "--cases", "16"); self.assertRegex(self.mf("ship", str(self.dir / "card.md")), r"权重只读一遍（16 -4\d\.\d%）")
        self.mf("note", "--ask", "先问的"); self.mf("note", "--settled", "先问的不用了"); self.mf("note", "--ask", "两条队列：建议做，快 2%")
        out = self.mf("status"); self.assertIn("- 权重只读一遍", out); self.assertIn("- 两条队列：建议做", out); self.assertNotIn("- 先问的", out)
        say("提交 1：权重只读一遍（-40%）"); say("【决定】两条队列：建议做，快 2%"); self.assertNotIn("还没告诉用户", self.mf("status"))
        self.mf("note", "--idea", "先算本卡就有的行"); self.assertIn("还没排进方向", self.mf("status")); self.assertIn("你提的，还没估值", (self.dir / "opt.md").read_text())  # from any chat: whoever works sees it
        self.mf("note", "--plan", "两条队列以后，再试先算本卡的行"); self.assertNotIn("还没排进方向", self.mf("status"))
        page = (self.dir / "opt.md").read_text(); self.assertIn("优化方向：权重读了两遍", page); self.assertRegex(page, r"第 \d+ 节：两条队列")

    def test_takes_over_until_done(self):
        """Silence, a launch that hangs, two without a network, one that works, one that finishes: then nobody is launched any more."""
        text, launches = self.night("hang", "offline", "offline", "work", "done", "work", until="晨报")
        self.assertIn("连不上", text); self.assertIn("卡住了，重启它", text); self.assertIn("接着做第 3 项", text); time.sleep(5)
        self.assertEqual(len((self.dir / "launches").read_text().splitlines()), 5); self.assertTrue(launches[0].startswith("--session-id")); self.assertTrue(launches[1].startswith("--resume="))
        self.assertFalse((self.dir / ".mf/keep.json").exists())

    def test_gives_up_without_progress(self):
        text, _ = self.night("nothing", "nothing", "work", until="没有进展"); time.sleep(3); self.assertEqual(len((self.dir / "launches").read_text().splitlines()), 2)

    def test_handed_back(self):
        """The chat is back: it may not work beside the other one, and gets the work with what was done."""
        self.night("hang", until="接手"); self.assertIn("先把活接回来", self.mf("start", ok=False)); self.assertIn("正在做这个任务", self.mf("status", ok=False))
        self.assertIn("活接回来了", self.mf("keep", "--stop")); self.assertFalse((self.dir / ".mf/keep.json").exists()); self.mf("start")

    def test_sees_to_the_command_line(self):
        """A new task installs it without a word; it is only told when that fails, or when it does not answer."""
        home = self.dir / "home"; old = {k: os.environ.get(k) for k in ("HOME", "MF_COPILOT", "MF_INSTALL")}; os.environ.update(HOME=str(home)); del os.environ["MF_COPILOT"]
        put = lambda says: f"mkdir -p {home}/.local/bin && printf '#!/bin/sh\\necho {says}\\n' > {home}/.local/bin/copilot && chmod +x {home}/.local/bin/copilot"
        try:
            os.environ["MF_INSTALL"] = "echo no route to host; false"; out = self.mf("start"); self.assertIn("装不上", out); self.assertIn("no route to host", out); self.assertIn("先看", out)
            os.environ["MF_INSTALL"] = put("please log in"); self.assertIn("/login", self.mf("start")); self.assertIn("/login", self.mf("start"))
            os.environ["MF_INSTALL"] = put("ok"); shutil.rmtree(home); self.assertNotIn("Copilot", self.mf("start")); self.assertTrue((home / ".local/bin/copilot").exists())
        finally:
            [os.environ.pop(k, None) if v is None else os.environ.update({k: v}) for k, v in old.items()]

    def test_waits_for_the_user(self):
        self.mf("note", "--ask", "4 行用哪条路径"); page = self.dir / "opt.md"; self.assertIn("节：4 行用哪条路径", page.read_text()); self.mf("note", "--settled", "用 decode"); self.assertIn("**等你定**：没有", page.read_text())


def one(name):
    r = subprocess.run([sys.executable, "-m", "unittest", f"tests.test_mf.{name}"], cwd=HOME, capture_output=True, text=True); print("ok  " if not r.returncode else "FAIL", name, "" if not r.returncode else "\n" + r.stderr, flush=True)
    return r.returncode


if __name__ == "__main__":
    names = [f"{c.__name__}.{t}" for c in (Method, Share, Look, Pages, Toy, Keep) for t in unittest.defaultTestLoader.getTestCaseNames(c)]
    with concurrent.futures.ThreadPoolExecutor(max(1, min(12, os.cpu_count() // 4))) as pool:
        bad = sum(map(bool, pool.map(one, names)))
    print(f"{len(names)} tests, {bad} failed"); sys.exit(bool(bad))
