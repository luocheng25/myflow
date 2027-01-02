"""The few things mf does with git: a snapshot of what is being worked on, clean trees to run versions from, and what was changed where."""
import builtins, fnmatch, os, shutil, subprocess, symtable, tempfile
from pathlib import Path


class RepoError(Exception):
    pass


def git(repo, *args, env=None):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env={**os.environ, **(env or {})})
    if r.returncode:
        raise RepoError(f"git {' '.join(args[:4])}：{(r.stderr or r.stdout).strip()[-600:]}")
    return r.stdout.strip()


def snapshot(repo, note):
    """The working tree with its new files as a commit on HEAD; branch, index and files stay as they are."""
    with tempfile.TemporaryDirectory() as d:
        index = Path(repo, git(repo, "rev-parse", "--git-path", "index"))
        env = {"GIT_INDEX_FILE": f"{d}/index"}
        if index.exists():
            shutil.copy2(index, f"{d}/index")  # with its time: git looks into files changed after it even when their size is the same
        else:
            git(repo, "read-tree", "HEAD", env=env)
        git(repo, "add", "-A", env=env)
        tree = git(repo, "write-tree", env=env)
    return git(repo, "commit-tree", tree, "-p", "HEAD", "-m", note)


def tree_at(repo, commit, path):
    """A clean checkout of the commit there; the same place is used again and again."""
    if Path(path).exists():
        git(path, "checkout", "-q", "--detach", "-f", commit); git(path, "clean", "-fdq")
    else:
        git(repo, "worktree", "add", "-q", "--detach", "-f", str(path), commit)
    return path


def move(repo, new):
    """Puts a working tree on another commit, with all that it has changed since the two parted on top, not committed. Returns the files where both changed the
    same lines (marked in there), and a commit that keeps what there was."""
    fork = git(repo, "merge-base", "HEAD", new); kept = git(repo, "commit-tree", git(repo, "rev-parse", f"{snapshot(repo, 'mf')}^{{tree}}"), "-p", fork, "-m", "mf: before it moved"); left = []
    git(repo, "add", "-A"); git(repo, "reset", "-q", "--hard", new)  # added first: new files have to go as well
    if changed(repo, fork, kept):
        try:
            git(repo, "cherry-pick", "-n", kept)
        except RepoError:
            left = git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
            if not left:
                raise
        git(repo, "reset", "-q")
    return left, kept


def changed(repo, old, new):
    return [x for x in git(repo, "diff", "--name-only", old, new).splitlines() if x]


def undefined(text):
    """Names that a module uses and has nowhere. Python finds them when it gets there: with the processes up, or a kernel half built."""
    have, used = {*dir(builtins), "__file__", "__path__"}, set()

    def see(table, top=False):
        for s in table.get_symbols():
            if (top or s.is_global()) and (s.is_assigned() or s.is_imported() or s.is_namespace()):
                have.add(s.get_name())
            elif (top or s.is_global()) and s.is_referenced():
                used.add(s.get_name())
        for t in table.get_children():
            see(t)
    see(symtable.symtable(text, "<code>", "exec"), True)
    return [] if " import *" in text else sorted(used - have)


def outside(files, scope):
    """The files that no pattern of the scope covers; * also matches /."""
    return [f for f in files if not any(fnmatch.fnmatchcase(f, g) for g in scope)]
