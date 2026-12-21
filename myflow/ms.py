"""Milestones: plan card -> prep (candidate; the acceptance measurement, ABBA or one three-arm run, for what is
missing; functional tests with the golden; static check; integration worktree) -> the review, recorded once (mf ms
review: the implementer's self-checked card, or one independent sub-agent at the --final milestone of a task that is
not small, self_review) -> close (final commit, correctness on it, tag, push).

Design: docs/DESIGN.md. Invariants enforced here:
- the pushed commit is the accepted one: its runtime tree (everything except doc and protected-test files, as
  defined by the globs pinned at prep; a protected test file that also holds the bench keeps its bench part) equals
  the candidate's, whose speedup vs the previous milestone was measured at prep under the current freeze (on the
  candidate or on a commit with the same runtime tree); correctness re-runs on that exact commit before any ref moves;
- the review changes documents and protected tests only, never code (the entry document and kernels.md only at the
  milestone planned with --final --docs); its record leaves a checkpoint tree, so any later change is visible; changed
  or deleted existing tests need a stated reason (--tests-why, published in the commit message), not an approval;
- pushes go only to the URL + branch the user approved (the gate key hashes them): fast-forward only, atomic, and
  only the recorded milestone commit is published.
"""

from __future__ import annotations

import ast
import html as _html
import json
import re
import shutil
import sys
import time
import urllib.parse
from pathlib import Path, PurePosixPath

from myflow import asks, cli, docgen, golden, guard, render
from myflow.core import (DEFAULTS, LANG_ZH, MS_TERMINAL, PASS, PKG_ROOT, MfError, MfRefused, State, append_event,
                         atomic_write, cjk_share, file_hash, gate_key, lang_rule, sha16, task_dir_of, verify_valid)
from myflow.gitops import (DEFAULT_IGNORE, commit_tree, delete_tag, ensure_worktree, git, github_web, is_ancestor,
                           ls_tree, make_tag, match, merge, numstat, push_atomic, ref_sha, remote_head, remote_tag,
                           reset_detached, rev_parse, runtime_tree_hash, snapshot, stage_worktree, tree_diff_names,
                           uncommitted_files, update_branch, valid_branch, write_tree)

MS_RE = re.compile(r"M\d{1,3}[a-z]?$")
TYPES = ("feature", "perf", "analysis", "maint")
TYPE_ZH = {"feature": "功能", "perf": "性能", "analysis": "分析", "maint": "维护"}
# the entry document is a design document a tech lead reads in 10 minutes (user request 11-22): its budget without
# mf's generated blocks, one thing per line (link targets not counted), and no process traces in it
DOC_MAX_LINES = DEFAULTS["doc"]["max_lines"]
DOC_MAX_LINE_CHARS = DEFAULTS["doc"]["max_line_chars"]
DOC_TRACES = (("runs/ 日志路径", r"\bruns/"), ("notes/ 笔记路径", r"\bnotes/"),
              ("尝试 / 验收测量编号（A7、V3）", r"(?<![A-Za-z0-9_/.#-])[AV]\d{1,3}(?![A-Za-z0-9_.])"),
              ("history 文档", r"\bhistory\.md\b"), ("“用户 MM-DD”式的过程记录", r"用户 ?\d{1,2}-\d{1,2}"))
DOC_EXT = (".md", ".rst")  # only formats that never execute; .txt can be requirements.txt / CMakeLists.txt
CARD_MAX_LINES = 60
ATTEMPTS_MAX = 15  # 用户 12-21 (D3): lines of the card's attempt log; more: "…另有 N 次"
PLACEHOLDER = "«"  # card skeleton placeholders; the writer must replace all of them
CJK_MIN = 0.15  # below this share of CJK letters (code and `identifiers` excluded) a text is not written in Chinese


# ---------------------------------------------------------------- paths, names, pins


def int_branch(st: State) -> str:
    return f"mf/{st.id}/_ms"  # lane names cannot start with "_", so no lane worktree can ever check this out


def remote_branch(st: State) -> str:
    return st.task["git"].get("branch") or f"mf/{st.id}"


def tag_name(st: State, mid: str) -> str:
    return f"{st.id}-{mid}"


def doc_paths(st: State) -> list:
    d = st.task["doc"]
    paths = list(d.get("paths") or [])
    if d.get("entry") and not match(d["entry"], paths):
        paths.append(d["entry"])
    return paths


def tests_paths(st: State) -> list:
    return list(st.task["tests"].get("paths") or [])


def pins_now(st: State) -> dict:
    """What decides the runtime tree and the review's files. Pinned at prep; review and close use the pinned copy."""
    t = st.task
    return {"doc": doc_paths(st), "tests": tests_paths(st), "protect": list(t["scope"]["protect"] or []),
            "bench": " ".join(t["commands"].get(k) or "" for k in ("bench", "bench_quick"))}


def doc_budget(st: State) -> int:
    return int(st.task["doc"].get("max_lines") or DOC_MAX_LINES)


def _reader_text(text: str) -> str:
    """An entry document as its reader sees it: without mf's generated blocks and without HTML comments (the template's
    writing hints are comments; GitHub does not show them)."""
    text = GEN_BLOCK.sub(r"\1\3", text)
    comment = r"<!--(?:(?!-->).)*-->"  # never runs past its own end
    text = re.sub(r"^[ \t]*(?:%s[ \t]*)+(?:\n|$)" % comment, "", text, flags=re.S | re.M)
    return re.sub(comment, "", text, flags=re.S)


def doc_core_lines(text: str) -> int:
    """Lines of an entry document that people have to read: without mf's generated blocks and blank lines (blank lines
    are free, so the budget never pushes writers to drop the ones GitHub's rendering needs)."""
    return sum(1 for ln in _reader_text(text).splitlines() if ln.strip())


# CommonMark HTML block start condition 6 (GitHub renders with cmark-gfm): a line starting with a block-level tag opens a
# raw-HTML block that runs to the next blank line, so Markdown right below it is shown as literal text
_HTML_BLOCK = re.compile(
    r"^ {0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|"
    r"dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|"
    r"link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|"
    r"thead|title|tr|track|ul)(?:[ \t>]|/>|$)", re.I)
_MD_BLOCK = re.compile(r"^ {0,3}(?:#{1,6}(?:[ \t]|$)|\||>|[-*+][ \t]|\d{1,9}[.)][ \t]|```|~~~)")
_MD_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MD_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_MD_ITEM = re.compile(r"^( {0,3}(?:[-*+]|\d{1,9}[.)])[ \t]+)|^ {0,3}>")
_MD_TABLE_RULE = re.compile(r"^ {0,3}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")


def _table_cells(row: str) -> int:
    """Cells of a GFM table row: every unescaped | splits, inside code spans too; one leading / trailing | is a border."""
    cells = re.split(r"(?<!\\)\|", row.strip())
    return len(cells) - (cells[0] == "") - (len(cells) > 1 and cells[-1] == "")


def render_problems(text: str) -> list:
    """Markdown GitHub would show as literal text (one report per block):
    - a heading / table / list / quote / fence line inside a raw-HTML block, i.e. below a <details>, </details>, <div>...
      line with no blank line in between;
    - a table right below a list item or quote with no blank line: its rows become the item's lazy continuation text;
    - a table whose header and delimiter rows have different cell counts (an unescaped | inside a cell)."""
    out, fence, comment, html, item, pre = [], None, False, None, None, False
    lines = text.splitlines()
    for n, ln in enumerate(lines, 1):
        if fence:
            fence = None if ln.strip().startswith(fence) else fence
        elif comment:
            comment = "-->" not in ln
        elif html:
            was = pre  # inside a <pre> (the full flows mf doc gen writes): chart text, not Markdown
            if "<pre" in ln or "</pre>" in ln:
                pre = ln.rfind("<pre") > ln.rfind("</pre>")
            if not ln.strip():
                html, pre = None, False
            elif html[1] and not was and _MD_BLOCK.match(ln):
                out.append(f"第 {n} 行「{ln.strip()[:40]}」在第 {html[0]} 行 `{html[1]}` 开始的 HTML 块里，"
                           "GitHub 会原样显示（HTML 行后空一行）")
                html = (html[0], "")
        elif not ln.strip() or _MD_HEADING.match(ln):
            item = None
        elif _MD_FENCE.match(ln):
            fence, item = _MD_FENCE.match(ln).group(1), None
        elif ln.lstrip().startswith("<!--"):
            comment = "-->" not in ln.split("<!--", 1)[1]
        elif _HTML_BLOCK.match(ln):
            html, item = (n, ln.strip()[:30]), None
        elif _MD_ITEM.match(ln):
            item = (n, _MD_ITEM.match(ln).group(1))  # group 1: a list item's marker; None: a quote
        elif n > 1 and "|" in ln and "|" in lines[n - 2] and _MD_TABLE_RULE.match(ln):
            head = lines[n - 2]
            inside = item and ((len(head) - len(head.lstrip(" ")) >= len(item[1])) if item[1]
                               else head.lstrip(" ").startswith(">"))
            if item and n - 1 > item[0] and not inside:
                out.append(f"第 {n - 1} 行的表格紧接在第 {item[0]} 行的{'列表项' if item[1] else '引用'}后、中间没有空行，"
                           "GitHub 不会渲染成表格（表格前空一行）")
            elif _table_cells(head.lstrip(" >")) != _table_cells(ln):
                out.append(f"第 {n - 1} 行的表头有 {_table_cells(head.lstrip(' >'))} 列、分隔行有 {_table_cells(ln)} 列，"
                           "GitHub 不会渲染成表格（格内的 | 写成 \\|）")
            item = None
    return out


# layered design documents (template KERNELS.md; user request 12-06, after a teach-back failed on exactly these)
_FOLD_VALUE_REF = re.compile(r"见[^，。；：、\n]{0,8}折叠[^，。；：\n]{0,4}(?:表|取值)|取值[^，。；\n]{0,2}见[^，。；\n]{0,6}折叠")
_FOLD_OK = re.compile(r"理由|依据|实测|原因|为什么|证据|出处|排布|全表|清单")  # reasons and full tables belong in folds
_CHART_MARK = re.compile(r"序言|稳态|收尾")
_B_TOKEN = re.compile(r"(?<![\w./-])b(?![\w/-])")
_B_VARIANT = re.compile(r"(?<![\w./-])b（([^）\n]{1,30})）")
_CONDITION = re.compile(r"(?:^|(?<=[\s→|（(]))\[[^\]\n]{1,60}\]")
_SECTION = re.compile(r"^ {0,3}(#{2,4})[ \t]+(.*?)\s*$")
# 任务划分 is a variant table with these headers, then the grid formula (grid = ...), then an examples table, then the
# rest (user requests 12-07, 12-08: text alone was confusing)
TASK_COLUMNS = ("变体", "用在哪", "每 CU 几个 WG（受什么限）", "寄存器 → 每 SIMD 最多几个 wave", "LDS / WG", "WG tile", "wave 数",
                "wave / SIMD（每个 WG → 满载）", "排布", "每个 wave 管什么")
EXAMPLE_COLUMNS = ("例子", "grid", "WG 数", "每 CU", "几轮")
_GRID = re.compile(r"grid\s*[=＝]")


def _scan(text: str) -> list:
    """doc_lines plus the fold depth after each line."""
    out, fence, fid, depth = [], None, -1, 0
    for n, ln in enumerate(text.splitlines(), 1):
        if fence:
            out.append((n, ln, fid, depth > 0, depth))
            fence = None if ln.strip().startswith(fence) else fence
            continue
        m = _MD_FENCE.match(ln)
        if m:
            fence, fid = m.group(1), fid + 1
            out.append((n, ln, fid, depth > 0, depth))
            continue
        html = ln.lstrip().lower()
        counted = html.startswith(("<details", "</details>", "<tr")) or "</pre></details>" in html
        opens = html.count("<details") if html.startswith(("<details", "<tr")) or "</pre></details>" in html else 0
        closes = html.count("</details>") if counted else 0
        folded = depth > 0 or opens > 0
        depth = max(0, depth + opens - closes)
        out.append((n, ln, None, folded, depth))
    return out


def doc_lines(text: str) -> list:
    """(line number, line, fence index or None, folded) per line: a fence line (delimiters included) carries its fence's
    index; folded = inside a <details> block (written as HTML blocks at the start of a line, as GitHub needs, or inside
    the HTML table rows mf doc gen writes: their lines start with <tr> or close a fold's <pre>)."""
    return [row[:4] for row in _scan(text)]


_SUMMARY = re.compile(r"<summary[^>]*>(.*?)</summary>", re.S | re.I)


def expanded_layer(text: str) -> str:
    """What a reader sees before opening any <details> fold: GitHub shows a closed fold as its <summary> line, so each
    top-level fold becomes 「▸ title」 in place (the HTML around it stays: a fold in a table cell stays a cell)."""
    rows, out, i = _scan(text), [], 0
    while i < len(rows):
        if not rows[i][3]:
            out.append(rows[i][1])
            i += 1
            continue
        j = i
        while j < len(rows) - 1 and rows[j][4] > 0:
            j += 1
        m = _SUMMARY.search("\n".join(r[1] for r in rows[i:j + 1]))
        title = " ".join(_html.unescape(re.sub(r"</?[A-Za-z][^<>]*>", "", m.group(1))).split()) if m else "（折叠）"
        head = re.split(r"(?i)<details", rows[i][1], maxsplit=1)[0]
        tail = re.split(r"(?i)</details>", rows[j][1])[-1] if "</details>" in rows[j][1].lower() else ""
        out.append(f"{head}▸ {title}{tail}")
        i = j + 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def _legend(lines: list) -> str:
    """Legend paragraphs: a line with 图例 (not a pointer 图例见…) and the lines that continue its paragraph."""
    out, i = [], 0
    while i < len(lines):
        if lines[i][2] is None and "图例" in lines[i][1] and "图例见" not in lines[i][1]:
            j = i
            while j < len(lines) and lines[j][2] is None and lines[j][1].strip() and \
                    (j == i or not re.match(r"^\s*(?:[-*+] |#|\||<)", lines[j][1])):
                out.append(lines[j][1])
                j += 1
            i = j
        else:
            i += 1
    return "\n".join(out)


def _numbering(lines: list) -> list:
    """Section numbers that skip or repeat: ## N. from 1, ### N.M under ## N. from 1, #### A. from A."""
    bad, top, sub, letter = [], 0, 0, 0
    for n, ln, fid, _ in lines:
        m = None if fid is not None else _SECTION.match(ln)
        if not m:
            continue
        level, title = len(m.group(1)), m.group(2)
        if level == 2 and re.match(r"\d+\.(?:\s|$)", title):
            k = int(title.split(".")[0])
            if k != top + 1:
                bad.append(f"第 {n} 行「{title[:14]}」排在 {top or '开头'} 之后")
            top, sub, letter = k, 0, 0
        elif level == 3 and re.match(r"\d+\.\d+(?:\s|$)", title):
            a, b = (int(x) for x in title.split()[0].split("."))
            if (a, b) != (top, sub + 1):
                bad.append(f"第 {n} 行「{title[:14]}」排在 {top}.{sub} 之后")
            sub, letter = b, 0
        elif level == 4 and re.match(r"[A-Z]\.(?:\s|$)", title):
            k = ord(title[0]) - 64
            if k != letter + 1:
                bad.append(f"第 {n} 行「{title[:14]}」排在 {chr(64 + letter) if letter else '开头'} 之后")
            letter = k
    return bad


def _row_cells(row: str) -> list:
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", row.strip())]
    return cells[1 if cells and not cells[0] else 0:len(cells) - (len(cells) > 1 and not cells[-1])]


def _md_tables(lines: list) -> list:
    """[(index of the header line, header cells, data rows as cell lists)] of the GFM tables in lines."""
    out, i = [], 0
    while i + 1 < len(lines):
        if lines[i].strip().startswith("|") and _MD_TABLE_RULE.match(lines[i + 1].strip()):
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            out.append((i, _row_cells(lines[i]), [_row_cells(r) for r in lines[i + 2:j]]))
            i = j
        else:
            i += 1
    return out


def _html_table(block: list):
    """(index after </table>, header cells, data rows) of the HTML table in block, as text, or None: mf doc gen writes
    a table with a 流程 column as HTML (its generated full-flow rows, <tr><td colspan=…>, are not data rows)."""
    start = next((k for k, ln in enumerate(block) if ln.strip() == "<table>"), None)
    if start is None:
        return None
    end = next((k for k in range(start, len(block)) if block[k].strip() == "</table>"), len(block) - 1)
    rows = block[start:end + 1]

    def plain(cell):
        return _html.unescape(re.sub(r"<[^>]+>", "", cell)).strip()

    head = next((re.findall(r"<th>(.*?)</th>", x) for x in rows if x.startswith("<thead>")), [])
    data = [re.findall(r"<td>(.*?)</td>", x) for x in rows if x.startswith("<tr><td>")]
    return end + 1, [plain(h) for h in head], [[plain(c) for c in r] for r in data]


def _division_problem(block: list) -> str:
    """Why a 任务划分 item is off its format (variant table, grid = ..., examples table), or ""."""
    tables = _md_tables(block)
    heads = (TASK_COLUMNS, TASK_COLUMNS + (docgen.FLOW_COLUMN,))
    html = _html_table(block)
    if html and tuple(html[1]) in heads:
        after, rows, width = html[0], html[2], len(html[1])
    else:
        variants = next((t for t in tables if tuple(t[1]) in heads), None)
        if variants is None:
            return "的变体表表头不对" if html or any(tuple(t[1]) != EXAMPLE_COLUMNS for t in tables) else "缺变体表"
        after, rows, width = variants[0] + 2 + len(variants[2]), variants[2], len(variants[1])
    if not rows:
        return "的变体表没有行"
    bad = [k + 1 for k, row in enumerate(rows) if len(row) != width or not all(row)]
    if bad:
        return f"的变体表第 {bad[0]} 行列数不对或有空格（取值相同写「同上」）"
    grid = next((k for k in range(after, len(block)) if _GRID.search(block[k])), None)
    if grid is None:
        return "的变体表之后缺 grid 公式（grid = …）"
    if not any(tuple(t[1]) == EXAMPLE_COLUMNS and t[0] > grid and t[2] for t in tables):
        return "的 grid 公式之后缺例子表"
    return ""


