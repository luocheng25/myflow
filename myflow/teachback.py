"""`mf teachback`: the teach-back acceptance of a task's design documents (template TEACHBACK.md; user request 12-06).

prep   copies the entry document and the design documents next to it - from the integration worktree (the milestone
       being closed, else the last closed one) or --rev - into teachback/<tag>/full/, the same with every <details> fold
       of the design documents collapsed to its title (what GitHub shows unopened) into teachback/<tag>/visible/, and writes one prompt per level from the task's
       fixed questions (teachback/questions.md; a skeleton is written on first use): 1 = entry document only,
       2 = entry document + expanded layer, 3 = full text. Each prompt names the only files its reader may open.
check  reads the result files the readers wrote (L1.md, L2.md, L3.md, first line 「…；N 题：能答 a、部分 b、答不了 c」) and
       judges them: levels 1 and 2 every question answerable, level 3 at least 80 % answerable and none unanswerable,
       level 3 not fewer answerable than the last check. The result is recorded for mf status (signal 听讲).
"""

from __future__ import annotations

import difflib
import re
import shutil
from pathlib import Path

from myflow import cli, ms
from myflow.core import PKG_ROOT, MfError, MfRefused, State, append_event, atomic_write, sha16, task_dir_of
from myflow.gitops import git, match, rev_parse, uncommitted_files

TEMPLATE = PKG_ROOT / "templates" / "TEACHBACK.md"
LEVELS = {1: "只读入口文档", 2: "入口文档 + 设计文档展开层", 3: "入口文档 + 设计文档全文"}
FULL_PASS = 0.8  # level 3: share of answerable questions
DRIFT_LINES, DRIFT_SHARE = 30, 0.10  # a design document changed this much after a teach-back counts as rewritten
# the dispatch rules of templates/TEACHBACK.md, verbatim (a self-test keeps them in step with the template)
RULES = ("只读指定的文档文件；不读代码、其他文档，不搜索仓库。",
         "文档没写的写“文档没写”，不用常识补、不猜实现细节。",
         "每题 ≤6 行：判定（能答 / 部分 / 答不了）、依据章节、缺什么。")
EXTRA = {1: "最后用 ≤5 行评价入口文档设计一节的组织：读者先看到什么、后看到什么，哪里要来回跳。",
         2: "最后用 ≤8 行评价流程图：能不能按序讲出每个 kernel 做什么、在哪等、在哪 barrier；哪里看不懂、要自己补。",
         3: "另写：15 分钟讲述提纲（标出会卡住的地方）；前 10 个缺口（章节、缺什么、类别：缺为什么 / 缺实测 / 缺图或时间线 /\n"
            "  缺输入输出契约 / 术语没定义 / 前后矛盾，以及一句话建议）。"}
COUNTS = re.compile(r"(\d+)\s*(?:题|问)\D{0,4}能答\s*(\d+)\D{0,4}部分\s*(\d+)\D{0,4}答不了\s*(\d+)")
QUESTION = re.compile(r"^\s*[-*]\s*([A-Z]{1,3}\d{1,2})(?![\w])")
LEVEL_HEAD = re.compile(r"^##\s.*?第\s*([123])\s*级")
SKELETON = """# 听讲测试题目（固定：前后两次测试用同一套）

按 /opt/myflow/templates/TEACHBACK.md 出题：每级一节（标题含「第 k 级」），每题一个以编号开头的列表项（T1、K1、Q1 …）。
填好全部 «…» 再 mf teachback prep；之后不再改题，否则前后结果不可比。

## 第 1 级：只读入口文档
- T1 一次调用分哪几步、按什么分档、各档怎么做。
- T2 «核心手段（例如跨卡归约）在哪里做、有几种做法、按什么选、为什么不用朴素做法»
- T3 «给 2–3 个具体形状 / 模式 / M：各走哪条路径、依次调哪些 kernel»
- T4 «各个变体（模型、模式）怎么并进这套流程、为什么»

## 第 2 级：入口文档 + 设计文档展开层（只问“是什么、怎么做”）
- K1 一次调用的步骤与各档各步的 kernel。
- K2 任务划分（每个 kernel 的 grid、WG tile、每个 WG 几个 wave、wave 排布 a×b 与各管什么、每 CU 同时几个）。
- K3 流水线骨架（每个流水线 kernel 的序言 / 稳态 / 收尾、谁和谁重叠）。
- K4 各档瓶颈与离峰值多远。
- K5 «核心手段：在哪一步、几种做法、怎么选»

## 第 3 级：入口文档 + 设计文档全文（按自己的 kernel 出 10–14 题）
- Q1 一次调用由哪几步组成；为什么分这几档；各档瓶颈与离峰值多远。
- Q2 «每个核心 kernel 一题：任务怎么分；某一步期间同时在做哪些事；每个 barrier / 等待保护什么；关键数字为什么是这个值»
- Q3 «数据布局：一个 lane 读到的是哪几行、哪段 K；为什么结果逐位不变（或为什么会变）»
- Q4 «同步协议：怎么知道数据到了；跨调用怎么不串数据；为什么不会死锁»
- Q5 «确定性：哪些路径各卡逐位一致、两次调用逐位一致，哪些不是、为什么»
- Q6 «移植：换一个新形状，按文档能决定哪些选择、缺什么»
"""


