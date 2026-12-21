"""`mf watch` / `mf notify`: push the alerts that need a person to a webhook (user request 12-09).

mf's alerts are pulled: someone has to run `mf status` / `mf await` or open the dashboard, so an orchestrator that is
stuck itself goes unnoticed. `mf watch` scans every unfinished task and pushes each crit / ask alert once per
--repeat-h hours while it lasts, and again when it comes back after it cleared; 用户 12-21 (A2): also an idle
orchestrator at warn level (guard's stale: no event for budget.heartbeat_min) when no mf job is running and nothing
waits for the user; 用户 12-21 (A1): each pass first records the default answers whose time is up (asks.apply_due), and
a question taken by its default is the ask alert timeout_default until the user confirms it; 用户 12-20: and every
--digest-h hours each task's digest (mf digest), unless it is the text pushed last time. Where to: MF_NOTIFY_URL /
MF_NOTIFY_FORMAT, else <home>/notify.json {"url": ..., "format": ...}.
"""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
import urllib.request
from pathlib import Path

from myflow import asks, digest, guard
from myflow.core import PROGRESS_KINDS, PROGRESS_NOTES, State, all_task_dirs, atomic_write, flocked, home, sha16

FORMATS = ("json", "slack", "feishu", "wecom", "ntfy")
PUSHED = {"crit": "严重", "ask": "需要你"}  # the alert levels that need a person
# 用户 12-21 (A2): warn-level alerts pushed too, only while the task is not done, no mf job is running and nothing waits
# for the user (waiting_user): the agents idle for budget.heartbeat_min (guard's stale), e.g. an orchestrator whose
# editor or tool hung
PUSHED_WARN = {"stale": "空转"}
_AGE = re.compile(r"\d+(?:\.\d+)?[smh](?![A-Za-z])")  # guard's durations (12m, 3.2h) change on every scan


def config_path() -> Path:
    return home() / "notify.json"


def state_path() -> Path:
    return home() / "notify_state.json"


def config() -> dict:
    """{"url", "format"}: the environment (MF_NOTIFY_URL, MF_NOTIFY_FORMAT) wins over <home>/notify.json; the file's
    format only goes with the file's url."""
    try:
        f = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        f = {}
    f = f if isinstance(f, dict) else {}
    env_url = os.environ.get("MF_NOTIFY_URL", "").strip()
    url = env_url or str(f.get("url") or "").strip()
    fmt = os.environ.get("MF_NOTIFY_FORMAT", "").strip() or ("" if env_url else str(f.get("format") or "").strip())
    return {"url": url, "format": (fmt or "json").lower()}


def _usable(cfg: dict) -> bool:
    """Say how to configure when the webhook is missing or its format unknown."""
    if not cfg["url"]:
        print("没有配置通知地址。mf watch 把需要人处理的告警（严重 / 需要你 / 空转 / 默认答案生效）推到一个 webhook，任选一种配置：\n"
              f"  环境变量：export MF_NOTIFY_URL=<webhook 地址> MF_NOTIFY_FORMAT=<{'|'.join(FORMATS)}>（默认 json）\n"
              f"  文件 {config_path()}：{{\"url\": \"<webhook 地址>\", \"format\": \"feishu\"}}（环境变量优先）\n"
              "  json / slack 发 {\"text\": …}，feishu / wecom 发各自群机器人的文本消息，ntfy 发纯文本\n"
              f"先试发一条：mf notify 测试；再常驻：nohup mf watch > {home() / 'watch.log'} 2>&1 &")
        return False
    if cfg["format"] not in FORMATS:
        print(f"通知格式 {cfg['format']!r} 不认识（MF_NOTIFY_FORMAT 或 {config_path()} 的 format）：可选 {' / '.join(FORMATS)}")
        return False
    return True


def payload(text: str, fmt: str) -> tuple:
    """(body, content type) of one message in webhook format `fmt`."""
    if fmt == "ntfy":
        return text.encode("utf-8"), "text/plain; charset=utf-8"
    body = {"json": {"text": text}, "slack": {"text": text}, "feishu": {"msg_type": "text", "content": {"text": text}},
            "wecom": {"msgtype": "text", "text": {"content": text}}}[fmt]
    return json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def _refused(reply: str, fmt: str) -> str:
    """Feishu and WeCom bots answer HTTP 200 with an error code in the body (wrong key, keyword filter ...)."""
    if fmt not in ("feishu", "wecom"):
        return ""
    try:
        r = json.loads(reply)
    except ValueError:
        return ""
    code = r.get("errcode" if fmt == "wecom" else "code") if isinstance(r, dict) else None
    return "" if code in (None, 0) else f"{code} {r.get('errmsg') or r.get('msg') or ''}".strip()


