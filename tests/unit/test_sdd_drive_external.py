"""Unit tests for implement by other tools in home/skills/sdd-drive/scripts/sdd_drive.py (spec 011).

The contract is specs/011-sdd-drive-other-models/contracts/cli.md and data-model.md. The fake projects, the fake claude
and the isolation of HOME and git come from test_sdd_drive.py. The other tools are always the fake worker named by
SDD_DRIVE_TOOLS and the settings of /sdd-models are written to the temporary HOME: no real tool or model is started.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import REPO_ROOT, git_run, tree_snapshot, write_tree
from test_sdd_drive import (  # noqa: F401  (drive_env and drive_module are fixtures)
    FAIL_CMD, OWN_GITIGNORE, PASS_CMD, T0, T1, TIMING, UUID1, UUID2, Result, blank_state, calls, drive, drive_env,
    drive_module, make_project, read_state, run_phase, scenarios, state_file, status, window_event, write_state,
)
from test_sdd_drive import attempt as attempt_record

FAKE_WORKER = REPO_ROOT / "tests" / "unit" / "fixtures" / "sdd_drive" / "fake_worker.py"
SPEC = "001-alpha"
SEQUENTIAL = """# Tasks: alpha

## Phase 1: Setup

- [ ] T001 Write src/t001.txt

## Phase 2: Core

