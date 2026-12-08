"""Generated full flows in design documents (user request 12-08: a flowchart that mixes several variants' branches
cannot be read; one chart per variant repeats itself).

A section's 流水线 is one main-path chart without variant conditions, plus change packs: folds
`<details><summary>Ⓐ name · who uses it</summary>` that each hold a ```diff block. A table of the section with a 流程
column says, per variant, which packs go on top of the main path (`Qwen TP2：Ⓑ Ⓒ；DS / MTP：主路径`). `mf doc gen`
turns that table into HTML (a Markdown table cell cannot hold a chart) and writes, under each of its rows, the full
flow of every variant its 流程 cell names: the main path with those packs applied in letter order, folded, with ◀ on
the lines that differ from the main path. The main chart, the packs and the 流程 cells are the source; the flows are
generated, and design_problems reports them stale until `mf doc gen` runs again.

Pack diff lines: `  …` separates hunks; ` ` keeps a line, `-` drops one, `+` adds one (the chart line as written,
indentation included; a kept or dropped line ending in … matches any line with that prefix); `~ 「a」→「b」` replaces a
with b in every line that has it (at least one must). A hunk must match exactly one place of the chart it applies to.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

from myflow.core import atomic_write

LETTERS = "".join(chr(c) for c in range(0x24B6, 0x24D0))  # Ⓐ … Ⓩ
FLOW_COLUMN = "流程"
TITLE = "完整流程"
MARK = " ◀"
_HEADING = re.compile(r"^ {0,3}(#{2,4})[ \t]+(.*?)\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^`\s]*)")
_PIPELINE = re.compile(r"^\s*[-*+] \*\*流水线\*\*")
_PACK = re.compile(r"^<details><summary>([Ⓐ-Ⓩ])")
_RULE = re.compile(r"^~ 「(.*?)」→「(.*?)」\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_GENERATED_ROW = '<tr><td colspan="'


class GenError(ValueError):
    pass


def _cells(row: str) -> list:
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", row.strip())]
    return cells[1 if cells and not cells[0] else 0:len(cells) - (len(cells) > 1 and not cells[-1])]


def _cell_html(text: str) -> str:
    """A Markdown table cell as HTML: code spans, bold and links (what the design documents use)."""
    t = html.escape(text.strip().replace("\\|", "|"), quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', t)


def _plain(cell_html: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", cell_html)).strip()


def _sections(lines: list) -> list:
    """[(start, end, heading)] of the ## – #### sections; fences hide headings."""
    out, start, title, fence = [], 0, "", None
    for i, ln in enumerate(lines):
        if fence:
            fence = None if ln.strip().startswith(fence) else fence
            continue
        m = _FENCE.match(ln)
        if m:
            fence = m.group(1)
            continue
        h = _HEADING.match(ln)
        if h and i:
            out.append((start, i, title))
            start, title = i, h.group(2)
        elif h:
            title = h.group(2)
    return out + [(start, len(lines), title)]


def _fence_body(lines: list, i: int, end: int) -> tuple:
    """(body lines, index after the closing fence) of the fence opening at lines[i]."""
    mark = _FENCE.match(lines[i]).group(1)
    k = i + 1
    while k < end and not lines[k].strip().startswith(mark):
        k += 1
    return lines[i + 1:k], k + 1


def _main_chart(lines: list, a: int, b: int):
    i = a
    while i < b:
        m = _FENCE.match(lines[i])
        if m:
            i = _fence_body(lines, i, b)[1]
            continue
        if _PIPELINE.match(lines[i]):
            j = i + 1
            while j < b and not lines[j].strip():
                j += 1
            f = _FENCE.match(lines[j]) if j < b else None
            if f and f.group(2).lower() in ("", "text"):
                return _fence_body(lines, j, b)[0]
            return None
        i += 1
    return None


