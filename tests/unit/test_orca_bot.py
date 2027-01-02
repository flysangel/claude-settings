"""The bot content under orca/project-supervisor/. No test runs uv, gh or orca, or needs the network; git runs only
in the temporary clone of a supervised project."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import REPO_ROOT, git_run, snapshot, write_tree

CHECK_PY = REPO_ROOT / "orca" / "project-supervisor" / "skills" / "sdd-watch" / "scripts" / "check.py"

REAL_WHICH = shutil.which

WAKE = 0
QUIET = 1


def ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def idle(**changes) -> dict:
    """What `sdd_drive.py status` prints between two steps (the fields check.py can use)."""
    return {
        "branch": "001-登入", "locked": False, "holder": None, "open_step": None,
        "last_attempt": {"id": 1, "spec": "001-登入", "phase": "plan", "ended_at": "2020-01-01T00:00:00Z"},
        "dirty": [], "next": {"action": "start", "spec": "001-登入", "phase": "tasks"}, **changes,
    }


def step(started_at: str) -> dict:
    return idle(open_step={"id": 2, "spec": "001-登入", "phase": "tasks", "started_at": started_at})


def locked_by_tests(started_at: str) -> dict:
    return idle(locked=True, holder={"agent": "claude", "spec": "001-登入", "started_at": started_at})


def pr(**changes) -> dict:
    return {"number": 7, "mergeable": "MERGEABLE", "reviewDecision": "",
            "statusCheckRollup": [{"conclusion": "SUCCESS"}], **changes}


class Watch:
    """check.py with a temporary state file and a fake subprocess.run."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        spec = importlib.util.spec_from_file_location("sdd_watch_check", CHECK_PY)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.state_file = tmp_path / "bot" / "state.json"
        self.state_file.parent.mkdir()
        self.capsys = capsys
        self.project = self.make_project(tmp_path / "專案 a")
        self.other = self.make_project(tmp_path / "專案 b")
        self.status: object = idle()  # an object to print as JSON, a str to print as it is, or an exception
        self.prs: object = []
        self.gh_exit = 0
        self.head = "a" * 40
        self.calls: list[tuple[tuple, dict]] = []
        self.clone = None  # the clone of a supervised project; git really runs there
        self.agents: object = []  # what orca lists
        self.orca_problem: object = None  # "missing", an exit code, a str to print or an exception
        self.real_run = subprocess.run
        self.records = tmp_path / "records"
        monkeypatch.setattr(self.module, "STATE_FILE", self.state_file)
        supervise = getattr(self.module, "supervise", None)
        if supervise is not None:  # the tests never see the real records
            monkeypatch.setattr(supervise, "RECORDS", self.records)
            monkeypatch.setattr(supervise.shutil, "which", lambda name, *args, **kwargs: name)  # all are fakes here
        monkeypatch.setattr(subprocess, "run", self.fake_run)

    @staticmethod
    def make_project(path):
        write_tree(path, {"specs/001-登入/spec.md": "# 登入\n", ".git/HEAD": "ref: refs/heads/main\n"})
        return path

    def fake_run(self, cmd, **kwargs):
        name = Path(cmd[0]).stem.lower()  # supervise.py passes the full path of the command
        if name == "git" and "worktree" in cmd and "list" in cmd:
            folder = Path(kwargs["cwd"]).resolve().as_posix()
            answer, code = f"worktree {folder}\nHEAD {self.head}\nbranch refs/heads/main\n\n", 0
        elif name == "git" and self.clone and Path(kwargs["cwd"]).resolve() == self.clone:
            self.calls.append((tuple(cmd), kwargs))
            return self.real_run(cmd, **kwargs)
        elif name == "git":
            answer, code = self.head + "\n", 0
        elif name == "uv":
            answer, code = self.status, 0
        elif name == "gh":
            answer, code = self.gh_answer(cmd), self.gh_exit
        elif name == "orca":
            answer, code = self.orca_answer()
        else:
            raise AssertionError(f"unexpected command {cmd}")
        self.calls.append((tuple(cmd), kwargs))
        if isinstance(answer, Exception):
            raise answer
        out = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        empty = ""
        if not kwargs.get("text"):
            out, empty = out.encode("utf-8"), b""
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr=empty)

    def gh_answer(self, cmd):
        if not isinstance(self.prs, list):
            return self.prs
        if "view" in cmd:
            return next((p for p in self.prs if str(p["number"]) in cmd or p.get("headRefName") in cmd), "")
        if "--head" in cmd:
            branch = cmd[cmd.index("--head") + 1]
            return [p for p in self.prs if p.get("headRefName") == branch]
        return self.prs

    def orca_answer(self):
        problem = self.orca_problem
        if problem == "missing":
            return FileNotFoundError("orca"), 0
        if isinstance(problem, int):
            return "", problem
        if problem is not None:
            return problem, 0
        return {"ok": True, "result": {"agents": self.agents}}, 0

    def check(self, project=None) -> int:
        code = self.module.main([str(project or self.project)])
        assert self.capsys.readouterr().out.startswith("wake" if code == WAKE else "quiet")
        return code

    def state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def record(self, project=None) -> dict:
        return self.state()[str((project or self.project).resolve())]

    def age_last_wake(self, hours: float) -> None:
        state = self.state()
        for entry in state.values():
            entry["woken_at"] -= hours * 3600
        self.state_file.write_text(json.dumps(state), encoding="utf-8")


@pytest.fixture
def watch(tmp_path, monkeypatch, capsys):
    return Watch(tmp_path, monkeypatch, capsys)


# ---------------------------------------------------------------- when to wake


def test_a_change_wakes_on_the_second_look_and_is_repeated_after_six_hours(watch):
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    watch.age_last_wake(5)
    assert watch.check() == QUIET
    watch.age_last_wake(2)
    assert [watch.check(), watch.check()] == [WAKE, QUIET]


@pytest.mark.parametrize("make", [step, locked_by_tests])
def test_a_running_step_does_not_wake(watch, make):
    for minutes in (0, 10, 29):
        watch.status = make(ago(minutes))
        assert watch.check() == QUIET
    assert watch.record() == {"seen": None}


@pytest.mark.parametrize("make", [step, locked_by_tests])
def test_a_stalled_step_wakes_exactly_once(watch, make):
    watch.status = make(ago(31))
    assert [watch.check() for _ in range(3)] == [WAKE, QUIET, QUIET]
    watch.age_last_wake(100)  # no reminder, unlike the other reasons to wake
    assert watch.check() == QUIET
    watch.status = make(ago(45))  # another step
    assert [watch.check(), watch.check()] == [WAKE, QUIET]