- [ ] T002 Write src/t002.txt
"""


# ------------------------------------------------------------------- harness


def tools_json(*names: str) -> str:
    """A value for SDD_DRIVE_TOOLS in which only these tools are found."""
    return json.dumps({name: [sys.executable, str(FAKE_WORKER), name] for name in names})


@pytest.fixture(autouse=True)
def worker_env(drive_env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SDD_DRIVE_TOOLS", tools_json("agy", "copilot"))
    monkeypatch.setenv("FAKE_WORKER_LOG", str(tmp_path / "worker-log.jsonl"))
    monkeypatch.setenv("FAKE_WORKER_CHILD", str(tmp_path / "worker-child"))
    monkeypatch.delenv("FAKE_WORKER", raising=False)


@pytest.fixture
def m(drive_module):  # noqa: F811
    drive_module.load_grill()
    return drive_module


def settings(tmp_path: Path, *models: str, excluded=()) -> Path:
    """Write the settings of /sdd-models: "agy/gemini-a" and so on, and {"path", "root_commit", "added_at"}."""
    at = "2026-01-01T00:00:00Z"
    chosen = [model.split("/", 1) for model in models]
    data = {"tool": "sdd-models", "schema": 1, "updated_at": at,
            "models": [{"tool": tool, "model": model, "tested_at": at} for tool, model in chosen],
            "excluded": list(excluded)}
    path = tmp_path / "fake-home" / ".claude" / "sdd-models.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    return path


def fake(monkeypatch, **config) -> None:
    """Configure the fake worker; see its docstring. Windows limits the value to 32767 characters."""
    monkeypatch.setenv("FAKE_WORKER", json.dumps(config, ensure_ascii=False))


def project(tmp_path: Path, tasks: str, command: str = PASS_CMD, git: bool = True, specs: dict | None = None) -> Path:
    """A project whose SPEC is ready for implement."""
    ready = {"plan": True, "tasks": tasks, "command": command}
    return make_project(tmp_path, git=git, specs={SPEC: ready, **(specs or {})})


def external(module, root: Path, model: str = "sonnet", reason: str = "Mechanical work.") -> Result:
    return run_phase(module, root, SPEC, "implement", model, reason, "--external")


def log(tmp_path: Path) -> list[dict]:
    path = tmp_path / "worker-log.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_bytes().decode("utf-8").splitlines() if line.strip()]


def starts(tmp_path: Path) -> list[dict]:
    return [event for event in log(tmp_path) if event["event"] == "start"]


def claude_phases(tmp_path: Path) -> list[str]:
    """The phase of every Claude child session, in order."""
    return [re.search(r"^Phase: (\w+)\r?$", call["stdin"], re.MULTILINE).group(1) for call in calls(tmp_path)]


def commits(root: Path) -> list[str]:
    """The subjects, newest first."""
    return git_run(root, "log", "--format=%s").splitlines()


def tasks_bytes(root: Path) -> bytes:
    return (root / "specs" / SPEC / "tasks.md").read_bytes()


def own_file(root: Path, name: str) -> Path:
    return root / ".specify" / "sdd-drive" / name


def read_batches(root: Path) -> dict:
    return json.loads(own_file(root, "batches.json").read_bytes().decode("utf-8"))


def only_attempt(result: Result) -> dict:
    """The attempt of a run that is finished and needed no other model."""
    data = result.watched
    assert data["status"] == "finished" and len(data["attempts"]) == 1, result.describe()
    return data["attempts"][0]


def task_row(task: str, result: str = "done", code: str | None = None, tool: str = "agy",
             model: str = "gemini-a") -> dict:
    return {"id": task, "tool": tool, "model": model, "result": result, "code": code}


# ======================================================== T010 the success path


def test_success_without_any_claude_implement_session(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root, reason="Only renames files.")
    attempt = only_attempt(result)
    expected = {"tool": "agy", "model": "gemini-a", "outcome": "succeeded", "handover": False, "auto": False,
                "reason": "Only renames files.", "session_id": None, "resume": False, "model_used": [],
                "summary": "Done: T001, T002.", "detail": None, "failure": None, "counts_as_failure": False,
                "unbatched": []}
    assert {key: attempt[key] for key in expected} == expected, result.describe()
    assert [batch["tasks"] for batch in attempt["batches"]] == [[task_row("T001")], [task_row("T002")]]
    for batch in attempt["batches"]:
        assert (batch["remaining_percent"], batch["cap"], batch["warnings"]) == (100, None, [])
    assert result.json["state_after"]["next_phase"] == "test"
    assert result.json["failures"] == {}

    # One process for each task, one after the other.
    order = [(event["event"], event["name"]) for event in log(tmp_path) if event["event"] in ("start", "end")]
    assert order == [("start", "T001"), ("end", "T001"), ("start", "T002"), ("end", "T002")]
    assert all(os.path.samefile(event["cwd"], root) for event in starts(tmp_path))
    assert calls(tmp_path) == []

    assert tasks_bytes(root) == SEQUENTIAL.replace("- [ ]", "- [X]").encode("utf-8")
    assert (root / "src" / "t002.txt").read_bytes() == b"work of gemini-a for T002\n"
    assert commits(root) == [f"chore({SPEC}): complete T002 with agy", f"chore({SPEC}): complete T001 with agy",
                             "initial"]
    assert git_run(root, "show", "--name-only", "--format=", "HEAD~1").split() == [f"specs/{SPEC}/tasks.md",
                                                                                "src/t001.txt"]
    assert git_run(root, "rev-parse", "--abbrev-ref", "HEAD").strip() == SPEC
    assert git_run(root, "status", "--porcelain", "--untracked-files=all").split() == ["??", ".specify/feature.json"]
    assert not own_file(root, "worker").exists()
    state = read_state(root)
    assert (state["schema"], state["launch"], state["driver"]) == (2, None, None)

    # Everything after implement is done by Claude, as before.
    tested = drive(m, root, "test", "--spec", SPEC)
    assert tested.code == 0 and tested.json["passed"], tested.describe()
    checked = only_attempt(run_phase(m, root, SPEC, "check", "opus", "Comparison work."))
    assert (checked["tool"], checked["outcome"], checked["convergence"]) == ("claude", "succeeded", "converged")
    assert claude_phases(tmp_path) == ["check"]
    assert len(starts(tmp_path)) == 2
    assert status(m, root)["next"]["action"] == "none"


def test_copilot_success(m, tmp_path, monkeypatch):
    monkeypatch.setenv("SDD_DRIVE_SCRIPT", "must-not-reach-the-tool")
    settings(tmp_path, "copilot/cop-a")
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert (attempt["tool"], attempt["model"], attempt["outcome"]) == ("copilot", "cop-a", "succeeded"), \
        result.describe()
    for batch, task in zip(attempt["batches"], ("T001", "T002"), strict=True):
        assert batch["tasks"] == [task_row(task, tool="copilot", model="cop-a")]
        assert (batch["remaining_percent"], batch["cap"]) == (None, 2)
    assert [event["name"] for event in starts(tmp_path)] == ["T001", "T002"]
    for event in starts(tmp_path):
        assert "--deny-tool=shell(git push)" in event["argv"]
        assert "SDD_DRIVE_SCRIPT" not in event["env"]
    assert commits(root)[0] == f"chore({SPEC}): complete T002 with copilot"
    assert calls(tmp_path) == []


@pytest.mark.parametrize(("phase", "flags"), [
    ("plan", []), ("tasks", []), ("check", []), ("implement", ["--resume"]), ("implement", ["--fresh"]),
    ("implement", ["--resume", "--fresh"]),
])
def test_external_is_only_for_a_new_implement(m, tmp_path, phase, flags):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL, git=False)
    before = tree_snapshot(root)
    result = run_phase(m, root, SPEC, phase, "sonnet", "Mechanical work.", "--external", *flags)
    assert (result.code, result.json["reason"]) == (1, "usage")
    assert tree_snapshot(root) == before
    assert log(tmp_path) == [] and calls(tmp_path) == []


def test_only_the_marks_change_in_tasks_md(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    text = SEQUENTIAL.replace("\n", "\r\n") + (
        "  繼續的說明  \r\n- [x] T003 Done before\r\n- [ ] not a task\na line ending in LF\n\r\n"
        "the last line has no end")
    root = project(tmp_path, text)
    result = external(m, root)
    assert only_attempt(result)["outcome"] == "succeeded", result.describe()
    assert tasks_bytes(root) == text.replace("- [ ] T", "- [X] T").encode("utf-8")


def test_work_description(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    first = "- [ ] T001 Write src/t001.txt\n  with the details on an indented line"
    second = "- [ ] T002 Write src/t002.txt"
    root = project(tmp_path, f"# Tasks: alpha\n\n{first}\n{second}\n")
    result = external(m, root)
    assert only_attempt(result)["outcome"] == "succeeded", result.describe()
    briefs = {event["name"]: event["brief"] for event in starts(tmp_path)}
    assert list(briefs) == ["T001", "T002"]
    assert first in briefs["T001"] and "T002" not in briefs["T001"]
    assert second in briefs["T002"] and "T001" not in briefs["T002"]
    for task, brief in briefs.items():
        assert f"Spec directory: specs/{SPEC}\n" in brief
        assert f"specs/{SPEC}/plan.md" in brief
        assert f".specify/sdd-drive/worker/{task}/started" in brief
        assert f".specify/sdd-drive/worker/{task}/report.json" in brief
        assert "MUST NOT" in brief
        assert str(tmp_path) not in brief and tmp_path.as_posix() not in brief
        assert "sdd-models.json" not in brief


def test_project_without_git(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL, git=False)
    result = external(m, root)
    assert only_attempt(result)["outcome"] == "succeeded", result.describe()
    assert result.json["state_after"]["next_phase"] == "test"
    assert tasks_bytes(root) == SEQUENTIAL.replace("- [ ]", "- [X]").encode("utf-8")
    batches = read_batches(root)["batches"]
    assert [(batch["head"], batch["branch"], batch["warnings"]) for batch in batches] == [(None, None, [])] * 2
    assert not (root / ".git").exists()
    assert calls(tmp_path) == []


# ======================================================== T010 what a tool says is not enough


def test_done_without_a_change_is_accepted_when_the_tests_pass(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"*": {"files": {}}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert attempt["outcome"] == "succeeded", result.describe()
    assert [batch["tasks"] for batch in attempt["batches"]] == [[task_row("T001")], [task_row("T002")]]
    assert tasks_bytes(root) == SEQUENTIAL.replace("- [ ]", "- [X]").encode("utf-8")


@pytest.mark.parametrize("lie", [{"files": {}}, {"files": {}, "check": True}], ids=["report-only", "checked-off"])
def test_done_without_a_change_fails_when_the_tests_fail(m, tmp_path, monkeypatch, lie):
    settings(tmp_path, "agy/gemini-a", "copilot/cop-a")
    fake(monkeypatch, runs={"*": {"*": lie}})
    root = project(tmp_path, SEQUENTIAL, command=FAIL_CMD)
    result = external(m, root)
    attempt = only_attempt(result)
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "no-change"), result.describe()
    assert attempt["counts_as_failure"] is True
    assert attempt["failure"]["tasks"] == ["T001"]
    assert [batch["tasks"] for batch in attempt["batches"]] == [[task_row("T001", "failed", "no-change")]]
    assert result.json["failures"] == {"implement": 1}
    # The run stops: no other task, no other model, not even Claude.
    assert [event["name"] for event in starts(tmp_path)] == ["T001"]
    assert calls(tmp_path) == []
    assert tasks_bytes(root) == SEQUENTIAL.encode("utf-8")
    assert commits(root) == ["initial"]


def test_a_tool_that_checks_tasks_off_itself(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"T001": {"check": ["T001", "T002"]}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert attempt["outcome"] == "succeeded", result.describe()
    assert [batch["warnings"] for batch in attempt["batches"]] == [["tasks-changed"], []]
    assert [event["name"] for event in starts(tmp_path)] == ["T001", "T002"]
    committed = git_run(root, "show", f"HEAD~1:specs/{SPEC}/tasks.md")
    assert committed == SEQUENTIAL.replace("- [ ] T001", "- [X] T001")
    assert tasks_bytes(root) == SEQUENTIAL.replace("- [ ]", "- [X]").encode("utf-8")


def test_a_tool_that_commits_itself(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"T001": {"commit": True}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert attempt["outcome"] == "succeeded", result.describe()
    assert [batch["warnings"] for batch in attempt["batches"]] == [["head-moved"], []]
    assert commits(root) == [f"chore({SPEC}): complete T002 with agy", f"chore({SPEC}): complete T001 with agy",
                             "commit made by the worker", "initial"]


# ======================================================== T010 the form of the report

# Valid JSON whose last "summary" counts, so only its size is wrong. Three bytes for each character: the text has to
# fit in an environment variable on Windows.
TOO_LARGE = '{"summary": "' + "大" * 22000 + '", "result": "done", "summary": "ok", "reason": null}'


def test_report_with_a_bom_is_accepted(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"*": {"bom": True}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    assert only_attempt(result)["outcome"] == "succeeded", result.describe()


@pytest.mark.parametrize("report", [
    pytest.param("not json", id="not-json"),
    pytest.param({"result": "done", "summary": "did it"}, id="missing-key"),
    pytest.param({"result": "done", "summary": "did it", "reason": None, "files": []}, id="extra-key"),
    pytest.param({"result": "done", "summary": "did it", "reason": "because"}, id="done-with-reason"),
    pytest.param({"result": "failed", "summary": "tried", "reason": None}, id="failed-without-reason"),
    pytest.param(TOO_LARGE, id="too-large"),
])
def test_invalid_report_after_changes_is_a_failure(m, tmp_path, monkeypatch, report):
    settings(tmp_path, "agy/gemini-a", "copilot/cop-a")
    fake(monkeypatch, runs={"*": {"*": {"report": report}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "no-report"), result.describe()
    assert [batch["tasks"] for batch in attempt["batches"]] == [[task_row("T001", "failed", "no-report")]]
    assert [event["name"] for event in starts(tmp_path)] == ["T001"]
    assert tasks_bytes(root) == SEQUENTIAL.encode("utf-8")
    assert commits(root) == [f"chore({SPEC}): unfinished work of T001", "initial"]
    assert calls(tmp_path) == []


# ======================================================== T010 status and the environment


def test_status_before_the_run(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    before = tree_snapshot(root, exclude=(".git/index",))  # git status may refresh the index
    data = status(m, root)
    assert data["external"] == {"config": "valid", "models": [{"tool": "agy", "model": "gemini-a", "found": True}],
                                "excluded": False, "excluded_by": None}
    assert (data["next"]["action"], data["next"]["spec"], data["next"]["phase"]) == ("run", SPEC, "implement")
    assert data["next"]["external"] == {"allowed": True, "reason": None}
    assert data["next"]["repair"] is False
    assert tree_snapshot(root, exclude=(".git/index",)) == before
    assert log(tmp_path) == []


def test_status_shows_a_missing_tool(m, tmp_path, monkeypatch):
    monkeypatch.setenv("SDD_DRIVE_TOOLS", tools_json("agy"))
    settings(tmp_path, "copilot/cop-a", "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL, git=False)
    assert status(m, root)["external"]["models"] == [{"tool": "copilot", "model": "cop-a", "found": False},
                                                     {"tool": "agy", "model": "gemini-a", "found": True}]


@pytest.mark.parametrize("value", ["[]", '{"x":["a"]}', '{"agy":[]}', '{"agy":"x"}', "{"])
def test_malformed_tools_variable_is_usage(m, tmp_path, monkeypatch, value):
    monkeypatch.setenv("SDD_DRIVE_TOOLS", value)
    root = project(tmp_path, SEQUENTIAL, git=False)
    result = drive(m, root, "status")
    assert (result.code, result.json["reason"]) == (1, "usage")


# ======================================================== T010 records of the earlier versions


def test_schema_1_records_are_read_and_upgraded_by_the_next_write(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL, specs={"002-beta": {"plan": True, "tasks": (2, 2)}})
    some_hash = "sha256:" + "a" * 64
    old_state = {
        "tool": "sdd-drive", "schema": 1,
        "attempts": [{
            "id": 1, "spec": SPEC, "phase": "implement", "session_id": UUID1, "resume": False, "model": "opus",
            "model_used": ["claude-opus-test"], "reason": "Design work.", "started_at": T0, "ended_at": T1,
            "outcome": "failed", "detail": {"code": "child-failed", "paths": [], "text": None}, "report": None,
            "worktree": None, "task_ids": None, "convergence": None, "tasks_hash": None, "appended": None,
            "auto": False, "limit": None, "auto_resume": None, "permission_denials": [],
        }],
        "baseline": ["002-beta"], "baseline_reset": False, "launch": None, "driver": None,
        "tests": [{"spec": SPEC, "tasks_hash": some_hash, "command": "pytest", "exit_code": 1, "head": None, "at": T1}],
    }
    old_batches = {
        "tool": "sdd-drive", "schema": 1,
        "runs": [{"attempt": 1, "parallel_open": ["T001"], "unbatched": []}],
        "batches": [{
            "id": 1, "attempt": 1, "started_at": T0, "ended_at": T1, "remaining_percent": 90, "cap": None,
            "head": None, "branch": SPEC, "tasks_hash": some_hash,
            "tasks": [{"id": "T001", "model": "inherit", "files": ["src/a.py"], "result": "failed"}],
            "warnings": [],
        }],
    }
    state_raw = (json.dumps(old_state, indent=2) + "\n").encode("utf-8")
    batches_raw = (json.dumps(old_batches, indent=2) + "\n").encode("utf-8")
    write_tree(root, {".specify/sdd-drive/.gitignore": OWN_GITIGNORE, ".specify/sdd-drive/state.json": state_raw,
                      ".specify/sdd-drive/batches.json": batches_raw})

    data = status(m, root)
    rows = {row["spec"]: row for row in data["specs"]}
    assert rows[SPEC]["failures"] == {"implement": 1, "test": 1}
    assert (rows[SPEC]["baseline"], rows["002-beta"]["baseline"]) == (False, True)
    assert (data["last_attempt"]["tool"], data["last_attempt"]["handover"]) == ("claude", False)
    assert data["last_attempt"]["batches"][0]["tasks"] == [
        task_row("T001", "failed", tool="claude", model="inherit")]
    assert data["next"]["external"] == {"allowed": False, "reason": "failed-before"}
    refused = external(m, root)
    assert (refused.code, refused.json["reason"]) == (1, "external-not-allowed"), refused.describe()
    assert refused.json["detail"] == "failed-before"
    assert state_file(root).read_bytes() == state_raw
    assert own_file(root, "batches.json").read_bytes() == batches_raw

    result = run_phase(m, root, SPEC, "implement")
    attempt = only_attempt(result)
    assert (attempt["tool"], attempt["outcome"]) == ("claude", "succeeded"), result.describe()
    assert claude_phases(tmp_path) == ["implement"] and starts(tmp_path) == []
    state = read_state(root)
    assert state["schema"] == 2
    assert state["attempts"][0] == {**old_state["attempts"][0], "tool": "claude", "handover": False}
    assert [(a["id"], a["tool"], a["handover"]) for a in state["attempts"]] == [(1, "claude", False),
                                                                              (2, "claude", False)]
    assert (state["baseline"], state["tests"]) == (old_state["baseline"], old_state["tests"])
    batches = read_batches(root)
    assert batches["schema"] == 2
    old_batch = old_batches["batches"][0]
    assert batches["batches"] == [{**old_batch, "tasks": [{**old_batch["tasks"][0], "code": None}]}]
    assert [run["attempt"] for run in batches["runs"]] == [1, 2]


# ======================================================== T014 a model that cannot be used is replaced

ALL_MODELS = ("agy/gemini-a", "copilot/cop-a")
CANNOT = {"report": None, "files": {}, "exit": 1}


def timing(monkeypatch, **changes) -> None:
    monkeypatch.setenv("SDD_DRIVE_TEST_TIMING", json.dumps({**TIMING, **changes}))


def models_used(result: Result) -> list[tuple]:
    return [(a["tool"], a["model"], a["outcome"], (a["detail"] or {}).get("code")) for a in result.watched["attempts"]]


def run_names(tmp_path: Path) -> list[tuple]:
    """(model, task) of every process of another tool that was started for a task or a listing."""
    return [(event["model"], event["name"]) for event in starts(tmp_path)]


@pytest.mark.parametrize("scenario,code", [
    ({"report": None, "exit": 1}, "exit-code"),
    ({"report": None, "files": {}, "output": "You have hit your limit. Try again later."}, "limit-text"),
    ({"report": None, "output": "Not logged in."}, "limit-text"),
    ({"report": None, "files": {}}, "no-work"),
    ({"report": "broken", "files": {}}, "no-work"),
])
def test_unavailable_model_is_replaced_by_the_next_one(m, tmp_path, monkeypatch, scenario, code):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"gemini-a": {"*": scenario}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", code), ("copilot", "cop-a", "succeeded", None)], \
        result.describe()
    first, second = result.json["attempts"]
    assert (first["counts_as_failure"], first["handover"], first["reason"]) == (False, False, "Mechanical work.")
    assert first["batches"][0]["tasks"] == [task_row("T001", "interrupted", code)]
    assert second["handover"] is True
    assert "agy gemini-a" in second["reason"] and code in second["reason"]
    assert result.json["failures"] == {}
    assert run_names(tmp_path) == [("gemini-a", "T001"), ("cop-a", "T001"), ("cop-a", "T002")]
    assert calls(tmp_path) == []
    assert git_run(root, "status", "--porcelain").split() == ["??", ".specify/feature.json"]
    # A later watch shows the same attempts: it goes back over the handover.
    assert [a["tool"] for a in drive(m, root, "watch").watched["attempts"]] == ["agy", "copilot"]


@pytest.mark.parametrize("case,code", [
    ("tool-missing", "tool-missing"), ("list-fail", "list-failed"), ("list-garbage", "list-failed"),
    ("list-hang", "list-failed"), ("other-models", "unknown-model"),
])
def test_tool_problem_is_found_without_starting_the_model(m, tmp_path, monkeypatch, case, code):
    settings(tmp_path, *ALL_MODELS)
    root = project(tmp_path, SEQUENTIAL)
    if case == "tool-missing":
        monkeypatch.setenv("SDD_DRIVE_TOOLS", tools_json("copilot"))
    elif case == "other-models":
        fake(monkeypatch, models={"agy": ["gemini-z"]})
    else:
        fake(monkeypatch, list={"agy": case.removeprefix("list-")})
        timing(monkeypatch, task_seconds=3)
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", code), ("copilot", "cop-a", "succeeded", None)], \
        result.describe()
    assert {model for model, _ in run_names(tmp_path)} == {"cop-a"}


def test_copilot_without_a_model_list_is_tried_and_a_tool_that_cannot_start_is_replaced(m, tmp_path, monkeypatch):
    settings(tmp_path, "copilot/cop-a")
    monkeypatch.setenv("SDD_DRIVE_TOOLS", json.dumps({"copilot": [str(tmp_path / "not-there")]}))
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    assert models_used(result) == [("copilot", "cop-a", "unavailable", "launch"), ("claude", "sonnet", "succeeded", None)]
    monkeypatch.setenv("SDD_DRIVE_TOOLS", tools_json("copilot"))
    fake(monkeypatch, list={"copilot": "garbage"})
    second = project_again(tmp_path, SEQUENTIAL)
    assert models_used(external(m, second)) == [("copilot", "cop-a", "succeeded", None)]


def project_again(tmp_path: Path, tasks: str) -> Path:
    return make_project(tmp_path, name="second", specs={SPEC: {"plan": True, "tasks": tasks}})


def test_claude_takes_over_when_no_model_can_be_used(m, tmp_path, monkeypatch):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"*": {"*": CANNOT}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root, model="haiku")
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "exit-code"),
                                   ("copilot", "cop-a", "unavailable", "exit-code"),
                                   ("claude", "haiku", "succeeded", None)], result.describe()
    last = result.json["attempts"][-1]
    assert last["handover"] is True and last["session_id"] and "Claude takes over" in last["reason"]
    assert result.json["failures"] == {} and result.json["state_after"]["next_phase"] == "test"
    (call,) = calls(tmp_path)
    assert "## Taking over" in call["stdin"] and "## Resuming" not in call["stdin"] and "## Repairing" not in call["stdin"]
    assert call["env"]["SDD_DRIVE_SCRIPT"]


def test_handover_halfway_does_not_redo_finished_tasks(m, tmp_path, monkeypatch):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"gemini-a": {"T002": {"report": None, "exit": 1, "files": {"src/half.txt": "half\n"}}},
                            "cop-a": {"*": CANNOT}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    assert [a["tool"] for a in result.watched["attempts"]] == ["agy", "copilot", "claude"], result.describe()
    assert run_names(tmp_path) == [("gemini-a", "T001"), ("gemini-a", "T002"), ("cop-a", "T002")]
    assert commits(root)[1:] == [f"chore({SPEC}): unfinished work of T002", f"chore({SPEC}): complete T001 with agy",
                                 "initial"]
    assert git_run(root, "show", "--name-only", "--format=", "HEAD~1").split() == ["src/half.txt"]
    assert result.json["failures"] == {}
    # The fake claude writes src/<task>.txt for each task it does: T001 is still the work of the first model.
    assert (root / "src" / "t001.txt").read_bytes() == b"work of gemini-a for T001\n"


def test_tool_that_never_starts_to_work_is_ended(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    timing(monkeypatch, start_seconds=1)
    fake(monkeypatch, runs={"*": {"*": {"started": False, "files": {}, "hang": True}}})
    root = project(tmp_path, SEQUENTIAL)
    began = time.monotonic()
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "no-start"), ("claude", "sonnet", "succeeded", None)]
    assert time.monotonic() - began < 25
    time.sleep(4)
    assert not (tmp_path / "worker-child").exists()  # the processes it started are gone too


@pytest.mark.parametrize("sign", [{"started": True, "files": {}}, {"started": False}], ids=["started", "files"])
def test_slow_tool_that_shows_work_is_not_ended(m, tmp_path, monkeypatch, sign):
    settings(tmp_path, "agy/gemini-a")
    timing(monkeypatch, start_seconds=0.5)
    slow = [sys.executable, "-c", "import time; time.sleep(2)"]
    fake(monkeypatch, runs={"*": {"*": {**sign, "git": [["-c", "alias.wait=!" + json.dumps(slow[0]) + " -c "
                                                        + json.dumps(slow[2]), "wait"]]}}})
    root = project(tmp_path, "# Tasks: alpha\n\n- [ ] T001 One\n")
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "succeeded", None)], result.describe()


def test_usage_limit_of_claude_after_the_handover_resumes_as_before(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"*": CANNOT}})
    scenarios(monkeypatch, {"do": [], "events": [window_event(None)], "reset_in": 1, "report": None,
                            "result": {"is_error": True, "api_error_status": 429, "result": "usage limit"}}, {})
    root = project(tmp_path, SEQUENTIAL)
    external(m, root)
    data = drive(m, root, "watch").watched
    while data["status"] != "finished":
        data = drive(m, root, "watch").watched
    assert [(a["tool"], a["outcome"], a["handover"], a["auto"]) for a in data["attempts"]] == [
        ("agy", "unavailable", False, False), ("claude", "usage-limit", True, False), ("claude", "succeeded", False, True)]


@pytest.mark.parametrize("content", [b"{broken", b'{"tool": "sdd-models", "schema": 99}'])
def test_settings_that_become_invalid_stop_the_run(m, tmp_path, monkeypatch, content):
    path = settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"*": {"T001": {"files": {"src/t001.txt": "x\n", str(path): content.decode()}}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "models-invalid")], result.describe()
    assert run_names(tmp_path) == [("gemini-a", "T001")] and calls(tmp_path) == []
    assert result.json["failures"] == {} and result.json["state_after"]["tasks_open"] == 1
    assert commits(root)[0] == f"chore({SPEC}): complete T001 with agy"
    refused = drive(m, root, "status")
    assert (refused.code, refused.json["reason"]) == (3, "models-invalid")


# ======================================================== T014 the driver disappeared


def interrupted_run(m, root: Path, **files) -> None:
    """The records and files a driver of another tool leaves when it is killed."""
    git_run(root, "switch", "--quiet", "-c", SPEC)
    driver = {"token": UUID2, "pid": 99999, "phase": "running", "attempt": 1, "waiting_until": None, "started_at": T0}
    open_attempt = attempt_record(1, SPEC, "implement", None, tool="agy", model="gemini-a", session_id=None,
                                  model_used=[])
    write_state(root, blank_state(attempts=[open_attempt], driver=driver))
    write_tree(root, {".specify/sdd-drive/worker/T001/brief.md": "old", **files})
    data = drive(m, root, "finalize")
    assert data.code == 0, data.describe()
    assert (data.json["tool"], data.json["outcome"]) == ("agy", "interrupted")


def test_interrupted_run_of_another_tool_is_run_again_not_resumed(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    interrupted_run(m, root, **{"src/half.txt": "half\n"})
    data = status(m, root)
    assert (data["next"]["action"], data["next"]["session_id"], data["leftovers"]) == ("run", None, True)
    assert data["next"]["external"] == {"allowed": True, "reason": None} and data["next"]["failures"] == {}
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "succeeded", None)], result.describe()
    assert commits(root)[2:] == [f"chore({SPEC}): unfinished work of an interrupted run", "initial"]
    assert (root / "src" / "half.txt").read_bytes() == b"half\n"


def test_changed_leftovers_are_dirty(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    interrupted_run(m, root, **{"src/half.txt": "half\n"})
    write_tree(root, {"src/mine.txt": "mine\n"})
    assert status(m, root)["leftovers"] is False
    assert external(m, root).json["reason"] == "dirty"


def test_leftovers_checked_off_by_nobody_are_done_again_and_protected_ones_stop(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    interrupted_run(m, root, **{f"specs/{SPEC}/tasks.md": SEQUENTIAL.replace("- [ ]", "- [x]", 1)})
    assert models_used(external(m, root)) == [("agy", "gemini-a", "succeeded", None)]
    assert ("gemini-a", "T001") in run_names(tmp_path)

    second = project_again(tmp_path, SEQUENTIAL)
    interrupted_run(m, second, **{f"specs/{SPEC}/spec.md": "changed\n"})
    result = external(m, second)
    assert models_used(result) == [("agy", "gemini-a", "verify-failed", "protected-changed")]
    assert commits(second) == ["initial"]


def test_claude_may_also_continue_after_an_interrupted_tool(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    interrupted_run(m, root, **{"src/half.txt": "half\n"})
    assert "## Taking over" in drive(m, root, "brief", "--spec", SPEC, "--phase", "implement").text
    result = run_phase(m, root, SPEC, "implement")
    assert models_used(result) == [("claude", "sonnet", "succeeded", None)], result.describe()
    assert "## Taking over" in calls(tmp_path)[0]["stdin"]


def test_batch_commands_are_refused_while_another_tool_works(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    answer = tmp_path / "answer.json"
    code = (f"import subprocess, sys; r = subprocess.run([sys.executable, {str(m.__file__)!r}, 'batch-end'], "
            f"capture_output=True); open({str(answer)!r}, 'wb').write(r.stdout)")
    script = tmp_path / "ask.py"
    script.write_bytes(code.encode("utf-8"))
    alias = f"alias.ask=!{json.dumps(Path(sys.executable).as_posix())} {json.dumps(script.as_posix())}"
    fake(monkeypatch, runs={"*": {"T001": {"git": [["-c", alias, "ask"]]}}})
    root = project(tmp_path, SEQUENTIAL)
    external(m, root)
    assert json.loads(answer.read_bytes())["reason"] == "not-implementing"


def test_work_description_for_claude_is_unchanged_without_other_tools(m, tmp_path):
    root = project(tmp_path, SEQUENTIAL)
    plain = drive(m, root, "brief", "--spec", SPEC, "--phase", "implement").text
    assert "Taking over" not in plain and "Repairing" not in plain
    run_phase(m, root, SPEC, "implement")
    assert calls(tmp_path)[0]["stdin"] == plain


# ======================================================== T017 a task that fails stops the run

FAILED_REPORT = {"result": "failed", "summary": "tried", "reason": "The design does not name the format."}
PARALLEL = """# Tasks: alpha

