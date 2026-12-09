"""Full flows embedded in the task-division tables of design documents (user requests 12-08: a flowchart that mixes
several variants' branches cannot be read, one chart per variant repeats itself; then: drop the 流程 column, every
kernel embeds its flows in its table).

A section's 流水线 is one main-path chart without variant conditions, plus change packs: folds
`<details><summary>Ⓐ name · who uses it：what it changes</summary>` that each hold a ```diff block. Under every row of
the section's task-division table (a section whose rows are roles or different kernels: a 「变体 | 用在哪」 table under
the main chart) a full-width row folds the full flow of each model the row covers: the main path with its packs applied
in letter order, ◀ and the letters of the packs that changed it (◀Ⓑ) on the lines that differ from the main path,
titled `完整流程 · <model> · 主路径 + Ⓑ <name> + …`.
Those titles say which packs each model takes: `mf doc gen` rewrites the flows (and the pack names) under them. To
start a table, give it a last 流程 column (`Qwen TP2：Ⓑ Ⓒ；DS / MTP：主路径`, or `主路径` alone): mf doc gen turns it
into HTML (a Markdown table cell cannot hold a chart) without that column. design_problems reports flows that cannot be
generated or are stale, and 流水线 items whose section embeds no flows.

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
MAIN = "主路径"
MARK = " ◀"
_HEADING = re.compile(r"^ {0,3}(#{2,4})[ \t]+(.*?)\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^`\s]*)")
_PIPELINE = re.compile(r"^\s*[-*+] \*\*流水线\*\*")
_PACK = re.compile(r"^<details><summary>([Ⓐ-Ⓩ])(.*?)</summary>")
_RULE = re.compile(r"^~ 「(.*?)」→「(.*?)」\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_FLOW_ROW = '<tr><td colspan="'
HOW = f"表格最后临时加一列「{FLOW_COLUMN}」写各模型叠哪些改动包（只有一种流程写「{MAIN}」），再运行 mf doc gen <文件>"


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


def _main_fence(lines: list, a: int, b: int):
    """(body lines, index after the fence) of the section's main-path chart: the first text fence after 流水线."""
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
                return _fence_body(lines, j, b)
            return None
        i += 1
    return None


def _main_chart(lines: list, a: int, b: int):
    found = _main_fence(lines, a, b)
    return found[0] if found else None


def no_symbol_line(text: str) -> list:
    """Sections whose main-path chart is followed neither by a 「记号：」 line (the chart's 5-6 commonest symbols, so that a
    reader need not go back to the legend; user 12-09) nor by the legend itself."""
    lines, out = text.splitlines(), []
    for a, b, title in _sections(lines):
        found = _main_fence(lines, a, b)
        if not found:
            continue
        j = found[1]
        while j < b and not lines[j].strip():
            j += 1
        if j >= b or not re.match(r"^\s*(?:[-*]\s+)?(?:记号：|图例(?!见))", lines[j]):  # or the full legend itself
            out.append(title)
    return out


def _packs(lines: list, a: int, b: int) -> dict:
    """{letter: (name, diff lines)} of the section's change packs; the name is the title up to its first ·."""
    out, i = {}, a
    while i < b:
        m = _PACK.match(lines[i])
        if not m:
            i += 1
            continue
        name = re.split(r"\s*·\s*", _plain(m.group(2)), maxsplit=1)[0].strip().replace(" + ", "＋")
        j = i + 1
        while j < b and not lines[j].startswith("</details>"):
            f = _FENCE.match(lines[j])
            if f and f.group(2).lower() == "diff":
                body, j = _fence_body(lines, j, b)
                out.setdefault(m.group(1), (name, body))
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
    return [ln for ln, _ in _apply([(ln, "") for ln in chart], hunks, rules, letter)]


