"""What mf prints and keeps for people: the table of all cases, a comparison, where to look next, and report.md with everything so far."""
import time, unicodedata

from .method import ENOUGH, PARTS

WORDS = ("note", "plan", "ask", "settled", "keep")  # entries that say something and take no time
WORTH = 0.03  # of a call: what removing something has to save before it is worth a larger change


def cells(rows):
    """Rows of texts as aligned lines; a Chinese character is two columns wide."""
    wide = lambda t: sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in t)
    size = [max(wide(r[k]) for r in rows) for k in range(len(rows[0]))]
    return "\n".join("  ".join((t + " " * (w - wide(t))) if k == 0 else (" " * (w - wide(t)) + t) for k, (t, w) in enumerate(zip(r, size))) for r in rows)


def table(gaps):
    """The gap of every case: {case: method.gap()}."""
    power = any("W" in g for g in gaps.values())
    rows = [["case", "受限于", "实测 us", "参考", "达成率", "线", *PARTS.values(), "读/必需", "算/必需", *(("功率 W", "GPU MHz", "HBM") if power else ())]]
    for case, g in gaps.items():
        rows.append([case, g["limit"], f"{g['call']:.0f}", f"{g['ref']:.0f}", f"{g['reached']:.0%}", f"{ENOUGH[g['limit']]:.0%}", *(f"{g['parts'][k]:.0f}" for k in PARTS),
                     f"{g['bytes']:.2f}" if g["bytes"] else "-", f"{g['flops']:.2f}" if g["flops"] else "-", *((str(g.get(k, "-")) for k in ("W", "GPU MHz", "HBM MHz")) if power else ())])
    return cells(rows)


def room(g):
    """The share of a call above the line; 0 when the case is good enough."""
    return max(0.0, 1 - g["ref"] / ENOUGH[g["limit"]] / g["call"])


def focus(gaps, n=3):
    """The cases with the most room, at most one of a kind first: the same limit and the same largest part usually have one cause."""
    order, kinds, picked = sorted(gaps, key=lambda c: -room(gaps[c])), set(), []
    for c in order:
        kind = gaps[c]["limit"], max(PARTS, key=lambda k: gaps[c]["parts"][k])
        if room(gaps[c]) and kind not in kinds:
            kinds.add(kind); picked.append(c)
    return (picked + [c for c in order if room(gaps[c]) and c not in picked])[:n]


def advice(gaps):
    """Where to look next."""
    at = focus(gaps)
    if not at:
        return "所有 case 都过线了。目标是 best 时继续找能省 3% 以上的；否则可以停。"
    out = [f"先看 {'、'.join(at)}："]
    for c in at:
        g = gaps[c]; top = sorted(PARTS, key=lambda k: -g["parts"][k])
        out.append(f"  {c}：达成率 {g['reached']:.0%}，线 {ENOUGH[g['limit']]:.0%}；最大的两项 " + "、".join(f"{PARTS[k]} {g['parts'][k]:.0f} us（{g['parts'][k] / g['call']:.0%}）" for k in top[:2]))
    if full := [c for c, g in gaps.items() if g.get("cap") and g["W"] >= 0.96 * g["cap"]]:
        out.append(f"功率到顶的 case：{'、'.join(full)}。那里省下的拍数会被降频吃掉，要少读、少算才会快。")
    return "\n".join(out + ["这些数只说明该看哪里。能省多少，要把那部分去掉再测：mf run --remove。"])


def timeline(case, res):
    """Every launch of a call: when it runs, what it reads and computes. * on a side stream."""
    out = []
    for name, rows in res.get("launches", {}).items():
        out += [f"{case} {name}", cells([["kernel", "从 us", "到", "用时", "读 MB", "GFLOP"]] + [[("* " if side else "") + (n or "?"), f"{a:.0f}", f"{z:.0f}", f"{z - a:.0f}", f"{b / 1e6:.1f}", f"{f / 1e9:.1f}"]
                                                                              for n, a, z, b, f, side in rows]), ""]
    return "\n".join(out)


def compared(case, res):
    """One case of mf run or mf ship."""
    stall = lambda x: f"；有一次调用停了 {x['worst'] / 1000:.0f} ms" if x.get("worst", 0) > 1e5 else ""  # the median does not show it
    out = [f"{case}  原版 {res['us']:.0f} us{stall(res)}"]
    for name, a in res["arms"].items():
        if a["verdict"] == "失败":
            out.append(f"  {name}：失败。{a['why']}"); continue
        word = "" if "right" not in a else ("，输出对" + ("、与原版逐位相同" if a["same"] else f"、与原版不逐位相同（{a['word']}）") if a["right"] else f"，**输出错**：{a['word']}")
        out.append(f"  {name}：{res['us'] + a['diff']:.0f} us，{a['diff']:+.0f} ±{a['sem']:.0f}（{a['diff'] / res['us']:+.1%}），{a['verdict']}，{a['blocks']} 轮{word}"
                   + stall(a) + issued(res["us"] + a["diff"], a.get("host", 0), res.get("host", 0)))
    if res["gap"]:
        out += ["  " + x for x in table({n: g for n, g in res["gap"].items()}).splitlines()]
    return "\n".join(out)