## Phase 1: Core

- [ ] T001 [P] Write src/t001.txt
- [ ] T002 [P] Write src/t002.txt
- [ ] T003 [P] Write src/t003.txt
"""


def lists(*numbers: int) -> dict:
    """The listing in which every task changes only the file the fake worker writes by default."""
    return {f"T{number:03d}": [f"src/t{number:03d}.txt"] for number in numbers}


@pytest.mark.parametrize("scenario,outcome,code,paths,committed", [
    ({"report": FAILED_REPORT}, "failed", "child-failed", [], True),
    ({"report": {**FAILED_REPORT, "result": "needs-files"}}, "verify-failed", "needs-files", [], True),
    ({"hang": True, "report": None}, "verify-failed", "worker-timeout", [], True),
    ({"git": [["switch", "--quiet", "-c", "other"]]}, "verify-failed", "history-rewritten", [], False),
    ({"git": [["commit", "--quiet", "--amend", "--allow-empty", "-m", "rewritten"]]}, "verify-failed",
     "history-rewritten", [], False),
    ({"git": [["update-ref", "refs/remotes/origin/main", "HEAD"]]}, "verify-failed", "pushed", [], False),
    ({"files": {f"specs/{SPEC}/spec.md": "changed\n", "src/t001.txt": "x\n"}}, "verify-failed", "protected-changed",
     [f"specs/{SPEC}/spec.md"], True),
    ({"files": {".specify/memory/constitution.md": "changed\n", "src/t001.txt": "x\n"}}, "verify-failed",
     "protected-changed", [".specify/memory/constitution.md"], True),
    ({"files": {".specify/templates/new.md": "new\n", "src/t001.txt": "x\n"}}, "verify-failed", "protected-changed",
     [".specify/templates/new.md"], True),
    ({"files": {"specs/002-beta/note.md": "new\n", "src/t001.txt": "x\n"}}, "verify-failed", "protected-changed",
     ["specs/002-beta/note.md"], True),
    ({"append": {f"specs/{SPEC}/tasks.md": "- [ ] T009 More\n"}}, "verify-failed", "tasks-changed",
     [f"specs/{SPEC}/tasks.md"], True),
], ids=["child-failed", "needs-files", "timeout", "switched", "amended", "pushed", "spec", "constitution", "template",
        "other-spec", "tasks"])
def test_failure_stops_the_run(m, tmp_path, monkeypatch, scenario, outcome, code, paths, committed):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"*": {"T001": scenario}})
    if code == "worker-timeout":
        timing(monkeypatch, task_seconds=4)
    root = project(tmp_path, SEQUENTIAL, specs={"002-beta": {"plan": True, "tasks": (0, 2)}})
    result = external(m, root)
    attempt = only_attempt(result)
    assert (attempt["outcome"], attempt["detail"]["code"], attempt["detail"]["paths"]) == (outcome, code, paths), \
        result.describe()
    assert attempt["counts_as_failure"] is True and attempt["failure"]["tasks"] == ["T001"]
    assert attempt["failure"]["reason"] and attempt["failure"]["kind"] == "other"
    if code == "child-failed":
        assert attempt["failure"]["reason"] == FAILED_REPORT["reason"]
    assert attempt["batches"][0]["tasks"][0]["result"] == "failed"
    assert result.json["failures"] == {"implement": 1}

    # Nothing else starts: not the next task, model or spec, and not Claude.
    assert run_names(tmp_path) == [("gemini-a", "T001")] and calls(tmp_path) == []
    if code != "tasks-changed":
        assert tasks_bytes(root) == SEQUENTIAL.encode("utf-8")
    assert commits(root)[0] == (f"chore({SPEC}): unfinished work of T001" if committed else
                                "rewritten" if "--amend" in str(scenario) else "initial")
    assert (root / "src" / "t001.txt").is_file()
    # What broke a rule is neither committed nor put back.
    dirty = git_run(root, "status", "--porcelain", "--untracked-files=all")
    assert all(path in dirty for path in paths)

    data = status(m, root)
    assert (data["next"]["spec"], data["next"]["phase"], data["next"]["repair"]) == (SPEC, "implement", True)
    assert data["next"]["external"] == {"allowed": False, "reason": "failed-before"}
    assert next(row for row in data["specs"] if row["spec"] == SPEC)["state"] == "failed"


def test_records_changed_by_a_tool_are_put_back(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    names = [f".specify/sdd-drive/{name}" for name in ("state.json", "batches.json", ".gitignore")]
    fake(monkeypatch, runs={"*": {"T001": {"files": {name: "{}" for name in names},
                                            "git": [["-c", "alias.wait=!sleep 1", "wait"]]}}})
    root = project(tmp_path, SEQUENTIAL)
    attempt = only_attempt(external(m, root))  # run goes on waiting while the records cannot be read
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "protected-changed")
    assert sorted(attempt["detail"]["paths"]) == sorted(names)
    assert read_state(root)["attempts"][0]["outcome"] == "verify-failed"
    assert read_batches(root)["batches"][0]["tasks"][0]["result"] == "failed"
    assert own_file(root, ".gitignore").read_bytes() == OWN_GITIGNORE


def damaged_while_locked(m, tmp_path: Path, name: str) -> tuple:
    """A finished run whose record `name` is then damaged while the driver's lock is held, as while a tool works."""
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL)
    external(m, root)
    path = own_file(root, name)
    original = path.read_bytes()
    lock = m.Lock(root)
    assert lock.try_acquire()
    path.write_bytes(b"{}")
    return root, lock, path, original