def _apply(chart: list, hunks: list, rules: list, letter: str) -> list:
    """apply_pack on [(line, letters of the packs that changed it)]: + lines get the letter, so do lines a ~ rule hits."""
    for hunk in hunks:
        keys = [t for op, t in hunk if op != "+"]
        if not keys:
            raise GenError(f"{letter} 有一段只有 + 行：先写一行上下文（空格开头），说明加在哪")
        at = [i for i in range(len(chart) - len(keys) + 1)
              if all(_same(k, chart[i + j][0]) for j, k in enumerate(keys))]
        if len(at) != 1:
            where = "找不到" if not at else f"有 {len(at)} 处"
            raise GenError(f"{letter} 的「{keys[0].strip()[:28]}」在叠到这里的图里{where}")
        i = j = at[0]
        out = []
        for op, t in hunk:
            if op == "+":
                out.append((t, letter))
                continue
            if op == " ":
                out.append(chart[j])
            j += 1
        chart = chart[:i] + out + chart[j:]
    for old, new in rules:
        if not any(old in ln for ln, _ in chart):
            raise GenError(f"{letter} 的「{old[:28]}」在叠到这里的图里没有一行有")
        chart = [(ln.replace(old, new), by + letter if old in ln and letter not in by else by) for ln, by in chart]
    return chart


def entries(cell: str, row_label: str) -> list:
    """[(label, letters)] of a 流程 cell: `label：Ⓐ Ⓑ` entries separated by ；, or one entry without a label."""
    out = []
    for part in [p.strip() for p in _plain(cell).split("；") if p.strip()]:
        label, spec = part.split("：", 1) if "：" in part else (row_label, part)
        letters = re.findall(f"[{LETTERS}]", spec)
        if not letters and MAIN not in spec:
            raise GenError(f"流程格「{part[:30]}」：写「{MAIN}」或改动包的字母（Ⓐ Ⓑ …）")
        out.append((label.strip(), sorted(set(letters), key=LETTERS.index)))
    if not out:
        raise GenError(f"「{row_label}」的流程格是空的")
    return out


def _title_entry(summary: str, row_label: str) -> tuple:
    """(label, letters) of a generated fold's title `完整流程 · <label> · 主路径 + Ⓑ <name> + …` (or `+ Ⓑ Ⓒ`)."""
    s = _plain(summary)
    k = s.rfind(f" · {MAIN}")
    if not s.startswith(f"{TITLE} · ") or k < 0:
        raise GenError(f"「{row_label}」下面的折叠标题「{s[:30]}」要写成「{TITLE} · 模型 · {MAIN} + Ⓑ …」")
    letters = []
    for part in [p.strip() for p in s[k + 3:].split(" + ")[1:]]:
        if re.fullmatch(f"[{LETTERS}](?:\\s+[{LETTERS}])*", part):
            letters += part.split()
        elif part and part[0] in LETTERS:
            letters.append(part[0])
        else:
            raise GenError(f"「{row_label}」的折叠标题「{s[:30]}」：{MAIN}后面写「 + Ⓑ 名字」")
    return s[len(TITLE) + 3:k].strip() or row_label, sorted(set(letters), key=LETTERS.index)


def full_flow(main: list, packs: dict, letters: list, label: str = "") -> list:
    return [ln for ln, _ in traced_flow(main, packs, letters, label)]


def traced_flow(main: list, packs: dict, letters: list, label: str = "") -> list:
    """The full flow as [(line, letters of the packs that changed it)]: the main path with the packs applied in order."""
    chart = [(ln, "") for ln in main]
    for x in letters:
        if x not in packs:
            raise GenError(f"「{label}」用了 {x}，这一节没有这个改动包")
        chart = _apply(chart, *parse_pack(packs[x][1], x), x)
    return chart


def marked(main: list, traced: list) -> list:
    """Flow lines with ◀ and the packs' letters (◀Ⓑ) on the lines that differ from the main path (user 12-09)."""
    return [ln + (MARK + by if ln not in main else "") for ln, by in traced]