def tb_dir(st: State) -> Path:
    return st.dir / "teachback"


def load_questions(path: Path) -> dict:
    """{level: (section text, [question ids])} from a questions file."""
    text = path.read_text(encoding="utf-8")
    if ms.PLACEHOLDER in text:
        raise MfRefused(f"题目文件里还有 {text.count(ms.PLACEHOLDER)} 处 «…» 没填：{path}（按 {TEMPLATE} 出题）")
    out, cur = {}, None
    for ln in text.splitlines():
        m = LEVEL_HEAD.match(ln)
        if m:
            cur = int(m.group(1))
            out[cur] = []
        elif ln.startswith("## "):
            cur = None
        elif cur:
            out[cur].append(ln)
    res = {k: ("\n".join(v).strip(), [q.group(1) for q in map(QUESTION.match, v) if q]) for k, v in out.items()}
    miss = [k for k in LEVELS if not (res.get(k) or ("", []))[1]]
    if miss:
        raise MfRefused(f"{path} 缺第 {'、'.join(map(str, miss))} 级的题（每级一节，标题含「第 k 级」，题目是以 T1 / K1 / Q1 "
                        "这样的编号开头的列表项）")
    return res


def _docs(st: State, rev: str = None):
    """[(relative path, text)] of the entry document and the design documents next to it, and where they came from."""
    entry = st.task["doc"].get("entry")
    if not entry:
        raise MfError(f"doc.entry 未设置：听讲测试读入口文档和它旁边的设计文档（mf set {st.id} doc.entry=<path>）")
    if rev:
        repo = ms._repo(st)
        sha = rev_parse(repo, rev)
        folder = str(Path(entry).parent)
        names = git(["ls-tree", "--name-only", sha, "--", f"{folder}/" if folder != "." else "."], repo).splitlines()
        paths = ms.doc_paths(st)
        docs = [(p, git(["show", f"{sha}:{p}"], repo) + "\n") for p in sorted(names)
                if p.endswith(".md") and (p == entry or match(p, paths))]
        src = f"提交 {sha[:10]}"
    else:
        wt = st.dir / "wt" / "_ms"
        if not (wt / entry).is_file():
            raise MfRefused("没有集成工作区（wt/_ms）里的入口文档：先 mf ms prep，或用 --rev 指定提交")
        docs = ms.design_docs(st, wt)
        dirty = [f for f in uncommitted_files(wt) if any(f == p for p, _ in docs)]
        src = f"集成工作区 wt/_ms（HEAD {git(['rev-parse', 'HEAD'], wt)[:10]}" + ("，含未提交的文档改动）" if dirty else "）")
    if not any(p == entry for p, _ in docs):
        raise MfRefused(f"找不到入口文档 {entry}（{src}）")
    if len(docs) < 2:
        raise MfRefused(f"{Path(entry).parent}/ 里没有别的设计文档（doc.paths 里的 .md，例如 kernels.md）：第 2、3 级无从测起")
    return docs, src


def _prompt(st: State, tag: str, level: int, files: list, section: str, ids: list, out: Path) -> str:
    label = LEVELS[level]
    lines = [f"# 听讲测试 第 {level} 级（{label}）· 任务 {st.id} · {tag}", "",
             "你是设计文档的听讲测试学员：没看过代码，只凭下面的文档回答固定问题。用简体中文作答。", "", "## 只读这些文件"]
    lines += [f"- {f}" + ("（每个 `<details>` 折叠块只留标题行「▸ …」，即 GitHub 上不点开时看到的，正文已去掉：测的是展开层够不够）" if level == 2 and note else "")
              for f, note in files]
    lines += ["", "## 规则（原样）"] + [f"- {r}" for r in RULES]
    lines += ["", f"## 题目（{len(ids)} 题）", section, "", "## 输出（必须完成，这是最后一步）",
              f"写进 {out}，首行固定格式「{label}；{len(ids)} 题：能答 a、部分 b、答不了 c」，之后每题一节。{EXTRA[level]}",
              "写完再回复 ≤3 行：统计结果与最大的缺口。没写文件就结束等于没做。"]
    return "\n".join(lines) + "\n"