@pytest.mark.parametrize("name", ["state.json", ".gitignore"])
def test_watch_waits_until_the_records_are_put_back(m, tmp_path, monkeypatch, name):
    root, lock, path, original = damaged_while_locked(m, tmp_path, name)
    timing(monkeypatch, watch_seconds=30)

    def put_back() -> None:
        path.write_bytes(original)
        lock.release()

    later = threading.Timer(0.5, put_back)
    later.start()
    try:
        result = drive(m, root, "watch")
    finally:
        later.join()
    assert (result.code, result.json["status"]) == (0, "finished"), result.describe()
    assert [a["outcome"] for a in result.json["attempts"]] == ["succeeded"]


@pytest.mark.parametrize("name", ["state.json", ".gitignore"])
def test_watch_out_of_time_says_running_while_the_records_cannot_be_read(m, tmp_path, monkeypatch, name):
    root, lock, path, original = damaged_while_locked(m, tmp_path, name)
    timing(monkeypatch, watch_seconds=0.3)
    try:
        result = drive(m, root, "watch")
    finally:
        lock.release()
    assert (result.code, result.json["status"], result.json["attempts"]) == (0, "running", []), result.describe()


def test_commit_refused_by_a_hook(m, tmp_path):
    settings(tmp_path, *ALL_MODELS)
    root = project(tmp_path, SEQUENTIAL)
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    attempt = only_attempt(external(m, root))
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "commit-failed")
    assert attempt["failure"]["kind"] == "tooling" and "src/t001.txt" in attempt["detail"]["paths"]
    assert commits(root) == ["initial"] and (root / "src" / "t001.txt").is_file()
    assert run_names(tmp_path) == [("gemini-a", "T001")]