def scanned(found, letters, head=True):
    """mf scan: a row a case, a column a setting; * the best one, where it is better by more than 1 %."""
    rows = [["case      ", "现在 us", *(f"{x:>8}" for x in letters)]]
    for case, us in found.items():
        was, best = us[""], min((s for s in us if us[s]), key=us.get)
        rows.append([case, f"{was:.0f}", *("失败" if us[s] is None else f"{us[s] / was - 1:+.1%}{'*' if s == best and us[s] < 0.99 * was else ' '}" for s in list(us)[1:])])
    return "\n".join(cells(rows).splitlines()[0 if head else 1:])


def issued(us, host, was=0):
    """A word on the CPU where issuing a call takes it about as long as the GPU needs to run it; was: with the old version, to speak only of what got worse."""
    if not host or host < 0.9 * us or host < 1.05 * was:
        return ""
    return f"；**主机下发一次 {f'{was:.0f} → ' if was else ''}{host:.0f} us**，GPU 跑一次 {us:.0f} us：不用 graph、连续调用时 GPU 要等主机"


def clock(seconds):
    return f"{seconds / 3600:.1f} 小时" if seconds >= 5400 else f"{seconds / 60:.1f} 分钟" if seconds >= 90 else f"{seconds:.0f} 秒"


def history(log):
    """Every command so far, what it found, and the time between the commands (reading, thinking, writing code)."""
    out, last = [], None
    for e in log:
        if last is not None and e["began"] - last > 60:
            out.append(f"| | *（{clock(e['began'] - last)}：读代码、想、写）* | | |")
        out.append(f"| {time.strftime('%m-%d %H:%M', time.localtime(e['began']))} | {e['do']}{'：' + e['idea'].replace(chr(10), ' / ') if e.get('idea') else ''} | {e.get('found', '')} | {clock(e['ended'] - e['began']) if e['do'] not in WORDS else ''} |")
        last = e["ended"]
    return "\n".join(["| 时间 | 做了什么 | 结果 | 用时 |", "|---|---|---|---:|", *out])


def spent(log):
    log = [e for e in log if e["do"] not in WORDS]
    if not log:
        return "还没有运行过。"
    mf = sum(e["ended"] - e["began"] for e in log); whole = log[-1]["ended"] - log[0]["began"]
    by = {}
    for e in log:
        by.setdefault(e["do"], []).append(e["ended"] - e["began"])
    return (f"从开工到现在 {clock(whole)}：mf 运行 {clock(mf)}（" + "，".join(f"{k} {len(v)} 次 {clock(sum(v))}" for k, v in by.items()) + f"），其余 {clock(whole - mf)} 在读代码、想和写。")


def now(log):
    """What a reader wants first: what is being done, what waits for his decision, and what is planned."""
    at = lambda e: time.strftime("%m-%d %H:%M", time.localtime(e["began"])); last = next((e for e in reversed(log) if e["do"] in ("note", "keep")), None)
    ask = [e for e in log[max((i for i, e in enumerate(log) if e["do"] == "settled"), default=0):] if e["do"] == "ask"]; plan = next((e for e in reversed(log) if e["do"] == "plan"), None)
    full = lambda e, pad="": e["idea"].replace("\n", "  \n" + pad)  # its lines stay lines in Markdown
    return (([f"**现在**（{at(last)}）：{full(last)}", ""] if last else []) + (["**等你决定**（不回就按建议做能撤回的部分）", "", *(f"- （{at(e)}）{full(e, '  ')}" for e in ask), ""] if ask else [])
            + ([f"**打算**（{at(plan)}）：{full(plan)}", ""] if plan else []))


def moved(ship):
    """The cases that a commit has changed most."""
    d = sorted(((x["diff"] / r["us"], c) for c, r in ship.get("cases", {}).items() for x in [r["arms"]["new"]] if "diff" in x), key=lambda x: -abs(x[0]))
    return "，".join(f"{c} {x:+.1%}" for x, c in d[:3] if abs(x) >= 0.01) or "持平"


def report(task, state, log):
    """report.md: the one page to read, open beside the chat. What is new comes first."""
    ships = [e for e in reversed(log) if e["do"] == "ship" and e.get("commit")]; last = next((e for e in reversed(log) if e["do"] == "final" and "table" in e), None)
    out = [f"# {task.goal}", "", *now(log)]
    if ships:
        out += [f"## 提交（{len(ships)} 次，新的在前）", "", "| 时间 | 做了什么 | 变化最大的 |", "|---|---|---|",
                *(f"| {time.strftime('%m-%d %H:%M', time.localtime(e['ended']))} | {e['card'].splitlines()[0]} | {moved(e)} |" for e in ships), ""]
    if last:
        out += ["## 和最初的基线比", "", "```", last["table"], "```", ""]
    for e in ships:
        out += [f"### 卡片 {e['commit'][:10]}", "", "```", e["card"], "```", ""]
    if state.get("table"):
        out += ["## 差距", "", "```", table(state["table"]), "```", "", advice(state["table"]), ""]
    return "\n".join(out + ["## 过程", "", spent(log), "", history(log), ""])