def test_a_lock_without_a_known_start_does_not_wake(watch):
    for status in (idle(locked=True), step("not a time"), step("2020-01-01T00:00:00")):
        watch.status = status
        assert [watch.check(), watch.check()] == [QUIET, QUIET]


@pytest.mark.parametrize("status", ["", "not json", "[]", OSError("no uv"), subprocess.TimeoutExpired("uv", 45)])
def test_an_unreadable_status_wakes_on_the_second_look(watch, status):
    watch.status = status
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]


# ---------------------------------------------------------------- pull requests


def test_the_end_of_ci_is_a_change(watch):
    watch.prs = [pr(statusCheckRollup=[{"conclusion": "", "status": "IN_PROGRESS"}, {"state": "SUCCESS"}])]
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    watch.prs = [pr()]
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]


@pytest.mark.parametrize("prs, gh_exit", [
    (FileNotFoundError("gh"), 0), (subprocess.TimeoutExpired("gh", 45), 0), ("", 1), ("", 0), ("not json", 0),
    ("null", 0), ("[1]", 0), ("[{}]", 0), ([pr(statusCheckRollup=[None])], 0),
])
def test_unusable_gh_counts_as_unknown_pull_requests(watch, prs, gh_exit):
    watch.prs, watch.gh_exit = prs, gh_exit
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    assert json.loads(watch.record()["woken"])[-1] is None


# ---------------------------------------------------------------- state.json


def test_two_projects_do_not_affect_each_other(watch):
    assert [watch.check(), watch.check()] == [QUIET, WAKE]
    first = watch.record()
    assert [watch.check(watch.other), watch.check(watch.other)] == [QUIET, WAKE]
    assert watch.record() == first
    assert set(watch.state()) == {str(watch.project.resolve()), str(watch.other.resolve())}
    assert [watch.check(), watch.check(watch.other)] == [QUIET, QUIET]


