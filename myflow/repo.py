"""The few things mf does with git: a snapshot of what is being worked on, clean trees to run versions from, and what was changed where."""
import fnmatch, os, shutil, subprocess, tempfile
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


def changed(repo, old, new):
    return [x for x in git(repo, "diff", "--name-only", old, new).splitlines() if x]


def outside(files, scope):
    """The files that no pattern of the scope covers; * also matches /."""
    return [f for f in files if not any(fnmatch.fnmatchcase(f, g) for g in scope)]
