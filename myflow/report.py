"""What mf prints and keeps for people: the table of all cases, a comparison, where to look next; opt.md, all reports to the user, and history.md, every command."""
import re, time, unicodedata

from .method import ENOUGH, PARTS

WORDS = ("note", "plan", "ask", "tell", "idea", "settled", "result", "keep")  # entries that say something and take no time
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
        which = f"（线 {e['line']}）" if "line" in e else ""
        out.append(f"| {time.strftime('%m-%d %H:%M', time.localtime(e['began']))} | {e['do']}{which}{'：' + e['idea'].replace(chr(10), ' / ') if e.get('idea') else ''} | {e.get('found', '')} | {clock(e['ended'] - e['began']) if e['do'] not in WORDS else ''} |")
        last = e["ended"]
    return "\n".join(["| 时间 | 做了什么 | 结果 | 用时 |", "|---|---|---|---:|", *out])


def spent(log):
    log = [e for e in log if e["do"] not in WORDS]
    if not log:
        return "还没有运行过。"
    mf, end, by = 0, log[0]["began"], {}
    for a, b in sorted((e["began"], e["ended"]) for e in log):  # several run at once
        mf += max(0, b - max(a, end)); end = max(end, b)
    for e in log:
        by.setdefault(e["do"], []).append(e["ended"] - e["began"])
    whole = end - log[0]["began"]; each = sum(map(sum, by.values()))
    return (f"从开工到现在 {clock(whole)}：mf 运行 {clock(mf)}" + f"，几个同时跑，合计 {clock(each)}" * (each > 1.05 * mf) + "（" + "，".join(f"{k} {len(v)} 次 {clock(sum(v))}" for k, v in by.items()) + f"），其余 {clock(whole - mf)} 在读代码、想和写。")


def doing(task, log):
    """What every line of work is at: its last note."""
    out, open_ = [], task.lines()
    for n in open_:
        last = next((e for e in reversed(log) if e["do"] in ("note", "keep") and e.get("line", 1) == n), None); which = f"，第 {n} 条线" if len(open_) > 1 else ""
        out += [f"**现在{which}**（{at(last['began'])}）：{last['idea']}", ""] if last else []
    return out


def now(task, log):
    """For whoever goes on with the work: what is being done, and what waits for the user's decision."""
    return (doing(task, log) + (["**等用户定**", "", *(f"- {e['idea'].splitlines()[0]}" for e in waiting(log)), ""] if waiting(log) else [])
            + (["**用户提的，还没估值、没排进方向**", "", *(f"- {e['idea'].splitlines()[0]}" for e in ideas(log)), ""] if ideas(log) else []))


def ideas(log):
    """What the user has thought of since the last plan: nobody has said yet what it is worth and when its turn comes."""
    return [e for e in log[max((i for i, e in enumerate(log) if e["do"] in ("plan", "result")), default=0):] if e["do"] == "idea"]


def waiting(log):
    """The questions since the last decision."""
    return [e for e in log[max((i for i, e in enumerate(log) if e["do"] == "settled"), default=0):] if e["do"] == "ask"]


def at(t):
    return time.strftime("%m-%d %H:%M", time.localtime(t))


def moved(ship):
    """The cases that a commit has changed most."""
    d = sorted(((x["diff"] / r["us"], c) for c, r in ship.get("cases", {}).items() for x in [r["arms"]["new"]] if "diff" in x), key=lambda x: -abs(x[0]))
    return "，".join(f"{c} {x:+.1%}" for x, c in d[:3] if abs(x) >= 0.01) or "持平"


# ---- opt.md: a report has a number and never changes; new ones come last
def shown(task, cases):
    """The cases that a report shows: those the task names, else the powers of two. history.md has all."""
    return [c for c in task.show if c in cases] or [c for c in cases if (n := re.search(r"\d+$", c)) and int(n[0]) & (int(n[0]) - 1) == 0] or list(cases)


def lines(rows):
    return ["| " + " | ".join(rows[0]) + " |", "|---|" + "---:|" * (len(rows[0]) - 1), *("| " + " | ".join(r) + " |" for r in rows[1:]), ""]


def gaps(task, new, was=None):
    """Where the time goes beyond what the machine allows; was: and what has become of that."""
    us, share = "{:.0f}".format, "{:.0%}".format

    def both(old, x, f):
        return f(x) if old is None or f(old) == f(x) else f"{f(old)} → {f(x)}"
    rows = [["尺寸", "实测 us", "最快能到", "达成率（线）", *PARTS.values()]]
    for c in shown(task, new):
        g, o = new[c], (was or {}).get(c, {})
        rows.append([c, both(o.get("call"), g["call"], us), us(g["ref"]), f"{both(o.get('reached'), g['reached'], share)}（{ENOUGH[g['limit']]:.0%}）", *(both(o["parts"][k] if o else None, g["parts"][k], us) for k in PARTS)])
    return lines(rows)


