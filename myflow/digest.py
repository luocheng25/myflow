"""`mf digest` (用户 12-20): what happened since the user last heard from the task, in at most 5 lines: the lanes'
best self-test, new approach cards, implementation rules broken, resource warnings (用户 12-21, B5), regressions
(attempts and acceptance measurements), milestone prep / close, and the questions waiting for the user.
`mf brief --digest` records it as a report; `mf watch --digest-h` pushes it to the webhook every few hours (not again
when nothing changed).

Since when: the later of the orchestrator's last report (task-level mf brief) and the last digest mf watch pushed.
"""

from __future__ import annotations

import json
import time

from myflow.core import PASS, TOUCHES, State, home

MAX_LINES = 5
LINE_CHARS = 200


def state_path():
    return home() / "digest_state.json"


def load_state() -> dict:
    try:
        d = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def since(st: State, pushed=None) -> float:
    """The cut-off: the last report to the user (mf brief without --lane), or the last digest mf watch pushed."""
    if pushed is None:
        pushed = (load_state().get(st.id) or {}).get("t")
    return max(st.last_report_t or 0, pushed or 0) or st.created_t


def _fx(v) -> str:
    return f"{v:.3f}×" if isinstance(v, (int, float)) else "—"


def _cut(s: str, n: int = LINE_CHARS) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def _self_tests(st: State, t0: float) -> list:
    out = []
    for ln in st.lanes.values():
        if ln.get("probe"):
            continue
        ok = [a for a in ln["attempts"] if a.get("kind", "full") == "full" and a.get("status") == PASS and a.get("speedup")]
        now = max(ok, key=lambda a: a["speedup"], default=None)
        before = max((a for a in ok if a["t"] <= t0), key=lambda a: a["speedup"], default=None)
        if now and (not before or now.get("n") != before.get("n")):
            out.append(f"{ln['name']} {_fx(before and before['speedup'])}→{_fx(now['speedup'])}（A{now.get('n')}）")
    return out


def _cards(st: State, t0: float) -> list:
    out = []
    for ln in st.lanes.values():
        for c in ln.get("approaches") or []:
            if c["t"] > t0:
                g = (st.gates.get(f"approach:{ln['name']}") or {}).get("state")
                if c.get("touches") is not None:  # 用户 12-21 (B1): the categories it touches, gated or only notified
                    names = "、".join(TOUCHES.get(x, x) for x in c["touches"])
                    wait = f"（触及{names}，等你点头）" if c.get("gated") and g == "pending" and c is ln.get("approach") \
                        else f"（触及{names}）" if names else ""
                else:
                    wait = "（新 kernel，等你点头）" if c.get("new_kernel") and g == "pending" and c is ln.get("approach") \
                        else "（新 kernel）" if c.get("new_kernel") else ""
                out.append(f"{ln['name']} #{c.get('n')}「{c.get('title', '')[:50]}」{wait}")
    return out


def _forbidden(st: State, t0: float) -> list:
    return [f"A{a.get('n')} [{a.get('lane')}] {(a.get('problems') or [''])[0].split('：', 1)[-1][:60]}"
            for a in st.attempts if a.get("status") == "forbidden" and a["t"] > t0]


def _resources(st: State, t0: float) -> list:
    """用户 12-21 (B5): attempts whose resource check (commands.resources) got worse than the lane's start."""
    return [f"A{a.get('n')} [{a.get('lane')}] " + "；".join(a["resources"]["alerts"][:3])
            + ("…" if len(a["resources"]["alerts"]) > 3 else "")
            for a in st.attempts if a["t"] > t0 and (a.get("resources") or {}).get("alerts")]


def _regressions(st: State, t0: float) -> list:
    out = []
    for v in st.verifies:
        if v["t"] > t0 and v.get("regressed"):
            what = f"对 {v.get('against_ms') or str(v.get('against'))[:9]}" if v.get("against") else "对冻结基线"
            who = f"A{v['attempt']}" if v.get("attempt") is not None else "头部"
            out.append(f"V{v.get('n')} [{v.get('lane')}] {who} {what} {len(v['regressed'])} 个 case 变慢："
                       + "、".join(v["regressed"][:3]))
    for a in st.attempts:
        if a["t"] > t0 and a.get("slower") and not (st.lanes.get(a.get("lane")) or {}).get("probe"):
            out.append(f"A{a.get('n')} [{a.get('lane')}] 自测比{a.get('slower_ref') or '起点'}慢："
                       + "、".join(a["slower"][:3]) + ("…" if len(a["slower"]) > 3 else ""))
    return out


def _milestones(st: State, t0: float) -> list:
    out = []
    for m in st.milestones.values():
        prep, close = m.get("prep") or {}, m.get("close") or {}
        if prep.get("t", 0) > t0:
            inc, cum = prep.get("inc") or {}, prep.get("cum") or {}
            num = f"增量 {_fx(inc['speedup'])}" if inc.get("speedup") and inc.get("v") != cum.get("v") else \
                f"累计 {_fx(cum['speedup'])}" if cum.get("speedup") else ""
            out.append(f"{m['id']} 收尾开始" + (f"（{num}）" if num else ""))
        if close.get("t", 0) > t0:
            out.append(f"{m['id']} 已收尾" + ("并推送" if m.get("pushed") else ""))
        drop, rev = m.get("drop") or {}, m.get("revoke") or {}
        if drop.get("t", 0) > t0:
            out.append(f"{m['id']} 放弃")
        if rev.get("t", 0) > t0:
            out.append(f"{m['id']} 撤回")
    return out


def lines(st: State, t0: float) -> list:
    """At most MAX_LINES lines; ["无新进展"] (plus the questions still waiting) when nothing happened after t0."""
    items = [(label, xs) for label, xs in (
        ("自测", _self_tests(st, t0)), ("方案卡", _cards(st, t0)), ("⚠ 违反禁忌", _forbidden(st, t0)),
        ("⚠ 资源", _resources(st, t0)), ("⚠ 回退", _regressions(st, t0)), ("里程碑", _milestones(st, t0))) if xs]
    out = [f"{label}：" + "；".join(xs) for label, xs in items] or ["无新进展"]
    gates = [f"【{g['key']}】{(g.get('brief') or '')[:60]}" + (f"（默认：{g['default'][:40]}）" if g.get("default") else "")
             for g in st.pending_gates()]
    if gates:
        out.append("等你决定：" + "；".join(gates))
    taken = [f"【{x['gate']}】默认「{x['text'][:50]}」" for x in st.unconfirmed()]  # 用户 12-21 (A1)
    if taken:
        out.append("已按默认答案继续、待你确认：" + "；".join(taken))
    if len(out) > MAX_LINES:
        out = out[:MAX_LINES - 1] + [" ｜ ".join(out[MAX_LINES - 1:])]
    return [_cut(x) for x in out]


def message(st: State, body: list, t0: float) -> str:
    """What mf watch pushes."""
    return (f"mf {st.id} 简报（{time.strftime('%m-%d %H:%M', time.localtime(t0))} 以来）：\n" + "\n".join(body)
            + f"\n状态：mf status {st.id} · 看板：mf serve → /t/{st.id}/")
