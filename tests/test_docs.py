"""Design-document checks and `mf teachback` (user request 12-06), CPU only."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import unittest

from test_milestones import MilestoneBase
from test_myflow import mf

from myflow import docgen, guard, ms, teachback
from myflow.core import PKG_ROOT, append_event

LEGEND = ("图例：`→` 必要先后；`|` 穿插；「等 X」= 用之前等 X 到达；`b` = WG barrier；`b（不等 LDS 写）` = 会合前不等 LDS 写；\n"
          "`[条件]` = 条件成立才做：写在行首管这一行余下的步骤，写在行中只管紧跟的一步。\n")
CHART = "```text\n序言\n  发读 A(0) → 等 A(0) → b\n稳态：每个 k\n  [k > 0] 等 W(k) → 解码 | MFMA → b（不等 LDS 写）\n收尾\n  写出\n```\n"
FOLDS = "<details><summary>为什么这样排 · 实测</summary>\n\n- 依据：…\n\n</details>\n"
VARIANTS = ("  | " + " | ".join(ms.TASK_COLUMNS) + " |\n  |" + "---|" * len(ms.TASK_COLUMNS) + "\n"
            "  | 4 wave 版 | #11 | 4（寄存器） | 128 → 4 | 16 KiB | 64 行 × 128 通道 | 4 | 1 → 4 | 1×4 | 64 行 × 32 通道 |\n")
EXAMPLES = "  | 例子 | grid | WG 数 | 每 CU | 几轮 |\n  |---|---|---|---|---|\n  | M4096 | (5, 1208) | 6040 | 75 | 19 |\n"
DIVISION = "- **任务划分**：\n\n" + VARIANTS + "\n  - grid = 64 × 每列块 32 个 X。\n\n" + EXAMPLES
# every kernel embeds its full flows in a table (user 12-08); generated from a 流程 column, as a writer starts it
EMBED = "| 变体 | 用在哪 | 流程 |\n|---|---|---|\n| 排序 | #1 | 主路径 |\n"
GOOD = docgen.generate(
    "# k\n\n## 1. 整体\n\n### 1.1 一次调用\n\n" + DIVISION + "\n## 2. 各步\n\n### 2.1 前端\n\n"
    "#### A. 排序\n\n- **流水线**（图例见下）：\n\n" + CHART + "\n" + LEGEND + "\n" + EMBED + "\n#### B. 量化\n\n"
    "- **数据放置**：激活放 LDS（理由与实测见折叠里的表）。\n\n<details><summary>为什么</summary>\n\n"
    "- 各形状的取值见折叠的表（折叠里不算）。\n\n</details>\n")[0]


def kernels_doc(extra=""):
    return GOOD + extra + "\n" + FOLDS


class DesignDocTest(unittest.TestCase):
    def test_design_problems_catch_what_failed_a_teachback(self):
        """mega-tp-a8w4-trim M18: the expanded layer pointed to folds for X / Y counts and the legend had no b variant
        and no [condition] scope - the teach-back readers could not answer; these checks find each of them."""
        self.assertEqual(ms.design_problems(kernels_doc()), [])
        bad = ms.design_problems(GOOD.replace("每列块 32 个 X", "每列块的 X，取值见折叠的表"))
        self.assertEqual(len(bad), 1, bad)
        grid_line = GOOD.splitlines().index("  - grid = 64 × 每列块 32 个 X。") + 1
        self.assertIn(f"展开层把取值推给折叠：第 {grid_line} 行「取值见折叠」", bad[0])
        quoted = GOOD.replace("grid = 64", "不写「见折叠的表」，grid = 64")  # a template quoting the phrase
        self.assertEqual(ms.design_problems(quoted), [])
        in_chart = GOOD.replace("  写出\n", "  写出（各形状用哪种见折叠里的表）\n")  # flowcharts are expanded layer too
        self.assertIn("见折叠里的表", ms.design_problems(in_chart)[0])
        no_variant = GOOD.replace("`b（不等 LDS 写）` = 会合前不等 LDS 写；", "")
        chart_line = GOOD.splitlines().index("  [k > 0] 等 W(k) → 解码 | MFMA → b（不等 LDS 写）") + 1
        self.assertIn(f"b（不等 LDS 写）（第 {chart_line} 行）", ms.design_problems(no_variant)[0])
        no_scope = GOOD.replace("写在行首管这一行余下的步骤，写在行中只管紧跟的一步", "只在条件成立时做")
        self.assertIn("[条件] 的作用范围", ms.design_problems(no_scope)[0])
        no_legend = GOOD.replace(LEGEND, "")
        self.assertIn("1 张流程图没有图例", ms.design_problems(no_legend)[0])
        diagram = "## 1. 整体\n\n```text\nTP 层 → kernel → 跨卡求和\n```\n"  # arrows only: not a flowchart
        self.assertEqual(ms.design_problems(diagram), [])

    def test_numbering_and_pipeline_flowchart(self):
        skip = "## 1. a\n\n### 1.1 b\n\n### 1.3 c\n\n## 3. d\n\n#### B. e\n"
        bad = ms.design_problems(skip)
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("第 5 行「1.3 c」排在 1.1 之后", bad[0])
        self.assertIn("第 7 行「3. d」排在 1 之后", bad[0])
        self.assertIn("第 9 行「B. e」排在 开头 之后", bad[0])
        prose = "## 1. a\n\n- **流水线**：先读、再算、再写。\n"
        self.assertIn("流水线没有流程图：第 3 行", ms.design_problems(prose)[0])
        # 任务划分's table format (user 12-08): variant table (fixed headers) -> grid = ... -> examples table -> the rest
        ok = "## 1. a\n\n" + DIVISION + "\n  - 其余。\n"
        self.assertEqual(ms.design_problems(ok), [])
        cases = ((ok.replace(VARIANTS, ""), "缺变体表"),
                 (ok.replace("| 每个 wave 管什么 |", "| 管什么 |"), "的变体表表头不对"),
                 (ok.replace("| 64 行 × 32 通道 |", "|  |"), "的变体表第 1 行列数不对或有空格"),
                 (ok.replace("  - grid = 64 × 每列块 32 个 X。\n", ""), "的变体表之后缺 grid 公式"),
                 (ok.replace(EXAMPLES, ""), "的 grid 公式之后缺例子表"),
                 (ok.replace("\n  - grid = 64 × 每列块 32 个 X。\n\n" + EXAMPLES, "\n" + EXAMPLES + "\n  - grid = 64。\n"),
                  "的 grid 公式之后缺例子表"))
        for bad_doc, why in cases:
            got = ms.design_problems(bad_doc)
            self.assertEqual(len(got), 1, (why, got))
            self.assertIn("任务划分不合表格格式：第 3 行" + why, got[0])
        self.assertEqual(ms.render_problems(ok), [])  # indented two spaces after a blank line: rendered inside the item

    def test_expanded_layer_keeps_fold_titles_only(self):
        doc = "# t\n\n" + FOLDS + "\n```text\n<details>\n不是折叠\n```\n\n- 展开层\n"
        out = ms.expanded_layer(doc)
        self.assertNotIn("依据", out)
        self.assertIn("\n▸ 为什么这样排 · 实测\n", out)  # GitHub shows a closed fold as its title
        self.assertIn("不是折叠", out)
        self.assertIn("- 展开层", out)

    def test_teachback_rules_are_the_templates(self):
        tpl = (PKG_ROOT / "templates" / "TEACHBACK.md").read_text(encoding="utf-8")
        for rule in teachback.RULES + (teachback.EXTRA[1], teachback.EXTRA[3]):
            self.assertIn(rule, tpl)


ROW = " | 4（寄存器） | 128 → 4 | 16 KiB | 16 行 × 256 列 | 1 | 1 → 4 | 1×1 | 16 行 × 256 列 | "
FLOW_DOC = ("## 1. a\n\n#### A. k\n\n- **任务划分**：\n\n"
            "  | " + " | ".join(ms.TASK_COLUMNS) + " | 流程 |\n  |" + "---|" * (len(ms.TASK_COLUMNS) + 1) + "\n"
            "  | 块 16 | `#4`" + ROW + "Qwen：Ⓑ；DS：主路径 |\n"
            "  | 块 32 | #6" + ROW + "DS：Ⓐ Ⓑ |\n\n  - grid = (H/512, 排序块上界)。\n\n" + EXAMPLES +
            "\n- **流水线**（图例见下）：\n\n```text\n序言\n  写小表 → 读块头 → 等\n  → 等 mq → 写进 LDS → b\n"
            "稳态：第 u 对，u = 0 … 3\n  → 每个 64-K 步 k：发读下一对的第 k 块 | 从 LDS 读 A(k) | 等 W(u, k) → 4·S 条 MFMA\n"
            "  → 收尾：写 routes\n```\n\n" + LEGEND +
            "\n<details><summary>Ⓐ 常驻 · 块 32：序言把激活读进寄存器常驻</summary>\n\n```diff\n-   → 等 mq → 写进 LDS → b\n"
            "+   → 等 mq → 写进 LDS → b → 读进寄存器、常驻\n  …\n~ 「| 从 LDS 读 A(k) 」→「」\n```\n\n</details>\n\n"
            "<details><summary>Ⓑ 原子加 · Qwen：收尾原子加进 out</summary>\n\n```diff\n+   → 算每行在 out 里的偏移\n  稳态：…\n  …\n"
            "-   → 收尾：写 routes\n+   → 收尾：原子加进 out\n```\n\n</details>\n")


class DocGenTest(unittest.TestCase):
    """mf doc gen (user requests 12-08): full flows = main path + change packs, folded under the variant rows of the
    task-division table; the 流程 column only starts a table, the fold titles say which packs each model takes."""

    def flow(self, text, title):
        return text.split(f"<summary>{title}</summary><pre>", 1)[1].split("</pre>", 1)[0]

    def test_generates_folds_under_variant_rows(self):
        self.assertIn("完整流程不是最新", " ".join(ms.design_problems(FLOW_DOC)))
        new, probs, count, bare = docgen.generate(FLOW_DOC)
        self.assertEqual((probs, count, bare), ([], 3, []))
        self.assertIn('<tr><td>块 16</td><td><code>#4</code></td>', new)  # the Markdown table became HTML
        self.assertNotIn("<th>流程</th>", new)  # without the 流程 column
        self.assertEqual(new.count('<td colspan="10">'), 2)
        qwen = self.flow(new, "完整流程 · Qwen · 主路径 + Ⓑ 原子加")  # the titles name the packs
        self.assertIn("  → 算每行在 out 里的偏移 ◀Ⓑ\n稳态：第 u 对", qwen)  # ◀ names the pack
        self.assertIn("  → 收尾：原子加进 out ◀Ⓑ", qwen)
        self.assertNotIn("◀", self.flow(new, "完整流程 · DS · 主路径"))
        both = self.flow(new, "完整流程 · DS · 主路径 + Ⓐ 常驻 + Ⓑ 原子加")
        self.assertIn("读进寄存器、常驻 ◀Ⓐ", both)
        self.assertIn("发读下一对的第 k 块 | 等 W(u, k) → 4·S 条 MFMA ◀Ⓐ", both)  # the ~ rule took the LDS read out
        self.assertEqual(docgen.generate(new)[0], new)  # idempotent: the fold titles are the source now
        self.assertEqual(ms.design_problems(new), [])  # the HTML variant table passes the 任务划分 format
        self.assertEqual(ms.render_problems(new), [])
        shown = ms.expanded_layer(new)
        self.assertNotIn("收尾：原子加进 out", shown)  # folds inside table cells are folds too (their body)
        self.assertIn("  → 收尾：写 routes", shown)
        self.assertIn('<tr><td colspan="10">▸ 完整流程 · Qwen · 主路径 + Ⓑ 原子加</td></tr>', shown)  # titles stay
        self.assertIn("\n▸ Ⓑ 原子加 · Qwen：收尾原子加进 out\n", shown)
        stale = new.replace("  写小表 → 读块头", "  写整套小表 → 读块头", 1)
        self.assertIn("完整流程不是最新", " ".join(ms.design_problems(stale)))
        # a title is the mapping: drop Ⓑ from it and the flow loses the pack; a renamed pack renames the titles
        fewer = docgen.generate(new.replace("· 主路径 + Ⓐ 常驻 + Ⓑ 原子加<", "· 主路径 + Ⓐ<"))[0]
        self.assertNotIn("原子加进 out", self.flow(fewer, "完整流程 · DS · 主路径 + Ⓐ 常驻"))
        bare = new.replace(LEGEND, "")  # nothing under the main chart tells its symbols (user 12-09: a 记号 line)
        self.assertIn("主路径图下面没有「记号：」行：「A. k」", " ".join(ms.design_problems(bare)))
        sym = new.replace(LEGEND, "记号：`→` 先后；`|` 穿插；`b` = WG barrier\n")
        self.assertNotIn("主路径图下面没有", " ".join(ms.design_problems(sym)))
        terse = new.replace("Ⓑ 原子加 · Qwen：收尾原子加进 out<", "Ⓑ 原子加 · Qwen<")  # the title is all a closed fold shows
        self.assertIn("改动包标题没写改了什么：「Ⓑ 原子加」", " ".join(ms.design_problems(terse)))
        renamed = new.replace("<summary>Ⓐ 常驻 · 块 32", "<summary>Ⓐ 激活常驻 · 块 32")
        self.assertIn("完整流程不是最新", " ".join(ms.design_problems(renamed)))
        self.assertIn("· 主路径 + Ⓐ 激活常驻 + Ⓑ 原子加<", docgen.generate(renamed)[0])

    def test_marks_name_every_pack_that_changed_a_line(self):
        main = ["序言", "  发读 A(0) → 等 → b", "收尾", "  写出"]
        packs = {"Ⓐ": ("一", ["~ 「发读 A(0)」→「发读 A(0..1)」"]),
                 "Ⓑ": ("二", ["  收尾", "-   写出", "+   原子加进 out", "~ 「等 → b」→「等」"])}
        got = docgen.marked(main, docgen.traced_flow(main, packs, ["Ⓐ", "Ⓑ"]))
        self.assertEqual(got, ["序言", "  发读 A(0..1) → 等 ◀ⒶⒷ", "收尾", "  原子加进 out ◀Ⓑ"])

    def test_tables_left_with_a_flow_column_and_rows_without_flows(self):
        new = docgen.generate(FLOW_DOC)[0]
        rows = [ln for ln in new.split("\n") if ln.startswith("<tr><td>")]
        old = new.replace("<th>每个 wave 管什么</th></tr>", "<th>每个 wave 管什么</th><th>流程</th></tr>")
        old = old.replace('colspan="10"', 'colspan="11"')
        old = old.replace(rows[0], rows[0][:-5] + "<td>Qwen：Ⓑ；DS：主路径</td></tr>")
        old = old.replace(rows[1], rows[1][:-5] + "<td>DS：Ⓐ</td></tr>")  # mf f20f6eb kept the column in HTML
        moved = docgen.generate(old)[0]
        self.assertNotIn("<th>流程</th>", moved)
        self.assertIn("<summary>完整流程 · DS · 主路径 + Ⓐ 常驻</summary>", moved)  # the column wins once
        lost = re.sub(r'<tr><td colspan="10"><details><summary>完整流程 · DS · 主路径 \+ Ⓐ.*?</td></tr>\n', "",
                      new, flags=re.S)
        self.assertIn("「块 32」下面没有完整流程", " ".join(docgen.generate(lost)[1]))
        bare = new.replace(new[new.index("<table>"):new.index("</table>") + len("</table>")], "")
        self.assertIn("流程没有嵌进表格：「A. k」", " ".join(ms.design_problems(bare)))

    def test_reports_packs_that_do_not_apply(self):
        cases = ((FLOW_DOC.replace("-   → 等 mq → 写进 LDS → b\n", "-   → 等 ms → 写进 LDS → b\n"),
                  "Ⓐ 的「→ 等 ms → 写进 LDS → b」在叠到这里的图里找不到"),
                 (FLOW_DOC.replace("DS：Ⓐ Ⓑ", "DS：Ⓒ"), "「DS」用了 Ⓒ，这一节没有这个改动包"),
                 (FLOW_DOC.replace("~ 「| 从 LDS 读 A(k) 」→「」", "~ 「从 HBM 读」→「」"), "Ⓐ 的「从 HBM 读」"),
                 (FLOW_DOC.replace("DS：Ⓐ Ⓑ", "DS：全部"), "写「主路径」或改动包的字母"))
        for doc, why in cases:
            new, probs, _, _ = docgen.generate(doc)
            self.assertEqual(new, doc)  # nothing written while a pack fails
            self.assertIn(why, " ".join(probs))
            self.assertIn("完整流程生成不了", " ".join(ms.design_problems(doc)))

    def test_cli(self):
        import tempfile
        from pathlib import Path
        path = Path(tempfile.mkdtemp(prefix="mf-doc-")) / "kernels.md"
        path.write_text(FLOW_DOC, encoding="utf-8")
        rc, out = mf("doc", "gen", path, "--check")
        self.assertEqual(rc, 1, out)
        self.assertIn("完整流程不是最新", out)
        rc, out = mf("doc", "gen", path)
        self.assertEqual(rc, 0, out)
        self.assertIn("已生成 3 张完整流程", out)
        rc, out = mf("doc", "gen", path, "--check")
        self.assertEqual(rc, 0, out)
        self.assertIn("3 张完整流程，已是最新", out)


class TeachbackTest(MilestoneBase):
    def test_review_lists_design_problems_of_changed_docs(self):
        """用户 12-18: the design documents are written and checked at the --final milestone; before it the review only
        hears how GitHub would render the documents it changed."""
        tdir = self.ready()
        self.configure()
        self.ok("set", "t1", 'doc.paths=["docs/*.md"]')
        self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
        self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
        self.verify("L1")
        bad = kernels_doc().replace(LEGEND, "") + "\n<div>\n## 不渲染\n"
        for mid, final in (("M1", ()), ("M2", ("--final", "--docs"))):
            self.ok("ms", "plan", "t1", mid, "--title", "speed 1.3", "--type", "perf", "--expect", "1.3", "--goal", "G1",
                    *final)
            self.ok("ms", "prep", "t1", mid, "--lane", "L1")
            wt, d = tdir / "wt" / "_ms", tdir / "milestones" / mid
            (wt / "docs" / "kernels.md").write_text(bad)
            (d / "card.md").write_text(f"### {mid}\n**What**: raise SPEED\n**Why**: toy\n")
            out = self.ok("ms", "review", "t1", mid, "--session", "r1", "--card", d / "card.md", "-m", "doc")
            self.assertIn("⚠ docs/kernels.md 渲染：第", out)
            if not final:
                self.assertNotIn("流程图没有图例", out)
                self.assertNotIn("⚠ 入口文档", out)  # prep's skeleton is not the design document yet
                self.ok("ms", "drop", "t1", mid, "the last one after all")
        self.assertIn("⚠ docs/kernels.md：1 张流程图没有图例", out)
        self.assertIn("改完重新 mf ms review", out)

    def answers(self, d, tag, counts):
        for k, (label, n, yes, part, no) in counts.items():
            (d / tag / f"L{k}.md").write_text(f"{label}；{n} 题：能答 {yes}、部分 {part}、答不了 {no}\n\n## T1\n…\n")

    def test_teachback_prep_check_and_status_signal(self):
        tdir, wt, _ = self.milestone1()
        self.ok("set", "t1", 'doc.paths=["docs/*.md"]')
        (wt / "docs" / "kernels.md").write_text(kernels_doc())
        rc, out = mf("teachback", "prep", "t1")
        self.assertEqual(rc, 3, out)  # no questions yet: mf writes a skeleton with «…» to fill
        q = tdir / "teachback" / "questions.md"
        self.assertIn("«", q.read_text())
        rc, out = mf("teachback", "prep", "t1")
        self.assertEqual(rc, 3, out)
        self.assertIn("«…» 没填", out)
        fixed = tdir / "q.md"
        fixed.write_text("# 题\n## 第 1 级：只读入口文档\n- T1 几步？\n- T2 怎么选？\n## 第 2 级：展开层\n- K1 grid？\n"
                         "## 第 3 级：全文\n- Q1 为什么？\n- Q2 门槛？\n- Q3 协议？\n- Q4 确定性？\n- Q5 移植？\n")
        out = self.ok("teachback", "prep", "t1", "--questions", fixed)
        self.assertIn("听讲 tb1 已备好", out)
        self.assertIn("teachback check t1 --tag tb1", out)  # the hint is a command that runs (it had task and action swapped)
        self.assertIn("kernel 设计说明 kernels.md", out)
        d = tdir / "teachback"
        self.assertIn("<details>", (d / "tb1" / "full" / "kernels.md").read_text())
        self.assertNotIn("<details>", (d / "tb1" / "visible" / "kernels.md").read_text())
        self.assertEqual((d / "tb1" / "visible" / "ENTRY.md").read_text(), (wt / "docs" / "ENTRY.md").read_text())
        p2 = (d / "tb1" / "prompt-L2.md").read_text()
        self.assertIn(str(d / "tb1" / "visible" / "kernels.md") + "（每个 `<details>` 折叠块只留标题行", p2)
        self.assertIn("「入口文档 + kernel 设计说明的展开层；1 题：能答 a、部分 b、答不了 c」", p2)
        self.assertIn(teachback.RULES[0], p2)
        self.assertNotIn("kernels.md", (d / "tb1" / "prompt-L1.md").read_text().split("## 规则")[0])
        # a reader that ended without writing its file, then a level 3 below 80 %
        self.answers(d, "tb1", {1: ("只读入口文档", 2, 2, 0, 0), 2: ("展开层", 1, 1, 0, 0)})
        rc, out = mf("teachback", "check", "t1")
        self.assertEqual(rc, 1, out)
        self.assertIn("第 3 级没写结果文件 L3.md", out)
        self.answers(d, "tb1", {3: ("全文", 5, 3, 2, 0)})
        rc, out = mf("teachback", "check", "t1")
        self.assertEqual(rc, 1, out)
        self.assertIn("第 3 级（入口文档 + kernel 设计说明全文）：5 题 能答 3、部分 2、答不了 0 ✗", out)
        sigs = {s["code"]: s for s in guard.direction(self.st())}
        self.assertEqual(sigs["teachback"]["level"], "warn")
        self.answers(d, "tb1", {3: ("全文", 5, 4, 1, 0)})
        out = self.ok("teachback", "check", "t1")
        self.assertIn("听讲 tb1：2/0/0 · 1/0/0 · 4/1/0 → 通过", out)
        sigs = {s["code"]: s for s in guard.direction(self.st())}
        self.assertEqual((sigs["teachback"]["level"], sigs["quality"]["level"]), ("ok", "ok"), sigs)
        (wt / "docs" / "kernels.md").write_text(kernels_doc().replace("grid = 64 × 每列块 32 个 X", "取值见折叠的表"))
        append_event(tdir, "phase", "报告", by="mf", phase="report", round=1)  # due at the report (and the --final one)
        sig = {s["code"]: s for s in guard.direction(self.st())}["quality"]
        self.assertEqual(sig["level"], "warn", sig)
        self.assertIn("kernels.md：展开层把取值推给折叠", sig["msg"])

    def test_teachback_is_optional_unless_asked_for(self):
        """用户 12-20: the teach-back is optional (doc.teachback=false by default): reaching the report without one is
        no warning; doc.teachback=true makes it one again."""
        tdir, wt, _ = self.milestone1()
        append_event(tdir, "phase", "报告", by="mf", phase="report", round=1)

        def sig():
            return {s["code"]: s for s in guard.direction(self.st())}["teachback"]

        self.assertEqual(sig()["level"], "ok")
        self.assertNotIn("ms_teachback", {a["code"] for a in guard.alerts(self.st())})
        self.ok("set", "t1", "doc.teachback=true")
        self.assertEqual((sig()["level"], sig()["msg"]), ("warn", "还没做听讲测试：报告前按模板测三级（mf teachback prep t1）"))

    def test_teachback_is_taken_once_and_a_failed_one_gets_one_rewrite(self):
        """用户 12-18: one teach-back; after a failed one the documents get one rewrite and no re-test, and documents
        changed after a pass are information only, at the report too."""
        tdir, wt, _ = self.milestone1()
        self.ok("set", "t1", 'doc.paths=["docs/*.md"]')
        (wt / "docs" / "kernels.md").write_text(kernels_doc())
        fixed = tdir / "q.md"
        fixed.write_text("# 题\n## 第 1 级：只读入口文档\n- T1 几步？\n- T2 怎么选？\n## 第 2 级：展开层\n- K1 grid？\n"
                         "## 第 3 级：全文\n- Q1 为什么？\n- Q2 门槛？\n- Q3 协议？\n- Q4 确定性？\n- Q5 移植？\n")
        self.ok("teachback", "prep", "t1", "--questions", fixed)
        d = tdir / "teachback"
        self.answers(d, "tb1", {1: ("只读入口文档", 2, 2, 0, 0), 2: ("展开层", 1, 1, 0, 0), 3: ("全文", 5, 3, 2, 0)})
        rc, out = mf("teachback", "check", "t1")
        self.assertEqual(rc, 1, out)
        self.assertIn("补写一轮（按规则不重测）", out)

        def sig():
            return {s["code"]: s for s in guard.direction(self.st())}["teachback"]

        self.assertEqual((sig()["level"], sig()["msg"]), ("warn", "听讲 tb1：2/0/0 · 1/0/0 · 3/2/0 → 未通过：补写一轮，不重测"))
        (wt / "docs" / "kernels.md").write_text(kernels_doc("\n".join(f"- 补写第 {i} 条" for i in range(40))))
        self.assertEqual((sig()["level"], sig()["msg"]), ("ok", "tb1 未通过，之后已补写（kernels.md 改了 40 行）：按规则不重测"))
        self.assertNotIn("ms_teachback", {a["code"] for a in guard.alerts(self.st())})
        self.ok("teachback", "prep", "t1", "--tag", "tb2")
        self.answers(d, "tb2", {1: ("只读入口文档", 2, 2, 0, 0), 2: ("展开层", 1, 1, 0, 0), 3: ("全文", 5, 4, 1, 0)})
        self.ok("teachback", "check", "t1", "--tag", "tb2")
        (wt / "docs" / "kernels.md").write_text(kernels_doc("\n".join(f"- 又改第 {i} 条" for i in range(40))))
        append_event(tdir, "phase", "报告", by="mf", phase="report", round=1)
        self.assertEqual(self.st().phase, "report")
        self.assertEqual(sig()["level"], "info", sig())  # no longer a warning at the report
        self.assertIn("tb2 通过后设计文档又改了（kernels.md 改了 40 行）", sig()["msg"])


class SkillCopyTest(unittest.TestCase):
    def test_lane_skill_quotes_every_compute_bound_rule(self):
        """The implementer reads the compute bound rules (user 11-29 / 11-30) in skill myflow-lane: word for word."""
        src = (PKG_ROOT / "skills" / "myflow-kernel-opt" / "compute-bound.md").read_text(encoding="utf-8")
        lane = (PKG_ROOT / "skills" / "myflow-lane" / "SKILL.md").read_text(encoding="utf-8")
        rules = re.findall(r"^\d+\. .*(?:\n[ \t]+\S.*)*", src, re.M)  # a numbered rule with its indented continuation
        self.assertTrue(rules)
        lines = "\n" + "\n".join(ln.strip() for ln in lane.splitlines()) + "\n"
        for rule in rules:
            self.assertIn("\n" + "\n".join(ln.strip() for ln in rule.splitlines()) + "\n", lines, rule[:40])

    def test_peak_script_shows_its_usage_without_a_gpu(self):
        """用户 12-21: skills/myflow-kernel-opt/peak.py measures the reachable peak on a GPU and ends with the mf set line
        of perf.peak_tflops / perf.peak_tbps; its --help and that line need neither a GPU nor torch."""
        r = subprocess.run([sys.executable, str(PKG_ROOT / "skills" / "myflow-kernel-opt" / "peak.py"), "--help"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        for needle in ("MF_PEAK name= value= unit= [shape=]", "mf run <task> -- python3", "--dtypes", "--mnk", "--gib",
                       "--iters", "perf.peak_tflops"):
            self.assertIn(needle, " ".join(r.stdout.split()))
        spec = importlib.util.spec_from_file_location("peak", PKG_ROOT / "skills" / "myflow-kernel-opt" / "peak.py")
        peak = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(peak)  # no torch: that is imported only to measure
        line = peak.set_line({"mm_bf16": 669.4, "mm_fp8": 1172.1, "read": 3.88, "copy": 3.81}, ["fp8", "bf16"], "t1")
        self.assertTrue(line.startswith("mf set t1 perf.peak_tflops=1172.1 perf.peak_tbps=3.88   # "), line)
        self.assertIn("bf16 任务用 mm_bf16 669.4、fp8 任务用 mm_fp8 1172.1（这里填的是 mm_fp8）", line)
        self.assertIn("peak_tbps 默认取 read，读写各半的 kernel 用 copy 3.81", line)


if __name__ == "__main__":
    unittest.main()