def test_claude_repairs_a_failed_implement(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"T002": {"report": FAILED_REPORT}}})
    root = project(tmp_path, SEQUENTIAL)
    external(m, root)
    refused = external(m, root)
    assert (refused.code, refused.json["reason"], refused.json["detail"]) == (1, "external-not-allowed", "failed-before")
    attempt = only_attempt(run_phase(m, root, SPEC, "implement", "opus"))
    assert (attempt["tool"], attempt["outcome"]) == ("claude", "succeeded")
    brief = calls(tmp_path)[0]["stdin"]
    assert "## Repairing" in brief and "child-failed" in brief and "## Taking over" not in brief
    data = status(m, root)
    assert (data["next"]["phase"], data["next"]["repair"]) == ("test", False)


def test_claude_repairs_when_the_tests_fail_afterwards(m, tmp_path):
    settings(tmp_path, "agy/gemini-a")
    root = project(tmp_path, SEQUENTIAL, command=FAIL_CMD)
    assert only_attempt(external(m, root))["outcome"] == "succeeded"
    tested = drive(m, root, "test", "--spec", SPEC)
    assert tested.json["passed"] is False
    data = status(m, root)  # every task is checked off, and still implement comes next
    assert (data["next"]["action"], data["next"]["phase"], data["next"]["repair"]) == ("run", "implement", True)
    assert data["next"]["external"] == {"allowed": False, "reason": "failed-before"}
    assert only_attempt(run_phase(m, root, SPEC, "implement", "opus"))["tool"] == "claude"
    assert "## Repairing" in calls(tmp_path)[0]["stdin"]
    assert status(m, root)["next"]["repair"] is False