def sections(task, log):
    """[(when, title, lines)] of every report."""
    out, first, ships, full = [], None, 0, lambda e: ["  \n".join(e["idea"].splitlines()[1:]), ""]  # its lines stay lines in Markdown
    for i, e in enumerate(log):
        title = e.get("idea", "").split("\n")[0]
        if e["do"] == "start" and e.get("gaps"):
            out.append((e["ended"], "差距重测" if first else "开工：差距分析", [f"能改：{'、'.join(task.scope)}。" + (f"不能做：{task.avoid}。" if task.avoid else ""), "",
                        "“最快能到”按必需的字节、FLOPs 和链路，用本机实测的上限算；括号里是好代码目前能到的线。后三列是多花的时间（us），加起来等于实测减去最快能到；小的负数是估算误差。", "",
                        *gaps(task, e["gaps"]), *("  \n".join(advice(e["gaps"]).splitlines()[:-1]), "")])); first = first or e["gaps"]
        elif e["do"] == "plan":
            out.append((e["ended"], f"优化方向：{title}", full(e)))
        elif e["do"] == "ship" and e.get("card"):
            ships += 1; body = "\n".join(x for x in e["card"].splitlines()[1:] if not re.match(r"(Co-authored|Signed-off)-by:", x)).strip()
            short = re.sub(r"^(\[[^]]*] *)+", "", title); out.append((e["ended"], f"提交 {ships}：{short}（{moved(e)}）", [f"`{e['commit'][:10]}`", "", "```", body, "```", ""]))
        elif e["do"] in ("ask", "tell", "idea", "settled", "result"):
            out.append((e["ended"], {"ask": "请你定：", "tell": "请你知道：", "idea": "你提的：", "settled": "你定了：", "result": "结论："}[e["do"]] + title, full(e)))
        elif e["do"] == "final" and e.get("results"):
            r = e["results"]; own = [c for c in r if r[c][4] is not None]; kept = [r[c][2] for c in r if r[c][4] is None]
            body = lines([["尺寸", "最初 us", "现在", "变化", "达成率"], *([c, f"{r[c][0]:.0f}", f"{r[c][1]:.0f}", f"{r[c][2]:+.1%}", f"{r[c][4]:.0%}"] for c in shown(task, own or r))])
            body += [f"两次启动的平均，共 {len(r)} 个尺寸，全部的在 history.md。" + (f"守着的其他模型 {len(kept)} 个尺寸：{min(kept):+.1%} ～ {max(kept):+.1%}。" if kept else "")
                     + next((f"仓库自己的测试：{t['found']}。" for t in log[i:] if t["do"] == "tests"), ""), ""]
            out.append((e["ended"], "结果", body + (["**差距的变化**（最初 → 现在）", "", *gaps(task, e["gaps"], first)] if e.get("gaps") else [])))
    return out


def document(task, log):
    """opt.md. Only its top changes: what is being done, what waits for the user, the list of the reports."""
    told = sections(task, log); open_ = [e["idea"].split("\n")[0] for e in waiting(log)]; number = {t: n for n, (_, t, _) in enumerate(told, 1)}
    out = [f"# {task.goal}", "", "mf 自动写：新的汇报加在最后，写过的不改，只有这一页开头会更新。每次测量的流水账在 [history.md](history.md)，不用看。", ""]
    out += doing(task, log)
    out += ["**等你定**", "", *(f"- 第 {number['请你定：' + q]} 节：{q}" for q in open_), ""] if open_ else ["**等你定**：没有", ""]
    out += ["**你提的，还没估值、没排进方向**", "", *(f"- {e['idea'].splitlines()[0]}" for e in ideas(log)), ""] if ideas(log) else []
    out += ["| 节 | 时间 | 汇报 |", "|---:|---|---|", *(f"| {n} | {at(t)} | {title} |" for n, (t, title, _) in enumerate(told, 1)), ""]
    for n, (t, title, body) in enumerate(told, 1):
        out += [f"## {n}. {title}", "", *body]
    return "\n".join(out).rstrip("\n") + "\n"


def ledger(task, state, log):
    """history.md: every command, and the tables with all cases."""
    out = [f"# 流水账：{task.goal}", "", spent(log), "", history(log), ""]
    for e in log:
        for title, text in (("差距", e.get("gaps") and table(e["gaps"])), ("和最初的基线比", e.get("table"))):
            out += [f"## {at(e['ended'])} {title}，全部尺寸", "", "```", text, "```", ""] if text else []
    return "\n".join(out)