def send(text: str, cfg=None) -> bool:
    """POST one message to the webhook (10 s timeout). Never raises: False, with the reason on stderr, when it did not
    go out. The reason never shows the url (webhook urls carry their token)."""
    try:
        cfg = cfg or config()
        if not cfg["url"].lower().startswith(("http://", "https://")):
            raise ValueError("通知地址没有配置，或不是 http(s) 地址")
        if cfg["format"] not in FORMATS:
            raise ValueError(f"不认识的格式 {cfg['format']!r}（可选：{' / '.join(FORMATS)}）")
        body, ctype = payload(text, cfg["format"])
        req = urllib.request.Request(cfg["url"], data=body, headers={"Content-Type": ctype}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            reply = r.read(4096).decode("utf-8", "replace")
        err = _refused(reply, cfg["format"])
        if err:
            raise ValueError(f"对方拒收：{err}")
        return True
    except Exception as e:  # a notification must never break its caller
        print(f"[mf notify] 发送失败：{e}", file=sys.stderr, flush=True)
        return False


def waiting_user(st: State) -> bool:
    """用户 12-21 (A2): the task waits for the user: a question is pending, or the latest milestone closed with
    --next await-user and nothing moved since (its push and the phase it set do not count; a recorded decision or a
    user message does)."""
    if st.pending_gates():
        return True
    close = (st.last_ms or {}).get("close") or {}
    if (close.get("next") or [None])[0] != "await-user":
        return False
    def moved(e):
        k = e.get("kind")
        return (k in PROGRESS_KINDS and k not in ("ms.push", "phase")) or k in ("decide", "steer") or \
            (k == "note" and (e.get("data") or {}).get("kind") in PROGRESS_NOTES)

    return not any(e.get("t", 0) > close["t"] and moved(e) for e in st.events)


def due_alerts(st: State, now: float) -> list:
    """The alerts of one task that need a person: crit / ask, and (A2) PUSHED_WARN at warn level while the task is not
    done, no mf job of it is running and it does not wait for the user."""
    al = guard.alerts(st, now)
    idle = not st.done() and not guard.job_running(st, now) and not waiting_user(st)
    return [x for x in al if x["level"] in PUSHED or (idle and x["level"] == "warn" and x["code"] in PUSHED_WARN)]


def alert_key(task_id: str, al: dict) -> str:
    """What makes alerts of two scans the same one: task, code, the first 80 characters of the text (durations masked,
    or "agent 3.2h 无任何活动" would be a new alert a few minutes later). A warn-level push (A2) has a key of its own:
    the same alert turning crit is pushed at once, not a --repeat-h later."""
    key = (task_id, al["code"], _AGE.sub("…", al["msg"])[:80])
    return "\t".join(key[:2] + ("warn",) + key[2:] if al["level"] == "warn" else key)


def message(task_id: str, al: dict) -> str:
    label = PUSHED.get(al["level"]) or PUSHED_WARN.get(al["code"]) or al["level"]
    return f"mf {task_id}：{al['msg']}\n{label} · 状态：mf status {task_id} · 看板：mf serve → /t/{task_id}/"


def scan(cfg: dict, repeat_s: float, now=None) -> list:
    """One pass over the unfinished tasks: push each alert that needs a person (due_alerts) and is due, and remember
    it; returns [(task id, alert, pushed)]. Due = absent at the last pass, or pushed `repeat_s` ago; a failed push is
    retried at the next pass. Only alerts still present are remembered, so one that clears and comes back is pushed
    again."""
    now = now or time.time()
    with flocked(home() / ".notify.lock"):  # a second watcher (or a --once from cron) sees what this one pushed
        try:
            old = json.loads(state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        old = {k: v for k, v in old.items() if isinstance(v, (int, float))} if isinstance(old, dict) else {}
        new, out = {}, []
        for d in all_task_dirs():
            try:
                st = State(d)
                if st.done():
                    continue
                if asks.apply_due(d, now):  # 用户 12-21 (A1): pushed below as the ask alert timeout_default
                    st = State(d)
                due = due_alerts(st, now)
            except Exception as e:  # one unreadable task must not stop the watch over the others
                print(f"[mf watch] {d}：读取失败，跳过（{e!r}）", file=sys.stderr, flush=True)
                continue
            for al in due:
                key = alert_key(st.id, al)
                last = new.get(key, old.get(key))
                if last is not None and now - last < repeat_s:
                    new[key] = last
                    continue
                ok = send(message(st.id, al), cfg)
                out.append((st.id, al, ok))
                if ok:
                    new[key] = now
        atomic_write(state_path(), json.dumps(new, ensure_ascii=False, indent=1))
    return out


def scan_digests(cfg: dict, every_s: float, now=None) -> list:
    """用户 12-20: each unfinished task's digest (mf digest: what happened since the last report or pushed digest)
    every `every_s` seconds; not pushed again while its text is the one pushed last time. Returns [(task id, text,
    pushed)]; a failed push is retried at the next pass."""
    now = now or time.time()
    with flocked(home() / ".notify.lock"):
        state, out = digest.load_state(), []
        for d in all_task_dirs():
            try:
                st = State(d)
                rec = state.get(st.id) or {}
                if st.done() or now - max(rec.get("t") or 0, rec.get("checked") or 0) < every_s:
                    continue
                t0 = digest.since(st, rec.get("t"))
                body = digest.lines(st, t0)
            except Exception as e:  # one unreadable task must not stop the watch over the others
                print(f"[mf watch] {d}：读取失败，跳过（{e!r}）", file=sys.stderr, flush=True)
                continue
            sha = sha16("\n".join(body))
            if sha == rec.get("sha"):
                state[st.id] = dict(rec, checked=now)
                continue
            text = digest.message(st, body, t0)
            ok = send(text, cfg)
            out.append((st.id, text, ok))
            if ok:
                state[st.id] = {"t": now, "sha": sha, "checked": now}
        atomic_write(digest.state_path(), json.dumps(state, ensure_ascii=False, indent=1))
    return out


def cmd_watch(a) -> int:
    """Every --interval-s seconds, push the alerts of all unfinished tasks that need a person (scan: crit / ask, and an
    idle orchestrator) and, every --digest-h hours, their digests (scan_digests); --once: one pass."""
    cfg = config()
    if not _usable(cfg):
        return 2
    if not a.once:  # main() replaced nohup's SIG_IGN: closing the terminal it was started from must not end it
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    print(f"mf watch：每 {a.interval_s:g} 秒检查所有未完成的任务，严重 / 需要你的告警，以及空转（没有 mf 作业在跑、也不在等你时"
          f"超过 budget.heartbeat_min 没有任何事件）、问题超时按默认答案生效，推到 {cfg['format']} webhook"
          f"（同一条 {a.repeat_h:g} 小时内只推一次，消失后再出现会重新推）"
          + (f"；每 {a.digest_h:g} 小时推一次各任务的简报（mf digest，与上次推送相同就不推）" if a.digest_h > 0 else ""),
          flush=True)
    while True:
        oks = []
        try:
            sent = scan(cfg, a.repeat_h * 3600)
        except Exception as e:  # the watcher outlives a bad pass (e.g. the registry being rewritten)
            print(f"[mf watch] 本轮检查失败：{e!r}", file=sys.stderr, flush=True)
            sent, oks = None, [False]
        for tid, al, ok in sent or []:
            oks.append(ok)
            print(f"{time.strftime('%m-%d %H:%M:%S')} {'已推送' if ok else '推送失败'} {tid} [{al['code']}] "
                  f"{al['msg'][:100]}", flush=True)
        if a.digest_h > 0:
            try:
                digests = scan_digests(cfg, a.digest_h * 3600)
            except Exception as e:
                print(f"[mf watch] 本轮简报失败：{e!r}", file=sys.stderr, flush=True)
                digests, oks = [], oks + [False]
            for tid, text, ok in digests:
                oks.append(ok)
                print(f"{time.strftime('%m-%d %H:%M:%S')} {'已推送' if ok else '推送失败'} {tid} [简报] "
                      f"{' ｜ '.join(text.splitlines()[1:-1])[:100]}", flush=True)
        if a.once:
            return 0 if all(oks) else 1
        time.sleep(max(1.0, a.interval_s))


def cmd_notify(a) -> int:
    cfg = config()
    if not _usable(cfg):
        return 2
    ok = send(" ".join(a.text), cfg)
    print(f"已发送（{cfg['format']}）" if ok else "发送失败（原因见上）")
    return 0 if ok else 1


def add_parser(cmd_factory) -> None:
    s = cmd_factory("watch", cmd_watch, "push the alerts that need a person (crit / ask; an idle orchestrator: no "
                                        "event for budget.heartbeat_min while no mf job runs and nothing waits for the "
                                        "user; a question taken by its default answer after ask.default_min minutes, "
                                        "which each pass records) of all unfinished tasks to a webhook (MF_NOTIFY_URL "
                                        "or <home>/notify.json); runs until stopped")
    s.add_argument("--interval-s", type=float, default=60, help="seconds between scans (default 60)")
    s.add_argument("--repeat-h", type=float, default=2,
                   help="push an alert that lasts again after this many hours (default 2)")
    s.add_argument("--digest-h", type=float, default=2,
                   help="push each unfinished task's digest (mf digest) every this many hours, not again when it is "
                        "the same text (default 2; 0 = off)")
    s.add_argument("--once", action="store_true", help="one scan, then exit (tests, cron); exit 1 if a push failed")
    s = cmd_factory("notify", cmd_notify, "send a test message to the webhook mf watch uses; exit 1 if it failed")
    s.add_argument("text", nargs="+")