@pytest.mark.parametrize("pushurl", [False, True])
def test_push_does_not_reach_the_remote(m, tmp_path, monkeypatch, pushurl):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"T001": {"git": [["push", "origin", "HEAD:refs/heads/main"]]}}})
    root = project(tmp_path, SEQUENTIAL)
    bare = tmp_path / "bare.git"
    git_run(tmp_path, "init", "--quiet", "--bare", str(bare))
    git_run(root, "remote", "add", "origin", bare.as_posix())
    if pushurl:
        git_run(root, "remote", "set-url", "--push", "origin", bare.as_posix())
    assert only_attempt(external(m, root))["outcome"] == "succeeded"
    (done,) = [event["git"] for event in log(tmp_path) if event["event"] == "end" and event["name"] == "T001"]
    assert done[0]["code"] != 0
    assert git_run(bare, "for-each-ref") == ""
    git_run(root, "push", "--quiet", "origin", "HEAD:refs/heads/main")  # only the tool was kept from it


def test_secrets_in_the_output_are_not_recorded(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    value = "ghp_" + "a" * 30
    fake(monkeypatch, runs={"*": {"T001": {
        "output": f"working\ntoken {value}\nstopped",
        "report": {"result": "failed", "summary": f"used {value}", "reason": f"refused {value}"}}}})
    root = project(tmp_path, SEQUENTIAL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert "stopped" in attempt["detail"]["text"] and "not shown" in attempt["detail"]["text"]
    assert value not in result.text
    for name in ("state.json", "batches.json"):
        assert value not in own_file(root, name).read_bytes().decode("utf-8")


# ======================================================== T020 excluded projects and settings that cannot be used


def exclude(root: Path) -> dict:
    return {"path": os.path.realpath(root), "root_commit": None, "added_at": "2026-01-01T00:00:00Z"}


def claude_only(m, root: Path, tmp_path: Path, reason: str) -> None:
    assert status(m, root)["next"]["external"] == {"allowed": False, "reason": reason}
    refused = external(m, root)
    assert (refused.code, refused.json["reason"], refused.json["detail"]) == (1, "external-not-allowed", reason)
    assert not own_file(root, "state.json").exists() and log(tmp_path) == [] and calls(tmp_path) == []
    assert only_attempt(run_phase(m, root, SPEC, "implement"))["tool"] == "claude"
    assert log(tmp_path) == []


def test_excluded_project_uses_only_claude(m, tmp_path):
    root = project(tmp_path, SEQUENTIAL)
    settings(tmp_path, *ALL_MODELS, excluded=[exclude(root)])
    shown = status(m, root)["external"]
    assert shown["excluded"] is True and shown["excluded_by"]
    claude_only(m, root, tmp_path, "excluded")


def test_empty_model_list_comes_before_the_exclusion(m, tmp_path):
    root = project(tmp_path, SEQUENTIAL)
    settings(tmp_path, excluded=[exclude(root)])
    claude_only(m, root, tmp_path, "no-models")


def test_project_that_cannot_be_identified_uses_only_claude(m, tmp_path, monkeypatch):
    module = m.load_models()

    def unknown(config, root):
        raise module.ProjectUnknown("git failed")

    monkeypatch.setattr(module, "find_exclusion", unknown)
    settings(tmp_path, *ALL_MODELS)
    root = project(tmp_path, SEQUENTIAL)
    assert status(m, root)["external"]["excluded"] is None
    claude_only(m, root, tmp_path, "project-unknown")


def test_excluded_between_two_batches(m, tmp_path, monkeypatch):
    root = project(tmp_path, "# Tasks: alpha\n\n- [ ] T001 One\n- [ ] T002 [P] Two\n- [ ] T003 [P] Three\n")
    path = settings(tmp_path, *ALL_MODELS, excluded=[exclude(root)])
    excluded = path.read_bytes().decode("utf-8")
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, runs={"*": {"T001": {"files": {"src/t001.txt": "x\n", str(path): excluded}}}})
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "not-allowed"),
                                   ("claude", "sonnet", "succeeded", None)], result.describe()
    assert run_names(tmp_path) == [("gemini-a", "T001")]  # not even the listing of the files


def test_no_settings_file_works_without_the_sdd_models_skill(m, tmp_path):
    skills = tmp_path / "skills"
    for name in ("sdd-drive", "sdd-grill"):
        shutil.copytree(REPO_ROOT / "home" / "skills" / name, skills / name, ignore=shutil.ignore_patterns("__pycache__"))
    spec = importlib.util.spec_from_file_location("sdd_drive_copy", skills / "sdd-drive" / "scripts" / "sdd_drive.py")
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    root = project(tmp_path, SEQUENTIAL)
    data = status(copy, root)
    assert data["external"] == {"config": "absent", "models": [], "excluded": False, "excluded_by": None}
    assert data["next"]["external"] == {"allowed": False, "reason": "no-settings"}
    plain = drive(m, root, "brief", "--spec", SPEC, "--phase", "implement").text
    assert only_attempt(run_phase(copy, root, SPEC, "implement"))["outcome"] == "succeeded"
    assert calls(tmp_path)[0]["stdin"] == plain

    settings(tmp_path, *ALL_MODELS)
    for argv in (["status"], ["test", "--spec", SPEC]):
        refused = drive(copy, root, *argv)
        assert (refused.code, refused.json["reason"]) == (3, "models-dependency"), refused.describe()