def design_problems(text: str) -> list:
    """What makes a layered design document fail its teach-back (template KERNELS.md):
    - the expanded layer (flowcharts included) sends the reader to a fold for values (「取值见折叠」「见折叠的表」);
      reasons, measurements and full tables may live there;
    - a symbol the flowcharts use (|, b, a variant such as b（不等 LDS 写）, [condition] and its scope) that no legend
      (a paragraph with 图例) or the chart's header line defines; a flowchart is a text fence with → and 序言 / 稳态 /
      收尾 or a b;
    - section numbers that skip or repeat;
    - a 流水线 item without its flowchart;
    - a 任务划分 item off its fixed format: a variant table headed TASK_COLUMNS (one row per variant, no empty cell;
      the HTML form mf doc gen writes, or a last 流程 column before it ran), then the grid formula (grid = ...), then
      an examples table headed EXAMPLE_COLUMNS, then the rest;
    - full flows (docgen) that a change pack cannot produce or that are stale, and a 流水线 whose section embeds no
      full flows in a table (user 12-08: every kernel)."""
    lines, out = doc_lines(text), []
    refs = []
    for n, ln, _, folded in lines:
        for m in ([] if folded else _FOLD_VALUE_REF.finditer(ln)):
            before = re.split(r"[。；]", ln[max(0, m.start() - 30):m.start()])[-1]
            if not _FOLD_OK.search(before + m.group(0)) and before.count("「") <= before.count("」"):
                refs.append(f"第 {n} 行「{m.group(0)}」")
    if refs:
        out.append("展开层把取值推给折叠：" + "、".join(refs[:4]) + (f" 等 {len(refs)} 处" if len(refs) > 4 else "")
                   + "（取值与组成写进展开层，折叠只放依据与全表）")
    fences = {}
    for i, (n, ln, fid, _) in enumerate(lines):
        if fid is not None:
            fences.setdefault(fid, []).append(i)
    charts = {}
    for fid, idx in fences.items():
        info = lines[idx[0]][1].strip().lstrip("`~").strip().lower()
        body = [lines[i] for i in idx[1:-1]]
        joined = "\n".join(ln for _, ln, _, _ in body)
        if info in ("", "text") and "→" in joined and (_CHART_MARK.search(joined) or _B_TOKEN.search(joined)):
            head = next((lines[i][1] for i in range(idx[0] - 1, -1, -1) if lines[i][1].strip()), "")
            charts[fid] = (body, head)
    if charts:
        legend = _legend(lines)
        if not legend:
            out.append(f"{len(charts)} 张流程图没有图例（一段写明 →、|、等、b 与 [条件] 的含义）")
        else:
            body = [x for b, _ in charts.values() for x in b]
            need = []
            if any("|" in ln for _, ln, _, _ in body) and "|" not in legend:
                need.append("|")
            if any(_B_TOKEN.search(ln) for _, ln, _, _ in body) and \
                    not re.search(r"(?<![\w./-])b`?\s*[=＝：:]", legend):
                need.append("b")
            if any(_CONDITION.search(ln) for _, ln, _, _ in body) and not ("[条件]" in legend and "行首" in legend):
                need.append("[条件] 的作用范围（行首管整行、行中只管紧跟的一步）")
            for b, head in charts.values():
                for n, ln, _, _ in b:
                    for m in _B_VARIANT.finditer(ln):
                        v = m.group(0)
                        if re.search(r"等|不", m.group(1)) and v not in legend and v not in head and \
                                not any(v in x for x in need):
                            need.append(f"{v}（第 {n} 行）")
            if need:
                out.append("流程图用到、图例没有定义：" + "、".join(need) + "（图例或图头写明，模板 KERNELS.md）")
    bad = _numbering(lines)
    if bad:
        out.append("编号不连续：" + "、".join(bad[:4]) + (f" 等 {len(bad)} 处" if len(bad) > 4 else ""))
    miss = []
    for i, (n, ln, fid, _) in enumerate(lines):
        if fid is None and re.match(r"^\s*[-*+] \*\*流水线\*\*", ln):
            nxt = [x for x in lines[i + 1:i + 4] if x[1].strip()]
            if not (nxt and nxt[0][2] is not None):
                miss.append(f"第 {n} 行")
    if miss:
        out.append("流水线没有流程图：" + "、".join(miss[:4]) + "（一张「序言 → 稳态 → 收尾」流程图）")
    off = []
    for i, (n, ln, fid, folded) in enumerate(lines):
        if fid is None and not folded and re.match(r"^\s*[-*+] \*\*任务划分\*\*", ln):
            block, in_table = [ln], False
            for _, nxt, f2, _ in lines[i + 1:]:  # the item: its blank and indented lines, and the HTML table of mf doc gen
                if in_table or nxt.strip() == "<table>":
                    in_table = nxt.strip() != "</table>"
                    block.append(nxt)
                    continue
                if f2 is not None or (nxt.strip() and not nxt.startswith((" ", "\t"))):
                    break
                block.append(nxt)
            problem = _division_problem(block)
            if problem:
                off.append(f"第 {n} 行{problem}")
    if off:
        out.append("任务划分不合表格格式：" + "；".join(off[:4]) + (f" 等 {len(off)} 处" if len(off) > 4 else "")
                   + "（依次写变体表 → grid = … → 例子表 → 其余；表头见模板 KERNELS.md）")
    return out + docgen.problems(text)


def writes_docs(m: dict) -> bool:
    """用户 12-20: the entry document and kernels.md are written only by the review of the last milestone (--final) of
    a task with a new kernel, pipeline or dispatch structure (--docs). A last milestone planned before --docs existed
    (no "docs" in its plan) wrote them, as the rule was then."""
    return bool(m.get("final")) and m.get("docs") is not False


def ancestor_lanes(st: State, candidate: str, parent: str) -> list:
    """The lanes whose code a candidate contains: its own commits since `parent` include one of their attempts (a lane
    started --from another, an integration lane, nested ones: whatever git merged in)."""
    try:
        own = set(git(["rev-list", candidate, "--not", parent], _repo(st)).split())
    except MfError:
        return []
    return [n for n, ln in st.lanes.items() if any(a.get("commit") in own for a in ln["attempts"])]


def _ms_lanes(st: State, m: dict) -> list:
    """The lanes whose code milestone m ships: once prepared, its candidate lane and the lanes whose attempts the
    candidate contains (recorded at prep; earlier preps: the lanes that one merged); before that, every lane not
    abandoned."""
    prep = m.get("prep") or {}
    if prep and m["status"] in ("closing", "done"):
        ln = st.lanes.get(prep.get("lane") or "") or {}
        names = ([prep["lane"]] if ln else []) + list(prep.get("lanes") or []) + \
            [x["lane"] for x in ln.get("merge") or []] + ([ln["conflict"].partition("@")[0]] if ln.get("conflict") else [])
    else:
        names = [n for n, ln in st.lanes.items() if ln["status"] != "abandoned"]
    return [st.lanes[n] for n in dict.fromkeys(names) if n in st.lanes]


def review_switched(st: State, m: dict) -> bool:
    """用户 12-21 (R1): prep chose the implementer's card, but the conditions changed (e.g. a new-kernel card): one
    independent review is due, recorded with mf ms review … --independent."""
    return m["status"] == "closing" and (m.get("prep") or {}).get("review") == "self" and not self_review(st, m)


def review_why(st: State, m: dict) -> list:
    """用户 12-21 (R1): why the last milestone (--final) gets one independent review sub-agent; [] when its card is the
    implementer's (self_review)."""
    if not m.get("final"):
        return []
    out = ["计划时标了 --independent-review"] if m.get("independent_review") else []
    others = sorted(x["id"] for x in st.milestones.values()
                    if x["id"] != m["id"] and x["status"] not in ("dropped", "revoked"))
    if others:
        out.append(f"任务还有其他里程碑 {'、'.join(others[:4])}")
    nk = [f"lane {ln['name']} 的方案卡 #{c.get('n')}" for ln in _ms_lanes(st, m) for c in ln.get("approaches") or []
          if c.get("new_kernel") or "new-kernel" in (c.get("touches") or [])]
    if nk:
        out.append("、".join(nk[:3]) + " 触及 new-kernel")
    if writes_docs(m):
        out.append("计划时标了 --docs（写入口文档与 kernels.md）")
    return out


def self_review(st: State, m: dict) -> bool:
    """用户 12-20 / 12-21 (R1): is the card written and recorded by the implementer by the self-check list (an
    integration lane's by the orchestrator from the lanes' reports), the orchestrator looking it over, instead of by one
    independent review sub-agent? Every milestone that is not the last one; the last one (--final) too when the task is
    small: it is the task's only milestone (no other that is not dropped or revoked), no approach card of its lanes
    touches new-kernel, it was planned without --docs — unless planned with --independent-review."""
    return not review_why(st, m)


SMALL_TASK = "小任务（只有 1 个里程碑、没有新 kernel、不写文档）"


def docs_due(st: State) -> bool:
    """When the design documents are checked (guard 质量, mf ms review): from the moment the milestone that writes them
    (writes_docs) is being closed; a task that never marked a last milestone (before 12-18): at the report."""
    live = [m for m in st.milestones.values() if m["status"] not in ("dropped", "revoked")]
    if any(m.get("final") for m in live):
        return any(writes_docs(m) and m["status"] in ("closing", "done") for m in live)
    return st.phase in ("report", "done")


def entry_written(st: State, wt) -> bool:
    """Is the entry document in worktree `wt` more than the skeleton prep writes from templates/ENTRY.md (mf's
    generated blocks and the template's comment hints aside)?"""
    entry = st.task["doc"].get("entry")
    p = Path(wt) / entry if entry else None
    if not (p and p.is_file()):
        return False
    tpl = (PKG_ROOT / "templates" / "ENTRY.md").read_text(encoding="utf-8")

    def lines(text):
        return [ln.rstrip() for ln in _reader_text(text).splitlines() if ln.strip()]

    return lines(p.read_text(encoding="utf-8")) != lines(tpl.replace("{{title}}", st.task.get("title") or st.id))


def design_docs(st: State, wt: Path) -> list:
    """The task's documents that sit next to its entry document (README + kernels.md ...): [(path, text)]."""
    entry = st.task["doc"].get("entry")
    if not entry or not (wt / entry).is_file():
        return []
    paths = doc_paths(st)
    out = []
    for p in sorted((wt / entry).parent.glob("*.md")):
        rel = p.relative_to(wt).as_posix()
        if rel == entry or match(rel, paths):
            out.append((rel, p.read_text(encoding="utf-8", errors="replace")))
    return out


def doc_problems(st: State, text: str) -> list:
    """What makes the entry document longer or harder to read than a design document should be: over the line budget,
    lines that say more than one thing, and process traces (they belong in commit messages and mf's report)."""
    core = _reader_text(text)
    lines, cap = [ln for ln in core.splitlines() if ln.strip()], doc_budget(st)
    width = int(st.task["doc"].get("max_line_chars") or DOC_MAX_LINE_CHARS)
    out = [f"{len(lines)} 行（不含 mf 生成块与空行）> 预算 {cap}"] if len(lines) > cap else []
    # a link's target is not read; table rows are not prose: fitting them into the width made writers abbreviate
    # (the slim M8 path table needed six abbreviations explained before it could be read)
    seen = [len(re.sub(r"\]\([^)]*\)", "]", ln)) for ln in lines if not ln.lstrip().startswith("|")]
    long_ = [n for n in seen if n > width]
    if long_:
        out.append(f"{len(long_)} 行超过 {width} 字（最长 {max(long_)}；一行只说一件事，链接地址与表格行不计）")
    traces = [f"{label} ×{n}" for label, pat in DOC_TRACES for n in [len(re.findall(pat, core))] if n]
    if traces:
        out.append("过程痕迹：" + "、".join(traces) + "（放提交信息或 mf 报告，设计文档只写当前设计）")
    # performance data is the main deliverable (user request 11-23): per tier the throughput of this implementation and
    # the reference, and the per-case data (mf's generated block, or a link to a data file)
    pk = st.task.get("perf") or {}
    want = [u for u, k in (("TB/s", "peak_tbps"), ("TFLOPS", "peak_tflops")) if pk.get(k)]
    miss = [u for u in want if u.lower() not in core.lower()]
    if miss:
        out.append(f"性能节没有 {' / '.join(miss)}：每档写本实现与对照的 {' / '.join(want)}（含占峰值）")
    if "<!-- mf:perf -->" not in text and not re.search(r"\]\([^)]*perf[^)]*\)", core, re.I):
        out.append("没有逐 case 详细数据：保留 <!-- mf:perf --> 生成块，或链接到详细数据文件")
    out += ["渲染：" + p for p in render_problems(text)]
    return out


def _bench_ref(path: str, pins: dict) -> bool:
    return bool(pins["bench"].strip()) and (path in pins["bench"] or Path(path).name in pins["bench"])


def is_doc(path: str, pins: dict) -> bool:
    """Documentation never executes: doc globs AND .md/.rst (so `doc.paths=["**"]` is harmless)."""
    return match(path, pins["doc"]) and path.lower().endswith(DOC_EXT)


def is_test(path: str, pins: dict) -> bool:
    """Protected tests only (lanes cannot touch them unless created with --tests; the closing review may, stating why
    with --tests-why); never the bench, except a test file that also holds it (`bench_split`, pinned at prep): its
    tests are tests, its bench part is runtime."""
    return (match(path, pins["tests"]) and match(path, pins["protect"])
            and (not _bench_ref(path, pins) or path in (pins.get("bench_split") or ())))


def non_runtime(pins: dict):
    return lambda p: is_doc(p, pins) or is_test(p, pins)


_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _top_names(node) -> set:
    """Names a top-level statement binds (imports, assignments, def / class), not looking into function bodies or
    lambdas, and without the loop variables of comprehensions (their own scope; a `:=` in one still binds here)."""
    out, todo = set(), [(node, False)]
    while todo:
        n, inner = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
            continue
        if isinstance(n, ast.Lambda):
            continue
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            out |= {(x.asname or x.name).split(".")[0] for x in n.names}
        elif isinstance(n, ast.NamedExpr):
            out.add(n.target.id)
            todo.append((n.value, inner))
            continue
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and not inner:
            out.add(n.id)
        todo.extend((c, inner or isinstance(n, _COMPREHENSIONS)) for c in ast.iter_child_nodes(n))
    return out


def _is_pytest(node) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.name.startswith("test") or any("fixture" in ast.dump(d) for d in node.decorator_list)
    return isinstance(node, ast.ClassDef) and node.name.startswith("Test")


def _is_main(node) -> bool:
    t = getattr(node, "test", None)
    return (isinstance(node, ast.If) and isinstance(t, ast.Compare) and isinstance(t.left, ast.Name)
            and t.left.id == "__name__" and len(t.comparators) == 1
            and getattr(t.comparators[0], "value", None) == "__main__")


def _binds_only(node) -> bool:
    """A top-level statement that only binds names: import, def / class, or an assignment to plain names."""
    if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return True
    targets = (node.targets if isinstance(node, ast.Assign) else
               [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else None)
    return targets is not None and all(
        isinstance(x, ast.Name) or isinstance(x, (ast.Tuple, ast.List)) and all(isinstance(e, ast.Name) for e in x.elts)
        for x in targets)


def bench_part(text: str):
    """What the script entry of a test file that also holds the bench runs (user request 11-23): the bench region
    (everything after the last pytest test / fixture, holding the `if __name__ == "__main__":` entry), the top-level
    definitions it uses (transitively) and the module-level statements that are not plain definitions (calls,
    attribute / item assignments, if / try ...). Its AST dump (comments and layout do not count), or None when the file
    is not laid out that way (then the whole file is the bench)."""
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError):
        return None
    last = max((i for i, n in enumerate(body) if _is_pytest(n)), default=-1)
    head, tail = body[:last + 1], body[last + 1:]
    if last < 0 or not any(_is_main(n) for n in tail):
        return None
    keep = {i for i, n in enumerate(head) if not _binds_only(n)
            and not (i == 0 and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))}  # not the docstring
    binds = [_top_names(n) for n in head]
    todo, seen = tail + [head[i] for i in keep], set()
    while todo:
        used = {x.id for n in todo for x in ast.walk(n) if isinstance(x, ast.Name)} - seen
        seen |= used
        new = {i for i, b in enumerate(binds) if i not in keep and b & used}
        keep |= new
        todo = [head[i] for i in new]
    return "\n".join(ast.dump(n) for n in [head[i] for i in sorted(keep)] + tail)


def _bench_fp(repo, blobs: dict, path: str) -> str:
    blob = blobs.get(path)
    part = bench_part(git(["cat-file", "blob", blob], repo)) if blob and path.endswith(".py") else None
    return sha16(part) if part is not None else f"whole:{blob}"


