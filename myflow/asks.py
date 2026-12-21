"""Default answers (用户 12-21, A1).

A question asked with a default answer (`mf brief --ask --default "<answer>" "<question>"`, `mf ms plan … --ask
--default "<answer>"`) takes that answer after `ask.default_min` minutes (30; 0 = never on its own) without the user's:
mf records a decide event by="timeout" whose text is the default; the gate counts as approved and reversible work goes
on. `mf await` and `mf watch` check it in their loops, and every other command on the task records what is due before it
runs (once: under a lock, from a fresh state). The user's later `mf decide --gate <key>` confirms it (or overrules it).

Irreversible steps wait for that confirmation (refusal): any push (mf ms push, the push of mf ms close), a re-freeze
(--add-cases too), mf ms revoke (moves the integration branch back, deletes a tag), mf report --done, and mf set of a
key that changes the goal, the measurement contract or loosens acceptance (UNDO_KEYS). A spec gate taken by the default
does not approve the push target.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

from myflow.core import GOALPOST_KEYS, MfError, State, append_event, file_hash, flocked, refreezes

# besides the measurement contract (core.REFREEZE_KEYS) and the goalposts (core.GOALPOST_KEYS): the correctness and
# acceptance tolerances; mf set of any of them waits for the user while a default answer is unconfirmed
TOLERANCE_KEYS = ("tests.golden", "tests.golden_growth", "verify.max_case_regress", "verify.max_noise")


def minutes(t: dict) -> float:
    """ask.default_min of a task's settings; a value that is no number (task.json edited by hand) counts as the default
    30, so that no command on the task breaks over it (mf set refuses such values)."""
    v = t["ask"].get("default_min", 30) if isinstance(t.get("ask"), dict) else 30
    try:
        v = float(v or 0) if not isinstance(v, bool) else 30.0
    except (TypeError, ValueError):
        return 30.0
    return v if math.isfinite(v) else 30.0


def default_min(st: State) -> float:
    return minutes(st.task)


def check_set(pairs: list) -> None:
    """mf set of ask / ask.default_min: minutes, 0 or more."""
    for k, v in pairs:
        if k not in ("ask", "ask.default_min"):
            continue
        x = v if k == "ask.default_min" else v.get("default_min", 30) if isinstance(v, dict) else None
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
            raise MfError(f"ask.default_min 是分钟数（≥0；0 = 不自动生效），不能是 {json.dumps(v, ensure_ascii=False)}")


def irreversible_key(key: str) -> bool:
    """Does mf set of `key` change the goal, the measurement contract or loosen acceptance?"""
    return refreezes(key) or any(key == k or key.startswith(k + ".") or k.startswith(key + ".")
                                 for k in tuple(GOALPOST_KEYS) + TOLERANCE_KEYS)


def due(st: State, now=None) -> list:
    """Questions with a default answer pending for ask.default_min minutes or more."""
    n = default_min(st)
    if n <= 0:
        return []
    now = now or time.time()
    return [g for g in st.pending_gates() if g.get("default") and now - (g.get("asked_t") or g["t"]) >= n * 60]


def notice(gate: str, minutes, default: str) -> str:
    """What the user is told (pushed at ask level) when a default answer takes effect."""
    return (f"【{gate}】{minutes:g} 分钟未答复，已按默认答案继续（只做可撤回的部分）：{default}；你的答复仍然有效")


def apply_due(tdir: Path, now=None) -> list:
    """Record the default answer of every question whose time is up (decide by="timeout"); each one once, also with
    mf await, mf watch and other commands racing. Returns [{"gate", "default", "min"}] of what this call recorded."""
    tdir = Path(tdir)
    if not due(State(tdir), now):
        return []
    out = []
    with flocked(tdir / ".asks.lock"):
        st = State(tdir)
        for g in due(st, now):
            n = default_min(st)
            # the spec gate's hash as for a user's answer, but no push_key: the push target is the user's to approve
            extra = {"spec_hash": file_hash(tdir / "SPEC.md")} if g["key"] == "spec" else {}
            append_event(tdir, "decide", g["default"], by="timeout", gate=g["key"], quote="", default_min=n,
                         asked_t=g.get("asked_t") or g["t"], **extra)
            out.append({"gate": g["key"], "default": g["default"], "min": n})
    return out


def pending_lines(st: State) -> list:
    """The decisions taken by a default answer that the user has not confirmed, one line each."""
    return [f"【{x['gate']}】默认「{x['text'][:80]}」（{time.strftime('%m-%d %H:%M', time.localtime(x['t']))}）"
            for x in st.unconfirmed()]


def refusal(st: State, what: str):
    """Why an irreversible step must wait, or None: decisions taken by a default answer the user has not confirmed."""
    items = pending_lines(st)
    if not items:
        return None
    return (f"{what}不可撤回，要等用户确认按默认答案超时生效的决定：{'；'.join(items)}。把它们转给用户，用户答复后 "
            f"mf decide {st.id} --gate <key> \"<用户原话>\"（与默认不同时先撤回按默认做的部分）")