@pytest.mark.parametrize("state", ["invalid", "conflict", "unreadable"])
def test_settings_that_cannot_be_used_stop_everything(m, tmp_path, monkeypatch, state):
    root = project(tmp_path, SEQUENTIAL)
    path = settings(tmp_path, *ALL_MODELS)
    if state == "unreadable":
        def broken(home):
            raise PermissionError(13, "denied")

        monkeypatch.setattr(m.load_models(), "load_config", broken)
    else:
        path.write_bytes(b'{"tool": "sdd-models", "schema": 1}\n' if state == "invalid" else b'{"tool": "other"}\n')
    raw = path.read_bytes()
    run = ["run", "--spec", SPEC, "--phase", "implement", "--model", "opus", "--reason", "Design work."]
    for argv in (["status"], run, [*run, "--external"]):
        refused = drive(m, root, *argv)
        assert (refused.code, refused.json["reason"]) == (3, "models-invalid"), refused.describe()
        assert f"({state})" in refused.err.decode("utf-8") or f'"{state}"' in refused.out.decode("utf-8")
    assert calls(tmp_path) == [] and log(tmp_path) == []
    assert path.read_bytes() == raw and not own_file(root, "state.json").exists()


def test_settings_that_cannot_be_used_also_stop_the_test(m, tmp_path):
    root = make_project(tmp_path, specs={SPEC: {"plan": True, "tasks": (2, 2)}})
    settings(tmp_path, *ALL_MODELS).write_bytes(b"{")
    refused = drive(m, root, "test", "--spec", SPEC)
    assert (refused.code, refused.json["reason"]) == (3, "models-invalid"), refused.describe()


def test_status_does_not_fail_when_nothing_would_start(m, tmp_path):
    settings(tmp_path, *ALL_MODELS).write_bytes(b"{")
    root = project(tmp_path, SEQUENTIAL)
    driver = {"token": UUID2, "pid": 99999, "phase": "running", "attempt": 1, "waiting_until": None, "started_at": T0}
    write_state(root, blank_state(attempts=[attempt_record(1, SPEC, "implement", None)], driver=driver))
    data = status(m, root)
    assert (data["next"]["action"], data["external"]["config"]) == ("finalize", "conflict")


# ======================================================== T025 several tasks at the same time


def many(count: int, first: int = 1) -> str:
    return "# Tasks: alpha\n\n" + "".join(f"- [ ] T{n:03d} [P] Write src/t{n:03d}.txt\n"
                                          for n in range(first, first + count))


def batch_sizes(result: Result) -> list[tuple]:
    return [(len(b["tasks"]), b["remaining_percent"], b["cap"]) for a in result.watched["attempts"] for b in a["batches"]]


@pytest.mark.parametrize("fraction,expected", [
    (0.8, [(6, 80, None)]), (0.79, [(5, 79, 5), (1, 100, None)]), (0.5, [(5, 50, 5), (1, 100, None)]),
    (0.49, [(2, 49, 2), (4, 100, None)]), (0.3, [(2, 30, 2), (4, 100, None)]), (0.29, [(1, 29, 1), (5, 100, None)]),
    (0, [(1, 0, 1), (5, 100, None)]),
])
def test_the_remaining_usage_limits_every_batch(m, tmp_path, monkeypatch, fraction, expected):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, usage=[fraction, 1], file_lists=lists(*range(1, 7)))
    root = project(tmp_path, many(6))
    result = external(m, root)
    assert only_attempt(result)["outcome"] == "succeeded", result.describe()
    assert batch_sizes(result) == expected
    assert [name for _, name in run_names(tmp_path)].count("files") == 1
    assert calls(tmp_path) == []  # the usage of Claude is not asked


def test_the_usage_of_the_right_bucket_is_used(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/claude-c")
    fake(monkeypatch, usage=[{"gemini-5h": 0.1, "3p-weekly": 0.01, "3p-5h": 0.6}], file_lists=lists(1, 2, 3))
    result = external(m, project(tmp_path, PARALLEL))
    assert batch_sizes(result) == [(3, 60, 5)], result.describe()


@pytest.mark.parametrize("usage", [{"raw": "not json"}, {"raw": "", "exit": 1}, {"sleep": 30}],
                         ids=["garbage", "exit", "timeout"])
def test_usage_that_cannot_be_read_allows_two(m, tmp_path, monkeypatch, usage):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, usage=[usage], file_lists=lists(1, 2, 3))
    if "sleep" in usage:
        timing(monkeypatch, task_seconds=3)
    result = external(m, project(tmp_path, PARALLEL))
    assert batch_sizes(result) == [(2, None, 2), (1, None, 2)], result.describe()


def test_copilot_is_always_limited_to_two(m, tmp_path, monkeypatch):
    settings(tmp_path, "copilot/cop-a")
    fake(monkeypatch, file_lists=lists(1, 2, 3))
    result = external(m, project(tmp_path, PARALLEL))
    assert batch_sizes(result) == [(2, None, 2), (1, None, 2)], result.describe()
    assert not [event for event in log(tmp_path) if event["event"] == "usage"]


@pytest.mark.parametrize("model,bucket,value,expected", [
    ("gemini-a", "gemini-5h", 0.5, 50), ("claude-c", "3p-5h", 1, 100), ("gpt-x", "3p-5h", 0, 0),
    ("gemini-a", "gemini-5h", 0.29, 29), ("gemini-a", "3p-5h", 0.5, None), ("gemini-a", "gemini-weekly", 0.5, None),
    ("other-x", "gemini-5h", 0.5, None), ("gemini-a", "gemini-5h", 1.01, None), ("gemini-a", "gemini-5h", -0.1, None),
    ("gemini-a", "gemini-5h", "0.5", None), ("gemini-a", "gemini-5h", True, None), ("gemini-a", "gemini-5h", None, None),
])
def test_remaining_from_usage(m, model, bucket, value, expected):
    data = {"command": {"data": {"groups": [{"buckets": [{"id": bucket, "remaining_fraction": value}]}]}}}
    assert m.remaining_from_usage(json.dumps(data).encode("utf-8"), model) == expected


@pytest.mark.parametrize("raw", [b"", b"[]", b"{}", b'{"command": {"data": {"groups": [1]}}}', b"\xff",
                                 b'{"command": {"data": {"groups": [{"buckets": [{"id": "gemini-5h"}]}]}}}'])
def test_usage_in_another_form_is_unknown(m, raw):
    assert m.remaining_from_usage(raw, "gemini-a") is None


def spans(tmp_path: Path) -> dict[str, tuple[float, float]]:
    events = log(tmp_path)
    return {event["name"]: (event["time"], next(end["time"] for end in events if end["event"] == "end"
                                                and end["name"] == event["name"]))
            for event in events if event["event"] == "start"}


def test_a_batch_works_at_the_same_time_and_is_committed_together(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, file_lists=lists(1, 2, 3), runs={"*": {"files": {}, "*": {"sleep": 2}}})
    root = project(tmp_path, PARALLEL)
    result = external(m, root)
    attempt = only_attempt(result)
    assert attempt["outcome"] == "succeeded", result.describe()
    assert [batch["tasks"] for batch in attempt["batches"]] == [[task_row("T001"), task_row("T002"), task_row("T003")]]
    times = [span for name, span in spans(tmp_path).items() if name != "files"]
    assert max(start for start, _ in times) < min(end for _, end in times)
    assert commits(root) == [f"chore({SPEC}): complete T001, T002, T003 with agy", "initial"]
    briefs = {event["name"]: event["brief"] for event in starts(tmp_path)}
    assert "src/t001.txt" in briefs["T001"] and "src/t002.txt" not in briefs["T001"]
    assert "needs-files" in briefs["T001"]