def _md_table(lines: list, i: int, end: int):
    """(header cells, [(row cells, None)], index after) of a Markdown table with a 流程 column at lines[i] (HTML)."""
    if not (lines[i].strip().startswith("|") and i + 1 < end and _TABLE_RULE.match(lines[i + 1])):
        return None
    head = _cells(lines[i])
    if FLOW_COLUMN not in head:
        return None
    k, rows = i + 2, []
    while k < end and lines[k].strip().startswith("|"):
        rows.append(([_cell_html(c) for c in _cells(lines[k])], None))
        k += 1
    return [_cell_html(c) for c in head], rows, k


def _html_table(lines: list, i: int, end: int):
    """(header cells, [(row cells, titles of the folds under the row)], index after) of an HTML table written by this
    module (rows followed by flow rows, or a 流程 column left by an older version) at lines[i]."""
    if lines[i].strip() != "<table>":
        return None
    k = i + 1
    while k < end and lines[k].strip() != "</table>":
        k += 1
    block = lines[i + 1:k]
    head = next((re.findall(r"<th>(.*?)</th>", x) for x in block if x.startswith("<thead>")), [])
    rows, flow = [], None
    for x in block:
        if flow is None and x.startswith("<tr><td>"):
            rows.append((re.findall(r"<td>(.*?)</td>", x), []))
            continue
        if flow is None and not x.startswith(_FLOW_ROW):
            continue
        flow = (flow or []) + [x]
        if x.rstrip().endswith("</td></tr>"):
            if rows:
                rows[-1][1].extend(re.findall(r"<summary>(.*?)</summary>", "\n".join(flow)))
            flow = None
    if FLOW_COLUMN not in [_plain(h) for h in head] and not any(t for _, t in rows):
        return None
    return head, rows, k + 1


def _flow_row(ncol: int, flows: list) -> list:
    parts = []
    for title, chart in flows:
        body = "\n".join(html.escape(ln, quote=False) for ln in chart if ln.strip())
        parts.append(f"<details><summary>{html.escape(title, quote=False)}</summary><pre>{body}</pre></details>")
    return (f'{_FLOW_ROW}{ncol}">' + "".join(parts) + "</td></tr>").split("\n")


def _flow_table(head: list, rows: list, main: list, packs: dict) -> tuple:
    """(HTML lines, number of flows): the table without a 流程 column, each row followed by its models' full flows
    (which packs: the row's 流程 cell if the table still has the column, else the titles of the folds under it)."""
    plain = [_plain(h) for h in head]
    col = plain.index(FLOW_COLUMN) if FLOW_COLUMN in plain else None
    keep = [h for k, h in enumerate(head) if k != col]
    out = ["<table>", "<thead><tr>" + "".join(f"<th>{h}</th>" for h in keep) + "</tr></thead>", "<tbody>"]
    count = 0
    for cells, titles in rows:
        name = _plain(cells[0]) if cells else ""
        if len(cells) != len(head):
            raise GenError(f"「{name}」这一行有 {len(cells)} 格、表头 {len(head)} 格")
        if col is not None:
            todo = entries(cells[col], name)
        elif titles:
            todo = [_title_entry(t, name) for t in titles]
        else:
            raise GenError(f"「{name}」下面没有完整流程：{HOW}")
        flows = []
        for label, letters in todo:
            traced = traced_flow(main, packs, letters, label)
            title = f"{TITLE} · {label} · {MAIN}" + "".join(f" + {x} {packs[x][0]}".rstrip() for x in letters)
            flows.append((title, marked(main, traced)))
        count += len(flows)
        out += ["<tr>" + "".join(f"<td>{c}</td>" for k, c in enumerate(cells) if k != col) + "</tr>",
                *_flow_row(len(keep), flows)]
    return out + ["</tbody>", "</table>"], count


