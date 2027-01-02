"""The night shift: when the chat that works on a task falls silent - the network is gone, its window is closed, a tool hangs, it just stopped - a session of
the Copilot command line on this machine takes the task over from what is on disk. It never opens the chat's own session: two programs in one session block
each other. `mf keep` starts a watcher of its own; `mf keep --stop` ends it and hands the work back."""
import json, os, re, shutil, signal, subprocess, sys, threading, time, uuid
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
INSTALL = "curl -fsSL https://gh.io/copilot-install | bash"
SILENT = float(os.environ.get("MF_SILENT", 30 * 60))  # s without an event in a session: a step may think or wait for a GPU for 10 minutes
TICK = min(60, SILENT / 4)
IDLE = 2  # launches in a row that leave nothing in the record: a person has to look

TAKE_OVER = """你来接手一个没人看着的任务。原来的聊天已经 {silent} 分钟没有动静，用户不在。
任务目录 {folder}，流程说明 {home}/skills/myflow/SKILL.md，命令 {home}/bin/mf -C {folder}。
1. 先看 mf status（几条线各在哪个目录、手上改了什么）、{folder}/opt.md（给用户的汇报）、{folder}/history.md 最后几条、被改仓库的 git status；手上没提交的改动先弄清楚再动，不要重复做过的。
2. 接着做下一项。每开始一项、每得出一个结论，用 mf note 记一行：做什么、为什么、接下来。这里是命令行，一轮结束就退出：要等的命令在前台等，不要结束这一轮。
3. 需要用户决定的事不要做，用 mf note --ask 记下来（建议、依据、代价），先做别的。不推送。
4. 清单做完了，或者只剩要用户决定的，用 mf note --result 写结论（做成了什么、数字、没做成的、下一步），然后运行 mf keep --stop。"""
GO_ON = "你又停下来了，任务还没完，仍然没人看着。看一眼 mf status，接着做；做完了或者只剩要用户决定的，就用 mf note --result 写结论并运行 mf keep --stop。"


def sessions():
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot") / "session-state"


def state(task):
    f = task.state / "keep.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def on_duty(task):
    """The night shift works on the task now, and the caller is not it."""
    k = state(task)
    return bool(k.get("since")) and os.environ.get("COPILOT_AGENT_SESSION_ID") != k["night"]


def _env():
    """gh, which knows the login, and the command line itself are often in ~/.local/bin only."""
    return {**{k: v for k, v in os.environ.items() if k != "COPILOT_AGENT_SESSION_ID"}, "PATH": f"{os.environ['PATH']}:{Path.home()}/.local/bin", "PREFIX": f"{Path.home()}/.local"}


def command():
    return os.environ.get("MF_COPILOT") or shutil.which("copilot", path=_env()["PATH"])


def ready(model=()):
    """Installs the command line if it is not there, and lets it answer once. What is wrong, "" if nothing."""
    if not command():
        try:  # without a terminal: the installer would ask there whether to change PATH
            said = subprocess.run(["bash", "-c", "set -o pipefail; " + os.environ.get("MF_INSTALL", INSTALL)], env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900, start_new_session=True).stdout
        except subprocess.TimeoutExpired:
            said = "15 分钟没有下载完"
        if not command():
            return f"**Copilot 命令行装不上，聊天断了没人能接手。** 原因：{said.strip()[-300:] or '没有输出'}\n手动装：{INSTALL.replace('| bash', '| PREFIX=$HOME/.local bash')}"
    p = call({"model": model}, "-p", "只回复 ok", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        said = p.communicate(timeout=180)[0]
    except subprocess.TimeoutExpired:
        p.kill(); said = "180 秒没有回答"
    return "" if not p.returncode and "ok" in said.lower() else f"**Copilot 命令行在，但用不了，聊天断了没人能接手。** 没登录的话，运行一次 copilot，输入 /login。它说：{said.strip()[-300:]}"


def getting_ready():
    """ready() beside other work; the result is a function that waits for it."""
    said = []; t = threading.Thread(target=lambda: said.append(ready()), daemon=True); t.start()
    return lambda: t.join() or said[0]


def call(k, *more, **kw):
    """The command line without questions; it must not push."""
    return subprocess.Popen([command(), *more, "--allow-all-tools", "--allow-all-paths", "--deny-tool=shell(git push)", "--no-ask-user", "-s", *k["model"]], env=_env(), stdin=subprocess.DEVNULL, start_new_session=True, **kw)


def model_of(chat):
    """The chat's model and effort, so that the night shift works like it."""
    now = {}
    for line in open(sessions() / chat / "events.jsonl", errors="replace"):
        if '"selectedModel"' in line or '"newModel"' in line:
            d = json.loads(line)["data"]; now.update({a: v for a, v in (("--model", d.get("newModel") or d.get("selectedModel")), ("--reasoning-effort", d.get("reasoningEffort"))) if v})
    return [x for kv in now.items() for x in kv]


def start(task, hours):
    """Sees to the command line while the user is still there, then leaves a watcher behind. Returns what to tell him."""
    chat = os.environ.get("COPILOT_AGENT_SESSION_ID", "")
    if not (sessions() / chat / "events.jsonl").is_file():
        return None, "这里不是 Copilot 的聊天，没有可以接替的会话"
    stop(task)
    k = {"chat": chat, "night": str(uuid.uuid4()), "until": time.time() + hours * 3600, "model": model_of(chat), "since": 0}
    if wrong := ready(k["model"]):
        return None, wrong
    (task.state / "keep.json").write_text(json.dumps(k))
    subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(HOME)!r}); from myflow import cli, keep; keep.watch(cli.Task({str(task.folder)!r}))"],
                     stdin=subprocess.DEVNULL, stdout=open(task.state / "keep.log", "a"), stderr=subprocess.STDOUT, start_new_session=True)
    return k, f"聊天超过 {SILENT / 60:.0f} 分钟没有动静，就由服务器上的另一个会话接着做，到 {time.strftime('%m-%d %H:%M', time.localtime(k['until']))} 为止"