def prep(a) -> int:
    tdir = task_dir_of(a.task)
    st = State(tdir)
    root = tb_dir(st)
    qfile = root / "questions.md"
    if a.questions:
        src = Path(a.questions).expanduser().resolve()
        if not src.is_file():
            raise MfError(f"{src} not found")
        root.mkdir(parents=True, exist_ok=True)
        if qfile.is_file() and qfile.read_bytes() != src.read_bytes() and _checks(st):
            print(f"[mf] ⚠ 题目换了：之后的结果与 {_checks(st)[-1]['tag']} 之前的不可比（固定题目，前后两次用同一套）")
        shutil.copyfile(src, qfile)
    if not qfile.is_file():
        root.mkdir(parents=True, exist_ok=True)
        atomic_write(qfile, SKELETON)
        raise MfRefused(f"先出题：已写好骨架 {qfile}，按 {TEMPLATE} 填好 «…»（固定下来，前后两次用同一套），再 mf teachback prep")
    questions = load_questions(qfile)
    docs, src = _docs(st, a.rev)
    tag = a.tag or f"tb{1 + sum(1 for p in root.iterdir() if p.is_dir())}"
    if not re.fullmatch(r"[\w.-]{1,40}", tag):
        raise MfError(f"tag {tag!r}: letters, digits, . _ - only")
    d = root / tag
    if d.exists():
        raise MfRefused(f"{d} 已存在：换一个 --tag")
    entry = st.task["doc"]["entry"]
    for sub in ("full", "visible"):
        (d / sub).mkdir(parents=True)
    names = {}
    for rel, text in docs:
        name = Path(rel).name
        names[rel] = name
        atomic_write(d / "full" / name, text)
        atomic_write(d / "visible" / name, text if rel == entry else ms.expanded_layer(text))
    others = [n for r, n in names.items() if r != entry]
    full = [(str(d / "full" / n), False) for n in [names[entry], *others]]
    visible = [(str(d / "visible" / names[entry]), False)] + [(str(d / "visible" / n), True) for n in others]
    files = {1: full[:1], 2: visible, 3: full}
    for k in LEVELS:
        atomic_write(d / f"prompt-L{k}.md", _prompt(st, tag, k, files[k], *questions[k], d / f"L{k}.md"))
    append_event(tdir, "teachback.prep", f"听讲 {tag}：{src}", by="agent", tag=tag, source=src,
                 docs={names[r]: sha16(t) for r, t in docs}, questions=sha16(qfile.read_text(encoding="utf-8")),
                 n={f"L{k}": len(questions[k][1]) for k in LEVELS})
    print(f"听讲 {tag} 已备好：{d}（{src}；设计文档 {', '.join(others)}）")
    print(f"派 3 个没看过代码的子 agent（{cli.SUBAGENT_MODEL}），可以并行，prompt 各一句：")
    for k in LEVELS:
        print(f"  第 {k} 级（{LEVELS[k]}）：先完整读 {d / f'prompt-L{k}.md'}，照它做听讲测试（只读它列出的文档）")
    print(f"都写完后：{cli.MF} teachback check {st.id} --tag {tag}")
    cli._after(tdir)
    return 0


def _checks(st: State) -> list:
    return [x for x in st.teachbacks if x["kind"] == "teachback"]


def _counts(res: dict) -> str:
    return " · ".join(f"{r['yes']}/{r['part']}/{r['no']}" for _, r in sorted(res.items()))