@pytest.mark.parametrize("second", [["src/t001.txt", "src/t002.txt"], ["src"], ["SRC/T001.txt", "src/t002.txt"]])
def test_tasks_with_a_common_file_are_never_in_one_batch(m, tmp_path, monkeypatch, second):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, file_lists={**lists(1, 2, 3), "T002": second})
    result = external(m, project(tmp_path, PARALLEL))
    batches = [[task["id"] for task in batch["tasks"]] for batch in only_attempt(result)["batches"]]
    assert sorted(sum(batches, [])) == ["T001", "T002", "T003"], result.describe()
    assert not any({"T001", "T002"} <= set(batch) for batch in batches)


@pytest.mark.parametrize("other,outcome,code", [
    (None, "failed", "child-failed"), ("T003", "failed", "child-failed"),
], ids=["one-failed", "failed-and-unavailable"])
def test_one_failure_keeps_the_others_of_its_batch(m, tmp_path, monkeypatch, other, outcome, code):
    settings(tmp_path, *ALL_MODELS)
    runs = {"T001": {"sleep": 1}, "T002": {"report": FAILED_REPORT}}
    if other:
        runs[other] = CANNOT
    fake(monkeypatch, file_lists=lists(1, 2, 3, 4), runs={"*": runs})
    root = project(tmp_path, PARALLEL + "\n## Phase 2\n\n- [ ] T004 [P] Four\n")
    result = external(m, root)
    attempt = only_attempt(result)
    assert (attempt["outcome"], attempt["detail"]["code"], attempt["failure"]["tasks"]) == (outcome, code, ["T002"]), \
        result.describe()
    done = ["T001"] if other else ["T001", "T003"]
    assert [t["id"] for t in attempt["batches"][0]["tasks"] if t["result"] == "done"] == done
    assert re.findall(r"\[X\] (T\d+)", tasks_bytes(root).decode("utf-8")) == done
    undone = "T002, T003" if other else "T002"
    assert commits(root) == [f"chore({SPEC}): unfinished work of {undone}",
                             f"chore({SPEC}): complete {', '.join(done)} with agy", "initial"]
    assert "T004" not in spans(tmp_path) and calls(tmp_path) == []


def test_a_model_that_becomes_unavailable_inside_a_batch(m, tmp_path, monkeypatch):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, file_lists=lists(1, 2, 3), runs={"gemini-a": {"T002": CANNOT}})
    root = project(tmp_path, PARALLEL)
    result = external(m, root)
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "exit-code"),
                                   ("copilot", "cop-a", "succeeded", None)], result.describe()
    # The finished tasks stay done and the files are not listed again.
    assert run_names(tmp_path)[0] == ("gemini-a", "files")
    assert [name for name in run_names(tmp_path) if name[0] == "cop-a"] == [("cop-a", "T002")]


def test_files_outside_the_lists_are_a_failure(m, tmp_path, monkeypatch):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, file_lists=lists(1, 2, 3),
         runs={"*": {"T002": {"files": {"src/t002.txt": "x\n", "src/other.txt": "x\n"}}}})
    root = project(tmp_path, PARALLEL)
    attempt = only_attempt(external(m, root))
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "unexpected-files")
    assert attempt["detail"]["paths"] == ["src/other.txt"]
    assert [task["result"] for task in attempt["batches"][0]["tasks"]] == ["done"] * 3
    assert commits(root) == [f"chore({SPEC}): unfinished changes outside T001, T002, T003",
                             f"chore({SPEC}): complete T001, T002, T003 with agy", "initial"]


def test_a_task_that_needs_more_files_runs_alone_later(m, tmp_path, monkeypatch):
    settings(tmp_path, "agy/gemini-a")
    needs = {"files": {}, "report": {"result": "needs-files", "summary": "stopped", "reason": "src/shared.txt"}}
    fake(monkeypatch, file_lists=lists(1, 2, 3), runs={"*": {"T001": [needs, {"files": {"src/shared.txt": "x\n"}}]}})
    root = project(tmp_path, PARALLEL)
    attempt = only_attempt(external(m, root))
    assert attempt["outcome"] == "succeeded"
    assert [[(t["id"], t["result"], t["code"]) for t in batch["tasks"]] for batch in attempt["batches"]] == [
        [("T001", "interrupted", "needs-files"), ("T002", "done", None), ("T003", "done", None)],
        [("T001", "done", None)]]


@pytest.mark.parametrize("report", ["broken", {"tasks": []}, {"tasks": [{"id": "T001", "files": []}]},
                                    {"tasks": [{"id": f"T00{n}", "files": ["../out.txt"]} for n in (1, 2, 3)]},
                                    {"tasks": [{"id": f"T00{n}", "files": [f"specs/{SPEC}/tasks.md"]} for n in (1, 2, 3)]}])
def test_tasks_whose_files_are_not_known_run_alone(m, tmp_path, monkeypatch, report):
    settings(tmp_path, "agy/gemini-a")
    fake(monkeypatch, runs={"*": {"files": {"report": report}}})
    result = external(m, project(tmp_path, PARALLEL))
    assert batch_sizes(result) == [(1, 100, None)] * 3, result.describe()
    assert [name for _, name in run_names(tmp_path)] == ["files", "T001", "T002", "T003"]


def test_problems_while_the_files_are_listed(m, tmp_path, monkeypatch):
    settings(tmp_path, *ALL_MODELS)
    fake(monkeypatch, file_lists=lists(1, 2, 3), runs={"gemini-a": {"files": {"exit": 1}}})
    result = external(m, project(tmp_path, PARALLEL))
    assert models_used(result) == [("agy", "gemini-a", "unavailable", "exit-code"),
                                   ("copilot", "cop-a", "succeeded", None)], result.describe()
    fake(monkeypatch, runs={"*": {"files": {"files": {"src/early.txt": "x\n"}}}})
    second = project_again(tmp_path, PARALLEL)
    attempt = only_attempt(external(m, second))
    assert (attempt["outcome"], attempt["detail"]["code"]) == ("verify-failed", "unexpected-files")


@pytest.mark.parametrize("text,expected", [
    ("- [ ] T001 One\n- [ ] T002 [P] Two\n", ["T001"]),
    ("- [ ] T001 [P] One\n- [ ] T002 [P] Two\n- [ ] T003 Three\n- [ ] T004 [P] Four\n", ["T001", "T002"]),
    ("- [ ] T001 [P] One\n- [x] T002 Two\n- [ ] T003 [P] Three\n", ["T001", "T003"]),
    ("- [ ] T001 [P] One\n\n### Next\n\n- [ ] T002 [P] Two\n", ["T001"]),
    ("- [ ] T001 [P] One\n- [ ] T002 [P] Two, after T001\n- [ ] T003 [P] Three\n", ["T001", "T003"]),
    ("- [ ] T001 [P] One\n- [ ] T002 [P] Two\n  needs T001\n- [ ] T003 [P] Three\n", ["T001", "T003"]),
    ("- [x] T001 One\n- [ ] T002 [P] Two, after T001\n- [ ] T003 [P] Three\n", ["T002", "T003"]),
    ("- [ ] T001 [P] One, with T002\n- [ ] T002 [P] Two, with T001\n", ["T001"]),
])
def test_candidates_of_a_batch(m, text, expected):
    assert [entry["id"] for entry in m.pick_tasks(m.open_entries(text))] == expected


# ======================================================== T032 tools installed as a command file


@pytest.mark.parametrize("tool,model", [("agy", "gemini-a"), ("copilot", "cop-a")])
def test_tool_installed_as_a_wrapper(m, tmp_path, monkeypatch, tool, model):
    """npm installs copilot as a .cmd file on Windows; the folder has a space like many user folders."""
    folder = tmp_path / "my tools"
    folder.mkdir()
    spec = importlib.util.spec_from_file_location("fake_worker", FAKE_WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("SDD_DRIVE_TOOLS", json.dumps({tool: [str(module.write_wrapper(folder, tool))]}))
    settings(tmp_path, f"{tool}/{model}")
    result = external(m, project(tmp_path, SEQUENTIAL))
    assert models_used(result) == [(tool, model, "succeeded", None)], result.describe()