def _packs(lines: list, a: int, b: int) -> dict:
    """{letter: diff lines} of the section's change packs."""
    out, i = {}, a
    while i < b:
        m = _PACK.match(lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < b and not lines[j].startswith("</details>"):
            f = _FENCE.match(lines[j])
            if f and f.group(2).lower() == "diff":
                body, j = _fence_body(lines, j, b)
                out.setdefault(m.group(1), body)
                continue
            j += 1
        i = j + 1
    return out


def parse_pack(body: list, letter: str) -> tuple:
    """(hunks [[(op, line)]], rules [(old, new)]) of a pack's diff."""
    hunks, rules, cur = [], [], []
    for ln in body:
        if not ln.strip():
            continue
        r = _RULE.match(ln)
        if r:
            rules.append((r.group(1), r.group(2)))
            continue
        op, text = ln[0], ln[2:]
        if op not in " -+":
            raise GenError(f"{letter} 的「{ln.strip()[:24]}」：行首要是空格、-、+ 或 ~")
        if op == " " and text.strip() == "…":
            if cur:
                hunks.append(cur)
            cur = []
            continue
        cur.append((op, text.rstrip()))
    return hunks + ([cur] if cur else []), rules


def _same(pattern: str, line: str) -> bool:
    line = line.rstrip()
    return line.startswith(pattern[:-1]) if pattern.endswith("…") else line == pattern


def apply_pack(chart: list, hunks: list, rules: list, letter: str) -> list:
    for hunk in hunks:
        keys = [t for op, t in hunk if op != "+"]
        if not keys:
            raise GenError(f"{letter} 有一段只有 + 行：先写一行上下文（空格开头），说明加在哪")
        at = [i for i in range(len(chart) - len(keys) + 1)
              if all(_same(k, chart[i + j]) for j, k in enumerate(keys))]
        if len(at) != 1:
            where = "找不到" if not at else f"有 {len(at)} 处"
            raise GenError(f"{letter} 的「{keys[0].strip()[:28]}」在叠到这里的图里{where}")
        i = j = at[0]
        out = []
        for op, t in hunk:
            if op == "+":
                out.append(t)
                continue
            if op == " ":
                out.append(chart[j])
            j += 1
        chart = chart[:i] + out + chart[j:]
    for old, new in rules:
        if not any(old in ln for ln in chart):
            raise GenError(f"{letter} 的「{old[:28]}」在叠到这里的图里没有一行有")
        chart = [ln.replace(old, new) for ln in chart]
    return chart


def entries(cell: str, row_label: str) -> list:
    """[(label, letters)] of a 流程 cell: `label：Ⓐ Ⓑ` entries separated by ；, or one entry without a label."""
    out = []
    for part in [p.strip() for p in _plain(cell).split("；") if p.strip()]:
        label, spec = part.split("：", 1) if "：" in part else (row_label, part)
        letters = re.findall(f"[{LETTERS}]", spec)
        if not letters and "主路径" not in spec:
            raise GenError(f"流程格「{part[:30]}」：写「主路径」或改动包的字母（Ⓐ Ⓑ …）")
        out.append((label.strip(), sorted(set(letters), key=LETTERS.index)))
    if not out:
        raise GenError(f"「{row_label}」的流程格是空的")
    return out


def full_flow(main: list, packs: dict, letters: list) -> list:
    chart = list(main)
    for x in letters:
        if x not in packs:
            raise GenError(f"流程格用了 {x}，这一节没有这个改动包")
        chart = apply_pack(chart, *parse_pack(packs[x], x), x)
    return chart


def _flow_row(ncol: int, flows: list) -> list:
    parts = []
    for title, chart in flows:
        body = "\n".join(html.escape(ln, quote=False) for ln in chart if ln.strip())
        parts.append(f"<details><summary>{html.escape(title, quote=False)}</summary><pre>{body}</pre></details>")
    return (f'{_GENERATED_ROW}{ncol}">' + "".join(parts) + "</td></tr>").split("\n")


def _table_at(lines: list, i: int, end: int):
    """(header cells, data rows [cells as HTML], index after the table) of a table with a 流程 column at lines[i]:
    a Markdown table (converted) or an HTML table written by this module; None for any other line."""
    ln = lines[i]
    if ln.strip().startswith("|") and i + 1 < end and _TABLE_RULE.match(lines[i + 1]):
        head = _cells(ln)
        if FLOW_COLUMN not in head:
            return None
        k, rows = i + 2, []
        while k < end and lines[k].strip().startswith("|"):
            rows.append([_cell_html(c) for c in _cells(lines[k])])
            k += 1
        return [_cell_html(c) for c in head], rows, k
    if ln.strip() != "<table>":
        return None
    k = i + 1
    while k < end and lines[k].strip() != "</table>":
        k += 1
    block = lines[i + 1:k]
    head = next((re.findall(r"<th>(.*?)</th>", x) for x in block if x.startswith("<thead>")), [])
    if FLOW_COLUMN not in [_plain(h) for h in head]:
        return None
    rows = [re.findall(r"<td>(.*?)</td>", x) for x in block if x.startswith("<tr><td>")]
    return head, rows, k + 1


def generate(text: str) -> tuple:
    """(new text, problems, number of full flows): every table with a 流程 column as HTML with its rows' full flows."""
    lines = text.split("\n")
    out, problems, count = [], [], 0
    for a, b, title in _sections(lines):
        main, packs = _main_chart(lines, a, b), _packs(lines, a, b)
        i = a
        while i < b:
            if _FENCE.match(lines[i]):
                body_end = min(_fence_body(lines, i, b)[1], b)
                out += lines[i:body_end]
                i = body_end
                continue
            found = _table_at(lines, i, b)
            if not found:
                out.append(lines[i])
                i += 1
                continue
            head, rows, end = found
            try:
                if main is None:
                    raise GenError("有「流程」列，但这一节的流水线下面没有主路径图")
                col = [_plain(h) for h in head].index(FLOW_COLUMN)
                table = ["<table>", "<thead><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead>", "<tbody>"]
                for row in rows:
                    if len(row) != len(head):
                        raise GenError(f"「{_plain(row[0]) if row else ''}」这一行有 {len(row)} 格、表头 {len(head)} 格")
                    flows = []
                    for label, letters in entries(row[col], _plain(row[0])):
                        name = "主路径" + ("".join(f" + {x}" if k == 0 else f" {x}" for k, x in enumerate(letters)))
                        flows.append((f"{TITLE} · {label} · {name}", full_flow(main, packs, letters)))
                        count += 1
                    marked = [(t, [ln + (MARK if ln not in main else "") for ln in c]) for t, c in flows]
                    table += ["<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>", *_flow_row(len(head), marked)]
                table += ["</tbody>", "</table>"]
            except GenError as e:
                problems.append(f"「{title}」：{e}")
                out += lines[i:end]
                i = end
                continue
            if out and out[-1].strip():
                out.append("")
            out += table
            if end < len(lines) and lines[end].strip():
                out.append("")
            i = end
    return "\n".join(out), problems, count


def problems(text: str) -> list:
    """What design_problems reports: packs that do not apply, and full flows older than their sources."""
    new, probs, _ = generate(text)
    if probs:
        return ["完整流程生成不了：" + "；".join(probs[:3]) + (f" 等 {len(probs)} 处" if len(probs) > 3 else "")]
    if new != text:
        return ["完整流程不是最新：主路径图、改动包或「流程」列改过以后没有重新生成（运行 mf doc gen <文件>）"]
    return []


def run(a) -> int:
    bad = 0
    for p in a.paths:
        path = Path(p)
        text = path.read_text(encoding="utf-8")
        new, probs, count = generate(text)
        if probs:
            bad += 1
            for x in probs:
                print(f"[mf] ✗ {p}：{x}", file=sys.stderr)
        elif new == text:
            print(f"{p}：{count} 张完整流程，已是最新")
        elif a.check:
            bad += 1
            print(f"[mf] ✗ {p}：完整流程不是最新（运行 mf doc gen {p}）", file=sys.stderr)
        else:
            atomic_write(path, new)
            print(f"{p}：已生成 {count} 张完整流程")
    return 1 if bad else 0


def add_parser(cmd_factory) -> None:
    s = cmd_factory("doc", run, "design docs: gen writes each variant's full flow (main path + its change packs) under the "
                    "rows of every table with a 流程 column; --check only reports")
    s.add_argument("action", choices=["gen"])
    s.add_argument("paths", nargs="+", metavar="file")
    s.add_argument("--check", action="store_true", help="exit 1 if a full flow is stale or a pack does not apply")