def tests_only_change(repo, wt, path: str, blob, pins: dict) -> bool:
    """A change to protected test file `path` (frozen as `blob`) in worktree `wt` that leaves what the bench runs as it
    was (lanes created with --tests): the file is under tests.paths and the bench command does not run it, or it also
    holds the bench and its bench part (bench_part) is the same."""
    if not blob or not (match(path, pins["tests"]) and match(path, pins["protect"])):
        return False
    if not _bench_ref(path, pins):
        return True
    if not path.endswith(".py"):
        return False
    try:
        new = bench_part((Path(wt) / path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return False
    return new is not None and new == bench_part(git(["cat-file", "blob", blob], repo))


def bench_split(repo, treeish: str, pins: dict) -> list:
    """Protected test files the bench command runs that split into tests + a bench part (see bench_part)."""
    blobs = dict(ls_tree(repo, treeish))
    return sorted(p for p in blobs if match(p, pins["tests"]) and match(p, pins["protect"]) and _bench_ref(p, pins)
                  and not _bench_fp(repo, blobs, p).startswith("whole:"))


def runtime_hash(repo, treeish: str, pins: dict) -> str:
    """Everything that can change what runs: the tree without docs and protected tests, plus the bench part of each
    test file that also holds the bench (a file that no longer splits counts whole, so any change shows)."""
    rt = runtime_tree_hash(repo, treeish, non_runtime(pins))
    split = pins.get("bench_split") or []
    if not split:
        return rt
    blobs = dict(ls_tree(repo, treeish))
    return sha16(rt + "".join(f"|{p}={_bench_fp(repo, blobs, p)}" for p in split))


def ms_dir(st: State, mid: str) -> Path:
    p = st.dir / "milestones" / mid
    p.mkdir(parents=True, exist_ok=True)
    return p


def _repo(st: State) -> Path:
    return Path(st.task["repo"])


def _ignore(st: State) -> list:
    return DEFAULT_IGNORE + list(st.task["scope"].get("ignore") or [])


def _sign_cfg(st: State) -> tuple:
    return () if st.task["git"].get("sign") else ("-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false")


def _pipeline_base(st: State, candidate: str, parent: str, what: str):
    """None when `candidate` already builds on the last milestone; else the previous milestone whose *candidate* it grew
    from while that milestone was being closed (pipelining, user request 11-22). Refuses anything else."""
    repo = _repo(st)
    if is_ancestor(repo, parent, candidate):
        return None
    last = st.closed_ms[-1] if st.closed_ms else None
    pc = ((last or {}).get("prep") or {}).get("candidate")
    if last and pc and is_ancestor(repo, pc, candidate):
        return last
    raise MfRefused(f"{what} 既不是从 {prev_label(st)}（{parent[:10]}）出发的，也不是从它收尾时的候选出发的：先叠加到当前 tip，例如 "
                    f"`mf lane new {st.id} <名字> --from {st.last_ms['id'] if st.last_ms else 'base'} --merge <lane>`")


def _merge_close(st: State, candidate: str, parent: str, last: dict, mid: str, src=None) -> str:
    """Bring the previous milestone's closing changes (documents and tests only) into a candidate that grew from that
    milestone's prep candidate, and check that the code is unchanged, so measurements of the candidate stay valid.

    A close commit is a squash onto the milestone before it, so a plain merge would use an older merge base and see
    the code change twice. The closing changes are therefore merged as a delta on top of the prep candidate, and the
    result is recorded with the close commit as second parent. src: what to merge into an integration lane when this
    conflicts (lane@attempt), None for the bootstrap worktree."""
    repo = _repo(st)
    pc = last["prep"]["candidate"]
    wt = st.dir / "wt" / "_merge"
    ensure_worktree(repo, wt, candidate)
    reset_detached(wt, candidate, "fd")
    close_tree = git(["rev-parse", f"{parent}^{{tree}}"], repo)
    delta = commit_tree(wt, close_tree, pc, f"mf {st.id}: {last['id']} 收尾时的文档 / 用例")
    try:
        merge(wt, delta, f"mf {st.id}: 合并 {last['id']} 的收尾提交（文档 / 用例）")
    except MfError as e:
        try:
            git(["merge", "--abort"], wt)
        except MfError:
            pass
        if src is None:  # the bootstrap worktree: nothing is frozen yet
            how = f"在 bootstrap worktree 里合并 {parent[:12]}（{last['id']} 的收尾提交）、解决冲突并提交，再 prep"
        else:  # a lane's tests stay checked against its start (the prep candidate): merging the review's tests there
            # is oracle_modified; a lane from the closed milestone has them in its start. The close commit is a squash
            # onto the milestone before, so that merge also meets the code twice: the candidate's version is right
            how = (f"从 {last['id']} 新建一条集成 lane 并入候选：{cli.MF} lane new {st.id} <名字> --from {last['id']} "
                   f"--merge {src} --direction \"{mid}：并入 {last['id']} 的收尾\"；在它的 worktree 里解决冲突：代码文件取候选的"
                   f"（git checkout --theirs <文件>：它已含 {last['id']} 的代码），文档 / 用例以 {last['id']} 的为准、补上候选的改动；"
                   f"提交后 {cli.MF} ms prep {st.id} {mid} --lane <名字>（运行时代码与候选相同，复用已有的测量）。不要在原 lane 里合并："
                   f"它的用例以 {last['id']} 收尾前的候选为准，并入复核改过的用例后 mf try 会判 oracle_modified")
        raise MfRefused(f"自动合并 {last['id']} 的收尾提交时冲突（下一个里程碑和复核改了同一个文档 / 用例文件）：{how}。\n"
                        f"{str(e)[:600]}")
    merged = commit_tree(wt, git(["rev-parse", "HEAD^{tree}"], wt), candidate,
                         f"mf {st.id}: 合并 {last['id']} 的收尾提交（文档 / 用例）到 {mid} 的候选", also=[parent])
    pins = pins_now(st)
    pins["bench_split"] = bench_split(repo, candidate, pins)
    if runtime_hash(repo, merged, pins) != runtime_hash(repo, candidate, pins):
        raise MfRefused(f"合并 {last['id']} 的收尾提交后运行时代码变了（收尾只应改文档 / 用例）：先查明再 prep")
    print(f"[mf] 流水线：候选是在 {last['id']} 收尾期间开始的，已自动合并 {last['id']} 的收尾提交（只多了文档 / 用例）→ {merged[:10]}",
          flush=True)
    return merged


def _check_id(mid: str) -> None:
    if not MS_RE.match(mid or ""):
        raise MfError("milestone id: M<number>[letter], e.g. M3 or M5a")


def _check_entry(entry: str) -> None:
    p = PurePosixPath(entry)
    if p.is_absolute() or ".." in p.parts or not entry.lower().endswith(DOC_EXT):
        raise MfError(f"doc.entry={entry!r}: must be a relative path inside the repo to a .md/.rst file")


def _get(st: State, mid: str) -> dict:
    _check_id(mid)
    m = st.milestones.get(mid)
    if not m:
        raise MfError(f"unknown milestone {mid}: plan it first (mf ms plan {st.id} {mid} --title ...)")
    return m


def parent_commit(st: State) -> str:
    if st.last_ms_commit:
        return st.last_ms_commit
    if st.freeze:
        return st.freeze["base"]
    if st.bootstrap:
        return st.bootstrap["start"]
    raise MfError(f"nothing to build on: mf freeze {st.id} first, or mf ms bootstrap {st.id} for a new operator")


def prev_label(st: State) -> str:
    if st.last_ms:
        return st.last_ms["id"]
    return "冻结基线" if st.freeze else "bootstrap 起点"


def plan_line(m: dict) -> str:
    s = f"{m['id']}[{TYPE_ZH.get(m.get('type'), m.get('type'))}] {m.get('title', '')}"
    if m.get("expect"):
        s += f" · 预期 {m['expect']:g}×"
    if m.get("basis"):
        s += f"（依据：{m['basis']}）"
    if m.get("accept"):
        s += f" · 验收：{m['accept']}"
    if m.get("scope"):
        s += f" · 范围：{m['scope']}"
    if m.get("est_h"):
        s += f" · 约 {m['est_h']:g}h"
    if m.get("commitment") == "tentative":
        s += " · 暂定"
    if m.get("final"):
        s += " · 最后一个里程碑" + ("（写入口文档与 kernels.md）" if writes_docs(m) else "") \
            + (" · 派独立复核（--independent-review）" if m.get("independent_review") else "")
    return s


_RUNTIME = {}  # (commit, pins) -> runtime_hash; a commit id fixes its content, so an entry never goes stale


def _runtime_of(repo, commit: str, pins: dict):
    """runtime_hash of `commit`, computed once per process; None when it cannot be computed (e.g. a commit gone)."""
    key = (commit, json.dumps(pins, sort_keys=True))
    if key not in _RUNTIME:
        try:
            _RUNTIME[key] = runtime_hash(repo, commit, pins)
        except (MfError, OSError):
            return None
    return _RUNTIME[key]


def same_runtime(st: State, commit, others) -> set:
    """The commits among `others` whose runtime tree is `commit`'s (they differ at most in documents and protected
    tests), hashed with the pins prep uses: the current globs plus `commit`'s bench split."""
    others = {c for c in others if c}
    out = {commit} & others
    if not commit or not others - out:
        return out
    repo, pins = _repo(st), pins_now(st)
    try:
        pins["bench_split"] = bench_split(repo, commit, pins)
    except (MfError, OSError):
        return out
    want = _runtime_of(repo, commit, pins)
    return out | {c for c in others - out if want and _runtime_of(repo, c, pins) == want}


SAME_CODE_NOTE = "冻结基线与上一里程碑运行时代码相同"


def same_code(st: State, a: str, b: str) -> bool:
    """用户 12-18: commit b descends from a and differs from it only in documents, protected tests and the protected
    files the bench command runs (a re-freeze that added bench cases changed no code): runtime_hash under pins in which
    those bench files count as tests."""
    repo, pins = _repo(st), pins_now(st)
    try:
        if not is_ancestor(repo, a, b):
            return False
        files = {p for c in (a, b) for p, _ in ls_tree(repo, c)}
        bench = sorted(p for p in files if match(p, pins["protect"]) and _bench_ref(p, pins))
        code = dict(pins, tests=list(pins["tests"]) + bench, bench="", bench_split=[])
        return runtime_hash(repo, a, code) == runtime_hash(repo, b, code)
    except (MfError, OSError):
        return False


def _pick_verify(st: State, attempt, against=None):
    """The verify to use for (attempt's commit, comparison), from the current freeze: the latest valid one of any
    commit with the same runtime tree (same_runtime), so a commit that changed only documents or protected tests (e.g.
    the previous milestone's closing documents merged into the lane) is not measured again (user request 12-09).
    Disagreeing repeats over that runtime tree = shopping: neither re-running `mf try` nor a docs-only commit resets
    the history. `attempt` may be an attempt number or a commit (an integration lane's head, which needs no try)."""
    at = {"commit": attempt} if isinstance(attempt, str) else (st.attempt(attempt) or {})
    commit = at.get("commit")
    vs = [v for v in st.verifies if verify_valid(v, st.task) and (v.get("against") or None) == against
          and st.same_epoch(v)]
    same = same_runtime(st, commit, {v.get("commit") for v in vs})
    vs = [v for v in vs if v.get("commit") == commit or v.get("commit") in same]
    if not vs:
        return None, None
    verdicts = [v["verdict"] for v in vs]
    if len(set(verdicts)) > 1:
        more = len(same - {commit})
        who = f"提交 {str(commit)[:10]}" + (f" 及运行时代码相同的 {more} 个提交" if more else " ")
        return vs[-1], (f"{who}的 {len(vs)} 次{'增量' if against else ''}验收测量结论不一致（{'/'.join(verdicts)}）：不能挑结果。"
                        "交给用户决定；用户认可时加 --verify-why \"原因\"（会写进卡片）")
    return vs[-1], None


def _vsum(v) -> dict:
    if not v:
        return None
    return {"v": v.get("n"), "speedup": v.get("speedup"), "verdict": v.get("verdict"), "noise": v.get("noise"),
            "pairs": v.get("pairs"), **({"arms": v["arms"]} if v.get("arms") else {}), "gpu": v.get("gpu"),
            **({"gpus": v["gpus"]} if v.get("gpus") else {}),
            **{k: v[k] for k in ("rounds", "carried", "carried_v", "fp_distrust", "fp_problem", "suspect", "iqr_flat",
                                 "env_mismatch", "weight0") if v.get(k)},  # 用户 12-20, 12-21 (B3, B4, A5)
            "regressed": v.get("regressed") or [], "against_ms": v.get("against_ms")}


def _size(st: State, parent: str, candidate: str, pins: dict) -> dict:
    excluded = non_runtime(pins)
    rows = [r for r in numstat(_repo(st), parent, candidate) if not excluded(r[2])]
    return {"lines": sum(r[0] + r[1] for r in rows), "files": len(rows), "names": [r[2] for r in rows][:20]}


def check_key(st: State, treeish: str) -> str:
    """What decides a correctness result: code + tests (not documents) and the commands and environment that run them.
    User request 11-22: the same code and tests are checked once (only runs by mf itself in a clean worktree count)."""
    pins, t = pins_now(st), st.task
    how = "|".join(str(t["commands"].get(k) or "") for k in ("setup", "correctness", "verify_extra"))
    how += "|" + json.dumps(t.get("env") or {}, sort_keys=True)
    if golden.enabled(t):  # 用户 12-18: a result is compared with the current golden; a new golden needs a new run
        how += "|golden=" + str((golden.current(st) or {}).get("sha") or "none")
    return sha16(runtime_tree_hash(_repo(st), treeish, lambda f: is_doc(f, pins)) + "|" + how)


def reuse_check(st: State, treeish: str):
    hit = st.checks.get(check_key(st, treeish))
    if hit and golden.enabled(st.task) and not (hit.get("golden") and all(Path(d).is_dir() for d in hit["golden"].values()
                                                                           if d)):
        hit = None  # the golden outputs of that run are gone: run again
    if hit:
        print(f"[mf] 功能用例：同一份代码与用例已在 {hit.get('what')}（{str(hit.get('commit', ''))[:10]}）通过，复用 {hit.get('log')}",
              flush=True)
    return hit


def record_check(st: State, commit: str, what: str, log, gold=None) -> None:
    """gold: the MF_GOLDEN_OUT directory of each command, reused with the result (用户 12-18)."""
    append_event(st.dir, "check", f"{what}: {commit[:10]}", by="mf", key=check_key(st, commit), commit=commit, what=what,
                 log=str(log), **({"golden": gold} if gold else {}))


def _correctness_at(st: State, commit: str, what: str) -> dict:
    """Frozen correctness (+ verify_extra) on exactly `commit`, in a clean worktree; reused when the same code and
    tests already passed that way."""
    hit = reuse_check(st, commit)
    if hit:
        return {"rc": 0, "log": hit.get("log"), "reused": hit.get("what"), "golden": hit.get("golden")}
    repo, t = _repo(st), st.task
    wt = st.dir / "wt" / "_ms-check"
    ensure_worktree(repo, wt, commit)
    reset_detached(wt, commit, "fd")
    run_dir = cli._run_dir(st, "_ms", what)
    ctx = cli._ctx(st, "_ms-check", wt, run_dir)
    timeout = cli._timeout(st)
    append_event(st.dir, "run.start", f"ms {what}: correctness on {commit[:10]}", by="mf", run=run_dir.name,
                 timeout=timeout * 3)
    try:
        if t["commands"].get("setup"):
            r = cli.run_cmd(cli.expand(t["commands"]["setup"], ctx), wt, cli.build_env(t, ctx), run_dir / "setup" / "out.log",
                            timeout)
            if r["rc"] != 0:
                return r
        res = cli._correctness(st, ctx, wt, run_dir / "correctness", timeout)
        gold = {"correctness": res.get("golden_out")}
        if res["rc"] == 0 and t["commands"].get("verify_extra"):
            extra = cli._correctness(st, ctx, wt, run_dir / "verify_extra", timeout, key="verify_extra")
            if extra["rc"] != 0:
                return extra
            gold["verify_extra"] = extra.get("golden_out")
        if res["rc"] == 0:
            record_check(st, commit, f"{what} {commit[:10]}", res["log"], gold=gold if golden.enabled(t) else None)
        if golden.enabled(t):
            res["golden"] = gold
        return res
    finally:
        append_event(st.dir, "run.end", "", by="mf", run=run_dir.name)


TEST_PRINCIPLE = ("用例分三类：基本功能测试（简短、数量少，覆盖主路径，每次改动先跑）、性能测试（bench，每个分档至少一个 case）、"
                  "其他覆盖测试（只测前两类覆盖不了的，写明原因）；前两类能覆盖的不再加，但不缺失覆盖")


def _oracle_change(st: State, m: dict, tree: str):
    """Protected files (tests, bench) that existed before this milestone and were changed or deleted in it,
    the key binding their content, and a one-line summary.

    User rule 11-22: such changes need no approval; the closing review states why they keep the test principle
    (--tests-why, published in the commit message) and only a violation goes to the user. New files need nothing."""
    repo, pins, parent = _repo(st), m["prep"]["pins"], m["prep"]["parent"]
    files = [f for f in tree_diff_names(repo, parent, tree) if match(f, pins["protect"])]
    if files:
        before = {p for p, _ in ls_tree(repo, parent)}
        files = [f for f in files if f in before]
    if not files:
        return [], None, ""
    blobs = dict(ls_tree(repo, tree))
    key = f"tests@{m['id']}:" + sha16(",".join(f"{f}={blobs.get(f, 'deleted')}" for f in sorted(files)))[:8]
    stat = {r[2]: r for r in numstat(repo, parent, tree)}
    summary = ", ".join(f"{f} +{stat[f][0]}/-{stat[f][1]}" if f in stat else f"{f}（删除）" for f in files[:8])
    return files, key, summary


def _tests_attested(m: dict, key) -> dict:
    """The latest review record that explained exactly this content of the changed pre-existing tests."""
    recs = [r for r in (m.get("roles") or {}).values() if r and r.get("tests_key") == key]
    return max(recs, key=lambda r: r["t"]) if key and recs else {}


def _prep_golden(st: State, fres: dict, why, prep_run) -> dict:
    """用户 12-18: the candidate's golden rows (correctness + verify_extra) against the current golden; suspicious rows
    stop the prep unless --golden-why. Recorded as prep["golden"]: the summary and the file of the merged rows (out),
    which mf ms close promotes to the next golden."""
    try:
        g = golden.check(st, [(k, d) for k, d in (fres.get("golden") or {}).items() if d], why)
    except MfError as e:
        raise MfRefused(f"金标：{e}") from None
    golden.refuse_suspicious(g, "--golden-why")
    rec = golden.write(g.pop("_rows"), prep_run() / "golden.jsonl")
    return dict(g, out=rec["path"], sha=rec["sha"], rows=rec["rows"])


def _static_check(st: State, wt: Path, candidate: str, rt: str, prep_run):
    """用户 12-18: commands.static_check on the candidate in the integration worktree, without a GPU (no lease, the gpu.env
    variable emptied), e.g. ISA replay + issue-trace dry run listing the kernels that changed against a reference; the
    review reads the log. {rc, log, dur} or None when not set; reused for the same runtime tree, command and env."""
    t = st.task
    cmd = (t["commands"].get("static_check") or "").strip()
    if not cmd:
        return None
    key = sha16(f"{rt}|{cmd}|{json.dumps(t.get('env') or {}, sort_keys=True)}")
    for m in st.milestones.values():
        old = (m.get("prep") or {}).get("static") or {}
        if old.get("key") == key and old.get("rc") == 0 and Path(str(old.get("log"))).is_file():
            print(f"[mf] 静态核对：同一运行时树已在 {m['id']} 的 prep 跑过，复用 {old['log']}", flush=True)
            return dict({k: old[k] for k in ("rc", "log", "dur", "key")}, reused=m["id"])
    run_dir = prep_run()
    ctx = cli._ctx(st, "_ms", wt, run_dir)
    timeout = cli._timeout(st)
    print(f"[mf] 静态核对（commands.static_check，不占卡）：候选 {candidate[:10]} …", flush=True)
    append_event(st.dir, "run.start", f"ms static check on {candidate[:10]}", by="mf", run=run_dir.name, timeout=timeout)
    try:
        r = cli.cpu_run(st, ctx, wt, cmd, run_dir / "static" / "out.log", timeout)
    finally:
        append_event(st.dir, "run.end", "", by="mf", run=run_dir.name)
    return {"rc": r["rc"], "log": r["log"], "dur": r["dur"], "key": key}


def _prep_forbid(st: State, candidate: str, prep_run):
    """用户 12-20: commands.forbid on the candidate before anything is measured, in a clean worktree, CPU only; a
    failure refuses the prep. {rc, log, dur, key} or None when not set; reused for the same runtime tree, command and
    env (a passing result only)."""
    t = st.task
    cmd = (t["commands"].get("forbid") or "").strip()
    if not cmd:
        return None
    repo, pins = _repo(st), pins_now(st)
    pins["bench_split"] = bench_split(repo, candidate, pins)
    key = sha16(f"{runtime_hash(repo, candidate, pins)}|{cmd}|{json.dumps(t.get('env') or {}, sort_keys=True)}")
    for m in st.milestones.values():
        old = (m.get("prep") or {}).get("forbid") or {}
        if old.get("key") == key and old.get("rc") == 0 and Path(str(old.get("log"))).is_file():
            print(f"[mf] 禁忌检查：同一运行时树已在 {m['id']} 的 prep 通过，复用 {old['log']}", flush=True)
            return dict({k: old[k] for k in ("rc", "log", "dur", "key")}, reused=m["id"])
    wt = st.dir / "wt" / "_ms-check"
    ensure_worktree(repo, wt, candidate)
    reset_detached(wt, candidate, "fd")
    run_dir = prep_run()
    ctx = cli._ctx(st, "_ms-check", wt, run_dir)
    timeout = cli._timeout(st)
    print(f"[mf] 禁忌检查（commands.forbid，不占卡）：候选 {candidate[:10]} …", flush=True)
    append_event(st.dir, "run.start", f"ms forbid check on {candidate[:10]}", by="mf", run=run_dir.name,
                 timeout=timeout + int(t["budget"].get("forbid_timeout_s") or 300))
    try:
        if t["commands"].get("setup"):
            r = cli.run_cmd(cli.expand(t["commands"]["setup"], ctx), wt, cli.build_env(t, ctx),
                            run_dir / "forbid-setup" / "out.log", timeout)
            if r["rc"] != 0:
                raise MfRefused(f"setup 在候选 {candidate[:10]} 上失败（rc={r['rc']}）：{r['log']}\n{cli.tail(r['log'])}")
        r = cli.forbid_check(st, ctx, wt, run_dir / "forbid")
    finally:
        append_event(st.dir, "run.end", "", by="mf", run=run_dir.name)
    if r["rc"] != 0 or r["timeout"]:
        raise MfRefused(f"候选 {candidate[:10]} 没过禁忌检查：{cli.forbid_problem(r, st)}。改掉后再 prep")
    return {"rc": 0, "log": r["log"], "dur": r["dur"], "key": key}


# ---------------------------------------------------------------- texts


def _zh(st: State) -> bool:
    """Language of what gets committed and pushed (card, mf's lines in the commit message): task.json git.lang."""
    return (st.task["git"].get("lang") or "en") == "zh"


VERDICT_ZH = {"improved": "提升", "no_gain": "无提升", "regression": "变慢"}
COMMIT_ZH = {"committed": "承诺", "tentative": "暂定"}


def _card_skeleton(st: State, m: dict, prep: dict) -> str:
    """The commit card answers the user's three questions: what was done, did it deviate, what is covered."""
    zh = _zh(st)
    L = {"what": "做了什么", "why": "为什么", "dev": "与计划的差异", "cov": "覆盖", "known": "已知问题",
         "perf": "性能（mf 生成）", "num": "数值（mf 生成）", "next": "下一步"} if zh else \
        {"what": "What", "why": "Why", "dev": "Deviation from plan", "cov": "Coverage", "known": "Known issues",
         "perf": "Perf (by mf)", "num": "Numerics (by mf)", "next": "Next"}
    P = ({"what": "«≤3 行：改了什么，用评审能核对的说法»",
          "why": "«≤3 行：需求或瓶颈 → 改法 → 为何正确 / 为何更快；数值是否逐位不变，否则给误差界»",
          "dev": "«无 | 计划是什么 → 实际怎么做 → 原因（含与上游 / 参照实现的差异）»",
          "cov": "«本里程碑新增 / 改动的逻辑由哪些用例覆盖（基本功能 / 性能 / 其他）"
                 + ("；全表见入口文档的测试覆盖一节»" if writes_docs(m) else "»" if m.get("final") else
                    "；全表在最后一个里程碑写»"),
          "known": "«无 | 一行一条»",
          "next": "（收尾时由 mf 按计划卡生成，这里写的会被替换）"} if zh else
         {"what": "«≤3 lines: what changed, in terms a reviewer can check»",
          "why": "«≤3 lines: need or bottleneck → change → why correct/faster; numerics bit-exact or the error bound»",
          "dev": "«none | planned → done instead → why (including differences from upstream/reference)»",
          "cov": "«which tests cover the logic added/changed here (basic / performance / other)"
                 + ("; the full table is in the entry doc»" if writes_docs(m) else "»" if m.get("final") else
                    "; the full table is written at the last milestone»"),
          "known": "«none | one per line»",
          "next": "(generated by mf at close from the plan cards; anything written here is replaced)"})
    perf = perf_line(st, prep) or ("无性能主张" if zh else "no performance claim")
    kind = TYPE_ZH.get(m.get("type"), m.get("type")) if zh else m.get("type")
    num = [f"**{L['num']}**: {golden.card_line(prep['golden'], zh)}"] if prep.get("golden") else []  # 用户 12-18
    att = attempts_block(st, m, time.time())  # 用户 12-21 (D3)
    kern = kernels_block(st, prep)  # 用户 12-21 (D1)
    return "\n".join([judge_block(st, m, prep, time.time()), ""]  # 用户 12-21 (K5): the judgement first
                     + [f"### {m['id']} · {m.get('title', '')} · {kind}"]
                     + [f"**{L[k]}**: {P[k]}" for k in ("what", "why", "dev", "cov", "known")]
                     + [f"**{L['perf']}**: {perf}"] + ([kern] if kern else []) + num + ([att] if att else [])
                     + [f"**{L['next']}**: {P['next']}", ""])


KERNELS_RE = re.compile(r"^\*\*(?:路径→kernel 表|Path → kernel)\*\*.*?(?=^\*\*|^```|\Z)", re.M | re.S)
JUDGE_RE = re.compile(r"^## (?:判断卡|Judgement)[^\n]*\n.*?(?=^#|^\*\*|^```|\Z)", re.M | re.S)


def ms_atts(st: State, m: dict, until=None) -> list:
    """用户 12-21 (K5): the latest mf note --kind att of each lane in milestone m's window (as ms_attempts)."""
    t1 = (m.get("prep") or {}).get("t") or until or time.time()
    t0 = max(((x.get("prep") or {}).get("t") or 0 for x in st.closed_ms
              if x["id"] != m["id"] and ((x.get("prep") or {}).get("t") or 0) < t1), default=0)
    latest = {}
    for n in st.notes:
        if n["kind"] == "att" and t0 < n["t"] <= t1:
            latest[n.get("lane") or "—"] = n
    return list(latest.values())


def judge_block(st: State, m: dict, prep: dict, until=None) -> str:
    """用户 12-21 (K5): the card's 「## 判断卡」, first in the skeleton: 瓶颈类型 «…»; 占可达峰值 and ÷参考 filled by mf from
    the candidate arm of the milestone's cumulative acceptance measurement (median, lowest / slowest); ATT from the
    latest mf note --kind att of each of the milestone's lanes, else «…»; 下一步 / 结论 «…». A line without data:
    JUDGE_NONE. Not counted in the card's 60 written lines."""
    zh = _zh(st)
    n = (prep.get("cum") or {}).get("v")
    v = render._verify_n(st, n) if n is not None else None
    peak, ref = render.judge_texts(render.judge(st, render.verify_perf(st, v)[1] if v else {}), zh)
    atts = "；".join(f"{x.get('lane') or '—'}：{x['title'][:120]}" for x in ms_atts(st, m, until))
    if zh:
        return "\n".join(["## 判断卡", "- 瓶颈类型：«算力 / 带宽 / 延迟受限，依据»", f"- 占可达峰值：{peak or render.JUDGE_NONE}",
                          f"- ÷参考：{ref or render.JUDGE_NONE}", f"- ATT：{atts or '«时间去向、能否解释离可达峰值的差距»'}",
                          "- 下一步 / 结论：«…»"])
    return "\n".join(["## Judgement", "- Bottleneck: «compute / bandwidth / latency bound, evidence»",
                      f"- Share of the reachable peak: {peak or render.JUDGE_NONE_EN}",
                      f"- ÷ reference: {ref or render.JUDGE_NONE_EN}",
                      f"- ATT: {atts or '«where the time goes; does it explain the gap to the reachable peak»'}",
                      "- Next / conclusion: «…»"])


def kernels_block(st: State, prep: dict) -> str:
    """用户 12-21 (D1): the card's path→kernel table, generated by mf from the MF_KERNEL rows of the milestone's
    cumulative acceptance measurement (base µs → now µs); "" when the bench printed none."""
    v = render._verify_n(st, (prep.get("cum") or {}).get("v")) if (prep.get("cum") or {}).get("v") is not None else None
    carried, w0 = (v or {}).get("carried") or [], (v or {}).get("weight0") or []
    # 用户 12-21: only the cases this measurement timed (what the milestone changed); a line on the others
    lines = render.kernel_table(st, render.verify_kernel_rows(v, set(carried) | set(w0)))
    if not lines:
        return ""
    zh = _zh(st)
    head = (f"**路径→kernel 表**（mf 生成，验收测量 V{v.get('n')}：基线 µs → 现在 µs）：" if zh else
            f"**Path → kernel** (by mf, acceptance measurement V{v.get('n')}: base µs → now µs):")
    rest = ((["其余 " + "；".join(([f"{len(carried)} 个 case 指纹未变、沿用"] if carried else [])
                                   + ([f"{len(w0)} 个{'' if carried else ' case '}权重 0 未测"] if w0 else []))]
             if zh else
             ["The other cases: " + "; ".join(([f"{len(carried)} with an unchanged path fingerprint, carried"]
                                                 if carried else []) + ([f"{len(w0)} of weight 0, not timed"] if w0 else []))])
            if carried or w0 else [])
    return "\n".join([head, ""] + lines + rest)


ATTEMPTS_RE = re.compile(r"^\*\*(?:尝试记录|Attempts)\*\*.*?(?=^\*\*|^```|\Z)", re.M | re.S)


def ms_attempts(st: State, m: dict, until=None) -> list:
    """用户 12-21 (D3): the attempts of milestone m, every lane's, failed ones too, in order: made after the prep of the
    milestone closed before it, up to m's own prep (`until` before it has one)."""
    t1 = (m.get("prep") or {}).get("t") or until or time.time()
    t0 = max(((x.get("prep") or {}).get("t") or 0 for x in st.closed_ms
              if x["id"] != m["id"] and ((x.get("prep") or {}).get("t") or 0) < t1), default=0)
    return [a for a in st.attempts if t0 < a["t"] <= t1]


def attempts_block(st: State, m: dict, until=None) -> str:
    """用户 12-21 (D3): the card's attempt log, generated by mf: one line per attempt, "A<n> <the idea's first 60
    characters> → <status, or the self-test speedup>", at most ATTEMPTS_MAX lines, then "…另有 N 次"; "" without
    attempts. Not part of the entry document."""
    zh, ats = _zh(st), ms_attempts(st, m, until)
    if not ats:
        return ""

    def result(a):
        if a.get("status") != PASS:
            return render.STATUS_ZH.get(a.get("status"), a.get("status")) if zh else str(a.get("status"))
        if not a.get("speedup"):
            return "通过" if zh else "pass"
        return render.fx(a["speedup"]) + ("（quick）" if zh else " (quick)") * (a.get("kind") == "quick") \
            + ("（快测）" if zh else " (cases)") * (a.get("kind") == "cases")  # 用户 12-21 (K2)

    def idea(a):
        text = " ".join(str(a.get("idea") or "").split())  # one line, and nothing the card checks would trip on
        return text.replace("**", "").replace(PLACEHOLDER, "‹").replace("»", "›")[:60]

    lines = [f"- A{a.get('n')} {idea(a)} → {result(a)}" for a in ats[:ATTEMPTS_MAX]]
    if len(ats) > ATTEMPTS_MAX:
        lines.append(f"- …另有 {len(ats) - ATTEMPTS_MAX} 次" if zh else f"- … {len(ats) - ATTEMPTS_MAX} more")
    head = ("**尝试记录**（mf 生成，本里程碑各 lane 的每次尝试；加速是自测，对冻结基线、未配对）：" if zh else
            "**Attempts** (by mf: every attempt of this milestone's lanes; speedups are self-tests vs the frozen base, "
            "unpaired):")
    return "\n".join([head] + lines)


NEXT_RE = re.compile(r"^\*\*(?:Next|下一步)\*\*.*?(?=^\*\*|^```|\Z)", re.M | re.S)
NUM_RE = re.compile(r"^\*\*(?:Numerics|数值)", re.M)


def next_block(st: State, m: dict, nxt: list) -> str:
    """The card's Next section, built at close from the plan cards: a writer's text can predate a re-plan."""
    zh = _zh(st)
    terms = ({"done": "完成", "report": "写报告", "stop": "停止", "await-user": "等用户决定"} if zh else
             {"done": "done", "report": "write the report", "stop": "stop", "await-user": "wait for the user's decision"})
    items = []
    for x in nxt:
        if x in MS_TERMINAL:
            items.append(terms[x])
            continue
        n = st.milestones[x]
        c = n.get("commitment", "committed")
        if zh:
            s = f"{x}（{COMMIT_ZH.get(c, c)}，{TYPE_ZH.get(n.get('type'), n.get('type'))}）：{n.get('title', '')}"
            if n.get("expect"):
                s += f"；预期相对 {m['id']} {n['expect']:g}×"
            s += "".join(f"；{label}：{n[key]}" for key, label in (("accept", "验收"), ("basis", "依据")) if n.get(key))
            s += f"；约 {n['est_h']:g} 小时" if n.get("est_h") else ""
        else:
            s = f"{x} ({c}, {n.get('type')}): {n.get('title', '')}"
            if n.get("expect"):
                s += f"; expected {n['expect']:g}x vs {m['id']}"
            s += "".join(f"; {key}: {n[key]}" for key in ("accept", "basis") if n.get(key))
            s += f"; ~{n['est_h']:g} h" if n.get("est_h") else ""
        items.append(s)
    later = [x for x in st.milestones.values() if x["status"] == "planned" and x["id"] not in nxt]
    if later and not any(x in MS_TERMINAL for x in nxt):
        if zh:
            items.append("之后：" + "；".join(f"{x['id']}（{COMMIT_ZH.get(x.get('commitment', 'committed'))}）："
                                            f"{x.get('title', '')}" for x in later))
        else:
            items.append("then " + "; ".join(f"{x['id']} ({x.get('commitment', 'committed')}): {x.get('title', '')}"
                                             for x in later))
    head = "**下一步**（mf 收尾时按计划卡生成）：" if zh else "**Next** (by mf, from the plan cards at close):"
    return "\n".join([head] + [f"- {x}" for x in items])


def _put_block(card: str, rx, block: str, before) -> str:
    """mf's own generated section in a card: replaced where the writer left it, else put before the first of `before`
    (regexes) found, else at the end; removed when there is none."""
    if rx.search(card):
        return rx.sub(lambda _: block + "\n" if block else "", card, count=1)
    if not block:
        return card
    hit = next((h for h in (r.search(card) for r in before) if h), None)
    return card[:hit.start()] + block + "\n" + card[hit.start():] if hit else card.rstrip() + "\n" + block + "\n"


def card_for_commit(st: State, m: dict, card: str, nxt: list) -> str:
    # 用户 12-21 (D3, D1): mf's own attempt log and path→kernel table, whatever the writer left of them
    card = _put_block(card, ATTEMPTS_RE, attempts_block(st, m), (NEXT_RE,))
    card = _put_block(card, KERNELS_RE, kernels_block(st, m.get("prep") or {}), (NUM_RE, ATTEMPTS_RE, NEXT_RE))
    block = next_block(st, m, nxt) + "\n"
    if NEXT_RE.search(card):
        return NEXT_RE.sub(lambda _: block, card, count=1).strip()
    return (card.rstrip() + "\n" + block).strip()


def perf_line(st: State, prep: dict) -> str:
    zh, inc, cum = _zh(st), prep.get("inc"), prep.get("cum")

    def how(x, verdict=True):
        v = (VERDICT_ZH.get(x["verdict"], x["verdict"]) if zh else x["verdict"]) if verdict else ""
        gpu = render.gpu_txt(x.get("gpu"), x.get("gpus"))
        if zh:
            return f"{v + '，' if v else ''}V{x['v']}，{render.how_measured(x, st)}，{gpu}"
        return f"{v + ', ' if v else ''}V{x['v']}, {render.how_measured(x, st, zh=False)}, {gpu}"

    if inc and cum and inc.get("v") == cum.get("v") and inc.get("note"):  # 用户 12-18: re-frozen after the previous one
        if zh:
            return (f"相对冻结基线 {render.fx(cum['speedup'])}（{how(cum)}；{inc['note']}：相对 {inc.get('against_ms')} "
                    "的增量 = 累计）")
        return (f"vs frozen base {render.fx(cum['speedup'])} ({how(cum)}; the frozen base runs {inc.get('against_ms')}'s "
                f"code: incremental vs {inc.get('against_ms')} = cumulative)")
    if inc and cum and inc.get("v") == cum.get("v"):
        if zh:
            return f"相对冻结基线 {render.fx(cum['speedup'])}（{how(cum)}；冻结后第一个里程碑：增量 = 累计）"
        return f"vs frozen base {render.fx(cum['speedup'])} ({how(cum)}; first milestone after freeze: incremental = cumulative)"
    parts = []
    if inc:
        against = inc.get("against_ms") or ("上一里程碑" if zh else "previous")
        parts.append(f"相对 {against} 增量 {render.fx(inc['speedup'])}（{how(inc)}）" if zh else
                     f"incremental vs {against} {render.fx(inc['speedup'])} ({how(inc)})")
    if cum:
        parts.append(f"相对冻结基线累计 {render.fx(cum['speedup'])}（{how(cum, False)}）" if zh else
                     f"cumulative vs frozen base {render.fx(cum['speedup'])} ({how(cum, False)})")
    return ("；" if zh else "; ").join(parts)


def entry_url(st: State, mid: str) -> str:
    """The entry document as GitHub renders it at this milestone's tag (the commit message itself is plain text)."""
    entry = st.task["doc"].get("entry")
    if not entry:
        return ""
    web = github_web(st.task["git"].get("url"))
    return f"{web}/blob/{tag_name(st, mid)}/{urllib.parse.quote(entry, safe='/')}" if web else entry


def commit_message(st: State, m: dict, nxt: list) -> str:
    zh, prep = _zh(st), m["prep"]
    card_p = ms_dir(st, m["id"]) / "card.md"
    # GitHub shows commit messages as plain text: the card (Markdown) is flattened, the rendered version is the entry doc
    card = render.md_text(card_for_commit(st, m, card_p.read_text(encoding="utf-8").strip() if card_p.is_file() else "", nxt))
    rv = m["roles"].get("review") or {}
    terms = {"done": "完成", "report": "写报告", "stop": "停止", "await-user": "等用户决定"}
    nxt_txt = ("；" if zh else "; ").join(
        (terms.get(x, x) if zh else x) if x in MS_TERMINAL else
        f"{x} {st.milestones[x].get('title', '')}" + (f"（{'承诺' if i == 0 else '暂定'}）" if zh else
                                                     f" ({'committed' if i == 0 else 'tentative'})")
        for i, x in enumerate(nxt))
    size = prep.get("size") or {}
    lines = [f"[{m['id']}] {m.get('title', '')}"[:100], "", card, ""]
    url = entry_url(st, m["id"])
    if url and (writes_docs(m) or entry_written(st, prep["wt"])):  # not prep's skeleton (用户 12-18: written at the end)
        lines += [f"入口文档（渲染版：总体设计、关键决策、性能与精度、测试覆盖）：{url}" if zh else
                  f"Entry document (rendered: design, key decisions, performance and accuracy, test coverage): {url}", ""]
    tests = max((r for r in m["roles"].values() if r and r.get("tests_files")), key=lambda r: r["t"], default=None)
    if tests:
        lines.append(f"改动已有用例：{', '.join(tests['tests_files'][:6])}；说明（复核）：{tests['tests_why']}" if zh else
                     f"Changed existing tests: {', '.join(tests['tests_files'][:6])}; why (review): {tests['tests_why']}")
    if perf_line(st, prep):
        lines.append(f"性能：{perf_line(st, prep)}" if zh else f"Perf: {perf_line(st, prep)}")
    if prep.get("golden"):
        lines.append(f"数值：{golden.card_line(prep['golden'], True)}" if zh else
                     f"Numerics: {golden.card_line(prep['golden'], False)}")
    notes = (("size_why", "超出规模预算", "over size budget"), ("regress_why", "接受的变慢", "accepted regressions"),
             ("verify_why", "接受不一致的验收测量", "disagreeing verifies accepted"))
    for key, label_zh, label_en in notes:
        if prep.get(key):
            lines.append(f"说明：{label_zh}：{prep[key]}" if zh else f"Note: {label_en}: {prep[key]}")
    if zh:
        lines.append(f"规模：{size.get('lines', 0)} 行，{size.get('files', 0)} 个文件（不含文档 / 用例）")
        lines.append(f"复核：{rv.get('session', '—')}")
        lines.append(f"下一步：{nxt_txt}")
    else:
        lines.append(f"Size: {size.get('lines', 0)} lines in {size.get('files', 0)} files (excluding docs/tests)")
        lines.append(f"Review: {rv.get('session', '—')}")
        lines.append(f"Next: {nxt_txt}")
    # machine-readable trailer (identifiers, not prose)
    lines.append(f"mf: task={st.id} milestone={m['id']}" + (f" attempt=A{prep['attempt']}" if prep.get("attempt") else "")
                 + (f" accept=V{prep['inc']['v']}" if prep.get("inc") else "") + f" runtime-tree={prep['runtime_tree']}")
    return "\n".join(lines).strip() + "\n"


def prep_results(st: State, prep: dict) -> str:
    """用户 12-18: the three results of prep the review reads and writes on the card: functional (with the golden
    summary), performance, static check."""
    func = (prep.get("func") or {}).get("log") or \
        ((render._verify_n(st, (prep.get("cum") or {}).get("v")) or {}).get("correctness") or {}).get("log")
    ftxt = f"日志 {func}" if func else "prep 没有单独跑，收尾时 mf 在最终提交上跑完整功能用例"
    g = prep.get("golden")
    if g:
        ftxt += f"；{golden.line(g)}；合并后的金标 {g['out']}"
    s = prep.get("static")
    stxt = f"日志 {s['log']}：与参考相比变了哪些 kernel" if s else "未设置 commands.static_check"
    return f"功能（{ftxt}）、性能（{perf_line(st, prep) or '无性能主张'}）、静态核对（{stxt}）"


def role_prompts(st: State, m: dict) -> str:
    """What happens after prep. 用户 12-20 (8.4): a milestone that is not the last one gets no independent review: its
    implementer writes the card by a self-check list and adds the missing tests (the orchestrator writes it from the
    lanes' reports when the candidate is an integration lane), the orchestrator looks it over; the last one (--final)
    gets one independent review sub-agent, which also writes the entry document and kernels.md with --docs; 用户 12-21
    (R1): a small task's last milestone is reviewed like the others (self_review)."""
    prep, mid = m["prep"], m["id"]
    wt, pins = prep["wt"], prep["pins"]
    d = ms_dir(st, mid)
    card = d / "card.md"
    entry = st.task["doc"].get("entry")
    entry_p = (f"{wt}/{entry}（给 tech lead 的设计文档，标准见 skill myflow-review：不含 mf 生成块与空行 ≤{doc_budget(st)} 行）"
               if entry else "（未设置 doc.entry：只写卡片）")
    split = pins.get("bench_split") or []
    tp = (", ".join(pins["tests"]) + "（且在 scope.protect 内、不是 bench"
          + (f"；{', '.join(split)} 兼作 bench：只能改其中的用例，末尾的性能测试区域、它用到的顶层定义和模块级语句不能改"
             if split else "") + "）") if pins["tests"] else "（未设置 tests.paths：不能改用例）"
    dp = (", ".join(pins["doc"]) + "（只限 .md / .rst）") if pins["doc"] else "（未设置 doc.paths：只写卡片）"
    mf, tid = cli.MF, st.id
    diff = f"git -C {wt} diff {prep['parent'][:12]} --stat"
    lane = prep.get("lane")
    ln = (st.lanes.get(lane) or {}) if lane else {}
    # an integration lane's sources: what it merged, and the lane whose merge conflicted and was resolved in it
    merged = [x["lane"] for x in ln.get("merge") or []] + \
        ([ln["conflict"].partition("@")[0]] if ln.get("conflict") else [])
    reports = [st.dir / "notes" / f"{x}-report.md" for x in ([lane] if lane else [mid]) + merged]
    have = [str(p) for p in reports if p.is_file()]
    report = "、".join(have) if have else f"{reports[0]}（没有：直接读代码）"
    head = f"收尾 {mid} 已就绪：集成 worktree {wt}（候选 {prep['candidate'][:10]}，运行时树 {prep['runtime_tree']}）。"
    record = (f"{mf} ms review {tid} {mid} --session <你的会话名> --card {card} -m \"<一句话>\""
              "（改动或删除了已有用例时加 --tests-why）")
    close = f"{mf} ms close {tid} {mid} --next <已计划的下一个里程碑 id，或 done|report|stop|await-user>"
    tests = "按测试原则补上本里程碑新增或改动的逻辑缺的用例"
    if self_review(st, m):
        integ = bool(merged)
        who = ("编排者按各条线的实现报告写（候选是集成 lane，实现者分散在多条线）" if integ else
               f"实现者（{'lane ' + lane if lane else 'bootstrap 实现者' if prep.get('bootstrap') else '编排者'}）在自己的会话里写")
        small = bool(m.get("final"))  # 用户 12-21 (R1)
        how = (f"{SMALL_TASK}：不派独立复核，提交卡片由{'编排者按各条线的实现报告写' if integ else '实现者按自检清单写'}"
               "（用户 12-21 R1），编排者过目卡片后收尾。" if small else
               f"中间里程碑不派独立复核（用户 12-20）：提交卡片由{who}并记录，编排者过目卡片后收尾；下一个里程碑的实现者现在就可以开工"
               "（流水线：下一个 prep 时 mf 自动合并本次收尾）。")
        scope = ("本里程碑是任务唯一、也是最后一个里程碑，计划时没标 --docs：只写卡片和用例，不改入口文档与 kernels.md。" if small else
                 "本里程碑不是最后一个：只写卡片和用例，不改入口文档与 kernels.md（只在最后一个里程碑、且计划时标了 --docs 才写；"
                 "已有入口文档里 mf 的生成块由 prep 自动刷新）。")
        return "\n".join([
            head,
            how,
            f"{'编排者自己做' if integ else '发给实现者'}：对照改动（{diff}）、{wt} 里的代码与用例和实现报告 {report}，"
            f"读 prep 的三份结果并写进卡片 {card}：{prep_results(st, prep)}。按自检清单（对照方案卡：{cli.APPROACH_HELP}）"
            "把 «…» 换成实际内容，逐条写明："
            f"每处改动是否必要、是否碰实现禁忌、用例改动的理由、数值变化的原因；{tests}（能改 {tp}）。"
            f"{scope}只跑新增 / 改动的用例文件（完整功能用例由 mf 收尾时在最终提交上跑），"
            f"然后运行：{record}；输出里若有「需要用户确认【…】」，原样带回给编排者",
            f"编排者：过目卡片（{mf} status {tid} {mid}），然后 {close}；收尾后 mf brief 向用户汇报",
        ])
    from myflow import teachback
    teach = writes_docs(m) and teachback.wanted(st)  # 用户 12-20: the teach-back is optional (doc.teachback)
    if writes_docs(m):  # 用户 12-18 / 12-20: the documents are written once, at the last milestone, when --docs
        docs = (f"本里程碑是任务的最后一个，且有新 kernel、流水线或派发结构变化（--docs）：更新入口文档 {entry_p}"
                "（只改受影响的节，写成现在的设计；本里程碑改了什么、为什么、与计划的差异写在卡片里），核对基线与对照的来源、"
                "测试覆盖表（按基本功能 / 性能 / 其他三类写覆盖了什么，其他类写明前两类为何覆盖不了，及未覆盖 / 跳过清单）。"
                "按现在的设计写入口文档与 kernels.md"
                + ("；复核记录之后、ms close 之前由编排者做一次听讲（mf teachback prep / check）；没过按修订单补写一轮、"
                   "重新 ms review，不重测。" if teach else "。"))
        can = f"能改 {dp}，以及 {tp}"
    else:
        docs = ("本里程碑是任务的最后一个，没有新 kernel、流水线或派发结构变化（计划时没标 --docs）：只写卡片和用例，"
                "不改入口文档与 kernels.md。")
        can = f"能改 {tp}"
    return "\n".join([
        head,
        f"最后一个里程碑派独立复核（{'；'.join(review_why(st, m))}）：派 1 个独立的复核子 agent（不是实现者的会话），只做一次：",
        f"子 agent 模型：{cli.SUBAGENT_MODEL}",
        f"prompt：使用 skill myflow-review。任务 {tid} 里程碑 {mid}：对照改动（{diff}）、{wt} 里的代码与用例、"
        f"实现者报告 {report}、`{mf} status {tid} {mid}` 的数据（计划卡、验收数字）。读 prep 的三份结果并写进卡片 {card}："
        f"{prep_results(st, prep)}。{docs}{tests}，把卡片 {card} 的 «…» 换成实际内容；{can}。"
        "发现与代码不符直接改，不打回。只跑你新增 / 改动的用例文件（完整功能用例由 mf 收尾时在最终提交上跑），然后运行："
        f"{record}；输出里若有「需要用户确认【…】」，原样放在给编排者的结果最前面",
        f"最后{'（听讲之后）' if teach else ''}：{close}",
        "编排者：子 agent 带回「需要用户确认」时当回合问用户，并 mf brief <任务> --gate <key>；复核完成后 mf brief 向用户汇报"
        + (f"；这是最后一个里程碑：复核记录之后、ms close 之前做一次听讲（{mf} teachback prep {tid} → 三个读者 → "
           f"{mf} teachback check {tid}）；没过按修订单补写一轮、重新 ms review，不重测" if teach else ""),
    ])


def plan_follows_promise(st: State) -> tuple:
    """(True, why) when the current plan is what the last pushed milestone promised as its next step: the user has
    already seen it in that commit (user rule 11-22: ask about a plan only when it deviates or the goal moved)."""
    if not st.closed_ms:
        return False, "还没有推送过承诺的下一步（第一次计划要问用户）"
    last = st.closed_ms[-1]
    close = last.get("close") or {}
    nxt = (close.get("next") or [None])[0]
    if not nxt or nxt in MS_TERMINAL or nxt not in st.milestones:
        return False, f"{last['id']} 没有承诺下一个里程碑"
    m, t0 = st.milestones[nxt], close.get("t") or 0
    if m["status"] in ("dropped", "revoked"):
        return False, f"承诺的 {nxt} 已放弃"
    moved = [p for p in m.get("plans") or [] if p["t"] > t0 and p.get("why")]
    if moved:
        return False, f"{nxt} 在 {last['id']} 推送后改过计划（{moved[-1]['why'][:80]}）"
    goal = [c for c in st.changes if c["t"] > t0 and c["key"] in ("goal", "metric.target")]
    if goal:
        return False, f"{last['id']} 推送后改过目标（{goal[-1]['key']}）"
    return True, f"计划与 {last['id']} 推送时承诺的下一步一致（{nxt}）"


FIRST_PLAN = "第一次计划：已通知，未等批准（用户 12-20）"


def first_plan(st: State) -> bool:
    """用户 12-20: no milestone has been pushed yet (none closed, none revoked): the plan is shown to the user, not
    asked; later plans are asked only when they leave the pushed promise (plan_follows_promise)."""
    return not st.closed_ms and not st.revoked


def plan_notice(st: State) -> str:
    """Why the current plan only needs to be shown to the user."""
    return "第一次计划只通知、不等批准（用户 12-20）" if first_plan(st) else "计划与上次推送的承诺一致"


def ensure_plan_gate(st: State, rnd: int) -> bool:
    """The round's plan gate is approved; or it is the task's first plan, or it follows the pushed promise, and mf
    records that it only notifies."""
    if st.gate_ok("plan", rnd):
        return True
    if first_plan(st):
        append_event(st.dir, "decide", FIRST_PLAN, by="mf", gate=gate_key("plan", rnd))
        print(f"[mf] {plan_notice(st)}：之后偏离推送承诺的计划（换方向、改目标）才问用户", file=sys.stderr)
        return True
    ok, why = plan_follows_promise(st)
    if not ok:
        return False
    append_event(st.dir, "decide", f"{why}：按用户规则（11-22）只通知，不再单独确认", by="mf", gate=gate_key("plan", rnd))
    print(f"[mf] {why}：计划只通知、不再问用户（换方向或改目标时才问）", file=sys.stderr)
    return True


def _over_count(st: State, a) -> bool:
    """用户 12-18: a task has at most milestone.max_count milestones (dropped and revoked ones do not count); a new one
    beyond that only with the user's words in --over-limit. True when this one is beyond it (and allowed)."""
    mx = int(st.task["milestone"].get("max_count") or 0)
    live = [m["id"] for m in st.milestones.values() if m["status"] not in ("dropped", "revoked")]
    if not mx or len(live) < mx:
        return False
    if not (a.over_limit or "").strip():
        raise MfRefused(f"任务已有 {len(live)} 个里程碑（{'、'.join(live)}），上限 milestone.max_count={mx}：并进已有里程碑"
                        f"（{cli.MF} ms plan {st.id} <已有编号> … 改它的计划卡），或经用户同意后加 --over-limit \"<用户原话>\"")
    return True


def cmd_plan(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    _check_id(a.id)
    m = st.milestones.get(a.id)
    if m and m["status"] in ("done", "dropped"):
        raise MfError(f"{a.id} is already {m['status']}; plan a new id")
    if m and m["status"] == "closing":
        raise MfRefused(f"{a.id} 正在收尾，计划卡不能再改（类型、验收会影响收尾要求）：先 mf ms drop，再用新编号计划")
    if not m and not a.title:
        raise MfError("--title is required for a new milestone")
    if (getattr(a, "default", None) or "").strip() and not a.ask:
        raise MfError("--default is the recommended answer of the plan question: use it with --ask")
    if getattr(a, "docs", False) and not (a.final or (m or {}).get("final")):
        raise MfError("--docs goes with --final: the last milestone writes the entry document and kernels.md when the task "
                      "has a new kernel, pipeline or dispatch structure")
    if getattr(a, "independent_review", False) and not (a.final or (m or {}).get("final")):
        raise MfError("--independent-review goes with --final: only the last milestone gets an independent review")
    over = (not m or m["status"] == "revoked") and _over_count(st, a)  # a new milestone (a revoked id starts over)
    mtype = a.type or (m or {}).get("type") or "perf"
    if mtype == "perf" and a.expect is None and not (m or {}).get("expect"):
        print("[mf] 提示：性能型里程碑请给出 --expect（预期相对上一里程碑的加速，如 1.10）和 --basis（依据）；"
              "方向检查会拿它对照实测", file=sys.stderr)
    data = {"id": a.id, "type": mtype, "goals": a.goal or [], "accept": a.accept, "expect": a.expect, "basis": a.basis,
            "scope": a.scope, "est_h": a.hours, "why": a.why, "round": st.round,
            "commitment": "tentative" if a.tentative else "committed",
            "final": True if a.final else None, "over_limit": (a.over_limit or "").strip(),
            "docs": True if getattr(a, "docs", False) else (False if a.final else None),
            "independent_review": True if getattr(a, "independent_review", False) else None}  # 用户 12-21 (R1)
    append_event(tdir, "ms.plan", a.title or m["title"], by="agent",
                 **{k: v for k, v in data.items() if v not in (None, "", [])})
    if getattr(a, "ceiling", None):
        append_event(tdir, "ceiling", a.basis or f"{a.id} 计划时的估计", by="agent", value=a.ceiling)
    st = State(tdir)
    print("计划卡 " + plan_line(st.milestones[a.id]))
    if over:
        print(f"[mf] 超出里程碑上限 milestone.max_count：已记下用户原话「{data['over_limit']}」")
    # rounds are performance rounds (a docs-only milestone does not start one), except after done: any plan means more
    # work was asked for, and reopening the task lets mf await and the stall / report signals watch it again
    if st.freeze and (mtype == "perf" or st.done()):
        cli.auto_phase(st, "plan", f"计划 {a.id}")
        st = State(tdir)
    if st.freeze and first_plan(st) and not st.gate_ok("plan", st.round):  # 用户 12-20: shown, not asked
        notice = plan_notice(st)
        ensure_plan_gate(st, st.round)
        st = State(tdir)
        print(f"{notice}：已记为「已通知，未等批准」；把计划卡转告用户即可，lane 可以开工")
    if a.ask and st.freeze and ensure_plan_gate(st, st.round):
        print(f"gate【{gate_key('plan', st.round)}】不需要问用户：{plan_notice(st)}（看板与提交里已可见）")
    elif a.ask:
        # before the freeze this plans the functional version: it must not pre-approve the R1 (performance) plan gate
        phase = "plan" if st.freeze else "bootstrap"
        key = gate_key(phase, st.round)
        mine = [x for x in st.milestones.values() if x["status"] == "planned" and x.get("round") == st.round]
        text = f"R{st.round} 计划：" if st.freeze else "功能版计划："
        text += "；".join(plan_line(x) for x in mine)
        default = (getattr(a, "default", None) or "").strip()  # 用户 12-21 (A1)
        append_event(tdir, "brief", text[:600], by="agent", phase=phase, round=st.round, ask=True,
                     **({"default": default[:300]} if default else {}))
        print(f"gate【{key}】已挂起：把计划卡给用户看并等待回复；回复后 "
              f"{cli.MF} decide {st.id} --gate {key} \"<用户原话>\"")
        if default:
            n = asks.default_min(st)
            print(f"默认答案「{default[:120]}」：" + (f"{n:g} 分钟（ask.default_min）没答复就按它继续，只做可撤回的部分"
                                                   if n > 0 else "ask.default_min=0：不会自动生效"))
    cli._after(tdir)


def cmd_bootstrap(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    if st.freeze:
        raise MfError("already frozen: bootstrap is for a new operator before the first freeze")
    if not st.gate_ok("spec", 1):
        raise MfRefused("需求尚未经用户确认（spec gate）：先对齐需求再做功能版")
    repo = _repo(st)
    wt = st.dir / "wt" / "_bootstrap"
    if st.phase == "spec":  # building the functional version is its own phase, not "still aligning requirements"
        append_event(tdir, "phase", "开始做功能版（bootstrap）", by="mf", phase="bootstrap", round=st.round)
    if st.bootstrap and (wt / ".git").exists():
        print(f"bootstrap worktree exists: {wt} (from {st.bootstrap['start'][:10]})")
        return
    start = rev_parse(repo, a.start or st.task.get("base") or "HEAD")
    branch = f"mf/{st.id}/_bootstrap"
    ensure_worktree(repo, wt, start, branch)
    append_event(tdir, "ms.bootstrap", f"bootstrap worktree from {start[:10]}", by="agent", wt=str(wt), start=start,
                 branch=branch)
    print(f"bootstrap worktree: {wt} (branch {branch}, from {start[:10]})")
    print(f"next: 在这里做出功能正确版 + 用例 + bench + 文档骨架 → {cli.MF} ms plan {st.id} M0 --type feature --title ... "
          f"→ {cli.MF} ms prep {st.id} M0 --bootstrap → 复核（{cli.MF} ms review）→ {cli.MF} ms close {st.id} M0 --next ... → {cli.MF} freeze {st.id}")
    cli._after(tdir)


def cmd_prep(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    m = _get(st, a.id)
    if m["status"] != "planned":
        raise MfError(f"{a.id} is {m['status']} (prep needs a planned milestone; mf ms drop abandons a closing one)")
    if st.open_ms:
        raise MfRefused(f"{st.open_ms['id']} is still closing: close or drop it first (one milestone at a time)")
    repo, t = _repo(st), st.task
    pins = pins_now(st)
    if t["doc"].get("entry"):
        _check_entry(t["doc"]["entry"])
    parent = parent_commit(st)
    inc = cum = func = fres = forbid = None
    attempt = lane = None
    run_dirs = []

    def prep_run() -> Path:  # one run directory for what prep runs itself (static check, merged golden)
        if not run_dirs:
            run_dirs.append(cli._run_dir(st, "_ms", "prep"))
        return run_dirs[0]

    if a.bootstrap:
        if st.freeze:
            raise MfError("--bootstrap is only for the first milestone of a new operator, before freeze")
        if not st.bootstrap:
            raise MfError(f"no bootstrap worktree: mf ms bootstrap {st.id}")
        if m["type"] != "feature":
            raise MfRefused(f"bootstrap 里程碑必须是功能型：mf ms drop {st.id} {a.id} 后用 --type feature 重新计划")
        if not st.gate_ok("spec", 1):
            raise MfRefused("需求尚未经用户确认（spec gate）：先对齐需求再做功能版")
        bwt = Path(st.bootstrap["wt"])
        candidate = snapshot(bwt, [], _ignore(st), f"mf {st.id}/bootstrap: {a.id} candidate")
        last = _pipeline_base(st, candidate, parent, f"bootstrap 候选 {candidate[:10]}")
        if last:
            candidate = _merge_close(st, candidate, parent, last, a.id)
            git(["merge", "-q", "--ff-only", candidate], bwt)  # the next milestone continues from the merged commit
        forbid = _prep_forbid(st, candidate, prep_run)
        res = _correctness_at(st, candidate, "prep")
        if res["rc"] != 0:
            raise MfRefused(f"功能用例在 bootstrap 候选上未通过（rc={res['rc']}）：{res['log']}\n{cli.tail(res['log'])}")
        func, fres = {"rc": 0, "log": res["log"]}, res
    else:
        why = guard.refusal(st, "verify")  # frozen, contract intact, spec confirmed
        if why:
            raise MfRefused(why)
    if a.lane and not a.bootstrap:
        ln = cli._lane(st, a.lane)
        lane = a.lane
        if a.attempt:
            at = st.attempt(a.attempt)
            if not at or at.get("lane") != lane:
                raise MfError(f"A{a.attempt} is not an attempt of lane {lane}")
        else:
            bv = ln["best_verified"]
            at = st.attempt(bv["attempt"]) if bv else ln["best_self"]
            if not at:  # an integration lane (merges only) needs no `mf try`: its head is the candidate
                wt_l = Path(ln["wt"])
                if uncommitted_files(wt_l):
                    raise MfRefused(f"lane {lane} 有未提交的改动：先提交或 mf try，再 prep")
                head = git(["rev-parse", "HEAD"], wt_l)
                if head == ln.get("start"):
                    raise MfError(f"lane {lane} has no changes and no passing attempt")
                at = {"n": None, "commit": head, "status": PASS, "lane": lane}
        if at.get("status") != PASS:
            raise MfRefused(f"A{at.get('n')} did not pass ({at.get('status')})")
        candidate, attempt = at["commit"], at.get("n")
        merge_src = f"{lane}@{attempt}" if attempt else "<它合并的 lane>@<尝试>"  # an integration lane's head
        last_pipe = _pipeline_base(st, candidate, parent, f"A{attempt}" if attempt else f"lane {lane} 的头部")
        forbid = _prep_forbid(st, candidate, prep_run)  # before any GPU time goes to the measurement
        # 用户 12-18: re-frozen on a commit after the previous milestone that changed only tests, bench or documents
        # runs the previous milestone's code: it is the previous-milestone arm (the frozen-base and previous arms are
        # then the same code, so one measurement against it gives both numbers); parent, size and the test-change check
        # stay relative to the previous milestone. Only for a candidate built on it: each arm runs its own bench
        fb = st.freeze["base"]
        prev = fb if fb != parent and is_ancestor(repo, fb, candidate) and same_code(st, parent, fb) else parent
        # a maintenance / analysis lane that changed only docs and tests (same runtime tree as the previous milestone)
        # runs the previous milestone's code: no timing at all (the increment is 1 by construction; it would wait for
        # exclusive GPUs to measure nothing), but its tests run on the candidate as for a reused verify below
        split = dict(pins, bench_split=bench_split(repo, candidate, pins))
        same = m["type"] in ("maint", "analysis") and \
            runtime_hash(repo, candidate, split) in {runtime_hash(repo, c, split) for c in {parent, prev}}
        if same:
            print(f"[mf] 候选与 {prev_label(st)}{'（或与它代码相同的冻结基线）' if prev != parent else ''}的运行时树相同"
                  f"（只改了文档 / 用例）：不测性能，沿用 {prev_label(st)} 的数字；在候选上补跑功能用例 …", flush=True)
            if attempt is None:  # an integration lane's head: no `mf try` checked its protected files and scope
                oracle, scope, _ = cli._oracle_check(st, ln, Path(ln["wt"]), cli._scope_base(st, ln), _ignore(st))
                if oracle or scope:
                    raise MfRefused(f"lane {lane} 的头部改了受保护 / 范围外的文件：{'; '.join((oracle + scope)[:5])}。"
                                    "撤销后再 prep")
            if last_pipe:
                candidate = _merge_close(st, candidate, parent, last_pipe, a.id, merge_src)
            res = _correctness_at(st, candidate, "prep")
            if res["rc"] != 0:
                raise MfRefused(f"功能用例在候选 {candidate[:10]} 上未通过（rc={res['rc']}）：{res['log']}\n"
                                f"{cli.tail(res['log'])}")
            func, fres = {"rc": 0, "log": res["log"]}, res
        else:
            # user request 11-22: prep measures what is missing itself (no separate verify / `mf try` first); when both
            # numbers are missing, one three-arm run (frozen base / previous milestone / candidate) gives both
            need_inc = prev != fb
            cumv, problem = _pick_verify(st, candidate)
            if problem and not a.verify_why:
                raise MfRefused(problem)
            incv = cumv if not need_inc else None
            if need_inc and m["type"] in ("perf", "maint"):
                incv, problem = _pick_verify(st, candidate, against=parent)
                if problem and not a.verify_why:
                    raise MfRefused(problem)
            if m["type"] in ("perf", "maint") and not (cumv and incv):
                prev_ms = st.last_ms["id"] if st.last_ms else None
                pairs = a.pairs
                if pairs is None and m["type"] == "maint":  # 用户 12-18: a maintenance milestone only shows it is not slower
                    pairs = int(t["verify"].get("pairs_maint") or 0) or None
                kw = dict(pairs=pairs, gpu=a.gpu, timeout=a.timeout, fixed=a.pairs is not None)
                if not cumv and need_inc:
                    print(f"[mf] 验收：一次三方交替测量（冻结基线 / {prev_label(st)} / 候选），同时得到累计与增量 …", flush=True)
                    cli.verify_commit(st, lane, at, against=parent, against_ms=prev_ms, both=True, **kw)
                elif not cumv and prev != parent:
                    print(f"[mf] 验收：冻结基线 {fb[:10]} 与 {prev_label(st)} 的运行时代码相同（只差用例 / bench / 文档）："
                          "候选对冻结基线做一次同卡 ABBA，同时记作累计与增量 …", flush=True)
                    cli.verify_commit(st, lane, at, **kw)
                elif not cumv:
                    print("[mf] 验收：候选对冻结基线做同卡 ABBA …", flush=True)
                    cli.verify_commit(st, lane, at, **kw)
                else:
                    print(f"[mf] 增量验收：候选对 {prev_label(st)} 做同卡 ABBA …", flush=True)
                    cli.verify_commit(st, lane, at, against=parent, against_ms=prev_ms, **kw)
                st = State(tdir)
                m = st.milestones[a.id]
                cumv, _ = _pick_verify(st, candidate)
                incv = cumv if not need_inc else _pick_verify(st, candidate, against=parent)[0]
                if not cumv:
                    raise MfRefused("验收没有得到有效结果（见上面的 verify 输出）")
            cum, inc = _vsum(cumv), _vsum(incv)
            # measured on another commit with this runtime tree (_pick_verify): its tests may differ, so they run below
            reused = [(what, v) for what, v in (("累计", cumv), ("增量", incv if need_inc else None))
                      if v and v.get("commit") != candidate]
            if last_pipe:  # measured on the lane commit; the merged commit has the same runtime tree
                candidate = _merge_close(st, candidate, parent, last_pipe, a.id, merge_src)
            if inc and not inc.get("against_ms"):
                inc["against_ms"] = st.last_ms["id"] if st.last_ms else "base"
            if inc and prev != parent:
                inc["note"] = SAME_CODE_NOTE
            if m["type"] in ("perf", "maint"):
                if not inc:
                    raise MfRefused(f"增量验收没有得到有效结果（见上面的 verify 输出）：{a.id} 不进入收尾")
                if m["type"] == "perf" and inc["verdict"] != "improved":
                    raise MfRefused(f"增量验收未通过：A{attempt} 对 {prev_label(st)} {render.fx(inc['speedup'])}（{inc['verdict']}，V{inc['v']}）。"
                                    "性能型里程碑要求 improved：换候选、改为其他类型，或 mf ms drop")
                if m["type"] == "maint" and inc["verdict"] == "regression":
                    raise MfRefused(f"维护型里程碑不能变慢：对 {prev_label(st)} {render.fx(inc['speedup'])}（V{inc['v']}）")
                if inc["regressed"] and not a.regress_why:
                    raise MfRefused(f"有 case 相对 {prev_label(st)} 变慢超阈值：{', '.join(inc['regressed'][:6])}。"
                                    "确认可接受时加 --regress-why \"原因\"（会写进卡片）")
            if reused:
                if attempt is None:  # an integration lane's head: no `mf try` checked its protected files and scope
                    oracle, scope, _ = cli._oracle_check(st, ln, Path(ln["wt"]), cli._scope_base(st, ln), _ignore(st))
                    if oracle or scope:
                        raise MfRefused(f"lane {lane} 的头部改了受保护 / 范围外的文件：{'; '.join((oracle + scope)[:5])}。"
                                        "撤销后再 prep")
                nums = "、".join(f"{what} V{v.get('n')}" for what, v in reused)
                src = "、".join(sorted({str(v.get("commit"))[:10] for _, v in reused}))
                print(f"[mf] 复用验收测量：{nums} 测的是提交 {src}，与候选 {candidate[:10]} 的运行时代码相同（只差文档 / 用例），"
                      "不再重测；在候选上补跑功能用例 …", flush=True)
                res = _correctness_at(st, candidate, "prep")
                if res["rc"] != 0:
                    raise MfRefused(f"功能用例在候选 {candidate[:10]} 上未通过（rc={res['rc']}）：{res['log']}\n"
                                    f"{cli.tail(res['log'])}")
                func, fres = {"rc": 0, "log": res["log"]}, res
    elif not a.bootstrap:
        if m["type"] not in ("analysis", "maint"):
            raise MfError("--lane (or --bootstrap) is required for feature/perf milestones; "
                          "analysis/maint milestones without --lane change only docs/tests")
        candidate = parent
        fb = (st.freeze or {}).get("base")
        if fb and fb != parent and is_ancestor(repo, parent, fb):
            # re-frozen on a commit after the last milestone (a user-approved measurement change, e.g. a finer
            # bench): that commit is what the new baseline measured, so this milestone publishes it
            candidate = fb
            print(f"[mf] 冻结基线 {fb[:10]} 在 {prev_label(st)} 之后（重新冻结时改了度量）：本里程碑以它为候选，一并推送。"
                  "这一步现在不是必需的（用户 12-18）：lane 默认从冻结基线出发，下一个里程碑会一并带上它", flush=True)
        forbid = _prep_forbid(st, candidate, prep_run)
    gold = None
    if golden.enabled(t) and (a.bootstrap or lane):  # 用户 12-18: the candidate's numbers against the current golden
        if fres is None:  # measured on the lane commit by the verify: the candidate's own run (reused when the same)
            fres = _correctness_at(st, candidate, "prep")
            if fres["rc"] != 0:
                raise MfRefused(f"功能用例在候选 {candidate[:10]} 上未通过（rc={fres['rc']}）：{fres['log']}\n"
                                f"{cli.tail(fres['log'])}")
            func = {"rc": 0, "log": fres["log"]}
        gold = _prep_golden(st, fres, a.golden_why, prep_run)
    pins["bench_split"] = bench_split(repo, candidate, pins)
    if pins["tests"]:
        under = [p for p, _ in ls_tree(repo, candidate) if match(p, pins["tests"])]
        loose = [p for p in under if not match(p, pins["protect"])]
        if loose or not under:
            print(f"[mf] ⚠ tests.paths 下{'有不受 scope.protect 保护的文件：' + ', '.join(loose[:5]) if loose else '目前没有文件'}。"
                  "复核只能改受保护的用例，新增的用例文件也必须匹配 scope.protect"
                  "（建议 protect 用目录通配，例如 tests/ops/<op>/**），否则收尾会拒绝", file=sys.stderr)
    rt = runtime_hash(repo, candidate, pins)
    size = _size(st, parent, candidate, pins)
    mx = int(t["milestone"].get("max_lines") or 0)
    if mx and size["lines"] > mx and not a.size_why:
        raise MfRefused(f"{a.id} 改动 {size['lines']} 行（不含文档/用例）> 上限 {mx}：该拆了。"
                        "确需一次提交时加 --size-why \"原因\"（会显示在卡片上）")
    wt = st.dir / "wt" / "_ms"
    ensure_worktree(repo, wt, candidate)
    reset_detached(wt, candidate, "fd")
    br = int_branch(st)
    cur = ref_sha(repo, f"refs/heads/{br}")
    if cur is None:
        update_branch(repo, br, parent)
    elif cur != parent:
        raise MfError(f"integration branch {br} is at {cur[:10]}, expected {parent[:10]} (the last milestone); moved by hand?")
    static = _static_check(st, wt, candidate, rt, prep_run)
    if static:
        reset_detached(wt, candidate, "fd")  # whatever the tool wrote stays out of the milestone
        if static["rc"] != 0:
            raise MfRefused(f"静态核对出错（commands.static_check rc={static['rc']}：工具本身出了错，不是发现了变化；变化只写在"
                            f"日志里给复核看）：修好命令或工具后再 prep。{static['log']}\n{cli.tail(static['log'])}")
    prep = {"id": a.id, "lane": lane, "attempt": attempt, "candidate": candidate, "parent": parent,
            "runtime_tree": rt, "pins": pins, "size": size, "size_why": a.size_why, "regress_why": a.regress_why,
            "verify_why": a.verify_why, "inc": inc, "cum": cum, "wt": str(wt), "bootstrap": bool(a.bootstrap),
            "func": func, "freeze_seq": (st.freeze or {}).get("seq"), "static": static, "golden": gold,
            **({"forbid": forbid} if forbid else {})}
    # 用户 12-21 (R1): who writes the card, as decided now (guard and close watch for a change)
    prep["lanes"] = ancestor_lanes(st, candidate, parent)
    prep["review"] = "self" if self_review(st, dict(m, prep=dict(prep, lane=lane), status="closing")) else "independent"
    entry = t["doc"].get("entry")
    if entry:
        p = wt / entry
        if not p.exists() and writes_docs(m):  # 用户 12-20: only the milestone whose review writes it gets the skeleton
            p.parent.mkdir(parents=True, exist_ok=True)
            tpl = (PKG_ROOT / "templates" / "ENTRY.md").read_text(encoding="utf-8")
            p.write_text(tpl.replace("{{title}}", t.get("title") or st.id), encoding="utf-8")
        if p.is_file():  # mf's generated blocks are refreshed in an entry document that exists
            _fill_entry(st, p, current=dict(m, prep=prep, status="closing"))
    stage_worktree(wt, _ignore(st))
    prep["tree"] = write_tree(wt)
    mine = tree_diff_names(repo, candidate, prep["tree"])
    if any(not is_doc(f, pins) for f in mine):  # mf itself only writes the entry document
        raise MfError(f"unexpected files in the integration worktree after prep: {mine}")
    d = ms_dir(st, a.id)
    if not (d / "card.md").exists():
        atomic_write(d / "card.md", _card_skeleton(st, m, prep))
    who = (f"A{attempt} [{lane}]" if attempt else f"[{lane}] 头部 {candidate[:10]}" if lane else
           "bootstrap" if a.bootstrap else "仅文档/用例")
    append_event(tdir, "ms.prep", f"{a.id} 收尾开始：候选 {who}", lane=lane, by="mf",
                 **{k: v for k, v in prep.items() if k != "lane"})
    st = State(tdir)
    m = st.milestones[a.id]
    print(f"{a.id} prep ok · 候选 {who} {candidate[:10]} · 父 {prev_label(st)} {parent[:10]} · 改动 {size['lines']} 行/{size['files']} 文件")
    if perf_line(st, prep):
        print(f"  {perf_line(st, prep)}")
    if gold:
        print(f"  {golden.line(gold)}；合并后的金标 {gold['out']}")
    if static:
        print(f"  静态核对：rc=0，{static['dur']:g}s{'（复用 ' + static['reused'] + ' 的结果）' if static.get('reused') else ''}，"
              f"日志 {static['log']}")
    print(role_prompts(st, m))
    if st.freeze:
        cli.auto_phase(st, "integrate", f"收尾 {a.id}")
    cli._after(tdir)


# ---------------------------------------------------------------- review


def _gate_missing(st: State, key: str) -> bool:
    """Nobody is being (or was successfully) asked about `key`: never opened, or opened and later superseded."""
    return (st.gates.get(key) or {}).get("state") not in ("pending", "approved")


def _open_gate(st: State, key: str, text: str) -> None:
    if _gate_missing(st, key):
        append_event(st.dir, "brief", text[:600], by="mf", phase=key, round=st.round, ask=True)


def relay_hint(st: State, key: str) -> str:
    """mf only records a gate; a person has to be asked. Printed wherever mf opens one."""
    return (f"mf 不会自己问用户：编排者现在就在对话里问（不要攒到后面），问完 {cli.MF} brief {st.id} --gate {key} \"<问了什么>\"；"
            f"用户答复后 {cli.MF} decide {st.id} --gate {key} \"<用户原话>\"。子 agent：把这段原样带回给编排者")


def _clear_gates(st: State, prefix: str, keep=None, why: str = "") -> None:
    """Retire pending gates that no longer apply, so they stop asking the user."""
    for key, g in list(st.gates.items()):
        if key.startswith(prefix) and key != keep and g.get("state") == "pending":
            append_event(st.dir, "gate.clear", why, by="mf", gate=key)


def cmd_review(a):
    """The closing review (user rule 11-21): it adds the missing tests and writes the card (用户 12-20: the implementer
    by a self-check list before the last milestone, one independent sub-agent at the --final one; 用户 12-21 R1: the
    implementer at a small task's --final one too, self_review); at the milestone
    planned with --final --docs it also writes the entry document (coverage table included) and kernels.md. It may
    change documents and protected tests, never code."""
    tdir = task_dir_of(a.task)
    st = State(tdir)
    m = _get(st, a.id)
    if m["status"] != "closing":
        raise MfError(f"{a.id} is not being closed (mf ms prep {st.id} {a.id} first)")
    repo, prep = _repo(st), m["prep"]
    pins, wt = prep["pins"], Path(prep["wt"])
    stage_worktree(wt, _ignore(st))
    tree = write_tree(wt)
    changed = tree_diff_names(repo, m.get("checkpoint") or prep["tree"], tree)
    split = set(pins.get("bench_split") or [])
    old, new = dict(ls_tree(repo, prep["tree"])), dict(ls_tree(repo, tree))
    benchy = [f for f in changed if match(f, pins["protect"]) and _bench_ref(f, pins)
              and (f not in split or _bench_fp(repo, old, f) != _bench_fp(repo, new, f))]
    if benchy:
        part = "；兼作 bench 的用例文件只能改用例，末尾的性能测试区域、它用到的顶层定义和模块级语句不能改" if split & set(benchy) else ""
        raise MfRefused(f"改到了 bench / 性能用例（{', '.join(benchy)}{part}）：这会改变度量，需要用户批准并重新冻结基线，"
                        "不能在收尾里做。先撤销，改为单独和用户确认")
    bad = [f for f in changed if not (is_doc(f, pins) or is_test(f, pins))]
    if bad:
        raise MfRefused(f"复核只能改 doc.paths（{', '.join(pins['doc']) or '未设置'}）里的 .md / .rst 文档，以及 tests.paths"
                        f"（{', '.join(pins['tests']) or '未设置'}）里受 scope.protect 保护的用例文件（bench 除外），"
                        f"但上次记录之后改了：{', '.join(bad[:8])}。在 {wt} 里撤销这些改动"
                        f"（git -C {wt} checkout HEAD -- <文件>，新文件直接删除）后再记录")
    # 用户 12-21 (R1): an independent review when prep chose one, or when the reviewer says so (--independent)
    data = {"id": a.id, "role": "review", "result": "done", "session": a.session, "tree": tree, "changed": changed,
            "mode": "independent" if getattr(a, "independent", False) or prep.get("review") != "self" else "self"}
    files, tkey, tsum = _oracle_change(st, m, tree)
    if files:
        if not (a.tests_why or "").strip():
            raise MfRefused(f"本里程碑改动或删除了已有的用例 / bench：{tsum}。不需要用户批准，但要说明为什么符合测试原则"
                            f"（{TEST_PRINCIPLE}）：加 --tests-why \"…\"（会写进提交信息）。若这个改动违反原则（放宽容差、"
                            "删掉仍需要的覆盖、加与已有用例重复的用例……），不要这样改，交编排者问用户")
        data.update(tests_key=tkey, tests_files=files, tests_why=a.tests_why.strip()[:600])
    d = ms_dir(st, a.id)
    card = Path(a.card).expanduser().resolve() if a.card else d / "card.md"
    if not card.is_file() or not card.read_text(encoding="utf-8").strip():
        raise MfRefused(f"卡片 {card} 不存在或为空")
    if card != (d / "card.md").resolve():
        shutil.copy2(card, d / "card.md")
    text = (d / "card.md").read_text(encoding="utf-8")
    if PLACEHOLDER in text:
        raise MfRefused(f"卡片里还有 {text.count(PLACEHOLDER)} 处 «…» 占位符没填：{d / 'card.md'}")
    entry = st.task["doc"].get("entry")
    entry_text = (wt / entry).read_text(encoding="utf-8") if entry and (wt / entry).is_file() else ""
    rule = lang_rule(st.task)
    if rule and rule[1] == "zh":  # the card goes into the pushed commit message; the entry doc is published too
        docs = [("卡片", text)] + ([("入口文档", entry_text)] if entry_text else [])
        wrong = [what for what, body in docs if cjk_share(body) < CJK_MIN]
        if wrong:
            raise MfRefused(f"规则：推送到 {rule[0]} 的文档、提交信息、PR 描述一律用中文，但{'、'.join(wrong)}"
                            "看起来不是中文（代码与标识符可以保留原文）：改成中文后再记录")
    n = len(JUDGE_RE.sub("", KERNELS_RE.sub("", ATTEMPTS_RE.sub("", text))).strip().splitlines())  # nor 判断卡 (K5)
    if n > CARD_MAX_LINES:
        print(f"[mf] ⚠ 卡片人写的部分 {n} 行 > {CARD_MAX_LINES}（不算判断卡与 mf 生成的尝试记录、路径→kernel 表）："
              "卡片要一屏读完，细节放入口文档或深度参考", file=sys.stderr)
    final = writes_docs(m)  # 用户 12-20: the design documents are written and checked at the last milestone with --docs
    for p in (doc_problems(st, entry_text) if entry_text and final else []):
        print(f"[mf] ⚠ 入口文档：{p}。按设计文档标准精简（skill myflow-review）", file=sys.stderr)
    for f in changed:  # before it: only how GitHub renders the documents changed since the last record
        if f.lower().endswith(".md") and is_doc(f, pins) and (wt / f).is_file():
            body = (wt / f).read_text(encoding="utf-8", errors="replace")
            for p in ([] if f == entry and final else render_problems(body)):
                print(f"[mf] ⚠ {f} 渲染：{p}", file=sys.stderr)
            for p in (design_problems(body) if final else []):
                print(f"[mf] ⚠ {f}：{p}。改完重新 mf ms review", file=sys.stderr)
    data.update(card=str(d / "card.md"), card_hash=file_hash(d / "card.md"))
    append_event(tdir, "ms.role", (a.summary or "")[:300], by="agent", **data)
    print(f"{a.id} 复核已记录（会话 {a.session}；改动 {len(changed)} 个文件）")
    if data.get("tests_files"):
        print(f"  已有用例 / bench 的改动已说明（写进提交信息）：{tsum}")
    st = State(tdir)
    missing = _close_blockers(st, st.milestones[a.id])
    print("  可以收尾：" + f"{cli.MF} ms close {st.id} {a.id} --next <M? | done|report|stop|await-user>" if not missing
          else "  收尾前还差：" + "；".join(missing))
    cli._after(tdir)


GEN_BLOCK = re.compile(r"(<!-- mf:(\w+) -->).*?(<!-- /mf:\2 -->)", re.S)


def _blocks_only(st: State, a, b) -> bool:
    """Trees a and b differ only inside mf's generated blocks of the entry document (mf data, not prose)."""
    entry = st.task["doc"].get("entry")
    if not (a and b and entry):
        return False
    repo = _repo(st)
    if tree_diff_names(repo, a, b) != [entry]:
        return False
    try:
        old, new = (git(["show", f"{t}:{entry}"], repo) for t in (a, b))
    except MfError:
        return False
    return GEN_BLOCK.sub(r"\1\3", old) == GEN_BLOCK.sub(r"\1\3", new)


def _close_blockers(st: State, m: dict, tree=None) -> list:
    out, d = [], ms_dir(st, m["id"])
    rv = m["roles"].get("review")
    if not rv:
        out.append("复核记录（mf ms review … --session <会话> --card …）")
    elif tree and rv.get("tree") != tree and not _blocks_only(st, rv.get("tree"), tree):
        out.append("复核记录之后 worktree 又有改动：让复核重新记录，或撤销")
    if rv and file_hash(d / "card.md") != rv.get("card_hash"):
        out.append("卡片在复核记录之后被改过：让复核重新记录")
    if review_switched(st, m) and (rv or {}).get("mode") != "independent":  # 用户 12-21 (R1): conditions changed
        out.append(f"复核方式改成了独立复核（{'；'.join(review_why(st, m))}）：派 1 个独立复核子 agent（skill myflow-review）"
                   f"写卡片，用 mf ms review {st.id} {m['id']} --independent … 记录")
    files, key, _ = _oracle_change(st, m, tree or m.get("checkpoint") or m["prep"]["tree"])
    if files and not _tests_attested(m, key):
        out.append(f"已有用例 / bench 的改动（{', '.join(files[:4])}）没有说明：复核记录时加 --tests-why")
    return out


# ---------------------------------------------------------------- close / push


def _close_golden_src(st: State, prep: dict):
    """The golden this close promotes (用户 12-18): prep's merged rows, else (tests.golden on) the current one carried
    over; checked against its record. None: nothing to record."""
    g = prep.get("golden")
    src = {"path": g["out"], "sha": g["sha"], "rows": g["rows"], "of": "prep"} if g and g.get("out") else \
        (golden.current(st) if golden.enabled(st.task) else None)
    if src:
        try:
            golden.load(src)
        except MfError as e:
            raise MfRefused(f"金标：{e}（prep 的金标坏了就 mf ms drop 后重新 prep）") from None
    return src


def _close_golden(st: State, prep: dict, src, mid: str):
    """Promote src to <task>/golden/<mid>.jsonl: the golden the next attempts and milestones are compared with."""
    if not src:
        return None
    rec = dict(golden.promote(src, st.dir / "golden" / f"{mid}.jsonl"), of=mid)
    g = prep.get("golden")
    if g and src.get("of") == "prep":
        rec.update({k: g.get(k) for k in ("same", "changed", "n_changed", "n_suspicious", "why_ok", "n_new", "against")
                    if g.get(k) is not None})
    else:
        rec.update(changed=[], n_changed=0, carried=src.get("of"))
    return rec


def cmd_close(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    m = _get(st, a.id)
    if m["status"] != "closing":
        raise MfError(f"{a.id} is {m['status']}: mf ms prep {st.id} {a.id} first")
    rule = lang_rule(st.task)
    wrong = [k for k in ("git", "doc") if rule and (st.task[k].get("lang") or "") != rule[1]]
    if wrong:
        raise MfRefused(f"规则：推送到 {rule[0]} 的文档、提交信息、PR 描述一律用{LANG_ZH.get(rule[1], rule[1])}："
                        f"先 mf set {st.id} " + " ".join(f"{k}.lang={rule[1]}" for k in wrong) + "，卡片也要用该语言写")
    if st.freeze and not st.contract_ok:
        raise MfRefused("冻结后度量契约被改动：先和用户确认并 mf freeze，再重新 prep")
    prep = m["prep"]
    if prep.get("freeze_seq") != (st.freeze or {}).get("seq"):
        raise MfRefused(f"prep 之后重新冻结过：验收数字属于旧基线。mf ms drop {st.id} {a.id} 后用新编号重新计划并 prep")
    nxt = [x.strip() for item in a.next for x in item.split(",") if x.strip()]
    if not nxt:
        raise MfError("--next is required: a planned milestone id, or done|report|stop|await-user")
    for x in nxt:
        if x in MS_TERMINAL:
            if len(nxt) > 1:
                raise MfError(f"terminal next '{x}' must be the only --next")
        elif x == a.id or x not in st.milestones or st.milestones[x]["status"] != "planned":
            raise MfRefused(f"--next {x}: 必须是已计划、未开始的里程碑（mf ms plan {st.id} {x} --title ... --expect ... --basis ...），"
                            "或 done|report|stop|await-user")
    repo, pins, wt = _repo(st), prep["pins"], Path(prep["wt"])
    stage_worktree(wt, _ignore(st))
    tree = write_tree(wt)
    blockers = _close_blockers(st, m, tree)
    if blockers:
        raise MfRefused(f"{a.id} 还不能收尾：" + "；".join(blockers))
    card = (ms_dir(st, a.id) / "card.md").read_text(encoding="utf-8")
    if PLACEHOLDER in card:
        raise MfRefused("卡片里还有 «…» 占位符")
    gsrc = _close_golden_src(st, prep)  # checked before any ref moves
    entry = st.task["doc"].get("entry")
    if entry and (wt / entry).is_file() and _fill_entry(st, wt / entry, current=m, nxt=nxt):
        # mf's own blocks (roadmap, summary) show the plan as of this close, not as of prep
        stage_worktree(wt, _ignore(st))
        tree = write_tree(wt)
    rt = runtime_hash(repo, tree, pins)
    if rt != prep["runtime_tree"]:
        raise MfRefused("运行时树与验收时的候选不同（文档 / 受保护用例之外有改动）：验收结果不再适用。"
                        f"撤销这些改动，或 mf ms drop {st.id} {a.id} 后用新编号重新计划并 prep")
    parent, br = prep["parent"], int_branch(st)
    if ref_sha(repo, f"refs/heads/{br}") != parent:
        raise MfError(f"integration branch {br} moved since prep (expected {parent[:10]})")
    tag = tag_name(st, a.id)
    if ref_sha(repo, f"refs/tags/{tag}"):
        raise MfError(f"tag {tag} already exists in {repo}; delete it or use another milestone id")
    msg = commit_message(st, m, nxt)
    cfg = _sign_cfg(st)
    commit = commit_tree(wt, tree, parent, msg, cfg)  # an unreferenced object until the branch moves
    res = _correctness_at(st, commit, "close")
    if res["rc"] != 0:
        raise MfRefused(f"最终提交上的功能用例未通过（rc={res['rc']}）：{res['log']}\n{cli.tail(res['log'])}")
    files, key, summary = _oracle_change(st, m, tree)
    d = ms_dir(st, a.id)
    make_tag(wt, tag, commit, msg.splitlines()[0], cfg)  # tag first: a failure here leaves nothing to undo
    try:
        update_branch(repo, br, commit, parent)
    except MfError:
        delete_tag(repo, tag)
        raise
    try:
        atomic_write(d / "commit-msg.txt", msg)
        gold = _close_golden(st, prep, gsrc, a.id)
        if files:
            rec = _tests_attested(m, key)
            append_event(tdir, "oracle.accept", f"{a.id}：{summary}", by="mf", id=a.id, gate=key, paths=files,
                         approved_by=f"{rec.get('role')}:{rec.get('session')}", tests_why=rec.get("tests_why"),
                         blobs={p: b for p, b in ls_tree(repo, tree) if p in files}, commit=commit)
        append_event(tdir, "ms.close", f"{a.id} {m.get('title', '')}", by="mf", id=a.id, commit=commit, tag=tag,
                     parent=parent, runtime_tree=rt, tree=tree, next=nxt, why=a.why, correctness_log=res["log"],
                     msg=str(d / "commit-msg.txt"), oracle=files, **({"golden": gold} if gold else {}))
    except Exception:
        update_branch(repo, br, parent, commit)
        delete_tag(repo, tag)
        raise
    print(f"✅ {a.id} 已收尾：{commit[:10]}（分支 {br}，tag {tag}）")
    if gold:
        print(f"  金标升级为 {gold['path']}（{gold['rows']} 行"
              + (f"，沿用 {gold['carried']} 的）" if gold.get("carried") else f"，数值有变化 {gold['n_changed']} 行）"))
    st = State(tdir)
    if nxt[0] in ("report", "done") and st.freeze:
        cli.auto_phase(st, "report", f"{a.id} 收尾：{nxt[0]}")
        st = State(tdir)
    moved = False
    if prep.get("bootstrap") and st.bootstrap and not st.freeze:
        bwt = Path(st.bootstrap["wt"])
        if git(["rev-parse", "HEAD"], bwt) == prep["candidate"] and not uncommitted_files(bwt):
            git(["reset", "-q", "--hard", commit], bwt)  # nobody started the next milestone yet: catch up
        else:  # pipelining: the next milestone already started there during the review; never throw that away
            moved = True
            print(f"  bootstrap worktree 里下一个里程碑已经开工：不重置；它 prep 时 mf 会自动合并 {a.id} 的收尾提交（只多了文档 / 用例）")
    print(push_pending(st, strict=False))  # the milestone is closed: a push problem is reported, not an error
    if prep.get("bootstrap") and not st.freeze:
        print(f"next: 继续在 bootstrap worktree（{'下一个里程碑已在进行' if moved else f'已对齐到 {a.id}'}）做下一个功能里程碑"
              f"（mf ms prep {st.id} M? --bootstrap），或 {cli.MF} freeze {st.id}（默认以最新的里程碑为冻结基线）")
    cli._after(tdir)


def spec_push_key(st: State):
    """The push gate that approving the requirements also approves (user rule 11-22: one question, not two).
    None when there is no valid target yet, or the user wants to be asked at every push."""
    url = (st.task["git"].get("url") or "").strip()
    if (not url or (st.task["git"].get("push") or "first-ask") != "first-ask" or url.startswith("-")
            or any(ch.isspace() for ch in url) or not valid_branch(remote_branch(st))):
        return None
    return push_gate_key(st)


def push_gate_key(st: State, mid=None) -> str:
    key = "push:" + sha16(f"{st.task['git'].get('url', '').strip()}|{remote_branch(st)}")[:8]
    return f"{key}@{mid}" if mid else key


def push_pending(st: State, strict: bool = True) -> str:
    url = (st.task["git"].get("url") or "").strip()
    if not url:
        return f"未配置 git.url：里程碑只在本地提交 + tag（mf set {st.id} git.url=<你的 fork> 后 mf ms push {st.id}）"
    br, mode = remote_branch(st), st.task["git"].get("push") or "first-ask"
    bad = (f"git.url={url!r} is not a repository URL" if url.startswith("-") or any(ch.isspace() for ch in url)
           else None if valid_branch(br) else f"git.branch={br!r} is not a valid branch name")
    if bad:
        if strict:
            raise MfError(bad)
        return f"✖ 没有推送：{bad}（修正后 mf ms push {st.id}）"
    if st.freeze and not st.contract_ok:
        raise MfRefused("冻结后度量契约被改动：先和用户确认并 mf freeze，再推送")
    pending = [m for m in st.closed_ms if not m.get("pushed")]
    if not pending:
        return "已完成的里程碑都已推送"
    ids = [m["id"] for m in pending]
    key = push_gate_key(st, ids[-1] if mode == "ask" else None)
    if mode != "auto" and (st.gates.get(key) or {}).get("state") != "approved":
        if _gate_missing(st, key):
            # another target or batch: the old question no longer applies and must stop asking the user
            _clear_gates(st, "push:", keep=key, why="推送目标或批次变了：旧的推送确认作废")
            append_event(st.dir, "ms.pushgate", f"推送目标 {url} · {br}", by="mf", key=key, url=url, branch=br, ids=ids)
            later = "之后每次推送都会再问" if mode == "ask" else "之后推到同一目标不再询问；目标变了会重新问"
            append_event(st.dir, "brief", f"请确认推送目标：{url} 分支 {br}（含 tag {', '.join(tag_name(st, i) for i in ids)}）。{later}。",
                         by="mf", phase=key, round=st.round, ask=True)
        return (f"⏸ 需要用户确认推送目标【{key}】：{url} · 分支 {br}。{relay_hint(st, key)}；批准后 {cli.MF} ms push {st.id}")
    why = asks.refusal(st, "推送")
    if why:  # 用户 12-21 (A1): mf ms push refuses; mf ms close keeps the milestone and leaves the push
        if strict:
            raise MfRefused(why)
        return f"⏸ 没有推送：{why}；确认后 {cli.MF} ms push {st.id}"
    repo, last = _repo(st), st.last_ms_commit
    local = ref_sha(repo, f"refs/heads/{int_branch(st)}")
    tags = [m["close"]["tag"] for m in st.closed_ms]
    leases = []
    if local != last:
        ok, out = False, f"集成分支 {int_branch(st)} 不在最后一个里程碑 {last[:10]} 上（现在 {str(local)[:10]}）：被移动过，拒绝推送"
    else:
        try:
            remote = remote_head(repo, url, br)
            leases, why = _replace_leases(st, repo, url, br, remote, last, tags)
            if why:
                ok, out = False, why
            elif leases:  # overwriting revoked milestones on the remote: always the user's call
                rkey = "push-replace:" + sha16(f"{url}|{br}|{last}|" + ",".join(f"{r}={o}" for r, o in leases))[:8]
                if (st.gates.get(rkey) or {}).get("state") != "approved":
                    gone = ", ".join(f"{r.split('/', 2)[-1]}（{o[:10]}）" for r, o in leases)
                    _open_gate(st, rkey, f"请确认覆盖远端：{url} 分支 {br} 上已撤销的内容（{gone}）将被新的 {', '.join(ids)} "
                                         f"（{last[:10]}）替换，旧提交从该分支消失；只在远端仍是这些对象时才会覆盖。")
                    return (f"⏸ 覆盖远端需要用户批准【{rkey}】：{gone} → {last[:10]}。{relay_hint(st, rkey)}；"
                            f"批准后 {cli.MF} ms push {st.id}")
                ok, out = push_atomic(repo, url, [f"{last}:refs/heads/{br}"] + [f"refs/tags/{x}:refs/tags/{x}" for x in tags],
                                      leases)
            else:  # publish the recorded milestone commit itself, never whatever a ref points to now
                ok, out = push_atomic(repo, url, [f"{last}:refs/heads/{br}"] + [f"refs/tags/{x}:refs/tags/{x}" for x in tags])
        except MfError as e:
            ok, out = False, str(e)
    append_event(st.dir, "ms.push", f"{'推送' if ok else '推送失败'} {', '.join(ids)} → {br}", by="mf", ok=ok, url=url,
                 branch=br, ids=ids, tags=tags, commit=last, replaced=[r for r, _ in leases] or None,
                 error=None if ok else out[-800:])
    if not ok:
        return f"✖ 推送失败（{', '.join(ids)}）：{out[-400:]}\n  修好后重试：{cli.MF} ms push {st.id}"
    _clear_gates(State(st.dir), "push", why="已推送：其余的推送确认不再需要")
    web = github_web(url)
    link = f"\n  GitHub：{web}/commits/{br} · {web}/tree/{tag_name(st, ids[-1])}" if web else ""
    return f"⬆ 已推送 {', '.join(ids)} → {url} · {br}（tag 原子推送{'；覆盖了已撤销的内容' if leases else ''}）{link}"


def _replace_leases(st: State, repo, url: str, br: str, remote, last: str, tags: list) -> tuple:
    """Remote refs this push must overwrite, as (ref, expected object) leases, or ([], why) when it may not.

    Only content mf itself pushed and later revoked can be overwritten: the branch while it holds a revoked
    milestone's pushed commit, a tag while it holds the tag object recorded when it was revoked."""
    leases = []
    if remote and remote != last and not is_ancestor(repo, remote, last):
        rv = next((r for r in reversed(st.revoked) if (r.get("push") or {}).get("commit") == remote
                   and r["push"].get("url") == url and r["push"].get("branch") == br), None)
        if not rv:
            return [], f"远端分支 {br} 有本地没有的提交（{remote[:10]}）：拒绝非快进推送，先查明是谁推的"
        leases.append((f"refs/heads/{br}", remote))
    revoked_tags = {r["tag"]: r.get("tag_obj") for r in st.revoked if r.get("push")}
    for tag in tags:
        theirs = remote_tag(repo, url, tag)
        mine = git(["rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"], repo, check=False) or None
        if theirs and theirs != mine:
            if revoked_tags.get(tag) != theirs:
                return [], f"远端 tag {tag} 指向别的对象（{theirs[:10]}），不是 mf 推送后又撤销的那个：拒绝覆盖"
            leases.append((f"refs/tags/{tag}", theirs))
    return leases, None


def cmd_push(a):
    tdir = task_dir_of(a.task)
    print(push_pending(State(tdir)))
    cli._after(tdir)


def cmd_drop(a):
    tdir = task_dir_of(a.task)
    st = State(tdir)
    m = _get(st, a.id)
    if m["status"] in ("done", "dropped", "revoked"):
        raise MfError(f"{a.id} is already {m['status']}" + ("（已收尾的用 mf ms revoke）" if m["status"] == "done" else ""))
    append_event(tdir, "ms.drop", " ".join(a.reason)[:300], by="agent", id=a.id)
    if m["status"] == "closing":
        reset_detached(Path(m["prep"]["wt"]), m["prep"]["parent"], "fd")
        p = ms_dir(st, a.id) / "card.md"
        if p.exists():
            p.rename(p.with_name(f"card.dropped-{int(time.time())}.md"))
    print(f"{a.id} dropped（编号不复用：用新编号重新计划）")
    cli._after(tdir)


def cmd_revoke(a):
    """Take back the latest closed milestone (it went the wrong way): the integration branch returns to its parent,
    its local tag goes, and the id can be planned again. A pushed copy is replaced by the next push, with the user's
    approval and only while the remote still holds exactly the revoked commit and tag (force-with-lease)."""
    tdir = task_dir_of(a.task)
    st = State(tdir)
    m = _get(st, a.id)
    if m["status"] != "done":
        raise MfError(f"{a.id} is {m['status']}: only a closed milestone can be revoked (while closing: mf ms drop)")
    if st.last_ms["id"] != a.id:
        raise MfRefused(f"只能撤销最近收尾的里程碑（现在是 {st.last_ms['id']}）：后面的里程碑建在它上面，先撤销后面的")
    if st.open_ms:
        raise MfRefused(f"{st.open_ms['id']} 正在收尾：先收尾或 mf ms drop")
    why = asks.refusal(st, f"撤销 {a.id}（集成分支回退、删 tag）")
    if why:  # 用户 12-21 (A1)
        raise MfRefused(why)
    close = m["close"]
    if st.freeze and st.freeze["t"] > close["t"]:
        raise MfRefused("冻结基线是在这个里程碑之后建立的：撤销会让基线和验收值失效。先和用户确认，再撤销并重新冻结")
    repo, br = _repo(st), int_branch(st)
    if ref_sha(repo, f"refs/heads/{br}") != close["commit"]:
        raise MfError(f"integration branch {br} is not at {a.id} ({close['commit'][:10]}): moved outside mf")
    bwt = Path(st.bootstrap["wt"]) if st.bootstrap and m["prep"].get("bootstrap") and not st.freeze else None
    if bwt and (bwt / ".git").exists():
        dirty = [f for f in uncommitted_files(bwt) if not match(f, _ignore(st))]
        if dirty and not a.discard:
            raise MfRefused(f"bootstrap worktree 有未提交的改动（{', '.join(dirty[:5])}）：撤销会把它重置到 {close['parent'][:10]}。"
                            "先提交或保存，确认可以丢弃时加 --discard")
    tag = close["tag"]
    tag_obj = git(["rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"], repo, check=False) or None
    update_branch(repo, br, close["parent"], close["commit"])
    try:
        append_event(tdir, "ms.revoke", a.why, by="agent", id=a.id, commit=close["commit"], parent=close["parent"],
                     tag=tag, tag_obj=tag_obj)
    except Exception:
        update_branch(repo, br, close["commit"], close["parent"])
        raise
    delete_tag(repo, tag)  # the tag name is reused when the id closes again
    if bwt and (bwt / ".git").exists():
        git(["reset", "-q", "--hard", close["parent"]], bwt)
    d = ms_dir(st, a.id)
    old = [p for p in d.iterdir() if p.is_file()]
    if old:  # a new card must start from scratch, not from the revoked one
        arch = d / f"revoked-{int(time.time())}"
        arch.mkdir()
        for p in old:
            p.rename(arch / p.name)
    pushed = m.get("pushed")
    print(f"↩ {a.id} 已撤销：集成分支回到 {close['parent'][:10]}，本地 tag {tag} 已删除"
          + ("，bootstrap worktree 已重置" if bwt else "") + f"；旧卡片等归档在 {d.name}/revoked-*")
    print(f"  重新计划同一编号：{cli.MF} ms plan {st.id} {a.id} --type {m.get('type')} --title ...")
    if pushed:
        print(f"  远端仍是旧的 {a.id}（{close['commit'][:10]}）：新的 {a.id} 收尾后推送会要求你批准覆盖（仅当远端仍是这个提交和 tag）")
    cli._after(tdir)


def show_text(st: State, mid: str) -> str:
    """One milestone (`mf status <task> M3`): plan, candidate, numbers, review, and the card as committed."""
    m = _get(st, mid)
    out = [render.ms_text(st, m)]
    d = ms_dir(st, mid)
    # a closed milestone: show what was committed (and pushed), whose Next section mf generated at close
    src = d / "commit-msg.txt" if m["status"] == "done" and (d / "commit-msg.txt").is_file() else d / "card.md"
    if src.is_file():
        out.append("\n" + src.read_text(encoding="utf-8").strip())
    return "\n".join(out)


# ---------------------------------------------------------------- entry document


def _fill_entry(st: State, path: Path, current=None, nxt=None) -> bool:
    text = path.read_text(encoding="utf-8")
    new = render.fill_blocks(text, render.entry_blocks(st, current, nxt))
    if new != text:
        path.write_text(new, encoding="utf-8")
        return True
    return False