@pytest.mark.parametrize("content", [
    b'{"seen": "x", "woken": "x", "woken_at": 1}', b"{", b"", b"[]", b"null", b'"\xff\xfe"',
], ids=["old-format", "broken", "empty", "list", "null", "not-utf-8"])
def test_an_old_or_damaged_state_counts_as_no_record(watch, content):
    watch.state_file.write_bytes(content)
    assert [watch.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    assert set(watch.state()) == {str(watch.project.resolve())}


@pytest.mark.parametrize("entry", ["text", None, {"seen": 1}, {"woken": []}, {"woken_at": "1"}, {"woken_at": True}])
def test_an_entry_with_wrong_types_counts_as_no_record_and_keeps_the_others(watch, entry):
    good = {"seen": "x", "woken": "x", "woken_at": 1}
    watch.state_file.write_text(
        json.dumps({str(watch.project.resolve()): entry, str(watch.other.resolve()): good}), encoding="utf-8")
    assert [watch.check(), watch.check()] == [QUIET, WAKE]
    assert watch.record(watch.other) == good


def test_no_temporary_file_is_left(watch, monkeypatch):
    watch.check()
    before = snapshot(watch.state_file.parent)
    assert set(before) == {"state.json"}

    def refuse(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(watch.module.os, "replace", refuse)
    with pytest.raises(PermissionError):
        watch.check()
    assert snapshot(watch.state_file.parent) == before


def test_two_checks_at_once_keep_what_the_other_wrote(watch, monkeypatch):
    """The other one starts after the first has read state.json and before it writes."""
    load, others = watch.module.load_state, []

    def load_while_another_runs():
        state = load()
        if not others:
            others.append(threading.Thread(target=watch.module.main, args=([str(watch.other)],)))
            others[0].start()
            others[0].join(0.3)
        return state

    monkeypatch.setattr(watch.module, "load_state", load_while_another_runs)
    assert watch.module.main([str(watch.project)]) == QUIET
    others[0].join()
    assert set(watch.state()) == {str(watch.project.resolve()), str(watch.other.resolve())}


def test_a_check_that_cannot_have_the_state_stays_quiet(watch, monkeypatch):
    watch.check()
    before = watch.state_file.read_bytes()
    monkeypatch.setattr(watch.module.supervise, "LOCK_SECONDS", 0.1)
    with watch.module.supervise.Lock(watch.records / "state.lock"):
        assert watch.check() == QUIET  # this look would wake
    assert watch.state_file.read_bytes() == before
    assert watch.check() == WAKE


def deny(watch, monkeypatch, what: str, times: float) -> list[str]:
    """Reading ("read") or replacing ("replace") state.json is denied this many times; the list grows with every try."""
    tries: list[str] = []

    def denied_first(real, concerns):
        def attempt(*args, **kwargs):
            if concerns(*args):
                tries.append(what)
                if len(tries) <= times:
                    raise PermissionError(13, "in use by another process")
            return real(*args, **kwargs)
        return attempt

    if what == "read":
        monkeypatch.setattr(Path, "read_text", denied_first(Path.read_text, lambda path, *_: path == watch.state_file))
    else:
        monkeypatch.setattr(watch.module.os, "replace",
                            denied_first(os.replace, lambda _, target: Path(target) == watch.state_file))
    return tries


@pytest.mark.parametrize("what", ["read", "replace"])
def test_windows_tries_again_while_another_check_uses_the_state(watch, monkeypatch, what):
    watch.check(watch.other)
    others = watch.record(watch.other)
    monkeypatch.setattr(watch.module, "WINDOWS", True)
    with monkeypatch.context() as patch:
        tries = deny(watch, patch, what, 2)
        assert watch.check() == QUIET
    assert len(tries) == 3
    assert watch.record(watch.other) == others and watch.record()["seen"]
    assert watch.check() == WAKE


def test_a_state_that_stays_unreadable_on_windows_is_not_overwritten(watch, monkeypatch):
    watch.check(watch.other)
    before = snapshot(watch.state_file.parent)
    monkeypatch.setattr(watch.module, "WINDOWS", True)
    monkeypatch.setattr(watch.module, "STATE_SECONDS", 0.1)
    with monkeypatch.context() as patch:
        tries = deny(watch, patch, "read", float("inf"))
        assert watch.check() == QUIET
    assert len(tries) > 1
    assert snapshot(watch.state_file.parent) == before


def test_a_state_that_stays_unreadable_while_deadlines_are_compared_stays_quiet(supervised, monkeypatch):
    question(supervised, minutes_ago=5)
    monkeypatch.setattr(supervised.module, "WINDOWS", True)
    monkeypatch.setattr(supervised.module, "STATE_SECONDS", 0.1)
    with monkeypatch.context() as patch:
        deny(supervised, patch, "read", float("inf"))
        assert supervised.check() == QUIET
    assert not supervised.state_file.exists()
    assert supervised.check() == WAKE


def test_other_systems_do_not_try_again(watch, monkeypatch):
    watch.check()
    monkeypatch.setattr(watch.module, "WINDOWS", False)
    with monkeypatch.context() as patch:
        tries = deny(watch, patch, "replace", 1)
        with pytest.raises(PermissionError):
            watch.check()
        assert len(tries) == 1
    with monkeypatch.context() as patch:
        tries = deny(watch, patch, "read", 1)
        assert watch.module.load_state() == {}
        assert len(tries) == 1


# ---------------------------------------------------------------- starting commands


def test_a_command_that_is_only_a_cmd_file_is_started_by_its_full_name(watch, monkeypatch):
    found = "C:/tools/gh.cmd"
    started = []
    with monkeypatch.context() as patch:
        patch.setattr(watch.module.supervise.shutil, "which", lambda name, *args, **kwargs: found)
        patch.setattr(watch.module.supervise.os, "name", "nt")
        patch.setattr(subprocess, "run", lambda cmd, **kwargs: started.append((cmd, kwargs))
                      or subprocess.CompletedProcess(cmd, 0, "中文\n".encode("utf-8"), b""))
        answer = watch.module.run(watch.project, "gh", "pr", "list")
    assert answer == (0, "中文\n")
    ((cmd, kwargs),) = started
    assert cmd == [found, "pr", "list"] and "shell" not in kwargs
    assert kwargs["creationflags"] == 0x08000000 and kwargs["timeout"] == 45


@pytest.mark.skipif(os.name != "nt", reason="only Windows has .cmd files")
def test_a_real_cmd_file_runs_on_windows(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("sdd_watch_check", CHECK_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "only-cmd.cmd").write_bytes(b"@echo off\r\necho got %1\r\n")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    code, out = module.run(tmp_path, "only-cmd", "one")
    assert (code, out.strip()) == (0, "got one")


# ---------------------------------------------------------------- the project and the command line


def test_the_project_is_only_read(watch):
    before = snapshot(watch.project, with_mtime=True)
    for status in (idle(), step(ago(1)), step(ago(31)), "not json"):
        watch.status = status
        watch.check()
        watch.check()
    assert snapshot(watch.project, with_mtime=True) == before
    for cmd, kwargs in watch.calls:
        cmd = (Path(cmd[0]).stem.lower(), *cmd[1:])
        assert cmd[:2] == ("uv", "run") and cmd[2].endswith("sdd_drive.py") and cmd[3:] == ("status",) \
            or cmd == ("git", "rev-parse", "HEAD") or cmd[:3] == ("gh", "pr", "list")
        assert kwargs["cwd"] == watch.project.resolve()
        assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        assert kwargs["timeout"] == 45


def test_the_output_is_ascii(watch):
    watch.status = step(ago(31))
    assert watch.module.main([str(watch.project)]) == WAKE
    out = watch.capsys.readouterr().out
    assert out.startswith("wake") and "stalled:001-" in out and out.isascii()


@pytest.mark.parametrize("args", [[], [""]])
def test_without_a_project_it_prints_the_usage_and_does_not_wake(watch, args):
    assert watch.module.main(args) == QUIET
    captured = watch.capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("usage:")
    assert watch.calls == [] and not watch.state_file.exists()


def test_plain_python_can_run_it():
    done = subprocess.run([sys.executable, str(CHECK_PY)], capture_output=True, timeout=60)
    assert done.returncode == QUIET
    assert done.stderr.startswith(b"usage:")


def test_the_state_file_is_ignored_by_git():
    lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "orca/project-supervisor/skills/sdd-watch/state.json" in lines


# ---------------------------------------------------------------- a supervised project

SPEC = "001-登入"
SESSION = "session-1"
TASKS = "- [x] T001 a\n- [ ] T002 b\n"
RED_LINES = ("maintainer-changes", "protected-or-diverged", "spec-change", "checklist",
             "usage-or-repeated-failure", "merge-confirmation")


class Supervised(Watch):
    """A project with a record of a handover and a real git repository as its clone."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        super().__init__(tmp_path, monkeypatch, capsys)
        self.supervise = self.module.supervise
        clone = self.project.parent / f"{self.project.name}-bot"
        write_tree(clone, {f"specs/{SPEC}/spec.md": "# 登入\n"})
        self.clone = clone.resolve()
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "agentsettings.source", str(self.project.resolve()))
        # Not in the status of git, so a change of the tasks is nothing but a change of the tasks.
        (self.clone / ".git" / "info").mkdir(exist_ok=True)
        (self.clone / ".git" / "info" / "exclude").write_bytes(b"tasks.md\n")
        (self.clone / "specs" / SPEC / "tasks.md").write_bytes(TASKS.encode("utf-8"))
        self.git("add", "-A")
        self.commit("start")

        real_which, missing = REAL_WHICH, self

        def which(name, *args, **kwargs):
            if Path(name).stem == "git":
                return real_which(name, *args, **kwargs)
            if name == "orca" and missing.orca_problem == "missing":
                return None
            return str(tmp_path / "bin" / name)

        monkeypatch.setattr(self.supervise.shutil, "which", which)
        drive = REPO_ROOT / "claude" / "skills" / "sdd-drive" / "scripts" / "sdd_drive.py"
        monkeypatch.setattr(self.supervise, "drive_path", lambda: drive)

        real_time, self.offset = time.time, 0.0
        monkeypatch.setattr(self.module.time, "time", lambda: real_time() + self.offset)

        self.events: list[dict] = []
        self.path = self.supervise.record_path(self.project.resolve())
        self.event("handover", source=str(self.project.resolve()), workspace=str(self.clone),
                   commit=self.git("rev-parse", "HEAD"), specs=[SPEC])
        self.agent("working")

    def git(self, *args: str) -> str:
        done = self.real_run(["git", *args], cwd=self.clone, check=True, capture_output=True)
        return done.stdout.decode("utf-8").strip()

    def commit(self, message: str) -> None:
        self.git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                 "commit", "--quiet", "--allow-empty", "-m", message)

    def event(self, kind: str, /, **fields) -> None:  # a question and a report have a field "kind"
        self.events.append({"v": 1, "id": len(self.events) + 1, "at": ago(-self.offset / 60), "type": kind, **fields})
        self.write()

    def reported(self, minutes: float) -> None:
        """The hourly report was sent this many minutes after the start of the test."""
        self.event("report", kind="hourly")
        self.events[-1]["at"] = ago(-minutes)
        self.write()

    def write(self) -> None:
        self.records.mkdir(exist_ok=True)
        lines = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in self.events)
        self.path.write_bytes(lines.encode("utf-8"))

    def dispatch(self, step_id: int = 2, started_at: str | None = None) -> None:
        """For the step the status shows now, unless told otherwise."""
        opened = (self.status.get("open_step") if isinstance(self.status, dict) else None) or {}
        self.event("dispatch", spec=SPEC, phase="tasks", step=step_id,
                   started_at=started_at or opened.get("started_at") or ago(0), agent="claude", model=None,
                   session=SESSION, reason=None)

    def deliver(self) -> None:
        self.event("delivery", branch=SPEC, spec=SPEC, pr=7, head=self.git("rev-parse", "HEAD"), files=None)

    def agent(self, state: str | None) -> None:
        other = {"orcaSessionId": "another", "state": "done"}
        self.agents = [other] if state is None else [other, {"orcaSessionId": SESSION, "state": state}]

    def at(self, minutes: float) -> int:
        """Look when this many minutes have passed since the start of the test."""
        self.offset = minutes * 60
        return self.check()

    def ran(self, name: str) -> list[tuple[tuple, dict]]:
        return [(cmd, kwargs) for cmd, kwargs in self.calls if Path(cmd[0]).stem.lower() == name]


@pytest.fixture
def supervised(tmp_path, monkeypatch, capsys):
    return Supervised(tmp_path, monkeypatch, capsys)


@pytest.mark.parametrize("state", ["done", "blocked", "waiting", None], ids=["done", "blocked", "waiting", "gone"])
def test_a_worker_that_ended_or_waits_for_input_wakes_once(supervised, state):
    supervised.status = step(ago(0))
    supervised.dispatch()
    supervised.agent(state)
    assert [supervised.check() for _ in range(3)] == [WAKE, QUIET, QUIET]
    supervised.age_last_wake(100)
    assert supervised.check() == QUIET
    assert any(cmd[1:] == ("agent", "list", "--json") for cmd, _ in supervised.ran("orca"))


def test_a_working_worker_does_not_wake_and_its_next_end_wakes_again(supervised):
    supervised.status = step(ago(0))
    supervised.dispatch()
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]
    supervised.agent("waiting")
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]
    supervised.agent("working")
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]
    supervised.agent("waiting")
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]


@pytest.mark.parametrize("problem", [
    "missing", 1, "not json", '{"ok": false}', subprocess.TimeoutExpired("orca", 45), "no-dispatch", "old-dispatch",
], ids=["missing", "exit", "garbage", "not-ok", "timeout", "no-dispatch", "dispatch-of-an-earlier-step"])
def test_an_unknown_worker_wakes_only_without_progress(supervised, problem):
    supervised.status = step(ago(0))
    if problem == "old-dispatch":
        supervised.dispatch(step_id=1)
    elif problem != "no-dispatch":
        supervised.dispatch()
    if problem in ("no-dispatch", "old-dispatch"):
        supervised.agent(None)
    else:
        supervised.orca_problem = problem
    assert [supervised.at(0), supervised.at(0), supervised.at(29)] == [QUIET, QUIET, QUIET]
    assert [supervised.at(31), supervised.at(32)] == [WAKE, QUIET]
    supervised.age_last_wake(100)
    assert supervised.check() == QUIET


def new_commit(supervised):
    supervised.commit("progress")


def new_file(supervised):
    (supervised.clone / "新的.py").write_bytes(b"a\n")
    supervised.status = {**supervised.status, "dirty": ["程式.py", "新的.py"]}


def longer_file(supervised):
    (supervised.clone / "程式.py").write_bytes(b"one\ntwo\n")


def more_tasks(supervised):
    (supervised.clone / "specs" / SPEC / "tasks.md").write_bytes(
        TASKS.replace("[ ]", "[x]").encode("utf-8") + b"- [x] T003 c\n")


@pytest.mark.parametrize("progress", [new_commit, new_file, longer_file, more_tasks])
def test_a_long_step_with_progress_does_not_wake_until_the_progress_ends(supervised, progress):
    supervised.status = {**step(ago(0)), "dirty": ["程式.py"]}
    (supervised.clone / "程式.py").write_bytes(b"one\n")
    supervised.dispatch()
    assert supervised.at(0) == QUIET
    progress(supervised)
    assert [supervised.at(10), supervised.at(35)] == [QUIET, QUIET]  # older than 30 minutes, changed 25 ago
    assert [supervised.at(45), supervised.at(46)] == [WAKE, QUIET]
    supervised.age_last_wake(100)
    assert supervised.check() == QUIET


def test_running_tests_wake_once_after_30_minutes_from_their_start(supervised):
    supervised.status = locked_by_tests(ago(0))
    assert [supervised.at(0), supervised.at(29)] == [QUIET, QUIET]
    assert [supervised.at(31), supervised.at(32)] == [WAKE, QUIET]
    supervised.age_last_wake(100)
    assert supervised.check() == QUIET
    supervised.offset = 0
    supervised.status = locked_by_tests(ago(31))  # another run, seen for the first time
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]
    assert supervised.ran("orca") == []


def test_a_change_of_the_status_or_of_the_delivered_pr_wakes_on_the_second_look(supervised):
    other = pr(number=8, headRefName="other", statusCheckRollup=[{"conclusion": "", "status": "IN_PROGRESS"}])
    mine = pr(headRefName=SPEC, statusCheckRollup=[{"conclusion": "", "status": "IN_PROGRESS"}])
    supervised.deliver()
    supervised.prs = [mine, other]
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]

    supervised.prs = [mine, {**other, "statusCheckRollup": [{"conclusion": "FAILURE"}]}]
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]

    supervised.prs = [{**mine, "statusCheckRollup": [{"conclusion": "SUCCESS"}]}, supervised.prs[1]]
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]

    supervised.status = idle(next={"action": "start", "spec": SPEC, "phase": "implement"})
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    assert supervised.ran("orca") == []
    assert all(Path(kwargs["cwd"]).resolve() == supervised.clone
               for name in ("uv", "gh") for _, kwargs in supervised.ran(name))
    assert supervised.ran("uv") and supervised.ran("gh")


def test_the_answer_of_github_about_conflicts_wakes_only_for_a_delivered_pr(supervised):
    supervised.deliver()
    supervised.prs = [pr(headRefName=SPEC, mergeable="UNKNOWN")]
    for project in (supervised.project, supervised.other):  # the other one was not handed over
        assert [supervised.check(project) for _ in range(3)] == [QUIET, WAKE, QUIET]

    supervised.prs = [pr(headRefName=SPEC)]
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    assert [supervised.check(supervised.other) for _ in range(3)] == [QUIET, QUIET, QUIET]


@pytest.mark.parametrize("checks", [[{"conclusion": "SUCCESS"}], [{"conclusion": "SKIPPED"}, {"conclusion": "NEUTRAL"}]],
                         ids=["passed", "all-skipped"])
def test_the_first_checks_of_a_delivered_pr_are_a_change(supervised, checks):
    supervised.deliver()
    supervised.prs = [pr(headRefName=SPEC, statusCheckRollup=[])]
    for project in (supervised.project, supervised.other):  # the other one was not handed over
        assert [supervised.check(project) for _ in range(3)] == [QUIET, WAKE, QUIET]
    supervised.prs = [pr(headRefName=SPEC, statusCheckRollup=checks)]
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    assert [supervised.check(supervised.other) for _ in range(3)] == [QUIET, QUIET, QUIET]  # as before


def test_a_damaged_record_wakes_once_on_the_second_look(supervised):
    supervised.path.write_bytes(b"not a record\n")
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]
    supervised.age_last_wake(100)
    assert supervised.check() == QUIET
    assert supervised.path.read_bytes() == b"not a record\n"


def test_a_stopped_project_never_wakes(supervised):
    supervised.dispatch()
    supervised.event("stop", reason="done")
    supervised.agent("done")
    for status in (idle(), step(ago(31)), locked_by_tests(ago(31)), "not json"):
        supervised.status = status
        assert [supervised.check(), supervised.check()] == [QUIET, QUIET]
    assert supervised.ran("uv") == []


def test_a_project_without_its_own_record_is_watched_as_before(supervised):
    supervised.status = step(ago(31))
    assert [supervised.check(supervised.other), supervised.check(supervised.other)] == [WAKE, QUIET]
    assert supervised.ran("orca") == []
    assert all(Path(kwargs["cwd"]).resolve() == supervised.other.resolve() for _, kwargs in supervised.calls)


def ask(supervised, kind: str) -> int:
    supervised.event("question", kind=kind, spec=SPEC, stage=None, background="b", options=["one", "two"],
                     recommended=1, scope="technical", covers=None)
    return supervised.events[-1]["id"]


def running_ci(**changes) -> dict:
    return pr(headRefName=SPEC, statusCheckRollup=[{"conclusion": "", "status": "IN_PROGRESS"}], **changes)


def another_status(supervised):
    supervised.status = idle(next={"action": "start", "spec": SPEC, "phase": "implement"})


def ended_ci(supervised):
    supervised.prs = [pr(headRefName=SPEC)]


@pytest.mark.parametrize("change", [another_status, new_commit, ended_ci])
def test_only_waiting_for_a_red_line_does_not_wake(supervised, change):
    supervised.deliver()
    supervised.prs = [running_ci()]
    assert [supervised.check(), supervised.check()] == [QUIET, WAKE]
    question = ask(supervised, "merge-confirmation")
    change(supervised)
    assert [supervised.check() for _ in range(3)] == [QUIET, QUIET, QUIET]

    supervised.event("answer", question=question, text="go on")
    assert [supervised.check() for _ in range(3)] == [QUIET, WAKE, QUIET]


@pytest.mark.parametrize("kind", RED_LINES)
def test_a_red_line_is_not_repeated_however_long_it_waits(supervised, kind):
    assert [supervised.check(), supervised.check()] == [QUIET, WAKE]
    ask(supervised, kind)
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]
    # A report as of then, so that no report is due either.
    supervised.event("report", kind="hourly", at=ago(-100 * 60))
    another_status(supervised)
    assert [supervised.at(100 * 60) for _ in range(3)] == [QUIET, QUIET, QUIET]


def test_an_open_step_whose_executor_ended_wakes_despite_a_red_line(supervised):
    ask(supervised, "spec-change")
    supervised.status = step(ago(0))
    supervised.dispatch()
    supervised.agent("done")
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]


READING_GIT = {"cat-file", "config", "diff", "for-each-ref", "log", "ls-files", "ls-tree", "rev-list", "rev-parse",
               "show", "status", "symbolic-ref", "worktree"}


def test_the_project_and_the_clone_are_only_read(supervised):
    supervised.dispatch()
    supervised.deliver()
    supervised.prs = [pr(headRefName=SPEC)]
    (supervised.clone / "程式.py").write_bytes(b"one\n")

    supervised.records.joinpath("state.lock").touch()  # the lock for state.json belongs to the bot

    def everything():
        return [snapshot(folder, with_mtime=True)
                for folder in (supervised.project, supervised.clone, supervised.records)]

    before = everything()
    for status in (idle(), step(ago(0)), step(ago(31)), locked_by_tests(ago(0)), "not json"):
        supervised.status = {**status, "dirty": ["程式.py"]} if isinstance(status, dict) else status
        for state in ("working", "done"):
            supervised.agent(state)
            supervised.check()
            supervised.check()
    assert everything() == before
    for cmd, kwargs in supervised.calls:
        name, args = Path(cmd[0]).stem.lower(), list(cmd[1:])
        assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        if name == "git":
            while args[0].startswith("-"):
                del args[:2 if args[0] in ("-c", "-C") else 1]
            assert args[0] in READING_GIT, cmd
            assert args[0] != "worktree" or args[1] == "list", cmd
        elif name == "gh":
            assert args[:2] in (["pr", "list"], ["pr", "view"], ["pr", "checks"]), cmd
        elif name == "orca":
            assert args == ["agent", "list", "--json"], cmd
        else:
            assert name == "uv" and args[0] == "run" and args[1].endswith("sdd_drive.py") and args[2:] == ["status"]


# ---------------------------------------------------------------- the content of the repo

BOT = REPO_ROOT / "orca" / "project-supervisor"
SKILL = BOT / "skills" / "sdd-watch"
CONTENT = git_run(REPO_ROOT, "ls-files", "-z", "--", "orca").split("\0")[:-1]

PRIVATE = {
    "e-mail": re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    "machine path": re.compile(r"/(home|Users|root|mnt|media)/\w|\b[A-Za-z]:[\\/]\w"),
    "conversation ID": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-|\b[0-9a-f]{24,}\b|\bsession_\w{8,}", re.IGNORECASE),
    "date": re.compile(r"\b20\d\d[-/.年]\s?\d{1,2}\b"),
}


def test_the_bot_has_exactly_the_managed_files():
    names = ["README.md", "project-supervisor/SOUL.md"]
    names += [f"project-supervisor/skills/sdd-watch/{name}" for name in (
        "README.md", "SKILL.md", "scripts/check.py", "scripts/supervise.py")]
    assert sorted(CONTENT) == [f"orca/{name}" for name in names]


@pytest.mark.parametrize("rel", CONTENT)
def test_the_content_has_nothing_private(rel, sdd_grill):
    text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), 1):
        assert not sdd_grill.looks_like_secret(line), f"{rel}:{number} looks like a secret"
        for kind, pattern in PRIVATE.items():
            assert not pattern.search(line), f"{rel}:{number} has a {kind}"


@pytest.mark.parametrize("kind, text", [
    ("e-mail", "寫信到 someone@example.invalid"),
    ("machine path", "在 /home/someone/wk"),
    ("machine path", r"在 C:\Users\someone"),
    ("conversation ID", "對話 3b36002d-38eb-4eac-adac-d63ff7e10b89"),
    ("date", "管理者 2020-01-01 同意"),
])
def test_the_private_patterns_find_what_they_are_for(kind, text):
    assert PRIVATE[kind].search(text)


def test_the_rules_are_the_baseline_with_the_agreed_changes():
    soul = (BOT / "SOUL.md").read_text(encoding="utf-8")
    contract = REPO_ROOT / "specs" / "021-orca-bot-deploy" / "contracts" / "soul-baseline.md"
    baseline = contract.read_text(encoding="utf-8").split("<!-- baseline:start -->")[1].split("<!-- baseline:end -->")[0]
    assert soul.startswith("# Project Supervisor\n")
    assert "project 監督者" not in soul
    assert "skills/sdd-watch/SKILL.md" in soul
    # Everything else is word for word the baseline: title, purpose, heading, take-over line and first item.
    changed = {line for line in baseline.splitlines() if line.strip()} - set(soul.splitlines())
    # A baseline line counts when SOUL.md no longer has it word for word; added lines do not count. 6 lines differ
    # since 021 (the separator and the second title count as two); 022 rewrites these 10 as well.
    rewritten = ("- **照 `sdd-drive` skill", "- **一個 Spec 一個 PR**", "- **保持工作區乾淨**", "4. 任務清單",
                 "5. 若過程中", "確認無問題後",
                 "  - 工作區有管理者未提交的改動", "- **即時提問", "- **每 1 小時", "- **自動結案")
    for start in rewritten:
        assert any(line.startswith(start) for line in changed), start
    assert len(changed) == 16
    for phrase in ("sdd_drive.py", "專用工作目錄", "依編號", "最新的 `main`", "不得 push", "高風險", "另一家",
                   "需求取捨"):
        assert phrase in soul, phrase
    headings = [line for line in soul.splitlines() if line.startswith("#")]
    assert [line for line in headings if line.startswith("# ")] == ["# Project Supervisor"]
    assert not any("never" in line.lower() for line in headings)
    assert "未經允許" not in soul


def test_the_rules_have_the_red_lines_of_the_supervision():
    soul = (BOT / "SOUL.md").read_text(encoding="utf-8")
    red_lines = soul.split("不可越界的紅線", 1)[1].split("記錄灰色地帶", 1)[0]
    assert "checklist 有未勾選的項目" in red_lines
    assert "plan-input" not in red_lines
    uncommitted = [line for line in red_lines.splitlines() if "未提交的改動" in line]
    assert len(uncommitted) == 1 and "會受影響的" in uncommitted[0]


def test_the_skill_is_english_and_has_a_chinese_readme():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert text.isascii()
    _, head, body = text.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in head.splitlines())
    assert fields["name"] == "sdd-watch"
    assert fields["description"].strip()
    assert "30 minutes" in body and "SOUL.md" in body
    readme = (SKILL / "README.md").read_text(encoding="utf-8")
    assert re.search(r"[\u4e00-\u9fff]{4}", readme)


@pytest.mark.parametrize("needed", [
    # 1 take over, 2 hand out a step
    "handover", "*/3 * * * *", "--precheck-timeout 120", "--runs-in chat", "check.py", "orca agent launch",
    "--agent claude", "--retry-launch", "dispatch",
    # 3 accept a step, 6 uncommitted changes, 7 merge, 9 nothing to do
    "SDD-REPORT", "finish", "abandon", "intervene", "gh pr merge", "git push", "NO_REPLY",
])
def test_the_skill_covers_the_steps_of_the_supervisor(needed):
    assert needed in (SKILL / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("action", [
    "worker-running", "worker-ended", "worker-unknown", "testing", "pr", "docs", "dirty", "deliver", "sync",
    "not-handed-over-spec", "start", "test", "blocked", "question-due", "waiting", "checklists",
    "spec-changed",
])
def test_the_skill_says_what_to_do_for_each_action(action):
    assert f"`{action}`" in (SKILL / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("command", ["supervise ask", "supervise answer", "supervise adopt"])
def test_the_skill_says_how_to_ask_and_to_settle_a_question(command):
    assert command in (SKILL / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", RED_LINES)
def test_the_skill_names_every_red_line(kind):
    assert f"`{kind}`" in (SKILL / "SKILL.md").read_text(encoding="utf-8")


def test_the_skill_leaves_open_checklists_to_the_maintainer():
    option = "--ignore-checklists"
    blocks = re.split(r"\n\s*\n", (SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert any(option in block and re.search(r"\bonly\b", block, re.IGNORECASE) and "maintainer" in block
               for block in blocks)


@pytest.mark.parametrize("command", ["gh pr merge", "git push"])
def test_the_skill_forbids_merging_and_pushing_by_hand(command):
    blocks = re.split(r"\n\s*\n", (SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert any(command in block and re.search(r"\b(not|never)\b", block, re.IGNORECASE) for block in blocks)


@pytest.mark.parametrize("name", ["check.py", "supervise.py"])
def test_the_scripts_declare_no_dependencies(name):
    assert "# dependencies = []\n" in (SKILL / "scripts" / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- deadlines (US3)


def question(supervised, kind: str = "decision", minutes_ago: float = 0) -> None:
    supervised.event("question", kind=kind, spec=SPEC, stage=None, background="?", options=["a", "b"],
                     recommended=1, scope="technical", covers=None)
    supervised.events[-1]["at"] = ago(minutes_ago)
    supervised.write()


def test_a_due_question_wakes_once_and_again_after_six_hours(supervised):
    question(supervised)
    assert [supervised.at(minutes) for minutes in (0, 2, 3.1, 6, 9)] == [QUIET, QUIET, WAKE, QUIET, QUIET]
    supervised.reported(minutes=6 * 60)
    assert [supervised.at(6 * 60), supervised.at(6 * 60 + 4), supervised.at(6 * 60 + 7)] == [QUIET, WAKE, QUIET]
    supervised.event("adoption", question=supervised.events[1]["id"], option=1, why="-")
    assert supervised.at(6 * 60 + 9) == QUIET


def test_every_deadline_wakes_on_its_own(supervised):
    question(supervised, minutes_ago=4)
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]
    question(supervised, minutes_ago=4)
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]


def test_the_end_of_a_wait_wakes_once_and_again_after_six_hours(supervised):
    supervised.event("wait", until=ago(-10), reason="quota")
    assert [supervised.at(minutes) for minutes in (0, 3, 9, 10.1, 13)] == [QUIET, QUIET, QUIET, WAKE, QUIET]
    assert supervised.at(16) == WAKE  # the status itself, which nobody had seen during the wait
    supervised.reported(minutes=6 * 60)
    assert [supervised.at(6 * 60 + 11), supervised.at(6 * 60 + 14)] == [WAKE, QUIET]


def test_a_wait_that_was_followed_by_work_is_over(supervised):
    supervised.status = step(ago(0))
    supervised.event("wait", until=ago(5), reason="quota")
    supervised.event("dispatch", spec=SPEC, phase="tasks", step=2, started_at=supervised.status["open_step"]["started_at"],
                     agent="claude", model="m", session=SESSION, reason="r")
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]


def test_the_skill_covers_the_quota_and_late_answers():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for words in ("supervise wait", "quota", "usage-or-repeated-failure", "supervise adopt", "due", "after\n   that"):
        assert words in text, words


def test_the_skill_records_the_gaps_of_a_check_before_it_goes_on():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    (row,) = [line for line in text.splitlines() if line.strip().startswith("| `gaps-found` |")]
    assert '"Gaps"' in row and "Go on" not in row
    gaps = re.search(r"^\*\*Gaps\.\*\*.*?(?=^\*\*|^## )", text, re.MULTILINE | re.DOTALL).group()
    assert "supervise intervene --stage check" in gaps
    assert re.search(r"without\s+`--repair-task`", gaps)
    for words in ("`findings`", "`missing`", "`partial`", "`contradicts`", "`unrequested`", "`limit`",
                  "`usage-or-repeated-failure`", "`spec-change`", "--scope requirement"):
        assert words in gaps, words
    # What is no plain omission is settled first; only then it is recorded and the work goes on.
    assert gaps.index("`unrequested`") < gaps.index("supervise intervene") < gaps.index("`limit`")


# ---------------------------------------------------------------- reports (US4)


def test_a_due_report_wakes_once_each_hour(supervised):
    supervised.status = step(ago(0))
    supervised.dispatch()
    marks = []
    for minutes in (0, 20, 40, 59, 60.1, 63):
        supervised.commit("progress")
        marks.append(supervised.at(minutes))
    assert marks == [QUIET, QUIET, QUIET, QUIET, WAKE, QUIET]
    supervised.reported(minutes=63)
    for minutes, expected in ((80, QUIET), (100, QUIET), (122, QUIET), (123.1, WAKE)):
        supervised.commit("progress")
        assert supervised.at(minutes) == expected


def test_the_rules_and_the_skill_cover_the_reports():
    soul = (BOT / "SOUL.md").read_text(encoding="utf-8")
    rhythm = soul.split("## 追蹤節奏")[1]
    for words in ("沒有新的 commit", "以文字提問", "`supervise.py`"):
        assert words in rhythm, words
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for words in ("`final-report`", "supervise report --hourly", "supervise report --final", "--sent",
                  "orca automations remove"):
        assert words in text, words
    assert re.search(r"[Kk]eep the clone", text)


def test_the_executor_of_a_step_with_the_same_number_does_not_wake(supervised):
    """The clone was made again: its steps are counted from 1 once more."""
    supervised.status = step(ago(5))
    supervised.dispatch()
    supervised.agent(None)
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]
    supervised.status = step(ago(0))
    assert [supervised.check(), supervised.check()] == [QUIET, QUIET]
    supervised.dispatch()
    assert [supervised.check(), supervised.check()] == [WAKE, QUIET]  # the new one ended too


def hand_over(supervised) -> None:
    supervised.event("handover", source=str(supervised.project.resolve()), workspace=str(supervised.clone),
                     commit=supervised.git("rev-parse", "HEAD"), specs=[SPEC])


def checks(supervised, *minutes: float) -> list[int]:
    """The results at these times while the step makes progress, so that only a deadline wakes."""
    marks = []
    for minute in minutes:
        supervised.commit("progress")
        marks.append(supervised.at(minute))
    return marks


def test_a_new_handover_does_not_put_off_the_hourly_report(supervised):
    supervised.status = step(ago(0))
    supervised.dispatch()
    assert checks(supervised, 0, 25, 50) == [QUIET, QUIET, QUIET]
    hand_over(supervised)
    assert checks(supervised, 59, 60.1, 63) == [QUIET, WAKE, QUIET]


def test_the_hour_starts_again_after_a_stop(supervised):
    supervised.status = step(ago(0))
    supervised.dispatch()
    assert checks(supervised, 0, 25, 50) == [QUIET, QUIET, QUIET]
    supervised.event("report", kind="hourly")
    supervised.event("stop", reason="pause")
    assert checks(supervised, 70) == [QUIET]
    supervised.at(75)
    hand_over(supervised)
    assert checks(supervised, 76, 100, 111, 134, 135.1, 138) == [QUIET, QUIET, QUIET, QUIET, WAKE, QUIET]


def skill_section(start: str) -> str:
    """The text of the skill from a heading or a bold lead to the next one."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    return re.search(rf"^{re.escape(start)}.*?(?=^\*\*[A-Z]|^## |\Z)", text, re.MULTILINE | re.DOTALL).group()


def test_the_skill_lets_only_the_maintainer_choose_the_version_of_a_changed_spec():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    (row,) = [line for line in text.splitlines() if line.startswith("| `spec-changed` |")]
    assert '"A changed spec"' in row
    section = skill_section("**A changed spec.**")
    for words in ("`changed_documents`", "`answer`", "`spec-change`", "supervise ask --kind spec-change --spec",
                  "supervise redo --spec <spec> --question <id>", "--condition spec-version", "`busy`"):
        assert words in section, words
    assert section.index("`answer`") < section.index("supervise ask") < section.index("supervise redo")
    for command in ("supervise redo", "--condition spec-version"):
        for block in re.split(r"\n\s*\n", text):
            if command in block:
                assert re.search(r"\bonly\b", block, re.IGNORECASE) and "maintainer" in block, command


def test_the_skill_names_the_spec_and_the_stage_of_a_question():
    asking = skill_section("## Asking")
    for words in ("[--stage <stage>]", "`--spec`", "`--stage`", "under way", "next one", "`merge-confirmation`"):
        assert words in asking, words
    for section in (skill_section("## Repairing"), skill_section("**Gaps.**")):
        assert "--kind usage-or-repeated-failure --spec <spec> --stage" in section
    text = " ".join((SKILL / "SKILL.md").read_text(encoding="utf-8").split())
    assert "maintainer's answer about this spec allows more" not in text
    assert "without `--stage`" in " ".join(skill_section("**The quota is used up.**").split())


def test_the_skill_covers_the_new_conditions_of_the_gate():
    gate = skill_section("## The gate")
    for start, words in (("| `questions` `pending` |", "End the round"), ("| `spec-version` `fail` |", '"A changed spec"')):
        (row,) = [line for line in gate.splitlines() if line.startswith(start)]
        assert words in row
    confirming = " ".join(skill_section("**Confirming.**").split())
    assert "--condition <condition> --question <id> --text" in confirming
    assert "ask again" in confirming and "`supervise deliver` again" not in confirming
    (secret,) = [line for line in (SKILL / "SKILL.md").read_text(encoding="utf-8").splitlines()
                 if line.startswith("| `secret` |")]
    assert "--condition secrets --question <id>" in secret


def test_the_skill_tells_the_two_choices_for_a_spec_under_way_apart():
    section = skill_section("**A changed spec.**")
    rows = {line.split("|")[1].strip(): line for line in section.splitlines() if line.startswith("| ")}
    wanted, unwanted = rows["not in `unwanted`"], rows["in `unwanted`"]
    assert "`redo`" in wanted and "`confirm`" in wanted and "`drop`" not in wanted
    assert "`drop`" in unwanted and "`confirm`" in unwanted and "`redo`" not in unwanted
    assert "recommend to give it up" in unwanted
    words = " ".join(section.split())
    assert "supervise drop --spec <spec> --question <id>" in words
    assert "`pr-open`: ask the maintainer to close the pull request, never close it yourself" in words


@pytest.mark.parametrize("command", ["supervise drop", "--condition pushed"])
def test_the_skill_uses_these_only_after_the_maintainer_chose(command):
    """In the same list item or table row."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    parts = [part for part in re.split(r"\n(?=- |\| |\n)", text) if command in part]
    assert parts
    for part in parts:
        assert re.search(r"Only after the\s+maintainer explicitly", part), part


def test_the_skill_judges_the_platforms_after_ci():
    text = " ".join((SKILL / "SKILL.md").read_text(encoding="utf-8").split())
    gate = skill_section("## The gate")
    assert "before you wait for a `pending` one" not in text
    assert "`platforms` is `pending` until `ci` has passed" in " ".join(gate.split())
    (row,) = [line for line in text.split(" | ") if line.startswith("Only after CI has passed for this commit")]
    assert "every platform" in row


def test_the_skill_covers_closed_pull_requests_and_withdrawn_documents():
    gate = skill_section("## The gate")
    (row,) = [line for line in gate.splitlines() if line.startswith("| `content` `fail` |")]
    for words in ("`docs-conflict`", "hand over again", "close the pull request"):
        assert words in row, words
    closed = " ".join(skill_section("**The pull request is no longer open**").split())
    assert closed.index("`CLOSED`") < closed.index("- The documents") < closed.index("- A spec")
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    (row,) = [line for line in text.splitlines() if line.startswith("| `not-handed-over-spec` |")]
    for words in ("finished it in their own branch", "merged into `main` first", "supervise handover"):
        assert words in row, words
    confirming = " ".join(skill_section("**Confirming.**").split())
    assert "another commit since" in confirming and "`not-ready`; ask again" in confirming


def test_the_rules_stop_for_a_spec_that_is_not_needed_any_more():
    soul = (BOT / "SOUL.md").read_text(encoding="utf-8")
    red_lines = soul.split("不可越界的紅線", 1)[1].split("記錄灰色地帶", 1)[0]
    (line,) = [line for line in red_lines.splitlines() if "進行中的 Spec" in line]
    for words in ("撤回", "自行完成", "繼續或放下", "由管理者關閉"):
        assert words in line, words


def test_the_rules_stop_for_a_spec_that_is_changed_during_the_work():
    soul = (BOT / "SOUL.md").read_text(encoding="utf-8")
    red_lines = soul.split("不可越界的紅線", 1)[1].split("記錄灰色地帶", 1)[0]
    (line,) = [line for line in red_lines.splitlines() if "實作中的 Spec" in line]
    for words in ("管理者修改", "保留 PR", "重做", "舊版合併"):
        assert words in line, words
    assert "實作中的 spec" in (SKILL / "README.md").read_text(encoding="utf-8")
