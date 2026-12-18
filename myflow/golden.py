"""Golden numerics (用户 12-18): every result row of the functional tests carries a hash of its output bytes and its
error metrics against the reference; mf compares them with the current golden, so a changed number is visible on every
attempt and milestone, and an error that grew by more than tests.golden_growth stops it until someone says why.

Test side, with tests.golden on: mf gives commands.correctness and commands.verify_extra MF_GOLDEN_OUT = a new empty
directory, and (except at the freeze) MF_GOLDEN_IN = the current golden JSONL. The tests write JSONL files anywhere
under MF_GOLDEN_OUT (one per process), one line per row:
  {"key": "<stable row id, card included>", "hash": "<hex hash of the output bytes>", "err": {"<metric>": <float>, ...}}
and compare nothing themselves. The current golden is the most recently recorded one: the latest closed milestone's
(mf ms close promotes what its prep measured) or the freeze's, whichever was recorded later. A re-freeze after the last
milestone therefore wins: lanes start from the frozen commit, so its output is the previous version.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

from myflow.core import MfError, MfRefused, atomic_write, sha16

LIST_MAX = 50  # keys kept per list in a summary
WHY_MAX = 10


def enabled(task: dict) -> bool:
    return bool((task.get("tests") or {}).get("golden"))


def growth(task: dict) -> float:
    return float((task.get("tests") or {}).get("golden_growth") or 2.0)


def current(st):
    """The golden record ({path, sha, rows, of}) new results are compared with, or None: 用户 12-18, the most recently
    recorded of the latest closed milestone's and the freeze's (by event seq; records without one by time)."""
    close, fz = (st.last_ms or {}).get("close") or {}, st.freeze or {}
    mg, fg = close.get("golden"), fz.get("golden")
    if not (mg and fg):
        return mg or fg
    if close.get("seq") is not None and fz.get("seq") is not None:
        return fg if fz["seq"] > close["seq"] else mg
    return fg if (fz.get("t") or 0) > (close.get("t") or 0) else mg


def env(st, out_dir: Path, with_in: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = {"MF_GOLDEN_OUT": str(out_dir)}
    cur = current(st) if with_in else None
    if cur and Path(cur["path"]).is_file():
        out["MF_GOLDEN_IN"] = cur["path"]
    return out


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def merge(outs) -> dict:
    """{key: row} from the MF_GOLDEN_OUT directories of one candidate, outs = [(source command, directory)]. Every row
    remembers its source; a key written twice (in one run or across commands) is an error."""
    rows, where = {}, {}
    for src, d in outs:
        if not d or not Path(d).is_dir():
            continue
        for f in sorted(p for p in Path(d).rglob("*") if p.is_file()):
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    r = None
                err = r.get("err", {}) if isinstance(r, dict) else None
                if not (isinstance(r, dict) and isinstance(r.get("key"), str) and r["key"]
                        and isinstance(r.get("hash"), str) and isinstance(err, dict)):
                    raise MfError(f"金标输出 {f} 第 {n} 行不是约定的格式 "
                                  '{"key": "<行标识>", "hash": "<输出字节的哈希>", "err": {"<指标>": <浮点>}}：' + line[:120])
                if r["key"] in rows:
                    raise MfError(f"金标输出里 key {r['key']!r} 重复：{where[r['key']]} 与 {f} 第 {n} 行（每行一个稳定且唯一的标识）")
                rows[r["key"]] = {"key": r["key"], "hash": r["hash"], "err": err, "src": src}
                where[r["key"]] = f"{f} 第 {n} 行"
    return dict(sorted(rows.items()))


def write(rows: dict, path: Path) -> dict:
    text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for _, r in sorted(rows.items()))
    atomic_write(path, text)
    return {"path": str(path), "sha": sha16(text), "rows": len(rows)}


def load(rec) -> dict:
    """The rows of a recorded golden; the file must still be what was recorded."""
    if not rec:
        return {}
    p = Path(rec["path"])
    try:
        data = p.read_bytes()
    except OSError:
        raise MfError(f"金标文件 {p} 不见了（记录于 {rec.get('of') or '?'}）：从备份恢复，或经用户同意重新冻结") from None
    if sha16(data) != rec.get("sha"):
        raise MfError(f"金标文件 {p} 与记录的 sha 不符（被改过）：恢复原文件；数值对比只认 mf 记下的那一份")
    return {r["key"]: r for r in (json.loads(x) for x in data.decode("utf-8").splitlines() if x.strip())}


def promote(src_rec: dict, dst: Path) -> dict:
    """Copy a golden file (checked against its record) to dst: the recorded copy a later comparison reads."""
    load(src_rec)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src_rec["path"], dst)
    return {"path": str(dst), "sha": src_rec["sha"], "rows": src_rec["rows"]}


def compare(new: dict, old: dict, grow: float, srcs=None) -> dict:
    """same: equal hash; changed: other hash, no error metric (in both) beyond grow × the old value (an old value of 0
    that is now > 0 is noted in from_zero); suspicious: other hash and some metric > grow × its old value (or no longer
    a finite number); new: only now; missing: only in the golden, among the rows of the commands that ran (srcs)."""
    out = {k: [] for k in ("same", "changed", "suspicious", "from_zero", "new", "missing", "why")}
    for k, r in new.items():
        o = old.get(k)
        if o is None:
            out["new"].append(k)
            continue
        if r["hash"] == o["hash"]:
            out["same"].append(k)
            continue
        worse, zero = [], False
        for metric, ov in sorted((o.get("err") or {}).items()):
            if metric not in (r.get("err") or {}):
                continue
            ov, nv = _num(ov), _num(r["err"][metric])
            if ov is None:
                continue
            if nv is None or (ov > 0 and nv > grow * ov):
                worse.append(f"{metric} {ov:.3g} → {r['err'][metric] if nv is None else format(nv, '.3g')}")
            elif ov == 0 and nv > 0:
                zero = True
        if worse:
            out["suspicious"].append(k)
            out["why"].append(f"{k}（{'；'.join(worse)}）")
        else:
            out["changed"].append(k)
            if zero:
                out["from_zero"].append(k)
    out["missing"] = [k for k, o in old.items() if k not in new and (srcs is None or o.get("src", "correctness") in srcs)]
    return out


def summary(cmp: dict, grow: float, against=None) -> dict:
    """What gets recorded (attempt, prep): counts, and at most LIST_MAX keys per list."""
    s = {"same": len(cmp["same"]), "growth": grow, "against": against}
    for k in ("changed", "suspicious", "from_zero", "new", "missing"):
        s[k], s[f"n_{k}"] = sorted(cmp[k])[:LIST_MAX], len(cmp[k])
    s["why"] = cmp["why"][:WHY_MAX]
    return s


def check(st, outs, why=None) -> dict:
    """Merge the MF_GOLDEN_OUT directories `outs` ([(source, dir)]) of one candidate and compare them with the current
    golden: the summary, plus the merged rows under "_rows" (not recorded)."""
    cur = current(st)
    rows = merge(outs)
    s = summary(compare(rows, load(cur), growth(st.task), {src for src, _ in outs}), growth(st.task),
                (cur or {}).get("of"))
    if why and s["n_suspicious"]:
        s["why_ok"] = why
    s["_rows"] = rows
    return s


def against_txt(s: dict) -> str:
    of = s.get("against")
    return "冻结基线" if of == "base" else (of or "（还没有金标）")


def line(s: dict) -> str:
    """One line for mf try / prep output and mf status."""
    out = f"金标（对 {against_txt(s)}）：逐位不变 {s['same']} 行；数值有变化 {s['n_changed']} 行"
    if s["n_changed"]:
        out += f"（{'、'.join(s['changed'][:3])}{' …' if s['n_changed'] > 3 else ''}）"
    if s.get("n_from_zero"):
        out += f"，其中 {s['n_from_zero']} 行原误差为 0"
    if s["n_suspicious"]:
        out += (f"；可疑 {s['n_suspicious']} 行（误差比上一版大 >{s['growth']:g} 倍）"
                + (f"，已认可：{s['why_ok']}" if s.get("why_ok") else ""))
    if s["n_new"]:
        out += f"；新增 {s['n_new']} 行"
    if s["n_missing"]:
        out += f"；缺少 {s['n_missing']} 行"
    return out


def refusal(s: dict) -> str:
    """Why suspicious rows stop an attempt / a prep."""
    return (f"金标：{s['n_suspicious']} 行误差比上一版大 >{s['growth']:g} 倍：{'、'.join(s['why'][:5])}"
            + (" …" if s["n_suspicious"] > 5 else ""))


def card_line(g: dict, zh: bool = True) -> str:
    """The card's numerics line (mf-generated, next to the perf line)."""
    keys = "、".join(g.get("changed", [])[:3]) + (" …" if g.get("n_changed", 0) > 3 else "")
    why = g.get("why_ok") or ""
    if zh:
        s = f"逐位不变 {g['same']} 行；数值有变化 {g['n_changed']} 行" + (f"（{keys}）" if keys else "")
        if g.get("n_suspicious"):
            s += f"；可疑已认可 {g['n_suspicious']} 行（{why}）"
        s += "".join(f"；{label} {g[f'n_{k}']} 行" for k, label in (("new", "新增"), ("missing", "缺少")) if g.get(f"n_{k}"))
        return s
    s = f"bit-identical {g['same']} rows; changed {g['n_changed']} rows" + (f" ({keys})" if keys else "")
    if g.get("n_suspicious"):
        s += f"; suspicious, accepted {g['n_suspicious']} rows ({why})"
    s += "".join(f"; {k} {g[f'n_{k}']} rows" for k in ("new", "missing") if g.get(f"n_{k}"))
    return s


def refuse_suspicious(s: dict, flag: str) -> None:
    if s["n_suspicious"] and not s.get("why_ok"):
        raise MfRefused(f"{refusal(s)}。确认可以接受时加 {flag} \"<原因>\"（会写进记录与卡片）")