def check(a) -> int:
    tdir = task_dir_of(a.task)
    st = State(tdir)
    preps = [x for x in st.teachbacks if x["kind"] == "teachback.prep"]
    tag = a.tag or (preps[-1]["tag"] if preps else None)
    prep_ev = next((x for x in reversed(preps) if x["tag"] == tag), None)
    if not prep_ev:
        raise MfError(f"没有 {tag} 的记录：先 mf teachback prep {st.id}" if tag else f"先 mf teachback prep {st.id}")
    d = tb_dir(st) / tag
    res, problems = {}, []
    for k in LEVELS:
        f, want = d / f"L{k}.md", prep_ev["n"][f"L{k}"]
        if not f.is_file():
            problems.append(f"第 {k} 级没写结果文件 {f.name}：让那个子 agent 补写（写文件是最后一步）")
            continue
        first = next((ln for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()), "")
        m = COUNTS.search(first)
        if not m:
            problems.append(f"第 {k} 级首行不是「…；N 题：能答 a、部分 b、答不了 c」：{first[:60]}")
            continue
        n, yes, part, no = map(int, m.groups())
        if n != want or yes + part + no != n:
            problems.append(f"第 {k} 级统计对不上：首行 {n} 题、{yes}+{part}+{no}，题目文件 {want} 题")
            continue
        ok = yes == n if k < 3 else (yes >= FULL_PASS * n and no == 0)
        res[f"L{k}"] = {"n": n, "yes": yes, "part": part, "no": no, "ok": ok}
    warn = []
    prev = next((x for x in reversed(_checks(st)) if x.get("tag") != tag and x.get("results", {}).get("L3")), None)
    if prev and res.get("L3") and res["L3"]["yes"] < prev["results"]["L3"]["yes"]:
        warn.append(f"第 3 级能答 {res['L3']['yes']} 题，比 {prev['tag']} 的 {prev['results']['L3']['yes']} 题少"
                    "（删减后能答的题数不能降）")
    passed = not problems and len(res) == len(LEVELS) and all(r["ok"] for r in res.values())
    title = f"听讲 {tag}：{_counts(res) or '无结果'} → {'通过' if passed else '未通过'}"
    append_event(tdir, "teachback", title, by="agent", tag=tag, results=res, ok=passed, problems=problems + warn,
                 docs=prep_ev.get("docs", {}))
    print(title)
    for k in LEVELS:
        r = res.get(f"L{k}")
        if r:
            need = "全部能答" if k < 3 else f"≥{FULL_PASS:.0%} 能答、0 答不了"
            print(f"  第 {k} 级（{LEVELS[k]}）：{r['n']} 题 能答 {r['yes']}、部分 {r['part']}、答不了 {r['no']} "
                  f"{'✓' if r['ok'] else '✗'}（要求{need}）")
    for p in problems + warn:
        print(f"  ⚠ {p}")
    if not passed:  # 用户 12-18: one rewrite, no re-test
        print("  没通过：把各级列出的缺口逐条对代码核实，交写文档的人补写一轮（按规则不重测）")
    cli._after(tdir)
    return 0 if passed else 1


def drift(st: State, rec: dict) -> list:
    """Design documents of the integration worktree changed since teach-back `rec` beyond DRIFT_LINES / DRIFT_SHARE of
    their lines: ["kernels.md 改了 N 行", ...]."""
    old = tb_dir(st) / rec["tag"] / "full"
    out = []
    for rel, text in ms.design_docs(st, st.dir / "wt" / "_ms"):
        name = Path(rel).name
        if rec.get("docs", {}).get(name) == sha16(text) or not (old / name).is_file():
            continue
        a, b = (old / name).read_text(encoding="utf-8", errors="replace").splitlines(), text.splitlines()
        changed = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in
                      difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != "equal")
        if changed >= max(DRIFT_LINES, DRIFT_SHARE * len(a)):
            out.append(f"{name} 改了 {changed} 行")
    return out


def signal(st: State, sig) -> None:
    """The 听讲 direction signal (guard.direction). 用户 12-18: the teach-back is taken once; a failed one gets one
    rewrite of the documents and no re-test, and documents changed after a pass are only information."""
    if not st.task["doc"].get("entry"):
        return
    checks = _checks(st)
    if not checks:
        if st.phase == "report":
            sig("teachback", "听讲", "warn", f"还没做听讲测试：报告前按模板测三级（mf teachback prep {st.id}）")
        return
    last = checks[-1]
    grown = drift(st, last)
    if not last.get("ok"):
        if grown:
            sig("teachback", "听讲", "ok", f"{last['tag']} 未通过，之后已补写（{'、'.join(grown)}）：按规则不重测")
        else:
            sig("teachback", "听讲", "warn", f"{last['title']}：补写一轮，不重测")
    elif grown:
        sig("teachback", "听讲", "info", f"{last['tag']} 通过后设计文档又改了（{'、'.join(grown)}）：听讲只测一次，不重测")
    else:
        sig("teachback", "听讲", "ok", f"{last['tag']} 通过（{_counts(last.get('results') or {})}）")


def add_parser(cmd_factory) -> None:
    s = cmd_factory("teachback", lambda a: prep(a) if a.action == "prep" else check(a),
                    "teach-back test of the design docs: prep (doc copies + 3 reader prompts) | check (judge + record)")
    s.add_argument("action", choices=["prep", "check"])
    s.add_argument("task")
    s.add_argument("--tag", help="name of this run (default tb<N>)")
    s.add_argument("--rev", help="prep: read the documents at this commit (default: the integration worktree wt/_ms)")
    s.add_argument("--questions", help="prep: the task's fixed questions (copied to teachback/questions.md)")
