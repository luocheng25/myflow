"""python3 -m unittest -v tests/test_mf.py: the method, then every command on the toy, no GPU needed."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
from myflow import method  # noqa: E402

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
        g = method.gap(3650, 3600, {"bytes": 2.5e9, "flops": 3.8e12}, work, times, self.MI325X)
        self.assertAlmostEqual(sum(g["parts"].values()), 3650 - g["ref"], places=6)
        self.assertGreater(g["parts"]["extra"], 0); self.assertAlmostEqual(g["parts"]["others"], 60)
        one = method.gap(500, 480, {"bytes": 1.5e9}, [("call", 3e9, 0)], [[(False, 0, 480)]], self.MI325X)
        self.assertAlmostEqual(sum(one["parts"].values()), 500 - one["ref"], places=6); self.assertAlmostEqual(one["bytes"], 2)

    def test_gap_of_overlapping_gemms(self):
        """Down starts on a side stream while Gate/Up is still at work: both are main GEMMs, the time they share counts once."""
        work, times = [("up", 1e9, 1e12), ("down", 1e9, 1e12), ("sum", 0, 0)], [[(False, 0, 1000), (True, 800, 1900), (False, 1900, 2000)]]
        g = method.gap(2000, 2000, {"bytes": 2e9, "flops": 2e12}, work, times, self.MI325X)["parts"]
        self.assertAlmostEqual(g["outside"], 100); self.assertAlmostEqual(g["slow"], 1900 - 2 * method.full_speed(1e9, 1e12, self.MI325X))

    def test_verdict(self):
        v = method.verdict
        self.assertIsNone(v([-50, -50], 1000)); self.assertEqual(v([-50, -48, -52], 1000), "快"); self.assertEqual(v([12, 13, 12], 1000), "慢")
        self.assertEqual(v([2, 1, 0], 1000), "平"); self.assertIsNone(v([-80, -50, -40, -70], 1000))  # scatters: a GPU between two clock states
        self.assertEqual(v([-80, -50, -40, -70], 1000, last=True), "快")
        self.assertEqual(v([4, 10, 4], 1000), "平"); self.assertIsNone(v([4, 10, 4], 1000, ship=True))  # exploring, no gain is enough; a commit has to rule out a loss


class Toy(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="mf-toy-")); self.repo = self.dir / "repo"; self.repo.mkdir()
        for f in ("adapter.py", "task.json"):
            shutil.copy(HOME / "examples/toy" / f, self.dir)
        shutil.copy(HOME / "examples/toy/kernel.py", self.repo)
        self.git("init", "-q", "-b", "main"); self.git("config", "user.name", "t"); self.git("config", "user.email", "t@t"); self.git("add", "-A"); self.git("commit", "-qm", "first")
        (self.dir / "card.md").write_text(CARD)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), *a], capture_output=True, text=True, check=True).stdout.strip()

    def mf(self, *a, ok=True):
        r = subprocess.run([str(HOME / "bin/mf"), "-C", str(self.dir), *a], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0 if ok else 1, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def edit(self, old, new):
        f = self.repo / "kernel.py"; s = f.read_text(); self.assertIn(old, s); f.write_text(s.replace(old, new))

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
        self.assertIn("已提交", self.mf("ship", str(self.dir / "card.md")))
        said = self.git("log", "-1", "--format=%B"); self.assertTrue(said.startswith("权重只读一遍")); self.assertRegex(said, r"16：\d+ → \d+ us（-\d"); self.assertIn("多做的功", said)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertRegex(self.mf("final"), r"16 +\d+ +\d+ +-4\d\.\d%"); self.assertIn("gemm", next((self.dir / ".mf/runs").glob("*run*/launches.txt")).read_text())
        out = self.mf("status"); self.assertIn("mf 运行", out)
        page = (self.dir / "report.md").read_text(); self.assertIn("权重只读一遍", page); self.assertIn("去掉 nosum", page)

    def test_refusals(self):
        self.mf("start")
        self.assertIn("没有差别", self.mf("run", "空的", ok=False))
        self.edit("TIMES_READ = 2", "TIMES_READ = 1"); (self.repo / "other.py").write_text("x = 1\n")
        self.assertIn("超出范围", self.mf("ship", str(self.dir / "card.md"), ok=False)); (self.repo / "other.py").unlink()
        self.assertIn("没有 typo 这个名字", self.mf("run", "拼错", "--remove", "typo", ok=False))
        (self.dir / "bad.md").write_text("只有标题\n"); self.assertIn("卡片缺", self.mf("ship", str(self.dir / "bad.md"), ok=False))
        self.edit("rows * k", "rows * k + 1"); self.assertIn("输出错", self.mf("run", "算错", ok=False)); self.assertIn("输出错", self.mf("ship", str(self.dir / "card.md"), ok=False))
        self.edit("rows * k + 1", "rows * k"); self.edit("+ rows", "+ rows * (2 if rows > 100 else 1)")  # faster at 16, slower at 400
        out = self.mf("ship", str(self.dir / "card.md"), ok=False); self.assertIn("重启进程再测一次", out); self.assertIn("变慢的 case：400", out)
        self.assertEqual(self.git("log", "--format=%s"), "first")

    def test_fails_when_measured_again(self):
        """A version that looks slower and then hangs or crashes in the next start is refused for that."""
        self.mf("start"); self.edit("+ rows", "+ rows * 2"); self.edit("import time", "import os, time")
        self.edit("def layer(rows):", f"if os.path.exists('{self.dir}/seen') and len(open('{self.dir}/seen').read()) > 1:\n    raise ValueError('second start')\nopen('{self.dir}/seen', 'a').write('x')\n\n\ndef layer(rows):")
        out = self.mf("ship", str(self.dir / "card.md"), ok=False); self.assertIn("重启进程再测一次", out); self.assertNotIn("Traceback (most recent call last):\n  File \"<string>\"", out); self.assertEqual(self.git("log", "--format=%s"), "first")

    def test_guarded_case(self):
        """Another model that shares the code: no row in the table, but it must not get slower."""
        for name, old, new in (("adapter.py", "        rows = int(case)\n", '        if ":" in case:\n            return {}\n        rows = int(case)\n'), ("adapter.py", "self.rows = int(case)", 'self.rows = int(case.split(":")[-1])'),
                               ("task.json", '"400"]', '"400", "flash:50"]')):
            f = self.dir / name; s = f.read_text(); self.assertIn(old, s); f.write_text(s.replace(old, new))
        self.assertIn("flash:50", self.mf("start")); self.assertNotIn("flash:50", json.loads((self.dir / ".mf/state.json").read_text())["table"])
        self.edit("TIMES_READ = 2", "TIMES_READ = 1"); self.edit("+ rows", "+ (400 if rows == 50 else rows)")
        self.assertIn("变慢的 case：flash:50", self.mf("ship", str(self.dir / "card.md"), ok=False)); self.assertEqual(self.git("log", "--format=%s"), "first")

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


if __name__ == "__main__":
    unittest.main()