def unsaid(task, before):
    """What the user should know by now and no message of this chat tells him: what it only thought, an agent takes for said, and texts that come with a tool call
    often end up in its thoughts."""
    chat = os.environ.get("COPILOT_AGENT_SESSION_ID", "-"); f = sessions() / chat / "events.jsonl"
    log = [e for e in task.log() if e.get("chat") == chat and e["ended"] < before]
    if not log or not f.is_file() or state(task).get("night") == chat:
        return []
    bare = lambda text: re.sub(r"\W", "", text.strip().splitlines()[0]) if text.strip() else ""
    said = "\n".join(re.sub(r"\W", "", json.loads(line)["data"].get("content") or "") for line in open(f, errors="replace") if '"assistant.message"' in line[:60])
    settled = max((i for i, e in enumerate(log) if e["do"] == "settled"), default=-1)  # no question before it is open any more
    out = [e["idea"].splitlines()[0] for i, e in enumerate(log) if e["do"] in ("plan", "ask", "tell", "ship", "result") and not (e["do"] == "ask" and i < settled) and bare(e["idea"])[:40] not in said]
    return ["差在哪、打算怎么做：先用 mf note --plan 写下来"] * (log[0]["do"] == "start" and all(e["do"] != "plan" for e in log)) + out


def stop(task):
    """Ends the night shift; True if it had taken over."""
    k = state(task); (task.state / "keep.json").unlink(missing_ok=True)
    if k.get("pid") and os.environ.get("COPILOT_AGENT_SESSION_ID") != k["night"]:
        _end(k["pid"])
    return bool(k.get("since"))


def _end(pid):
    for s in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, s); time.sleep(2)
        except (ProcessLookupError, PermissionError):
            return


def _last(session):
    """When something last happened in a session; 0 if never."""
    try:
        return (sessions() / session / "events.jsonl").stat().st_mtime
    except OSError:
        return 0


def _answers(session):
    """How often the model has answered in a session: without a network a launch writes events too, but no answer."""
    try:
        return open(sessions() / session / "events.jsonl", errors="replace").read().count('"assistant.message"')
    except OSError:
        return 0


def watch(task):
    """The watcher. A launch without an answer (no network, no login) is tried again every few minutes until the end; one that does nothing counts as idle."""
    say = lambda text: type(task)(task.folder).add(do="keep", idea=text, began=time.time(), ended=time.time())  # a new one: the others change its state
    p, idle, dead = None, 0, False
    while (k := state(task)) and time.time() < k["until"]:
        if p and p.poll() is None:
            if time.time() - max(_last(k["night"]), k["launched"]) > SILENT:  # it hangs: this process is ours to end
                _end(p.pid); say("接手的会话卡住了，重启它")
        elif p or k["since"] or time.time() - _last(k["chat"]) > SILENT:
            if p:  # it stopped by itself
                answered = _answers(k["night"]) > before
                if not answered and not dead:
                    say("接手的会话连不上，每隔几分钟再试"); dead = True
                done = [e for e in task.log() if e["began"] >= k["launched"] and e["do"] != "keep"]
                idle = 0 if done or not answered else idle + 1
                if idle == IDLE:
                    say(f"接手的会话连着 {IDLE} 次没有进展，停了，等人来看"); (task.state / "keep.json").unlink(missing_ok=True); return
                if not answered:
                    time.sleep(min(300, SILENT))
            first = not _last(k["night"])
            if not k["since"]:
                k["since"] = time.time(); say(f"聊天 {(time.time() - _last(k['chat'])) / 60:.0f} 分钟没有动静，服务器上的另一个会话接手")
            k["launched"], before = time.time(), _answers(k["night"])
            p = call(k, *(("--session-id", k["night"], "-p", TAKE_OVER.format(silent=round(SILENT / 60), folder=task.folder, home=HOME)) if first else (f"--resume={k['night']}", "-p", GO_ON)),
                     cwd=task.folder, stdout=open(task.state / "keep.log", "a"), stderr=subprocess.STDOUT)
            k["pid"] = p.pid
            if state(task):  # not stopped meanwhile
                (task.state / "keep.json").write_text(json.dumps(k))
            else:
                _end(p.pid)
        time.sleep(TICK)
    if p and p.poll() is None and state(task):  # the time is up
        say("到时间了，接手的会话停下"); _end(p.pid)
    (task.state / "keep.json").unlink(missing_ok=True)
