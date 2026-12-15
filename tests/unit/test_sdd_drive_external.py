"""Unit tests for implement by other tools in home/skills/sdd-drive/scripts/sdd_drive.py (spec 011).

The contract is specs/011-sdd-drive-other-models/contracts/cli.md and data-model.md. The fake projects, the fake claude
and the isolation of HOME and git come from test_sdd_drive.py. The other tools are always the fake worker named by
SDD_DRIVE_TOOLS and the settings of /sdd-models are written to the temporary HOME: no real tool or model is started.
"""

from __future__ import annotations

import json
import os
import re
import sys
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
    scenarios(monkeypatch, {"do": [], "events": [window_event(time.time() + 1)], "report": None,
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