def generate(text: str) -> tuple:
    """(new text, problems, number of full flows, sections with a 流水线 but no embedded flows)."""
    lines = text.split("\n")
    out, problems, count, bare = [], [], 0, []
    for a, b, title in _sections(lines):
        main, packs = _main_chart(lines, a, b), _packs(lines, a, b)
        pipeline, tables, i = False, 0, a
        while i < b:
            if _FENCE.match(lines[i]):
                body_end = min(_fence_body(lines, i, b)[1], b)
                out += lines[i:body_end]
                i = body_end
                continue
            pipeline = pipeline or bool(_PIPELINE.match(lines[i]))
            found = _md_table(lines, i, b) or _html_table(lines, i, b)
            if not found:
                out.append(lines[i])
                i += 1
                continue
            head, rows, end = found
            tables += 1
            try:
                if main is None:
                    raise GenError("有完整流程，但这一节的流水线下面没有主路径图")
                table, n = _flow_table(head, rows, main, packs)
            except GenError as e:
                problems.append(f"「{title}」：{e}")
                out += lines[i:end]
                i = end
                continue
            count += n
            if out and out[-1].strip():
                out.append("")
            out += table
            if end < len(lines) and lines[end].strip():
                out.append("")
            i = end
        if pipeline and not tables:
            bare.append(title)
    return "\n".join(out), problems, count, bare


def terse_packs(text: str) -> list:
    """Change packs whose title only names them (no 「：what it changes」 after the users): unopened, a fold shows only its
    title, so the expanded layer (and GitHub) cannot tell what the variant does (mega-tp-a8w4-trim teach-back tb1)."""
    out = []
    for ln in text.splitlines():
        m = _PACK.match(ln)
        if m:
            parts = re.split(r"\s*·\s*", _plain(m.group(2)), maxsplit=1)
            if len(parts) < 2 or "：" not in parts[1]:
                out.append(m.group(1) + " " + parts[0].strip())
    return out


def problems(text: str) -> list:
    """What design_problems reports: flows that cannot be generated or are stale, kernels that embed none, change packs
    whose title does not say what they change, and main-path charts without a 记号 line under them."""
    new, probs, _, bare = generate(text)
    out = []
    nosym = no_symbol_line(text)
    if nosym:
        out.append("主路径图下面没有「记号：」行：" + "、".join(f"「{x}」" for x in nosym[:4])
                   + (f" 等 {len(nosym)} 节" if len(nosym) > 4 else "") + "（列这张图最常用的 5–6 个记号，读者不用回头查图例）")
    terse = terse_packs(text)
    if terse:
        out.append("改动包标题没写改了什么：" + "、".join(f"「{t}」" for t in terse[:4])
                   + (f" 等 {len(terse)} 个" if len(terse) > 4 else "")
                   + "（写成「Ⓐ 名字 · 谁用：改哪段、怎么改」：不点开时只看得到标题）")
    if probs:
        out.append("完整流程生成不了：" + "；".join(probs[:3]) + (f" 等 {len(probs)} 处" if len(probs) > 3 else ""))
    elif new != text:
        out.append("完整流程不是最新：主路径图、改动包或完整流程的标题改过以后没有重新生成（运行 mf doc gen <文件>）")
    if bare:
        out.append("流程没有嵌进表格：" + "、".join(f"「{t}」" for t in bare[:4]) + (f" 等 {len(bare)} 节" if len(bare) > 4 else "")
                   + f"（每个变体行下面嵌入它的完整流程：{HOW}）")
    return out


def run(a) -> int:
    bad = 0
    for p in a.paths:
        path = Path(p)
        text = path.read_text(encoding="utf-8")
        new, probs, count, bare = generate(text)
        for t in bare:
            print(f"[mf] ⚠ {p}：「{t}」的流程没有嵌进表格（{HOW}）", file=sys.stderr)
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
        bad += bool(a.check and bare and not probs)
    return 1 if bad else 0


def add_parser(cmd_factory) -> None:
    s = cmd_factory("doc", run, "design docs: gen writes each variant's full flow (main path + its change packs) under its "
                    "row of the task-division table; --check only reports")
    s.add_argument("action", choices=["gen"])
    s.add_argument("paths", nargs="+", metavar="file")
    s.add_argument("--check", action="store_true",
                   help="exit 1 if a full flow is stale, a pack does not apply or a kernel embeds no flows")
