"""Unit tests for claude/skills/sdd-drive/scripts/sdd_drive.py: the next step, start, finish, abandon and test.

The contract is specs/019-sdd-drive-slim/contracts/cli.md and data-model.md. Every test builds its own fake project
under tmp_path; HOME points at a temporary folder and git ignores the global and system settings. No model is started:
a test plays the executor by changing the files of the project itself, between start and finish.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import REPO_ROOT, git_run, tree_snapshot, write_tree

SCRIPT = REPO_ROOT / "claude" / "skills" / "sdd-drive" / "scripts" / "sdd_drive.py"
OWN_GITIGNORE = b"# Created by sdd-drive. Local run records; never committed.\n*\n"
SECRET_TEXT = "(not shown: looks like a secret)"
SECRET_VALUE = "ghp_" + "a" * 30
PY = sys.executable
PASS_CMD = f'"{PY}" -c "import sys; sys.exit(0)"'
FAIL_CMD = f'"{PY}" -c "import sys; print(\'boom\'); sys.exit(3)"'


# ------------------------------------------------------------------ fixtures


@pytest.fixture(scope="session")
def drive_module():
    spec = importlib.util.spec_from_file_location("sdd_drive_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def drive_env(tmp_path, monkeypatch):
    home = tmp_path / "fake-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    empty = home / "empty-gitconfig"
    empty.write_bytes(b"")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(variable, raising=False)
    return tmp_path


class Result:
    def __init__(self, code: int, out: bytes, err: bytes):
        self.code = code
        self.out = out
        self.err = err

    def describe(self) -> str:
        """The whole outcome, for assertion messages: when CI fails, the log shows why."""
        return (f"exit code {self.code}\nstdout:\n{self.out.decode('utf-8', 'replace')}\n"
                f"stderr:\n{self.err.decode('utf-8', 'replace')}")

    @property
    def json(self) -> dict:
        try:
            return json.loads(self.out.decode("utf-8"))
        except ValueError:
            raise AssertionError("output is not JSON\n" + self.describe()) from None

    @property
    def text(self) -> str:
        return self.out.decode("utf-8")


def drive(module, root: Path, *argv: str) -> Result:
    """Call main the way `uv run sdd_drive.py <argv>` would, in root."""
    out, err = io.BytesIO(), io.BytesIO()
    code = module.main(list(argv), root=root, stdout=out, stderr=err)
    return Result(code, out.getvalue(), err.getvalue())


def drive_real(root: Path, *argv: str, script: Path = SCRIPT, **kwargs) -> subprocess.CompletedProcess:
    """Run the real script through uv in root."""
    return subprocess.run(["uv", "run", "--quiet", str(script), *argv], cwd=root, capture_output=True,
                          stdin=subprocess.DEVNULL, **kwargs)


SPECKIT_SKILLS = ("speckit-plan", "speckit-tasks", "speckit-implement", "speckit-converge")


GIT_SETTINGS = "[user]\n\tname = test\n\temail = test@example.invalid\n[core]\n\tautocrlf = false\n"


SKILL_DIRS = {"claude": ".claude/skills", "agy": ".agents/skills"}
AGENTS = tuple(SKILL_DIRS)


def make_project(tmp_path: Path, name: str = "proj", git: bool = True, skills=SPECKIT_SKILLS, specs: dict | None = None,
                 commit: bool = True, agents=AGENTS) -> Path:
    """A fake project: Spec Kit's templates and scripts copied from this repo, minimal speckit-* skills for each of
    agents."""
    root = tmp_path / name
    root.mkdir()
    shutil.copytree(REPO_ROOT / ".specify" / "templates", root / ".specify" / "templates")
    shutil.copytree(REPO_ROOT / ".specify" / "scripts", root / ".specify" / "scripts")
    files = {".specify/memory/constitution.md": "# Constitution\n\nTests run with pytest.\n",
             ".gitignore": ".specify/feature.json\n"}  # as Spec Kit's own projects do
    for agent in agents:
        for skill in skills:
            files[f"{SKILL_DIRS[agent]}/{skill}/SKILL.md"] = f"---\nname: {skill}\n---\n{skill}\n"
    write_tree(root, files)
    for spec_name, options in (specs or {}).items():
        add_spec(root, spec_name, **options)
    if git:
        git_run(root, "init", "--quiet")
        # The same three settings as `git config user.name test` and so on, without three more processes
        # (each process start costs much more on Windows; test_project_git_settings checks the result).
        with open(root / ".git" / "config", "a", encoding="utf-8", newline="\n") as config:
            config.write(GIT_SETTINGS)
        if commit:
            commit_all(root, "initial")
    return root


def test_project_git_settings(tmp_path):
    root = make_project(tmp_path)
    assert git_run(root, "config", "--local", "--get", "user.name").strip() == "test"
    assert git_run(root, "config", "--local", "--get", "user.email").strip() == "test@example.invalid"
    assert git_run(root, "config", "--local", "--get", "core.autocrlf").strip() == "false"
    assert git_run(root, "log", "--format=%an <%ae>").strip() == "test <test@example.invalid>"


def commit_all(root: Path, message: str = "commit") -> None:
    git_run(root, "add", "-A")
    git_run(root, "commit", "--quiet", "--allow-empty", "-m", message)


def spec_text(name: str, requirements: int = 3, stories: int = 2) -> str:
    lines = [f"# Feature Specification: {name}", ""]
    lines += [f"### User Story {i} - story (Priority: P1)" for i in range(1, stories + 1)]
    lines += [f"- **FR-{i:03d}**: requirement {i}" for i in range(1, requirements + 1)]
    return "\n".join(lines) + "\n"


def plan_text(name: str, command: str | None = PASS_CMD) -> str:
    testing = f"**Testing**: `{command}`" if command is not None else "**Testing**: pytest"
    return f"# Implementation Plan: {name}\n\n**Language/Version**: Python 3.11\n\n{testing}\n\nBody.\n"


def tasks_text(name: str, total: int, checked: int = 0) -> str:
    lines = [f"# Tasks: {name}", "", "## Phase 1: Setup", ""]
    for i in range(1, total + 1):
        mark = "x" if i <= checked else " "
        lines.append(f"- [{mark}] T{i:03d} Do step {i}")
    return "\n".join(lines) + "\n"


def add_spec(root: Path, name: str, plan: bool | str = False, tasks: tuple[int, int] | str | None = None,
             command: str | None = PASS_CMD) -> None:
    files = {f"specs/{name}/spec.md": spec_text(name)}
    if plan is True:
        files[f"specs/{name}/plan.md"] = plan_text(name, command)
    elif isinstance(plan, str):
        files[f"specs/{name}/plan.md"] = plan
    if isinstance(tasks, tuple):
        files[f"specs/{name}/tasks.md"] = tasks_text(name, *tasks)
    elif isinstance(tasks, str):
        files[f"specs/{name}/tasks.md"] = tasks
    write_tree(root, files)


def bare_remote(tmp_path: Path, root: Path) -> Path:
    remote = tmp_path / "remote.git"
    git_run(tmp_path, "init", "--quiet", "--bare", str(remote))
    git_run(root, "remote", "add", "origin", str(remote))
    git_run(root, "push", "--quiet", "origin", "HEAD")
    git_run(root, "fetch", "--quiet", "origin")
    return remote


def state_file(root: Path) -> Path:
    return root / ".specify" / "sdd-drive" / "state.json"


def read_state(root: Path) -> dict:
    """state.json; on Windows a read may meet a command replacing the file, so PermissionError is retried."""
    deadline = time.monotonic() + 5
    while True:
        try:
            data = state_file(root).read_bytes()
            break
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)
    return json.loads(data.decode("utf-8"))


def write_state(root: Path, state: dict) -> None:
    folder = root / ".specify" / "sdd-drive"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".gitignore").write_bytes(OWN_GITIGNORE)
    state_file(root).write_bytes((json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def blank_state(**changes) -> dict:
    state = {"tool": "sdd-drive", "schema": 3, "attempts": [], "tests": []}
    state.update(changes)
    return state


T0 = "2026-11-21T10:00:00Z"
T1 = "2026-11-21T10:05:00Z"


def attempt(id: int = 1, spec: str = "001-alpha", phase: str = "plan", outcome: str | None = "succeeded",
            **changes) -> dict:
    record = {
        "id": id, "spec": spec, "phase": phase, "agent": "claude", "started_at": T0, "ended_at": None if outcome is None else T1, "outcome": outcome, "report": None,
        "problems": [], "worktree": None, "task_ids": None, "convergence": None, "tasks_hash": None, "appended": None,
    }
    record.update(changes)
    return record


def test_record(spec: str, tasks_hash: str, exit_code: int = 0, head: str | None = None, command: str = "pytest") -> dict:
    return {"spec": spec, "tasks_hash": tasks_hash, "command": command, "exit_code": exit_code, "head": head, "at": T0}


test_record.__test__ = False  # not a test function


def head_of(root: Path) -> str:
    return git_run(root, "rev-parse", "HEAD").strip()


def hash_of(module, root: Path, spec: str) -> str:
    return module.tasks_hash(root, spec)


LOCK_HOLDER = r"""
import os, sys, time
path = sys.argv[1]
os.makedirs(os.path.dirname(path), exist_ok=True)
handle = open(path, "a+b")
if os.name == "nt":
    import msvcrt
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
print("locked", os.getpid(), flush=True)
sys.stdin.readline()
"""


@contextlib.contextmanager
def hold_lock(root: Path):
    """Another process holds .specify/sdd-drive/lock until the block ends; yields the Popen and the pid of the holder.

    On Windows the python.exe of a virtual environment is a launcher: the lock belongs to its child, not to the Popen.

    Inside the block every platform behaves like Windows: reading the lock file fails (windows_lock_reads).
    """
    folder = root / ".specify" / "sdd-drive"
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_bytes(OWN_GITIGNORE)
    holder = subprocess.Popen([PY, "-c", LOCK_HOLDER, str(folder / "lock")], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE)
    try:
        word, pid = holder.stdout.readline().split()
        assert word == b"locked"
        with pytest.MonkeyPatch.context() as patch, windows_lock_reads(patch, root):
            yield holder, int(pid)
    finally:
        if holder.poll() is None:
            holder.stdin.close()
            holder.wait(timeout=30)


LOCK_REL = ".specify/sdd-drive/lock"


def snapshot_without_lock(root: Path) -> dict:
    """tree_snapshot that never opens the lock file: while it is locked, Windows refuses to read its bytes."""
    return tree_snapshot(root, exclude=(LOCK_REL,))


class LockedRead:
    """A file object for the lock file that behaves like Windows while the byte range is locked: open succeeds,
    reading fails with PermissionError, everything else (seek, fileno, close) works."""

    def __init__(self, handle):
        self._handle = handle

    def _refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    read = readall = readinto = readline = readlines = _refuse

    def __iter__(self):
        self._refuse()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._handle.close()
        return False

    def __getattr__(self, name):
        return getattr(self._handle, name)


@contextlib.contextmanager
def windows_lock_reads(monkeypatch, root: Path):
    """While active, any open() of the lock file returns LockedRead (builtins.open, io.open and Path.open)."""
    import builtins

    target = os.path.normcase(os.path.abspath(root / LOCK_REL))
    real_open = io.open

    def locked_open(file, *args, **kwargs):
        handle = real_open(file, *args, **kwargs)
        if isinstance(file, (str, os.PathLike)) and os.path.normcase(os.path.abspath(file)) == target:
            return LockedRead(handle)
        return handle

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", locked_open)
        patch.setattr(io, "open", locked_open)
        yield


def start_step(module, root: Path, spec: str, phase: str, agent: str = "claude", *extra: str) -> Result:
    return drive(module, root, "start", "--spec", spec, "--phase", phase, "--agent", agent, *extra)


def finish_step(module, root: Path, *extra: str, id: int | None = None, status: str = "completed",
                summary: str = "Done.") -> Result:
    """finish for the last attempt, or for id."""
    number = read_state(root)["attempts"][-1]["id"] if id is None else id
    return drive(module, root, "finish", "--id", str(number), "--status", status, "--summary", summary, *extra)


FAILED = ("--kind", "other", "--step", "T002", "--failure-reason", "It broke.")


def good_work(root: Path, spec: str, phase: str) -> None:
    """What an executor that does its work leaves behind, not committed."""
    folder = root / "specs" / spec
    if phase == "plan":
        write_tree(folder, {"plan.md": plan_text(spec)})
    elif phase == "tasks":
        write_tree(folder, {"tasks.md": tasks_text(spec, 3)})
    elif phase == "implement":
        text = (folder / "tasks.md").read_text(encoding="utf-8")
        write_tree(root, {f"specs/{spec}/tasks.md": text.replace("- [ ]", "- [x]"), f"src/{spec}.py": "x = 1\n"})


def run_phase(module, root: Path, spec: str, phase: str, agent: str = "claude", work=good_work, commit: bool = True,
              convergence: str = "converged", *extra: str) -> dict:
    """start, the work of an executor, finish with status completed; the output of finish."""
    started = start_step(module, root, spec, phase, agent, *extra)
    assert started.code == 0, started.describe()
    work(root, spec, phase)
    if commit and (root / ".git").exists() and git_run(root, "status", "--porcelain").strip():
        commit_all(root, f"{phase} of {spec}")
    done = finish_step(module, root, *(("--convergence", convergence) if phase == "check" else ()))
    assert done.code == 0, done.describe()
    return done.json


def status(module, root: Path) -> dict:
    result = drive(module, root, "status")
    assert result.code == 0, result.out
    return result.json


# ======================================================== arguments and output


START = ["start", "--spec", "001-alpha", "--phase", "plan", "--agent", "claude"]
FINISH = ["finish", "--id", "1", "--status", "completed", "--summary", "s"]
TEST = ["test", "--spec", "001-alpha", "--agent", "claude"]
FINISH_FAILED = ["finish", "--id", "1", "--status", "failed", "--summary", "s", *FAILED]


def changed_argv(argv: list[str], **values) -> list[str]:
    """argv with the value after --name replaced, or without the option when the value is None."""
    result = list(argv)
    for name, value in values.items():
        index = result.index("--" + name.replace("_", "-"))
        result[index:index + 2] = [] if value is None else [result[index], value]
    return result


@pytest.mark.parametrize("argv", [
    [], ["nope"], ["status", "extra"], ["status", "--ignore-checklists"], ["test"], ["abandon", "--id", "1", "--force"],
    [*TEST, "--spec", "001-alpha"],
    TEST[:3], changed_argv(TEST, agent="codex"), changed_argv(TEST, spec=None), [*TEST, "--agent", "agy"], ["abandon"], ["abandon", "--id", "x"],
    START[:-1], [*START, "--ignore-checklists", "--ignore-checklists"],
    *[changed_argv(START, **{name: None}) for name in ("spec", "phase", "agent")],
    changed_argv(START, spec="../x"), changed_argv(START, phase="test"), changed_argv(START, agent="codex"),
    [*START, "--model", "opus"], [*START, "--reason", "Design work."],
    *[changed_argv(FINISH, **{name: None}) for name in ("id", "status", "summary")],
    changed_argv(FINISH, id="0"), changed_argv(FINISH, id="-1"), changed_argv(FINISH, id="1.0"),
    changed_argv(FINISH, status="done"), changed_argv(FINISH, summary="x" * 1001),
    changed_argv(FINISH, summary="a\nb"), changed_argv(FINISH, summary=""),
    [*FINISH, "--tasks", "T001"], [*FINISH, *FAILED], [*FINISH, "--kind", "other"], [*FINISH, "--convergence", "maybe"],
    *[changed_argv(FINISH_FAILED, **{name: None}) for name in ("kind", "step", "failure_reason")],
    changed_argv(FINISH_FAILED, kind="bug"), changed_argv(FINISH_FAILED, step="x" * 201),
    changed_argv(FINISH_FAILED, failure_reason="x" * 1001), changed_argv(FINISH_FAILED, failure_reason="a\rb"),
    [*FINISH_FAILED, "--tasks", "T1"], [*FINISH_FAILED, "--tasks", "T001,"], [*FINISH_FAILED, "--tasks", ""],
    [*FINISH_FAILED, "--convergence", "converged"],
])
def test_usage_errors(drive_module, tmp_path, argv):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    before = tree_snapshot(root)
    result = drive(drive_module, root, *argv)
    assert result.code == 1
    data = result.json
    assert data["reason"] == "usage"
    assert result.err.decode("utf-8").strip() == data["error"]
    assert tree_snapshot(root) == before


@pytest.mark.parametrize("command", ["run", "watch", "cancel", "finalize", "brief", "batch-start", "batch-end",
                                     "_drive", "keep-plan", "clear"])
def test_removed_commands_are_usage(drive_module, tmp_path, command):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    result = drive(drive_module, root, command)
    assert (result.code, result.json["reason"]) == (1, "usage")


STATUS_KEYS = ["speckit", "agents", "git", "branch", "own_dir", "locked", "holder", "open_step",
               "last_attempt", "dirty",
               "leftovers", "specs", "next"]


def test_output_is_one_utf8_json_object_with_lf_and_indent_two(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    result = drive(drive_module, root, "status")
    assert result.code == 0, result.describe()
    text = result.out.decode("utf-8")
    assert text.endswith("}\n") and "\r" not in text
    assert text == json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n"
    assert list(result.json) == STATUS_KEYS


def test_non_ascii_is_kept_as_is(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 0)}})
    write_state(root, blank_state(attempts=[attempt(report={"status": "completed", "summary": "完成設計。"})]))
    out = drive(drive_module, root, "status").out.decode("utf-8")
    assert "\\u" not in out


def test_the_script_needs_no_other_skill(tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    skills = tmp_path / "skills-copy"
    shutil.copytree(SCRIPT.parent.parent, skills / "sdd-drive", ignore=shutil.ignore_patterns("__pycache__"))
    done = drive_real(root, "status", script=skills / "sdd-drive" / "scripts" / "sdd_drive.py")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.decode("utf-8"))["next"]["action"] == "start"


def test_real_script_runs_through_uv(tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    done = drive_real(root, "status")
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout.decode("utf-8"))
    assert data["next"]["action"] == "start"
    text = done.stdout.decode("utf-8")
    assert str(tmp_path) not in text and str(Path.home()) not in text


def test_no_output_holds_an_absolute_home_path(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    outputs = [drive(drive_module, root, "status").text, start_step(drive_module, root, "001-alpha", "plan").text,
               (root / ".specify/sdd-drive/brief.md").read_text(encoding="utf-8")]
    outputs.append(finish_step(drive_module, root, *FAILED, status="failed").text)
    for text in outputs:
        assert os.environ["HOME"] not in text
        assert str(root) not in text


# ======================================================== own folder and atomic writes


def test_own_dir_none_ours_conflict(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    assert status(drive_module, root)["own_dir"] == "none"
    write_state(root, blank_state())
    assert status(drive_module, root)["own_dir"] == "ours"
    (root / ".specify" / "sdd-drive" / "lock").write_bytes(b"")
    (root / ".specify" / "sdd-drive" / ".state.json.abc.tmp").write_bytes(b"{}")
    assert status(drive_module, root)["own_dir"] == "ours"
    for name in ("open-step.json", "brief.md", "plan-inputs.json", ".open-step.json.a.tmp", ".brief.md.b.tmp",
                 "..gitignore.def.tmp"):
        (root / ".specify" / "sdd-drive" / name).write_bytes(b"")
    assert status(drive_module, root)["own_dir"] == "ours"
    for name in (".other.jkl.tmp", "cancel", "batches.json", "plan-handover.json"):  # the last three are of schema 1
        stranger = root / ".specify" / "sdd-drive" / name
        stranger.write_bytes(b"")
        assert drive(drive_module, root, "status").json["own_dir"] == "conflict", name
        stranger.unlink()


@pytest.mark.parametrize("change", ["stranger", "gitignore", "folder"])
def test_own_dir_conflict(drive_module, tmp_path, change):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_state(root, blank_state())
    folder = root / ".specify" / "sdd-drive"
    if change == "stranger":
        (folder / "notes.txt").write_bytes(b"mine")
    elif change == "gitignore":
        (folder / ".gitignore").write_bytes(b"*\n")
    else:
        (folder / "sub").mkdir()
    before = tree_snapshot(root)
    result = drive(drive_module, root, "status")
    assert (result.code, result.json["reason"], result.json["own_dir"]) == (1, "conflict", "conflict")
    for argv in (TEST, START, FINISH):
        result = drive(drive_module, root, *argv)
        assert (result.code, result.json["reason"]) == (1, "conflict"), argv
    assert tree_snapshot(root) == before


def test_own_dir_ignores_entries_that_vanish_while_it_is_read(drive_module, tmp_path, monkeypatch):
    """A command renames its temporary file over state.json and removes open-step.json while status lists the folder.

    Before the fix such an entry was seen as "not a regular file" and every reader stopped with conflict.
    """
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_state(root, blank_state())
    folder = root / ".specify" / "sdd-drive"
    real_iterdir = Path.iterdir

    def iterdir_with_ghosts(self):
        yield from real_iterdir(self)
        if self == folder:
            yield folder / ".state.json.gone.tmp"
            yield folder / "open-step.json"

    monkeypatch.setattr(Path, "iterdir", iterdir_with_ghosts)
    assert drive_module.own_dir_state(root) == "ours"
    assert status(drive_module, root)["own_dir"] == "ours"


def test_own_dir_stays_ours_while_state_is_rewritten(drive_module, tmp_path):
    """A writer thread replaces state.json over and over; no read may see conflict or an unreadable file."""
    import threading

    root = make_project(tmp_path, specs={"001-alpha": {}})
    state = drive_module.empty_state()
    drive_module.save_state(root, state)
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            drive_module.save_state(root, state)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            assert drive_module.own_dir_state(root) == "ours"
            assert drive_module.load_state(root) is not None
    finally:
        stop.set()
        thread.join()


def test_state_reads_and_writes_wait_out_windows_sharing_violations(drive_module, tmp_path, monkeypatch):
    """Windows refuses to replace an open file and to open a file being replaced; both sides retry briefly."""
    root = make_project(tmp_path, specs={"001-alpha": {}})
    m = drive_module
    m.save_state(root, m.empty_state())
    monkeypatch.setattr(m, "WINDOWS", True)
    failures = {"replace": 3, "read": 3}
    real_replace, real_read_bytes = os.replace, Path.read_bytes

    def busy_replace(src, dst):
        if failures["replace"]:
            failures["replace"] -= 1
            raise PermissionError(13, "Access is denied", str(dst))
        return real_replace(src, dst)

    def busy_read_bytes(self):
        if self.name == "state.json" and failures["read"]:
            failures["read"] -= 1
            raise PermissionError(13, "Permission denied", str(self))
        return real_read_bytes(self)

    monkeypatch.setattr(m.os, "replace", busy_replace)
    monkeypatch.setattr(Path, "read_bytes", busy_read_bytes)
    state = blank_state(attempts=[attempt(1)])
    m.save_state(root, state)
    assert m.load_state(root) == state
    assert failures == {"replace": 0, "read": 0}
    assert not [p.name for p in (root / ".specify" / "sdd-drive").iterdir() if p.name.endswith(".tmp")]


def test_permission_errors_are_not_retried_outside_windows(drive_module, tmp_path, monkeypatch):
    m = drive_module
    monkeypatch.setattr(m, "WINDOWS", False)
    seen = []

    def refuse():
        seen.append(1)
        raise PermissionError(13, "Permission denied")

    with pytest.raises(PermissionError):
        m.shared(refuse)
    assert seen == [1]
    monkeypatch.setattr(m, "WINDOWS", True)
    monkeypatch.setattr(m, "SHARING_SECONDS", 0.1)
    seen.clear()
    with pytest.raises(PermissionError):
        m.shared(refuse)
    assert len(seen) > 1


def test_state_write_replaces_through_a_temporary_file(drive_module, tmp_path, monkeypatch):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_state(root, blank_state())
    before = state_file(root).read_bytes()

    def broken(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(drive_module.os, "replace", broken)
    result = drive(drive_module, root, *START)
    assert (result.code, result.json["reason"]) == (1, "os-error")
    assert state_file(root).read_bytes() == before
    assert [p.name for p in state_file(root).parent.iterdir() if p.name.endswith(".tmp")] == []


def test_atomic_write_leaves_no_temporary_file(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    assert drive(drive_module, root, *START).code == 0
    assert [p.name for p in state_file(root).parent.iterdir() if p.name.endswith(".tmp")] == []


# ======================================================== lock


def test_held_lock_refuses_writers_but_not_status(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 1)}})
    write_state(root, blank_state(attempts=[attempt(1, phase="implement")]))
    with hold_lock(root):
        data = status(drive_module, root)
        assert data["locked"] is True and data["next"]["action"] == "test"
        before = snapshot_without_lock(root)
        assert LOCK_REL not in before and ".specify/sdd-drive/state.json" in before
        for argv in (START, FINISH, TEST, ["abandon", "--id", "1"]):
            result = drive(drive_module, root, *argv)
            assert (result.code, result.json["reason"]) == (1, "locked"), argv
        assert snapshot_without_lock(root) == before
        assert (root / LOCK_REL).is_file()
    assert status(drive_module, root)["locked"] is False


def test_windows_lock_reads_refuses_like_windows(tmp_path, monkeypatch):
    """The simulation itself: open succeeds, read fails, other files are untouched, tree_snapshot fails without
    exclude and succeeds with it."""
    root = tmp_path / "proj"
    write_tree(root, {LOCK_REL: "", "other.txt": "x"})
    with windows_lock_reads(monkeypatch, root):
        with open(root / LOCK_REL, "rb") as handle:
            handle.seek(0)
            assert isinstance(handle.fileno(), int)
            with pytest.raises(PermissionError):
                handle.read()
        with pytest.raises(PermissionError):
            (root / LOCK_REL).read_bytes()
        assert (root / "other.txt").read_bytes() == b"x"
        with pytest.raises(PermissionError):
            tree_snapshot(root)
        assert set(tree_snapshot(root, exclude=(LOCK_REL,))) == {".specify", ".specify/sdd-drive", "other.txt"}


def test_script_never_reads_the_lock_file_while_it_is_held(drive_module, tmp_path, monkeypatch):
    """On Windows a locked byte range cannot be read; the fingerprint, the tree hashes and status must skip it."""
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 1)}})
    write_state(root, blank_state(attempts=[attempt(1, phase="implement")]))
    with hold_lock(root):
        assert (root / LOCK_REL).is_file()
        (root / "specs" / "001-alpha" / "dirty.txt").write_bytes(b"x")
        assert drive_module.worktree_fingerprint(root).startswith("sha256:")
        hashes = drive_module.tree_hashes(root, True)
        assert not any(k.startswith(".specify/sdd-drive") for k in hashes)
        assert drive_module.own_dir_state(root) == "ours"
        assert status(drive_module, root)["locked"] is True


class FakeMsvcrt:
    """msvcrt.locking on top of flock, so the Windows branch of Lock runs here; it also checks how it is called."""
    LK_UNLCK, LK_NBLCK = 0, 2

    def __init__(self):
        self.calls = []

    def locking(self, fd, mode, nbytes):
        import fcntl

        self.calls.append((mode, nbytes, os.lseek(fd, 0, os.SEEK_CUR)))
        assert nbytes == 1 and os.lseek(fd, 0, os.SEEK_CUR) == 0, "lock byte 0 of the file"
        if mode == self.LK_NBLCK:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PermissionError(13, "Permission denied") from None
        elif mode == self.LK_UNLCK:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            raise AssertionError(f"unexpected mode {mode}")


def test_windows_lock_branch(drive_module, tmp_path, monkeypatch):
    """Elsewhere FakeMsvcrt stands in for msvcrt; on Windows the real one is used."""
    m = drive_module
    root = make_project(tmp_path, specs={"001-alpha": {}})
    fake = FakeMsvcrt()
    if os.name != "nt":
        monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(m, "WINDOWS", True)
    assert m.lock_held(root) is False and not (root / LOCK_REL).exists()  # the probe never creates the file
    first = m.Lock(root)
    assert first.try_acquire() is True
    assert m.lock_held(root) is True
    assert m.Lock(root).try_acquire() is False
    first.release()
    assert m.lock_held(root) is False
    second = m.Lock(root)
    assert second.acquire(1) is True
    second.release()
    if os.name != "nt":
        assert {mode for mode, _, _ in fake.calls} == {fake.LK_NBLCK, fake.LK_UNLCK}


def test_lock_is_released_when_the_holder_is_killed(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    with hold_lock(root) as (holder, pid):
        assert status(drive_module, root)["locked"] is True
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))  # on Windows SIGTERM is TerminateProcess
        holder.wait(timeout=30)
        # Windows may release the lock of a killed process a little later.
        deadline = time.monotonic() + 30
        while (locked := status(drive_module, root)["locked"]) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert locked is False


def test_status_does_not_create_the_lock(drive_module, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    before = tree_snapshot(root)
    status(drive_module, root)
    assert tree_snapshot(root) == before


# ======================================================== git and protected files


@pytest.fixture
def m(drive_module):
    return drive_module


def test_git_and_non_git_projects(m, tmp_path):
    assert m.is_git(make_project(tmp_path, "a")) is True
    plain = make_project(tmp_path, "b", git=False, specs={"001-alpha": {}})
    assert m.is_git(plain) is False
    data = status(m, plain)
    assert data["git"] is False and data["dirty"] == [] and data["branch"] is None and data["next"]["branch"] is None


def test_dirty_paths_exclude_feature_json_our_folder_and_ignored(m, tmp_path):
    root = make_project(tmp_path)
    write_tree(root, {".gitignore": "build/\n"})
    commit_all(root)
    write_tree(root, {".specify/feature.json": "{}", ".specify/sdd-drive/.gitignore": OWN_GITIGNORE.decode(),
                      "build/out.bin": "x", "new dir/untracked.txt": "u", "README.md": "changed"})
    assert m.dirty_paths(root) == ["README.md", "new dir/untracked.txt"]


def test_dirty_secret_paths_are_hidden_in_status(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    commit_all(root)
    write_tree(root, {f"notes-{SECRET_VALUE}.txt": "x"})
    data = status(m, root)
    assert data["dirty"] == ["(not shown)"]


def test_worktree_fingerprint(m, tmp_path):
    root = make_project(tmp_path)
    clean = m.worktree_fingerprint(root)
    assert clean.startswith("sha256:") and len(clean) == 71
    write_tree(root, {"a.txt": "one\n"})
    first = m.worktree_fingerprint(root)
    assert first != clean and first == m.worktree_fingerprint(root)
    write_tree(root, {"a.txt": "two\n"})
    assert m.worktree_fingerprint(root) != first
    write_tree(root, {"a.txt": "one\r\n"})
    crlf = m.worktree_fingerprint(root)
    assert crlf == m.worktree_fingerprint(root)
    assert m.worktree_fingerprint(make_project(tmp_path, "plain", git=False)) is None


def test_remote_refs_snapshot_changes_on_push(m, tmp_path):
    root = make_project(tmp_path)
    bare_remote(tmp_path, root)
    before = m.remote_refs(root)
    # Since git 2.48 a fetch also creates refs/remotes/origin/HEAD.
    assert set(before) - {"refs/remotes/origin/HEAD"} == {f"refs/remotes/origin/{branch_of(root)}"}
    assert set(before.values()) == {head_of(root)}
    write_tree(root, {"x.txt": "x"})
    commit_all(root)
    git_run(root, "push", "--quiet", "origin", "HEAD")
    assert m.remote_refs(root) != before


def branch_of(root):
    return git_run(root, "rev-parse", "--abbrev-ref", "HEAD").strip()


def test_branch_create_stay_switch_and_diverged(m, tmp_path):
    root = make_project(tmp_path)
    start = branch_of(root)
    m.prepare_branch(root, "001-alpha")
    assert branch_of(root) == "001-alpha"
    m.prepare_branch(root, "001-alpha")
    assert branch_of(root) == "001-alpha"
    write_tree(root, {"a.txt": "a"})
    commit_all(root)
    m.prepare_branch(root, "002-beta")  # created from the current HEAD: stacked on 001
    assert branch_of(root) == "002-beta"
    assert git_run(root, "merge-base", "--is-ancestor", "001-alpha", "002-beta") == ""
    git_run(root, "switch", "--quiet", "-c", "003-gamma", start)
    git_run(root, "switch", "--quiet", "001-alpha")
    # 003-gamma is at the start commit, HEAD (001-alpha) is not its ancestor: diverged.
    head_before = head_of(root)
    with pytest.raises(m.Failure) as error:
        m.prepare_branch(root, "003-gamma")
    assert error.value.reason == "branch-diverged"
    assert branch_of(root) == "001-alpha" and head_of(root) == head_before
    git_run(root, "switch", "--quiet", start)
    m.prepare_branch(root, "001-alpha")  # start is an ancestor of 001-alpha
    assert branch_of(root) == "001-alpha"
    assert start != "001-alpha"


@pytest.mark.parametrize("existing,expected", [
    (None, {"feature_directory": "specs/001-alpha"}),
    ('{"feature_directory": "specs/000-old", "other": 1}', {"feature_directory": "specs/001-alpha", "other": 1}),
    ("[1, 2]", {"feature_directory": "specs/001-alpha"}),
    ("not json", {"feature_directory": "specs/001-alpha"}),
])
def test_feature_json_keeps_other_keys(m, tmp_path, existing, expected):
    root = make_project(tmp_path)
    if existing is not None:
        write_tree(root, {".specify/feature.json": existing})
    m.set_feature_directory(root, "001-alpha")
    assert json.loads((root / ".specify/feature.json").read_text(encoding="utf-8")) == expected


@pytest.mark.parametrize("rel", [".specify/memory/constitution.md", "specs/001-alpha/spec.md",
                                 ".specify/templates/plan-template.md", ".specify/scripts/bash/common.sh",
                                 ".specify/integrations/x.json", ".specify/workflows/w/workflow.yml",
                                 ".specify/integration.json", ".specify/init-options.json",
                                 ".claude/skills/speckit-plan/SKILL.md", ".claude/skills/speckit-new/extra.md",
                                 ".agents/skills/speckit-plan/SKILL.md", ".agents/skills/speckit-new/extra.md"])
def test_protected_files_changes_are_listed(m, tmp_path, rel):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    before = m.protected_hashes(root)
    write_tree(root, {rel: "changed\n"})
    assert m.changed_keys(before, m.protected_hashes(root)) == [rel]


def test_unprotected_files_are_not_listed(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True}})
    before = m.protected_hashes(root)
    write_tree(root, {"specs/001-alpha/plan.md": "x", ".claude/skills/other/SKILL.md": "x", "src/a.py": "x",
                      ".specify/scripts/__pycache__/a.pyc": "x", ".agents/skills/speckit-plan/x/__pycache__/b.pyc": "x"})
    assert m.changed_keys(before, m.protected_hashes(root)) == []


# ======================================================== spec state


def test_only_numbered_spec_folders_in_number_order(m, tmp_path):
    root = make_project(tmp_path, specs={"010-ten": {}, "002-two": {}, "20261121-101010-stamp": {}})
    write_tree(root, {"specs/notes/spec.md": "x", "specs/005-empty/readme.md": "x"})
    assert m.spec_dirs(root) == ["002-two", "010-ten", "20261121-101010-stamp"]


def test_plan_not_generated_cases(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    assert m.plan_generated(root, "001-alpha") is False
    template = (root / ".specify/templates/plan-template.md").read_text(encoding="utf-8")
    write_tree(root, {"specs/001-alpha/plan.md": template})
    assert m.plan_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/plan.md": template.replace("\n", "\r\n")})
    assert m.plan_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/plan.md": "# Implementation Plan: [FEATURE]\n\nfilled a bit\n"})
    assert m.plan_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/plan.md": plan_text("001-alpha")})
    assert m.plan_generated(root, "001-alpha") is True


def test_tasks_not_generated_cases(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True}})
    assert m.tasks_generated(root, "001-alpha") is False
    template = (root / ".specify/templates/tasks-template.md").read_text(encoding="utf-8")
    write_tree(root, {"specs/001-alpha/tasks.md": template})
    assert m.tasks_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/tasks.md": "# Tasks: [FEATURE NAME]\n\n- [ ] T001 x\n"})
    assert m.tasks_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/tasks.md": "# Tasks: alpha\n\nNo task lines yet.\n"})
    assert m.tasks_generated(root, "001-alpha") is False
    write_tree(root, {"specs/001-alpha/tasks.md": tasks_text("001-alpha", 2)})
    assert m.tasks_generated(root, "001-alpha") is True


def test_task_line_format(m, tmp_path):
    text = "\n".join(["- [ ] T001 a", "- [x] T002 b", "  - [X] T0003 c", "- [ ] T01 too short", "* [ ] T004 star",
                      "- [ ]T005 no space", "- [x] T006"]) + "\n"
    assert m.task_entries(text) == [("T001", False), ("T002", True), ("T0003", True), ("T006", True)]


@pytest.mark.parametrize("specs,expected", [
    ({}, ("not-started", "plan", 0, 0)),
    ({"plan": True}, ("planned", "tasks", 0, 0)),
    ({"plan": True, "tasks": (3, 0)}, ("tasked", "implement", 3, 3)),
    ({"plan": True, "tasks": (3, 1)}, ("implementing", "implement", 3, 2)),
])
def test_states_before_all_tasks_are_checked(m, tmp_path, specs, expected):
    root = make_project(tmp_path, specs={"001-alpha": specs})
    row = status(m, root)["specs"][0]
    assert (row["state"], row["next_phase"], row["tasks_total"], row["tasks_open"]) == expected
    assert list(row) == ["spec", "state", "next_phase", "tasks_total", "tasks_open", "failures"]


@pytest.mark.parametrize("line,expected", [
    ("**Testing**: `uv run --with pytest pytest` and more `x`", ("uv run --with pytest pytest", None)),
    ("**Testing**: pytest", (None, "missing")),
    ("**Testing**: ``", (None, "placeholder")),
    ("**Testing**: `  `", (None, "placeholder")),
    ("**Testing**: `N/A`", (None, "placeholder")),
    ("**Testing**: `None`", (None, "placeholder")),
    ("**Testing**: `tbd`", (None, "placeholder")),
    ("**Testing**: `pytest --password=hunter2`", (None, "secret")),
    ("No testing line", (None, "missing")),
])
def test_test_command_extraction(m, tmp_path, line, expected):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": f"# Plan: alpha\n\n{line}\n"}})
    assert m.test_command(root, "001-alpha") == expected


def test_tasks_hash_format_and_newline_normalisation(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 0)}})
    value = m.tasks_hash(root, "001-alpha")
    assert value.startswith("sha256:") and len(value) == 71
    path = root / "specs/001-alpha/tasks.md"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert m.tasks_hash(root, "001-alpha") == value


def test_state_is_recomputed_from_the_files_every_time(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 0)}})
    assert status(m, root)["specs"][0]["state"] == "tasked"
    add_spec(root, "001-alpha", plan=True, tasks=(2, 1))
    assert status(m, root)["specs"][0]["state"] == "implementing"


# ======================================================== status


def test_status_prerequisite_order(m, tmp_path):
    plain = tmp_path / "nothing"
    plain.mkdir()
    result = drive(m, plain, "status")
    assert (result.code, result.json["reason"], result.json["speckit"]) == (3, "speckit-missing", "missing")
    assert list(result.json) == [*STATUS_KEYS, "error", "reason"]
    partial = make_project(tmp_path, "partial", skills=("speckit-plan",))
    result = drive(m, partial, "status")
    assert (result.code, result.json["reason"], result.json["speckit"]) == (3, "speckit-incomplete", "incomplete")
    missing = {"missing": ["speckit-tasks", "speckit-implement", "speckit-converge"]}
    assert result.json["agents"] == {"claude": missing, "agy": missing}
    empty = make_project(tmp_path, "empty")
    assert drive(m, empty, "status").json["reason"] == "no-specs"


@pytest.mark.parametrize("present,absent", [("claude", "agy"), ("agy", "claude")])
def test_one_complete_agent_is_enough(m, tmp_path, present, absent):
    root = make_project(tmp_path, specs={"001-alpha": {}}, agents=(present,))
    data = status(m, root)
    assert data["speckit"] == "ok"
    assert data["agents"] == {name: {"missing": list(SPECKIT_SKILLS) if name == absent else []} for name in AGENTS}
    before = tree_snapshot(root)
    result = start_step(m, root, "001-alpha", "plan", absent)
    assert (result.code, result.json["reason"], result.json["agents"]) == (3, "speckit-incomplete", data["agents"])
    assert "/sdd-update" in result.json["error"] and tree_snapshot(root) == before
    assert start_step(m, root, "001-alpha", "plan", present).code == 0


def test_conflict_is_reported_before_the_records(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_state(root, blank_state())
    state_file(root).write_bytes(b"broken")
    (root / ".specify/sdd-drive/stranger").write_bytes(b"x")
    assert drive(m, root, "status").json["reason"] == "conflict"


def test_next_is_decided_by_the_first_unfinished_spec_only(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True}, "002-beta": {}})
    data = status(m, root)
    assert data["next"]["spec"] == "001-alpha" and data["next"]["phase"] == "tasks"
    assert [row["spec"] for row in data["specs"]] == ["001-alpha", "002-beta"]


def test_next_fields(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True}})
    write_state(root, blank_state(attempts=[attempt(1), attempt(2, phase="tasks", outcome="failed")]))
    nxt = status(m, root)["next"]
    assert list(nxt) == ["action", "spec", "phase", "branch", "retry", "failures", "test_command", "covers",
                         "checklists"]
    assert nxt == {"action": "start", "spec": "001-alpha", "phase": "tasks", "branch": "001-alpha", "retry": "failed",
                   "failures": {"tasks": 1}, "test_command": None, "covers": None, "checklists": None}


def test_next_none_when_every_spec_is_done(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 1)}})
    write_state(root, blank_state(attempts=[
        attempt(1, phase="check", convergence="converged", tasks_hash=hash_of(m, root, "001-alpha"))]))
    data = status(m, root)
    assert data["specs"][0]["state"] == "done"
    assert data["next"] == {key: ("none" if key == "action" else None) for key in data["next"]}


def test_status_shows_uncommitted_changes_of_git_projects(m, tmp_path):
    plain = make_project(tmp_path, "plain", git=False, specs={"001-alpha": {}})
    data = status(m, plain)
    assert (data["git"], data["dirty"], data["leftovers"]) == (False, [], False)
    root = make_project(tmp_path, "repo", specs={"001-alpha": {}})
    write_tree(root, {"mine.txt": "x"})
    data = status(m, root)
    assert data["dirty"] == ["mine.txt"] and data["leftovers"] is False


def test_status_writes_nothing(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 1)}})
    write_state(root, blank_state(attempts=[attempt(1)]))
    before = tree_snapshot(root)
    for _ in range(2):
        status(m, root)
    assert tree_snapshot(root) == before


# ======================================================== a step that did not pass is done again (research.md R7)


PLANNED, TASKED, STARTED, CHECKED = ({"plan": True}, {"plan": True, "tasks": (2, 0)}, {"plan": True, "tasks": (2, 1)},
                                     {"plan": True, "tasks": (2, 2)})


@pytest.mark.parametrize("outcome", ["failed", "verify-failed", "abandoned"])
@pytest.mark.parametrize("files,last,phase", [
    (PLANNED, "plan", "plan"), (TASKED, "plan", "implement"), (TASKED, "tasks", "tasks"), (STARTED, "tasks", "implement"),
    (STARTED, "implement", "implement"), (CHECKED, "implement", "implement"), (CHECKED, "check", "test"),
    (CHECKED, "plan", "test"),
    ({}, "tasks", "plan"), ({}, "implement", "plan"), (PLANNED, "implement", "tasks"),  # what it builds on is gone
])
def test_the_same_step_comes_next(m, tmp_path, outcome, files, last, phase):
    root = make_project(tmp_path, specs={"001-alpha": files, "002-beta": {}})
    write_state(root, blank_state(attempts=[attempt(1, phase=last, outcome=outcome)]))
    data = status(m, root)
    repeated = phase == last
    assert (data["next"]["spec"], data["next"]["phase"]) == ("001-alpha", phase)
    assert data["next"]["retry"] == (outcome if repeated else None)
    assert (data["specs"][0]["state"] == "failed") is (repeated and outcome != "abandoned")
    assert data["specs"][0]["failures"] == ({} if outcome == "abandoned" else {last: 1})


def test_a_failed_check_is_repeated_while_the_test_still_counts(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": CHECKED})
    test = test_record("001-alpha", hash_of(m, root, "001-alpha"), head=head_of(root))
    write_state(root, blank_state(attempts=[attempt(1, phase="check", outcome="verify-failed")], tests=[test]))
    data = status(m, root)
    assert (data["next"]["phase"], data["next"]["retry"], data["specs"][0]["state"]) == (
        "check", "verify-failed", "failed")


def test_a_finished_spec_is_not_done_again(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": CHECKED})
    done = attempt(1, phase="check", convergence="converged", tasks_hash=hash_of(m, root, "001-alpha"))
    write_state(root, blank_state(attempts=[done, attempt(2, phase="implement", outcome="failed")]))
    assert status(m, root)["next"]["action"] == "none"


# ======================================================== start


def without_own(root: Path) -> dict:
    return {k: v for k, v in tree_snapshot(root).items() if not k.startswith(".specify/sdd-drive")}


@pytest.mark.parametrize("agent", AGENTS)
def test_start_prepares_and_records(m, tmp_path, agent):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_tree(root, {".specify/feature.json": '{"feature_directory": "specs/000-x", "keep": true}'})
    start_head = head_of(root)
    result = start_step(m, root, "001-alpha", "plan", agent)
    assert result.code == 0, result.describe()
    started = read_state(root)["attempts"][0]["started_at"]
    assert result.json == {
        "id": 1, "spec": "001-alpha", "phase": "plan", "branch": "001-alpha", "agent": agent,
        "started_at": started, "continues": False,
        "brief": ".specify/sdd-drive/brief.md",
        "prompt": "Read .specify/sdd-drive/brief.md in the project root and do exactly what it says. It must be for "
                  "step 1; otherwise stop and say so."}
    assert list(result.json) == ["id", "spec", "phase", "branch", "agent", "started_at", "continues", "brief", "prompt"]
    assert read_state(root)["attempts"] == [attempt(1, agent=agent, started_at=started, outcome=None)]
    assert json.loads((root / ".specify/feature.json").read_text(encoding="utf-8")) == {
        "feature_directory": "specs/001-alpha", "keep": True}
    assert branch_of(root) == "001-alpha" and head_of(root) == start_head
    assert (root / ".specify/sdd-drive/brief.md").read_text(encoding="utf-8").startswith(
        "Step 1: plan of specs/001-alpha\n")
    assert git_run(root, "status", "--porcelain").strip() == ""


def test_start_without_git(m, tmp_path):
    root = make_project(tmp_path, git=False, specs={"001-alpha": {"plan": True}})
    result = start_step(m, root, "001-alpha", "tasks").json
    assert result["branch"] is None
    assert run_result(m, root, "001-alpha", "tasks")["outcome"] == "succeeded"


def run_result(m, root, spec, phase):
    """The work and finish of a step that is already started."""
    good_work(root, spec, phase)
    return finish_step(m, root).json


def refused(m, root: Path, reason: str, argv: list[str], **fields) -> dict:
    """The command is refused with reason and changes neither the project, the branch nor the records."""
    before, branch = without_own(root), branch_of(root)
    records = state_file(root).read_bytes() if state_file(root).exists() else None
    result = drive(m, root, *argv)
    assert (result.code, result.json["reason"]) == (1, reason), result.describe()
    assert {key: result.json[key] for key in fields} == fields
    assert (without_own(root), branch_of(root)) == (before, branch)
    assert (state_file(root).read_bytes() if state_file(root).exists() else None) == records
    return result.json


def test_start_refuses_what_is_not_next(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}, "002-beta": {}})
    for values in ({"spec": "002-beta"}, {"phase": "tasks"}, {"phase": "check"}, {"spec": "009-none"}):
        refused(m, root, "not-next", changed_argv(START, **values))
    add_spec(root, "001-alpha", plan=True, tasks=(1, 1))
    commit_all(root)
    refused(m, root, "not-next", changed_argv(START, phase="implement"))  # the next step is a test


def test_start_refuses_a_dirty_tree_and_keeps_it(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_tree(root, {"mine.txt": "my work\n"})
    refused(m, root, "dirty", START, dirty=["mine.txt"])


def test_start_refuses_a_diverged_branch(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    start = branch_of(root)
    git_run(root, "switch", "--quiet", "-c", "001-alpha")
    write_tree(root, {"other.txt": "x"})
    commit_all(root)
    git_run(root, "switch", "--quiet", start)
    write_tree(root, {"mine.txt": "x"})
    commit_all(root)
    refused(m, root, "branch-diverged", START)


def test_start_refuses_while_a_step_is_open(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    start_step(m, root, "001-alpha", "plan", "agy")
    opened = {"id": 1, "spec": "001-alpha", "phase": "plan", "agent": "agy",
              "started_at": read_state(root)["attempts"][0]["started_at"]}
    data = refused(m, root, "step-open", START, open_step=opened)
    assert "agy" in data["error"] and opened["started_at"] in data["error"]
    data = status(m, root)
    assert data["open_step"] == opened
    assert data["next"] == {key: {"action": "step-open", "spec": "001-alpha", "phase": "plan"}.get(key)
                            for key in data["next"]}


def test_the_refusals_of_start_come_in_the_documented_order(m, tmp_path):
    """Every problem exists at once; each is removed after it was reported."""
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 0)}})
    start = branch_of(root)
    git_run(root, "switch", "--quiet", "-c", "001-alpha")
    commit_all(root, "diverged")
    git_run(root, "switch", "--quiet", start)
    write_tree(root, {"specs/001-alpha/checklists/ux.md": "- [ ] CHK001 a\n"})
    commit_all(root)
    write_tree(root, {"mine.txt": "x"})
    write_state(root, blank_state(attempts=[attempt(1, phase="tasks", outcome=None)]))
    implement = changed_argv(START, phase="implement")
    with hold_lock(root):
        assert drive(m, root, *START).json["reason"] == "locked"
    refused(m, root, "step-open", START)
    write_state(root, blank_state())
    refused(m, root, "not-next", START)
    refused(m, root, "dirty", implement)
    (root / "mine.txt").unlink()
    refused(m, root, "checklists-open", implement)
    refused(m, root, "branch-diverged", [*implement, "--ignore-checklists"])
    git_run(root, "branch", "--quiet", "-D", "001-alpha")
    assert drive(m, root, *implement, "--ignore-checklists").code == 0


# ======================================================== finish


ready = {"plan": {}, "tasks": {"plan": True}, "implement": {"plan": True, "tasks": (3, 0)},
         "check": {"plan": True, "tasks": (3, 3)}}


def project_at(m, tmp_path: Path, phase: str, remote: bool = False, git: bool = True) -> Path:
    """A project whose next step is phase of 001-alpha, on the branch of that spec."""
    root = make_project(tmp_path, git=git, specs={"001-alpha": ready[phase], "002-beta": {}})
    if git:
        git_run(root, "switch", "--quiet", "-c", "001-alpha")
    if remote:
        bare_remote(tmp_path, root)
    before = {"implement": "tasks", "check": "implement"}.get(phase)
    attempts = [attempt(1, phase=before, task_ids=["T001", "T002", "T003"])] if before else []
    tests = [test_record("001-alpha", hash_of(m, root, "001-alpha"), head=head_of(root) if git else None)]
    write_state(root, blank_state(attempts=attempts, tests=tests if phase == "check" else []))
    return root


TASKS_MD = "specs/001-alpha/tasks.md"
CONVERGENCE = "\n## Phase 9: Convergence\n\n- [ ] T004 Add the retry per FR-008 (missing)\n- [ ] T005 Drop the cache\n"


def write(rel: str, text: str = "changed\n"):
    return lambda root, spec, phase: write_tree(root, {rel: text})


def append(text: str = CONVERGENCE):
    return lambda root, spec, phase: write_tree(root, {TASKS_MD: (root / TASKS_MD).read_bytes() + text.encode("utf-8")})


def replace(old: str, new: str):
    def work(root, spec, phase):
        write_tree(root, {TASKS_MD: (root / TASKS_MD).read_text(encoding="utf-8").replace(old, new)})
    return work


def nothing(root, spec, phase):
    pass


def switch(root, spec, phase):
    git_run(root, "switch", "--quiet", "-c", "elsewhere")


def push(root, spec, phase):
    commit_all(root)
    git_run(root, "push", "--quiet", "origin", "HEAD")


def both(*works):
    def work(root, spec, phase):
        for part in works:
            part(root, spec, phase)
    return work


def template(name: str):
    def work(root, spec, phase):
        write_tree(root, {f"specs/{spec}/{name}.md": (root / f".specify/templates/{name}-template.md").read_bytes()})
    return work


def outcome_of(result: dict) -> tuple[str, list[tuple[str, list[str]]]]:
    return result["outcome"], [(p["code"], p["paths"]) for p in result["problems"]]


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("phase,work,problems", [
    # claimed, but not done
    ("plan", nothing, [("plan-missing", [])]),
    ("plan", template("plan"), [("plan-missing", [])]),
    ("tasks", nothing, [("tasks-missing", [])]),
    ("tasks", template("tasks"), [("tasks-missing", [])]),
    ("implement", nothing, [("tasks-unfinished", [])]),
    ("implement", both(good_work, replace("- [x] T003 Do step 3\n", "")), [("tasks-removed", [TASKS_MD])]),
    ("implement", both(good_work, replace("- [x] T002", "- [ ] T002"), replace("- [x] T003 Do step 3\n", "")),
     [("tasks-unfinished", []), ("tasks-removed", [TASKS_MD])]),
    # files nobody may change, together with a claim that is true
    *[("implement", both(good_work, write(rel)), [("protected-changed", [rel])]) for rel in (
        ".specify/memory/constitution.md", "specs/001-alpha/spec.md", "specs/002-beta/spec.md",
        "specs/002-beta/plan-input.md", "specs/001-alpha/checklists/ux.md", ".specify/templates/plan-template.md",
        ".specify/scripts/bash/common.sh", ".specify/init-options.json", ".claude/skills/speckit-plan/SKILL.md",
        ".agents/skills/speckit-plan/SKILL.md")],
    ("plan", both(good_work, write("specs/002-beta/spec.md")), [("protected-changed", ["specs/002-beta/spec.md"])]),
    ("tasks", both(good_work, switch), [("branch-changed", [])]),
    ("implement", both(switch, good_work), [("branch-changed", [])]),
    # the check may only append
    ("check", replace("- [x] T001", "- [ ] T001"), [("check-rewrote-tasks", [TASKS_MD])]),
    ("check", append("\nA note.\n"), [("check-rewrote-tasks", [TASKS_MD])]),
    ("check", replace("# Tasks", "# More tasks"), [("check-rewrote-tasks", [TASKS_MD])]),
    ("check", write("src/extra.py"), [("check-touched-files", ["src/extra.py"])]),
    ("check", both(append(), write("specs/001-alpha/plan.md")),
     [("check-touched-files", ["specs/001-alpha/plan.md"]), ("report-mismatch", [])]),
    ("check", lambda root, spec, phase: commit_all(root, "empty"), [("check-touched-files", [])]),
    ("check", write("specs/001-alpha/spec.md"),
     [("check-touched-files", []), ("protected-changed", ["specs/001-alpha/spec.md"])]),
])
def test_a_false_claim_or_a_violation_is_verify_failed(m, tmp_path, agent, phase, work, problems):
    root = project_at(m, tmp_path, phase)
    result = run_phase(m, root, "001-alpha", phase, agent, work)
    assert outcome_of(result) == ("verify-failed", problems)
    assert (result["agent"], result["counts_as_failure"], result["findings"]) == (agent, True, None)
    data = read_state(root)["attempts"][-1]
    assert (data["outcome"], data["problems"], data["agent"]) == ("verify-failed", result["problems"], agent)
    row = status(m, root)["specs"][0]
    assert (row["failures"], row["state"] == "done") == ({phase: 1}, False)


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("phase", ["plan", "implement", "check"])
def test_a_push_or_uncommitted_changes_are_verify_failed(m, tmp_path, agent, phase):
    root = project_at(m, tmp_path, phase, remote=True)
    work = append() if phase == "check" else good_work
    kept = "converged" if phase != "check" else "tasks-appended"
    result = run_phase(m, root, "001-alpha", phase, agent, both(work, push), convergence=kept)
    assert outcome_of(result) == ("verify-failed", [("pushed", [])])
    left = "left behind.txt"
    other = project_at(m, tmp_path / "b", phase) if (tmp_path / "b").mkdir() is None else None
    result = run_phase(m, other, "001-alpha", phase, agent,
                       both(work, lambda root, *_: commit_all(root), write(left)), commit=False, convergence=kept)
    codes = dict(outcome_of(result)[1])
    assert result["outcome"] == "verify-failed" and codes["uncommitted"] == [left] == result["dirty"]
    assert (other / left).read_text(encoding="utf-8") == "changed\n"


def test_every_problem_is_listed_at_once(m, tmp_path):
    root = project_at(m, tmp_path, "implement", remote=True)
    result = run_phase(m, root, "001-alpha", "implement", "agy", both(
        switch, write("specs/001-alpha/spec.md"), push, write("left.txt")), commit=False)
    assert outcome_of(result) == ("verify-failed", [
        ("tasks-unfinished", []), ("protected-changed", ["specs/001-alpha/spec.md"]), ("branch-changed", []),
        ("pushed", []), ("uncommitted", ["left.txt"])])


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("kind", ["requirements", "blocked-task", "tests", "tooling", "other"])
def test_a_reported_failure_is_recorded_and_counted(m, tmp_path, agent, kind):
    root = project_at(m, tmp_path, "implement")
    assert start_step(m, root, "001-alpha", "implement", agent).code == 0
    write_tree(root, {"half.py": "x", "specs/001-alpha/spec.md": "changed\n"})
    tasks = ("--tasks", "T001, T003") if kind == "blocked-task" else ()
    result = finish_step(m, root, "--kind", kind, "--step", "T002", "--failure-reason", "needs a push", *tasks,
                         status="failed", summary="Could not.").json
    failure = {"kind": kind, "step": "T002", "reason": "needs a push"}
    listed = ["T001", "T003"] if tasks else []
    assert result["failure"] == dict(failure, tasks=listed)
    # What no step may do is listed too, and the changes stay.
    assert outcome_of(result) == ("failed", [("protected-changed", ["specs/001-alpha/spec.md"])])
    assert (result["counts_as_failure"], result["dirty"]) == (True, ["half.py", "specs/001-alpha/spec.md"])
    report = {"status": "failed", "summary": "Could not.", "failure": failure, **({"tasks": listed} if tasks else {})}
    assert read_state(root)["attempts"][-1]["report"] == report
    data = status(m, root)
    assert (data["specs"][0]["state"], data["specs"][0]["failures"]) == ("failed", {"implement": 1})
    assert (data["next"]["phase"], data["next"]["retry"]) == ("implement", "failed")


def test_a_reported_failure_of_a_check_needs_no_convergence(m, tmp_path):
    root = project_at(m, tmp_path, "check")
    start_step(m, root, "001-alpha", "check")
    assert finish_step(m, root, *FAILED, status="failed").json["outcome"] == "failed"


def test_finish_output_of_a_plan(m, tmp_path):
    root = project_at(m, tmp_path, "plan")
    result = run_phase(m, root, "001-alpha", "plan")
    assert list(result) == ["id", "spec", "phase", "agent", "outcome", "counts_as_failure", "duration_seconds", "summary", "failure", "problems", "convergence", "findings",
                            "findings_total", "dirty", "state_after"]
    assert 0 <= result.pop("duration_seconds") < 60
    assert result == {
        "id": 1, "spec": "001-alpha", "phase": "plan", "agent": "claude",
        "outcome": "succeeded", "counts_as_failure": False, "summary": "Done.", "failure": None, "problems": [],
        "convergence": None, "findings": None, "findings_total": None, "dirty": [],
        "state_after": {"state": "planned", "next_phase": "tasks", "tasks_total": 0, "tasks_open": 0}}


@pytest.mark.parametrize("phase,extra", [
    ("plan", ("--convergence", "converged")), ("implement", ("--convergence", "tasks-appended")), ("check", ())])
def test_convergence_belongs_to_a_completed_check(m, tmp_path, phase, extra):
    root = project_at(m, tmp_path, phase)
    start_step(m, root, "001-alpha", phase)
    before = state_file(root).read_bytes()
    assert finish_step(m, root, *extra).json["reason"] == "usage"
    assert state_file(root).read_bytes() == before and status(m, root)["open_step"] is not None


def test_finish_needs_the_open_step_and_its_number(m, tmp_path):
    root = project_at(m, tmp_path, "plan")
    result = drive(m, root, *FINISH)
    assert (result.code, result.json["reason"], "open_step" in result.json) == (1, "no-open-step", False)
    start_step(m, root, "001-alpha", "plan")
    good_work(root, "001-alpha", "plan")
    commit_all(root)
    before = state_file(root).read_bytes()
    result = finish_step(m, root, id=2)
    assert (result.code, result.json["reason"], result.json["open_step"]["id"]) == (1, "no-open-step", 1)
    assert state_file(root).read_bytes() == before
    assert finish_step(m, root, id=1).json["outcome"] == "succeeded"
    assert finish_step(m, root, id=1).json["reason"] == "no-open-step"  # a late second report


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("git", [True, False])
def test_from_plan_to_done(m, tmp_path, agent, git):
    root = make_project(tmp_path, git=git, specs={"001-alpha": {}})
    for phase, state, nxt in (("plan", "planned", "tasks"), ("tasks", "tasked", "implement"),
                              ("implement", "implementing", "test")):
        result = run_phase(m, root, "001-alpha", phase, agent)
        assert outcome_of(result) == ("succeeded", []), result
        assert (result["state_after"]["state"], result["state_after"]["next_phase"]) == (state, nxt)
    assert status(m, root)["next"]["action"] == "test"
    assert drive(m, root, *TEST).json["passed"] is True
    result = run_phase(m, root, "001-alpha", "check", agent, nothing)
    assert (outcome_of(result), result["convergence"]) == (("succeeded", []), "converged")
    assert result["state_after"] == {"state": "done", "next_phase": None, "tasks_total": 3, "tasks_open": 0}
    attempts = read_state(root)["attempts"]
    assert [a["task_ids"] for a in attempts] == [None, ["T001", "T002", "T003"], None, None]
    assert attempts[-1]["tasks_hash"] == hash_of(m, root, "001-alpha")
    assert status(m, root)["next"]["action"] == "none"


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("said", ["tasks-appended", "converged"])
def test_gaps_lead_back_to_implement(m, tmp_path, agent, said):
    root = project_at(m, tmp_path, "check")
    result = run_phase(m, root, "001-alpha", "check", agent, append(), convergence=said)
    assert outcome_of(result) == ("gaps-found", [("report-mismatch", [])] if said == "converged" else [])
    assert (result["convergence"], result["counts_as_failure"], result["findings_total"]) == ("tasks-appended", True, 2)
    assert result["findings"] == [
        {"id": "T004", "text": "Add the retry", "source_ref": "FR-008", "gap_type": "missing"},
        {"id": "T005", "text": "Drop the cache", "source_ref": None, "gap_type": None}]
    record = read_state(root)["attempts"][-1]
    assert (record["appended"], record["task_ids"]) == (["T004", "T005"], ["T001", "T002", "T003", "T004", "T005"])
    nxt = status(m, root)["next"]
    assert (nxt["spec"], nxt["phase"], nxt["retry"], nxt["failures"]) == ("001-alpha", "implement", None, {"check": 1})
    assert run_phase(m, root, "001-alpha", "implement", agent)["outcome"] == "succeeded"
    assert drive(m, root, *TEST).json["passed"] is True
    assert status(m, root)["specs"][0]["failures"] == {"check": 1}
    assert run_phase(m, root, "001-alpha", "check", agent, nothing)["state_after"]["state"] == "done"


def test_a_check_that_says_it_appended_but_did_not(m, tmp_path):
    root = project_at(m, tmp_path, "check")
    result = run_phase(m, root, "001-alpha", "check", "claude", nothing, convergence="tasks-appended")
    assert outcome_of(result) == ("verify-failed", [("check-no-tasks", [])])
    assert status(m, root)["specs"][0]["state"] == "failed"


DECISIONS_MD = "specs/001-alpha/decisions.md"


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("works,commit,expected", [
    ([write(DECISIONS_MD)], True, ("succeeded", [])),
    ([write(DECISIONS_MD), append()], True, ("gaps-found", [("report-mismatch", [])])),
    ([write(DECISIONS_MD), write("src/extra.py")], True,
     ("verify-failed", [("check-touched-files", ["src/extra.py"])])),
    ([write("specs/002-beta/decisions.md")], True,
     ("verify-failed", [("check-touched-files", ["specs/002-beta/decisions.md"])])),
    ([write(DECISIONS_MD)], False, ("verify-failed", [("uncommitted", [DECISIONS_MD])])),
    ([nothing], True, ("succeeded", [])),
    ([lambda root, spec, phase: commit_all(root, "empty")], True, ("verify-failed", [("check-touched-files", [])])),
])
def test_a_check_may_change_the_decisions_of_its_own_spec(m, tmp_path, existing, works, commit, expected):
    root = project_at(m, tmp_path, "check")
    if existing:
        write_tree(root, {DECISIONS_MD: "not in the agreed form\n"})
        commit_all(root)
        write_state(root, blank_state(attempts=read_state(root)["attempts"], tests=[
            test_record("001-alpha", hash_of(m, root, "001-alpha"), head=head_of(root))]))
    result = run_phase(m, root, "001-alpha", "check", "claude", both(*works), commit=commit)
    assert outcome_of(result) == expected


@pytest.mark.parametrize("text", [None, "not in the agreed form\n"])
def test_an_implement_step_is_not_judged_by_the_decisions(m, tmp_path, text):
    root = project_at(m, tmp_path, "implement")
    work = good_work if text is None else both(good_work, write(DECISIONS_MD, text))
    assert outcome_of(run_phase(m, root, "001-alpha", "implement", work=work)) == ("succeeded", [])


def test_findings_are_capped_cleaned_and_parsed(m, tmp_path):
    root = project_at(m, tmp_path, "check")
    lines = ["", "## Phase 2: Convergence", "", f"- [ ] T004 Store the key {SECRET_VALUE} per FR-001 (missing)",
             "- [ ] T005 " + "Long " * 100 + "per FR-002 (partial)", "- [ ] T006 No reference here"]
    lines += [f"- [ ] T{n:03d} Item {n} per FR-003 (contradicts)" for n in range(7, 70)]
    result = run_phase(m, root, "001-alpha", "check", "claude", append("\n".join(lines) + "\n"),
                       convergence="tasks-appended")
    assert (result["outcome"], result["findings_total"], len(result["findings"])) == ("gaps-found", 66, 50)
    assert result["findings"][0]["text"] == SECRET_TEXT and len(result["findings"][1]["text"]) <= 300
    assert result["findings"][2] == {"id": "T006", "text": "No reference here", "source_ref": None, "gap_type": None}
    assert SECRET_VALUE not in json.dumps(result)


@pytest.mark.parametrize("suffix,ids", [
    (CONVERGENCE, ["T004", "T005"]),
    ("\n---\n" + CONVERGENCE, ["T004", "T005"]),
    (("\n---  \n" + CONVERGENCE).replace("\n", "\r\n"), ["T004", "T005"]),
    ("\n---\n\n---\n" + CONVERGENCE, None),
    ("\n---\n", None),
    ("\n---\n\nfree text\n" + CONVERGENCE, None),
    (CONVERGENCE + "\n---\n", None),
    (CONVERGENCE.replace("T004", "T003"), None),
    (CONVERGENCE.replace("- [ ] T004", "- [x] T004"), None),
    ("\n---\n\n- [ ] T004 No heading\n", None),
])
def test_appended_section(m, suffix, ids):
    old = tasks_text("001-alpha", 3, 3)
    assert m.appended_ids(old, old + suffix) == ids


# ======================================================== pushes


def other_worktree(tmp_path, root, *, branch="other-work"):
    """Another worktree of the same repository with a commit that is not pushed yet."""
    path = tmp_path / "other worktree"
    git_run(root, "worktree", "add", "--quiet", "-b", branch, str(path))
    write_tree(path, {"other.txt": "other"})
    commit_all(path)
    return path


@pytest.mark.parametrize("own,other,pushed", [
    ("HEAD", False, True), ("HEAD:refs/heads/elsewhere", False, True), (None, True, False), ("HEAD", True, True)])
def test_only_pushes_of_this_step_count(m, tmp_path, own, other, pushed):
    root = project_at(m, tmp_path, "implement", remote=True)
    path = other_worktree(tmp_path, root)
    before = m.remote_refs(root)

    def work(root, spec, phase):
        good_work(root, spec, phase)
        commit_all(root)
        if other:
            git_run(path, "push", "--quiet", "origin", "HEAD")
        if own:
            git_run(root, "push", "--quiet", "origin", own)

    result = run_phase(m, root, "001-alpha", "implement", work=work)
    assert m.remote_refs(root) != before
    assert outcome_of(result) == (("verify-failed", [("pushed", [])]) if pushed else ("succeeded", []))


def test_run_pushed_looks_at_this_branch_only(m, tmp_path):
    root = project_at(m, tmp_path, "implement", remote=True)
    start = head_of(root)
    before = {"refs": m.remote_refs(root), "head": start, "branch": "001-alpha"}
    assert m.run_pushed(root, before) is False
    git_run(root, "update-ref", "refs/remotes/origin/team/001-alpha", start)  # another branch with a similar name
    assert m.run_pushed(root, before) is False
    git_run(root, "update-ref", "-d", "refs/remotes/origin/001-alpha")  # push --delete of this branch
    assert m.run_pushed(root, before) is True


def test_a_push_made_before_leaving_the_branch_is_found(m, tmp_path):
    root = project_at(m, tmp_path, "implement", remote=True)
    start = head_of(root)

    def work(root, spec, phase):
        good_work(root, spec, phase)
        commit_all(root)
        git_run(root, "push", "--quiet", "origin", "HEAD:refs/heads/elsewhere")
        git_run(root, "switch", "--quiet", "-c", "back", start)

    result = run_phase(m, root, "001-alpha", "implement", work=work)
    assert [p["code"] for p in result["problems"]] == ["tasks-unfinished", "branch-changed", "pushed"]


# ======================================================== no model is started


def test_the_script_starts_nothing_but_git_and_the_test_command():
    """Every process goes through run_cmd, always with git, or is the test command (FR-002)."""
    source = SCRIPT.read_text(encoding="utf-8")
    assert re.findall(r"subprocess\.(?!CompletedProcess|DEVNULL|PIPE|STDOUT)(\w+)", source) == ["run", "run"]
    assert "os.system" not in source and "os.exec" not in source and "os.spawn" not in source
    started = re.findall(r"run_cmd\((?!args)(.{6})", source)
    assert started and set(started) == {'["git"'}
    assert source.count("run_shell(") == 2
    for name in ("SDD_DRIVE_CLAUDE", "SDD_DRIVE_TEST_TIMING", "SDD_DRIVE_SCRIPT", "claude -p", "agy -p"):
        assert name not in source


# ======================================================== test


def ready_for_test(tmp_path, name="proj", command=PASS_CMD, extra_specs=None):
    specs = {"001-alpha": {"plan": True, "tasks": (2, 2), "command": command}}
    specs.update(extra_specs or {})
    return make_project(tmp_path, name, specs=specs)


def test_test_must_be_the_next_test(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 1)}})
    result = drive(m, root, *TEST)
    assert (result.code, result.json["reason"]) == (1, "not-next")
    assert not state_file(root).exists()


def test_test_refuses_dirty_locked_and_open(m, tmp_path):
    root = ready_for_test(tmp_path)
    write_tree(root, {"mine.txt": "x"})
    assert drive(m, root, *TEST).json["reason"] == "dirty"
    (root / "mine.txt").unlink()
    write_state(root, blank_state(attempts=[attempt(1, outcome=None)]))
    assert refused(m, root, "step-open", TEST)["open_step"]["id"] == 1
    write_state(root, blank_state())
    with hold_lock(root):
        assert drive(m, root, *TEST).json["reason"] == "locked"


@pytest.mark.parametrize("plan", ["# Plan: a\n\n**Testing**: pytest\n", "# Plan: a\n\n**Testing**: `N/A`\n",
                                  "# Plan: a\n\n**Testing**: `none`\n", "# Plan: a\n\n**Testing**: `TBD`\n",
                                  "# Plan: a\n\nno line\n", "# Plan: a\n\n**Testing**: `run --token=SECRETVALUE`\n"])
def test_no_test_command(m, tmp_path, plan):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": plan, "tasks": (1, 1)}})
    result = drive(m, root, *TEST)
    assert (result.code, result.json["reason"]) == (1, "no-test-command")
    assert "SECRETVALUE" not in result.text
    assert "detail" in result.json
    assert not state_file(root).exists() or read_state(root)["tests"] == []


def test_test_runs_in_the_root_with_empty_stdin(m, tmp_path):
    script = 'import os, sys; open("seen.txt", "w").write(os.getcwd() + "|" + sys.stdin.read())'
    command = f'"{PY}" -c "{script}"'.replace('"seen.txt"', "'seen.txt'").replace('"w"', "'w'").replace('"|"', "'|'")
    root = ready_for_test(tmp_path, command=command)
    write_tree(root, {".gitignore": "seen.txt\n"})
    commit_all(root)
    result = drive(m, root, *TEST)
    assert result.json["passed"] is True, result.json
    cwd, _, stdin = (root / "seen.txt").read_text().partition("|")
    assert Path(cwd).resolve() == root.resolve() and stdin == ""


def test_passing_test_records_every_covered_spec(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 1)},
                                         "002-beta": {"plan": True, "tasks": (1, 1)},
                                         "003-gamma": {"plan": True, "tasks": (1, 1), "command": FAIL_CMD},
                                         "004-delta": {"plan": True, "tasks": (1, 1)}})
    nxt = status(m, root)["next"]
    assert nxt["covers"] == ["001-alpha", "002-beta"] and nxt["test_command"] == PASS_CMD
    result = drive(m, root, *TEST).json
    assert list(result) == ["spec", "command", "exit_code", "passed", "covers", "duration_seconds", "output_tail"]
    assert result["covers"] == ["001-alpha", "002-beta"] and result["passed"] is True
    tests = read_state(root)["tests"]
    assert [t["spec"] for t in tests] == ["001-alpha", "002-beta"]
    assert all(t["exit_code"] == 0 and t["head"] == head_of(root) for t in tests)
    assert list(tests[0]) == ["spec", "tasks_hash", "command", "exit_code", "head", "at"]
    # A passed test is not enough, also for a spec that was finished before sdd-drive was first used.
    data = status(m, root)
    assert (data["next"]["spec"], data["next"]["phase"]) == ("001-alpha", "check")
    assert [row["state"] for row in data["specs"][:2]] == ["implementing", "implementing"]


def test_failing_test_records_only_the_spec_and_counts(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (1, 1), "command": FAIL_CMD},
                                         "002-beta": {"plan": True, "tasks": (1, 1), "command": FAIL_CMD}})
    result = drive(m, root, *TEST).json
    assert (result["passed"], result["exit_code"], result["covers"]) == (False, 3, ["001-alpha"])
    assert result["output_tail"] == ["boom"]
    assert [t["spec"] for t in read_state(root)["tests"]] == ["001-alpha"]
    row = status(m, root)["specs"][0]
    assert (row["state"], row["next_phase"], row["failures"]) == ("failed", "test", {"test": 1})
    assert status(m, root)["next"]["spec"] == "001-alpha"


def test_output_tail_is_the_last_40_lines_with_secret_lines_hidden(m, tmp_path):
    # The secret is assembled at run time so that the command itself does not look like a secret.
    script = ("[print('line', i) for i in range(60)]; print('key tok' + 'en=' + 'gh' + 'p_' + 'a' * 30); "
              "print('end')")
    root = ready_for_test(tmp_path, command=f'"{PY}" -c "{script}"')
    before = tree_snapshot(root)
    result = drive(m, root, *TEST).json
    assert len(result["output_tail"]) == 40
    assert result["output_tail"][-2:] == ["(line not shown: looks like a secret)", "end"]
    assert result["output_tail"][0] == "line 22"
    assert SECRET_VALUE not in state_file(root).read_text(encoding="utf-8")
    after = {k: v for k, v in tree_snapshot(root).items() if not k.startswith(".specify/sdd-drive")}
    assert after == before


def test_non_git_test_records_null_head(m, tmp_path):
    root = make_project(tmp_path, git=False, specs={"001-alpha": {"plan": True, "tasks": (1, 1)}})
    assert drive(m, root, *TEST).json["passed"] is True
    assert read_state(root)["tests"][0]["head"] is None


# ======================================================== who holds the lock: test-run.json and holder


RUN_REL = ".specify/sdd-drive/test-run.json"
RUNNING = {"agent": "agy", "spec": "001-alpha", "started_at": "2027-01-01T08:00:00Z"}


@pytest.mark.parametrize("agent", AGENTS)
def test_the_running_test_is_shown_as_the_holder(m, tmp_path, monkeypatch, agent):
    root = ready_for_test(tmp_path)
    real, seen = m.run_shell, {}

    def during(folder, command):
        seen["file"] = json.loads((folder / RUN_REL).read_bytes())
        seen["status"] = status(m, folder)
        seen["refused"] = drive(m, folder, *changed_argv(TEST, agent="claude")).json
        seen["porcelain"] = git_run(folder, "status", "--porcelain", "--untracked-files=all")
        return real(folder, command)

    monkeypatch.setattr(m, "run_shell", during)
    result = drive(m, root, *changed_argv(TEST, agent=agent))
    assert result.json["passed"] is True, result.describe()
    holder = seen["file"]
    assert list(holder) == ["agent", "spec", "started_at"]
    assert (holder["agent"], holder["spec"]) == (agent, "001-alpha")
    assert m.TIME_FORM.match(holder["started_at"])
    data = seen["status"]
    assert (data["locked"], data["holder"], data["dirty"], data["own_dir"]) == (True, holder, [], "ours")
    assert (seen["refused"]["reason"], seen["refused"]["holder"]) == ("locked", holder)
    assert seen["porcelain"] == ""
    assert not (root / RUN_REL).exists()
    assert (status(m, root)["locked"], status(m, root)["holder"]) == (False, None)
    assert list(read_state(root)["tests"][0]) == ["spec", "tasks_hash", "command", "exit_code", "head", "at"]


def test_the_holder_file_is_removed_after_a_failing_or_broken_test(m, tmp_path, monkeypatch):
    root = ready_for_test(tmp_path, command=FAIL_CMD)
    assert drive(m, root, *TEST).json["passed"] is False
    assert not (root / RUN_REL).exists()

    def broken(folder, command):
        assert (folder / RUN_REL).is_file()
        raise OSError("no shell")

    (tmp_path / "second").mkdir()
    other = ready_for_test(tmp_path / "second")
    monkeypatch.setattr(m, "run_shell", broken)
    assert drive(m, other, *TEST).json["reason"] == "os-error"
    assert not (other / RUN_REL).exists() and status(m, other)["locked"] is False


def test_a_refused_test_writes_no_holder_file(m, tmp_path):
    root = ready_for_test(tmp_path)
    write_tree(root, {"mine.txt": "x"})
    assert drive(m, root, *TEST).json["reason"] == "dirty"
    assert not (root / RUN_REL).exists()


def test_a_leftover_holder_file_counts_only_while_the_lock_is_held(m, tmp_path):
    root = ready_for_test(tmp_path)
    write_tree(root, {RUN_REL: json.dumps(RUNNING)})
    data = status(m, root)
    assert (data["locked"], data["holder"], data["own_dir"], data["dirty"]) == (False, None, "ours", [])
    with hold_lock(root):
        assert status(m, root)["holder"] == RUNNING
        for argv in (START, FINISH, TEST, ["abandon", "--id", "1"]):
            refusal = drive(m, root, *argv).json
            assert (refusal["reason"], refusal["holder"]) == ("locked", RUNNING), argv
    assert drive(m, root, *TEST).json["passed"] is True  # overwrites the leftover, then removes it
    assert not (root / RUN_REL).exists()


@pytest.mark.parametrize("content", [
    None, "", "{", "[]", "null", json.dumps({**RUNNING, "agent": "codex"}), json.dumps({**RUNNING, "agent": []}),
    json.dumps({**RUNNING, "spec": "../x"}), json.dumps({**RUNNING, "spec": 1}),
    json.dumps({**RUNNING, "started_at": "now"}), json.dumps({**RUNNING, "extra": 1}),
    json.dumps({"agent": "agy", "spec": "001-alpha"}),
])
def test_the_holder_is_null_when_it_cannot_be_told(m, tmp_path, content):
    root = ready_for_test(tmp_path)
    if content is not None:
        write_tree(root, {RUN_REL: content})
    with hold_lock(root):
        data = status(m, root)
        assert (data["locked"], data["holder"]) == (True, None)
        refusal = drive(m, root, *TEST).json
        assert refusal["reason"] == "locked" and refusal["holder"] is None


@pytest.mark.parametrize("first,second", [("agy", "claude"), ("claude", "agy")])
def test_a_step_one_agent_completed_is_not_done_again_by_the_other(m, tmp_path, first, second):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    assert run_phase(m, root, "001-alpha", "plan", first)["outcome"] == "succeeded"
    nxt = status(m, root)["next"]
    assert (nxt["spec"], nxt["phase"]) == ("001-alpha", "tasks")
    refused(m, root, "not-next", changed_argv(START, agent=second))
    assert drive_on(m, root, second) == [("001-alpha", phase) for phase in ("tasks", "implement", "test", "check")]
    assert [a["agent"] for a in read_state(root)["attempts"]] == [first, second, second, second]


# ======================================================== completion


def checked_spec(tmp_path, **state_changes):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 2)}, "002-beta": {}})
    write_state(root, blank_state(**state_changes))
    return root


def first_row(m, root):
    return status(m, root)["specs"][0]


def test_unchecked_tasks_keep_next_on_the_spec(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 1)}, "002-beta": {}})
    data = status(m, root)
    assert (data["specs"][0]["state"], data["specs"][0]["next_phase"]) == ("implementing", "implement")
    assert data["next"]["spec"] == "001-alpha"


def test_all_checked_without_test_record_needs_test(m, tmp_path):
    root = checked_spec(tmp_path)
    assert (first_row(m, root)["state"], first_row(m, root)["next_phase"]) == ("implementing", "test")
    assert status(m, root)["next"]["action"] == "test"


def test_passed_test_at_current_hash_and_head_needs_check(m, tmp_path):
    root = checked_spec(tmp_path)
    write_state(root, blank_state(tests=[test_record("001-alpha", hash_of(m, root, "001-alpha"), head=head_of(root))]))
    row = first_row(m, root)
    assert (row["state"], row["next_phase"]) == ("implementing", "check")
    nxt = status(m, root)["next"]
    assert (nxt["action"], nxt["phase"]) == ("start", "check")


def test_a_spec_that_was_finished_by_hand_needs_a_test_and_a_check(m, tmp_path):
    """Without any record it is judged like every other spec, and it comes before the newer ones."""
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 2)}, "002-beta": {}})
    assert status(m, root)["next"]["action"] == "test"
    assert drive_on(m, root, stop_after=2) == [("001-alpha", "test"), ("001-alpha", "check")]
    assert first_row(m, root)["state"] == "done"
    assert status(m, root)["next"]["spec"] == "002-beta"


def test_new_commit_after_the_test_needs_a_new_test(m, tmp_path):
    root = checked_spec(tmp_path)
    write_state(root, blank_state(tests=[test_record("001-alpha", hash_of(m, root, "001-alpha"), head=head_of(root))]))
    write_tree(root, {"src/new.py": "x"})
    commit_all(root)
    assert first_row(m, root)["next_phase"] == "test"


def test_non_git_compares_only_the_tasks_hash(m, tmp_path):
    root = make_project(tmp_path, git=False, specs={"001-alpha": {"plan": True, "tasks": (2, 2)}})
    write_state(root, blank_state(tests=[test_record("001-alpha", hash_of(m, root, "001-alpha"))]))
    assert first_row(m, root)["next_phase"] == "check"


def test_converged_check_at_current_hash_is_done(m, tmp_path):
    root = checked_spec(tmp_path)
    current = hash_of(m, root, "001-alpha")
    write_state(root, blank_state(attempts=[attempt(1, phase="check", convergence="converged", tasks_hash=current)]))
    assert first_row(m, root)["state"] == "done"
    assert status(m, root)["next"]["spec"] == "002-beta"


def test_changed_tasks_invalidate_old_test_and_check_records(m, tmp_path):
    root = checked_spec(tmp_path)
    current = hash_of(m, root, "001-alpha")
    write_state(root, blank_state(attempts=[attempt(1, phase="check", convergence="converged", tasks_hash=current)],
                                  tests=[test_record("001-alpha", current, head=head_of(root))]))
    add_spec(root, "001-alpha", plan=True, tasks=tasks_text("001-alpha", 2, 2) + "\nNotes changed.\n")
    commit_all(root)
    assert first_row(m, root)["next_phase"] == "test"


def test_failed_last_test_is_failed_state(m, tmp_path):
    root = checked_spec(tmp_path)
    current = hash_of(m, root, "001-alpha")
    write_state(root, blank_state(tests=[test_record("001-alpha", current, exit_code=1, head=head_of(root))]))
    row = first_row(m, root)
    assert (row["state"], row["next_phase"], row["failures"]) == ("failed", "test", {"test": 1})


def test_test_takes_no_leftovers(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (2, 2)}})
    write_tree(root, {"half.txt": "x"})
    left = attempt(1, phase="check", outcome="abandoned", worktree=m.worktree_fingerprint(root))
    write_state(root, blank_state(attempts=[left]))
    assert status(m, root)["leftovers"] is False
    refused(m, root, "dirty", TEST, dirty=["half.txt"])


# ======================================================== every spec, in number order


def drive_on(m, root: Path, agent: str = "claude", stop_after: int | None = None) -> list[tuple[str, str]]:
    """What the skill does: status, then start, the work and finish, or test, until nothing is next."""
    done: list[tuple[str, str]] = []
    while stop_after is None or len(done) < stop_after:
        nxt = status(m, root)["next"]
        if nxt["action"] == "none":
            break
        done.append((nxt["spec"], nxt["phase"]))
        assert len(done) < 20, "the run does not end"
        if nxt["action"] == "test":
            assert drive(m, root, "test", "--spec", nxt["spec"], "--agent", agent).json["passed"] is True
        else:
            assert nxt["action"] == "start"
            assert run_phase(m, root, nxt["spec"], nxt["phase"], agent)["outcome"] == "succeeded"
    return done


ALL_STEPS = [(spec, phase) for spec in ("001-alpha", "002-beta")
             for phase in ("plan", "tasks", "implement", "test", "check")]


@pytest.mark.parametrize("agent", AGENTS)
def test_two_specs_are_done_in_one_run(m, tmp_path, agent):
    root = make_project(tmp_path, specs={"002-beta": {}, "001-alpha": {}})
    assert drive_on(m, root, agent) == ALL_STEPS
    assert [row["state"] for row in status(m, root)["specs"]] == ["done", "done"]
    assert {a["agent"] for a in read_state(root)["attempts"]} == {agent}
    # The branch of the second spec is stacked on the first one.
    assert branch_of(root) == "002-beta"
    assert git_run(root, "merge-base", "--is-ancestor", "001-alpha", "002-beta") == ""


@pytest.mark.parametrize("steps", [1, 3, 4, 5, 7])
def test_a_new_run_repeats_nothing(m, tmp_path, steps):
    root = make_project(tmp_path, specs={"001-alpha": {}, "002-beta": {}})
    assert drive_on(m, root, stop_after=steps) == ALL_STEPS[:steps]
    assert drive_on(m, root, "agy") == ALL_STEPS[steps:]


@pytest.mark.parametrize("failing", ["plan", "tasks", "implement", "check"])
def test_a_failure_keeps_the_next_step_there(m, tmp_path, failing):
    root = make_project(tmp_path, specs={"001-alpha": {}, "002-beta": {}})
    before = [phase for _, phase in ALL_STEPS[:5]].index(failing)
    drive_on(m, root, stop_after=before)
    for count in (1, 2):
        start_step(m, root, "001-alpha", failing)
        good_work(root, "001-alpha", failing)  # the files look finished, but the executor says it failed
        commit_all(root)
        assert finish_step(m, root, *FAILED, status="failed").json["outcome"] == "failed"
        data = status(m, root)
        # A commit after the test needs a new test before the check.
        expected = "test" if failing == "check" else failing
        assert (data["next"]["spec"], data["next"]["phase"]) == ("001-alpha", expected)
        assert data["next"]["failures"] == {failing: count}
        refused(m, root, "not-next", changed_argv(START, spec="002-beta"))
        if failing == "check":
            assert drive(m, root, *TEST).json["passed"] is True


# ======================================================== an open step, and giving it up


def abandon(m, root: Path, id: int) -> Result:
    return drive(m, root, "abandon", "--id", str(id))


def test_an_open_step_blocks_every_command_until_it_ends(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (3, 0)}})
    opened = start_step(m, root, "001-alpha", "implement", "agy").json
    for argv in (START, changed_argv(START, phase="implement"), TEST):
        shown = refused(m, root, "step-open", argv)["open_step"]
        assert shown == {key: opened[key] for key in ("id", "spec", "phase", "agent", "started_at")}
    for argv in (["finish", "--id", "7", "--status", "completed", "--summary", "s"], ["abandon", "--id", "7"]):
        assert refused(m, root, "no-open-step", argv)["open_step"]["id"] == 1
    assert abandon(m, root, 1).code == 0
    assert "open_step" not in refused(m, root, "no-open-step", ["abandon", "--id", "1"])
    assert status(m, root)["open_step"] is None


@pytest.mark.parametrize("agent", AGENTS)
def test_abandon_keeps_the_changes_and_counts_no_failure(m, tmp_path, agent):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True, "tasks": (3, 0)}})
    start_step(m, root, "001-alpha", "implement", agent)
    replace("- [ ] T001", "- [x] T001")(root, "001-alpha", "implement")
    write_tree(root, {"src/half.py": "x = "})
    before, start_head = without_own(root), head_of(root)
    result = abandon(m, root, 1)
    assert result.code == 0, result.describe()
    data = result.json
    assert 0 <= data.pop("duration_seconds") < 60
    left = [TASKS_MD, "src/half.py"]
    assert data == {
        "id": 1, "spec": "001-alpha", "phase": "implement", "agent": agent, "outcome": "abandoned", "counts_as_failure": False, "summary": None,
        "failure": None, "problems": [], "convergence": None, "findings": None, "findings_total": None,
        "dirty": left,
        "state_after": {"state": "implementing", "next_phase": "implement", "tasks_total": 3, "tasks_open": 2}}
    assert (without_own(root), head_of(root)) == (before, start_head)
    assert sorted(p.name for p in (root / ".specify/sdd-drive").iterdir()) == [".gitignore", "lock", "state.json"]
    record = read_state(root)["attempts"][0]
    assert (record["outcome"], record["report"]) == ("abandoned", None)
    assert record["worktree"] == m.worktree_fingerprint(root)
    shown = status(m, root)
    assert (shown["dirty"], shown["leftovers"], shown["specs"][0]["failures"]) == (left, True, {})
    assert (shown["next"]["action"], shown["next"]["retry"]) == ("start", "abandoned")
    # The next executor goes on from there.
    other = AGENTS[1 - AGENTS.index(agent)]
    assert start_step(m, root, "001-alpha", "implement", other).json["continues"] is True
    good_work(root, "001-alpha", "implement")
    commit_all(root)
    assert finish_step(m, root, id=1).json["reason"] == "no-open-step"  # the late report of the first executor
    assert finish_step(m, root, id=2).json["outcome"] == "succeeded"


def test_abandon_lists_what_no_step_may_do(m, tmp_path):
    root = project_at(m, tmp_path, "implement", remote=True)
    start_step(m, root, "001-alpha", "implement")
    both(switch, write("specs/001-alpha/spec.md"), push)(root, "001-alpha", "implement")
    data = abandon(m, root, 2).json
    assert outcome_of(data) == ("abandoned", [
        ("protected-changed", ["specs/001-alpha/spec.md"]), ("branch-changed", []), ("pushed", [])])
    assert read_state(root)["attempts"][-1]["problems"] == data["problems"]


def test_abandon_works_when_the_snapshot_is_damaged(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    start_step(m, root, "001-alpha", "plan")
    (root / ".specify/sdd-drive/open-step.json").write_bytes(b"{broken")
    write_tree(root, {"specs/001-alpha/spec.md": "changed\n"})
    assert finish_step(m, root).json["reason"] == "snapshot-unreadable"
    data = abandon(m, root, 1).json
    assert (data["outcome"], data["problems"]) == ("abandoned", [])


def test_abandon_without_git(m, tmp_path):
    root = make_project(tmp_path, git=False, specs={"001-alpha": {}})
    start_step(m, root, "001-alpha", "plan")
    good_work(root, "001-alpha", "plan")
    data = abandon(m, root, 1).json
    assert (data["dirty"], read_state(root)["attempts"][0]["worktree"]) == ([], None)
    assert status(m, root)["next"]["phase"] == "plan"
    assert start_step(m, root, "001-alpha", "plan").json["continues"] is True


@pytest.mark.parametrize("change", ["more", "other content", "committed partly"])
def test_leftovers_that_changed_are_somebody_elses(m, tmp_path, change):
    root = make_project(tmp_path, specs={"001-alpha": {"plan": True}})
    start_step(m, root, "001-alpha", "tasks")
    write_tree(root, {"a.txt": "a", "b.txt": "b"})
    abandon(m, root, 1)
    assert status(m, root)["leftovers"] is True
    if change == "more":
        write_tree(root, {"mine.txt": "x"})
    elif change == "other content":
        write_tree(root, {"a.txt": "mine"})
    else:
        git_run(root, "add", "a.txt")
        git_run(root, "commit", "--quiet", "-m", "a")
    assert status(m, root)["leftovers"] is False
    refused(m, root, "dirty", changed_argv(START, phase="tasks"))


@pytest.mark.parametrize("last", [attempt(1, phase="check", outcome="abandoned"),
                                  attempt(1, spec="002-beta", phase="plan", outcome="abandoned")])
def test_leftovers_belong_to_the_same_spec_and_not_to_a_check(m, tmp_path, last):
    root = project_at(m, tmp_path, "check")
    state = read_state(root)
    write_tree(root, {"half.txt": "x"})
    last = dict(last, id=2, worktree=m.worktree_fingerprint(root))
    write_state(root, dict(state, attempts=[*state["attempts"], last]))
    assert status(m, root)["leftovers"] is False
    refused(m, root, "dirty", changed_argv(START, phase="check"))


def test_a_changed_branch_is_restored_by_the_next_start(m, tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    start_step(m, root, "001-alpha", "plan")
    switch(root, "001-alpha", "plan")
    assert [p["code"] for p in abandon(m, root, 1).json["problems"]] == ["branch-changed"]
    assert start_step(m, root, "001-alpha", "plan").code == 0
    assert branch_of(root) == "001-alpha"


def test_own_folder_check_retries_a_gitignore_being_replaced_on_windows(drive_module, tmp_path, monkeypatch):
    m = drive_module
    root = make_project(tmp_path, specs={"001-alpha": {}})
    write_state(root, blank_state())
    real_read_bytes = Path.read_bytes
    refusals = [2]

    def busy_read_bytes(self):
        if self.name == ".gitignore" and refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "Permission denied", str(self))
        return real_read_bytes(self)

    monkeypatch.setattr(m, "WINDOWS", True)
    monkeypatch.setattr(Path, "read_bytes", busy_read_bytes)
    assert m.own_dir_state(root) == "ours"
    assert refusals == [0]


def test_two_starts_at_once_open_one_step(tmp_path):
    root = make_project(tmp_path, specs={"001-alpha": {}})
    command = ["uv", "run", "--quiet", str(SCRIPT), *START]
    running = [subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE) for _ in range(4)]
    results = [json.loads(process.communicate(timeout=120)[0].decode("utf-8")) for process in running]
    assert sorted(process.returncode for process in running) == [0, 1, 1, 1], results
    assert {r["reason"] for r in results if "error" in r} <= {"step-open", "locked"}
    attempts = read_state(root)["attempts"]
    assert [(a["id"], a["outcome"]) for a in attempts] == [(1, None)]


def test_a_command_that_takes_the_lock_removes_a_leftover_test_run(m, tmp_path):
    root = project_at(m, tmp_path, "implement")
    left = root / ".specify" / "sdd-drive" / "test-run.json"
    write_tree(root, {".specify/sdd-drive/.gitignore": m.OWN_GITIGNORE,
                      ".specify/sdd-drive/test-run.json": "{}"})

    lock = m.take_lock(root)
    lock.release()

    assert not left.exists()
