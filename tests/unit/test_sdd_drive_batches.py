"""Unit tests for the parallel batches of home/skills/sdd-drive/scripts/sdd_drive.py (spec 009).

The contract is specs/009-sdd-drive-parallel-tasks/contracts/cli.md and data-model.md. The fake projects, the fake
claude and the isolation of HOME and git come from test_sdd_drive.py. batch-start and batch-end run in this process
while another process holds the lock, as the driver does during an implement child session.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git_run
from test_sdd_drive import (  # noqa: F401  (drive_env and drive_module are fixtures)
    SCRIPT, SECRET_VALUE, T0, T1, UUID2, Result, attempt, blank_state, commit_all, drive, drive_env, drive_module,
    head_of, hold_lock, make_project, read_state, status, write_state,
)

SPEC = "001-alpha"
TASKS = """# Tasks: alpha

- [x] T001 [P] Already done in src/one.py
- [ ] T002 Sequential in src/two.py
- [ ] T003 Mentions [P] only in the text, src/three.py
- [ ] T004 [P] [US1] Write src/a.py
- [ ] T005 [P] [US1] Write src/b.py
- [ ] T006 [P] Write src/c.py
- [ ] T007 [P] Write src/d.py
- [ ] T008 [P] Write src/e.py
- [ ] T009 [P] Write src/f.py
"""


@pytest.fixture
def m(drive_module):  # noqa: F811
    drive_module.load_grill()
    return drive_module


def usage(monkeypatch, *answers) -> None:
    """Probe n gets answer n: a remaining percentage, or the dict the fake claude documents."""
    items = [a if isinstance(a, dict) else {"five_hour": {"utilization": (100 - a) / 100, "status": "allowed"}}
             for a in answers]
    monkeypatch.setenv("FAKE_CLAUDE_USAGE", json.dumps(items))


@pytest.fixture(autouse=True)
def probe_log(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "probes.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_PROBE_LOG", str(path))
    return path


def probes(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def driver_record(attempt_id: int = 1, phase: str = "running") -> dict:
    return {"token": UUID2, "pid": 4242, "phase": phase, "attempt": attempt_id, "waiting_until": None, "started_at": T0}


def implementing(tmp_path, model: str = "opus", tasks: str = TASKS, git: bool = True, attempt_id: int = 1) -> Path:
    root = make_project(tmp_path, git=git, specs={SPEC: {"plan": True, "tasks": tasks}})
    if git:
        git_run(root, "switch", "--quiet", "-c", SPEC)
    earlier = [attempt(i, phase="implement", outcome="interrupted") for i in range(1, attempt_id)]
    write_state(root, blank_state(
        attempts=[*earlier, attempt(attempt_id, phase="implement", outcome=None, model=model)],
        driver=driver_record(attempt_id)))
    return root


def batches_file(root: Path) -> Path:
    return root / ".specify" / "sdd-drive" / "batches.json"


def read_batches(root: Path) -> dict:
    return json.loads(batches_file(root).read_text(encoding="utf-8"))


def candidate(task_id: str, *files: str, model: str = "inherit") -> dict:
    return {"id": task_id, "model": model, "files": list(files) or [f"src/{task_id.lower()}.py"]}


def start_raw(module, root: Path, raw: bytes) -> Result:
    out, err = io.BytesIO(), io.BytesIO()
    code = module.main(["batch-start"], root=root, stdout=out, stderr=err, stdin=io.BytesIO(raw))
    return Result(code, out.getvalue(), err.getvalue())


def start(module, root: Path, *tasks: dict) -> Result:
    return start_raw(module, root, json.dumps({"tasks": list(tasks)}).encode("utf-8"))


def started(module, root: Path, *tasks: dict) -> dict:
    result = start(module, root, *tasks)
    assert result.code == 0, result.describe()
    return result.json


def end(module, root: Path, **results: str) -> Result:
    argv = [item for name, ids in results.items() for item in ("--" + name, ids)]
    return drive(module, root, "batch-end", *argv)


def refused(result: Result) -> tuple:
    data = result.json
    assert result.code == 1 and data["reason"] == "batch-input", result.describe()
    return data["detail"], data["tasks"]


def batch(number: int = 1, attempt_id: int = 1, **changes) -> dict:
    record = {"id": number, "attempt": attempt_id, "started_at": T0, "ended_at": T1, "remaining_percent": 62.0, "cap": 5,
              "head": "a" * 40, "branch": SPEC, "tasks_hash": "sha256:" + "0" * 64,
              "tasks": [{"id": "T004", "model": "haiku", "files": ["src/a.py"], "result": "done", "code": None}],
              "warnings": []}
    record.update(changes)
    return record


def records(*batches: dict, runs=()) -> dict:
    return {"tool": "sdd-drive", "schema": 2, "runs": list(runs), "batches": list(batches)}


def write_batches(root: Path, data) -> None:
    raw = data if isinstance(data, bytes) else (json.dumps(data, indent=2) + "\n").encode("utf-8")
    batches_file(root).write_bytes(raw)


def open_batch(number: int = 1, attempt_id: int = 1) -> dict:
    return batch(number, attempt_id, ended_at=None,
                 tasks=[{"id": "T004", "model": "haiku", "files": ["src/a.py"], "result": None, "code": None}])


# ======================================================== T005 batches.json, paths, [P]


def test_batches_round_trip_and_missing_file_is_empty(m, tmp_path):
    root = make_project(tmp_path, git=False)
    assert m.load_batches(root) == m.empty_batches() and not batches_file(root).exists()
    data = records(batch(), open_batch(2, 3), runs=[{"attempt": 1, "parallel_open": ["T004"], "unbatched": []},
                                                    {"attempt": 3, "parallel_open": [], "unbatched": None}])
    m.save_batches(root, data)
    assert m.load_batches(root) == data
    assert b"\r" not in batches_file(root).read_bytes()


TASK = {"id": "T004", "model": "haiku", "files": ["src/a.py"], "result": "done", "code": None}
OTHER = dict(TASK, id="T005", files=["src/b.py"])


@pytest.mark.parametrize("data,path", [
    (dict(records(), tool="other"), "tool"),
    (dict(records(), schema=3), "schema"),
    (dict(records(), extra=1), "(top level)"),
    ([], "(top level)"),
    (records(batch(2), batch(2)), "batches[1].id"),
    (records(open_batch(1), open_batch(2)), "batches"),
    (records(batch(cap=0)), "batches[0].cap"),
    (records(batch(cap=1, tasks=[TASK, OTHER])), "batches[0].tasks"),
    (records(batch(tasks=[])), "batches[0].tasks"),
    (records(batch(remaining_percent=101)), "batches[0].remaining_percent"),
    (records(batch(remaining_percent=True)), "batches[0].remaining_percent"),
    (records(batch(head="main")), "batches[0].head"),
    (records(batch(tasks_hash=None)), "batches[0].tasks_hash"),
    (records(batch(warnings=["odd"])), "batches[0].warnings"),
    (records(batch(tasks=[TASK, dict(OTHER, id="T004")])), "batches[0].tasks[1].id"),
    (records(batch(tasks=[TASK, dict(OTHER, files=["SRC"])])), "batches[0].tasks[1].files"),
    (records(batch(tasks=[dict(TASK, files=[]), OTHER])), "batches[0].tasks[0].files"),
    (records(batch(tasks=[dict(TASK, code="odd")])), "batches[0].tasks[0].code"),
    (records(batch(tasks=[dict(TASK, model="fable")])), "batches[0].tasks[0].model"),
    (records(batch(tasks=[dict(TASK, files=["../x"])])), "batches[0].tasks[0].files[0]"),
    (records(batch(tasks=[dict(TASK, files=[SECRET_VALUE])])), "batches[0].tasks[0].files[0]"),
    (records(batch(tasks=[dict(TASK, result=None)])), "batches[0].tasks[0].result"),
    (records(batch(ended_at=None)), "batches[0].tasks[0].result"),
    (records(runs=[{"attempt": 1, "parallel_open": None, "unbatched": None}]), "runs[0].parallel_open"),
    (records(runs=[{"attempt": 1, "parallel_open": [], "unbatched": None}] * 2), "runs[1].attempt"),
    (b"{broken", "(file)"),
    (b"\xff\xfe", "(file)"),
])
def test_unreadable_batches_are_reported_and_never_overwritten(m, tmp_path, data, path):
    root = implementing(tmp_path)
    write_batches(root, data)
    before = batches_file(root).read_bytes()
    with hold_lock(root):
        for result in (start(m, root, candidate("T004")), end(m, root, done="T004")):
            assert (result.code, result.json["reason"], result.json["detail"]) == (3, "batches-unreadable", path)
            assert SECRET_VALUE.encode() not in result.out + result.err
    m.begin_batch_run(root, read_state(root)["attempts"][0])
    m.end_batch_run(root, read_state(root)["attempts"][0])
    assert batches_file(root).read_bytes() == before


def test_batches_file_and_its_temporary_file_are_ours(m, tmp_path):
    root = make_project(tmp_path, specs={SPEC: {}})
    write_state(root, blank_state())
    write_batches(root, records())
    (batches_file(root).parent / ".batches.json.abc.tmp").write_bytes(b"")
    assert status(m, root)["own_dir"] == "ours"


@pytest.mark.parametrize("raw,expected", [
    ("src/a.py", "src/a.py"), ("./src//a.py", "src/a.py"), ("src\\sub\\", "src/sub"), ("src/./a.py", "src/a.py"),
    ("Src/A.py", "Src/A.py"), ("././a", "a"), (".", ""), ("/etc/x", "/etc/x"), (".github/ci.yml", ".github/ci.yml"),
])
def test_normalize_path(m, raw, expected):
    assert m.normalize_path(raw) == expected


@pytest.mark.parametrize("first,second,expected", [
    ("src/a.py", "src/a.py", True), ("src/A.py", "SRC/a.py", True), ("src", "src/sub/a.py", True),
    ("src/sub/a.py", "src/sub", True), ("src/a.py", "src/a.pyc", False), ("src/sub", "src/subway/a.py", False),
    ("src/a.py", "tests/a.py", False),
])
def test_conflicts(m, first, second, expected):
    assert m.conflicts(first, second) is expected and m.conflicts(second, first) is expected


def test_parallel_mark_must_follow_the_id(m):
    marks = m.task_marks(TASKS + "  - [ ] T010  [P] indented\n- [X] T011 [P]\n- [ ] T012 [US1] [P] late\n"
                                 "- [ ] T013 [P]x\n- [ ] T014 `[P]`\n")
    assert {i for i, (_, parallel) in marks.items() if parallel} == {
        "T001", "T004", "T005", "T006", "T007", "T008", "T009", "T010", "T011"}
    assert [i for i, (done, _) in marks.items() if done] == ["T001", "T011"]


# ======================================================== T008 probe and cap


@pytest.mark.parametrize("remaining,cap", [
    (100, None), (80, None), (79.999999, 5), (79, 5), (50, 5), (49, 2), (30, 2), (29, 1), (10, 1), (0, 1), (None, 2),
])
def test_cap_boundaries(m, remaining, cap):
    assert m.batch_cap(remaining) == cap


@pytest.mark.parametrize("remaining", range(0, 101))
def test_probe_has_no_floating_point_error(m, remaining):
    used = (100 - remaining) / 100
    event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": used}}}}
    assert m.remaining_from_stream(json.dumps(event).encode()) == remaining


def test_probe_arguments_and_stdin(m, tmp_path, monkeypatch, probe_log):
    usage(monkeypatch, 42)
    assert m.probe_remaining(tmp_path) == 42
    assert probes(probe_log) == [{"stdin": "Reply OK", "argv": [
        "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--tools", "",
        "--setting-sources", "", "--strict-mcp-config", "--system-prompt", "Reply OK."]}]


def event_line(window) -> str:
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": window}}})


@pytest.mark.parametrize("answer,expected", [
    ({"five_hour": {"utilization": 0.5, "status": "rejected"}}, 0),
    ({"five_hour": {"status": "rejected"}}, 0),
    ({"five_hour": {"utilization": 1.2, "status": "allowed_warning"}}, 0),
    ({"five_hour": {"utilization": 0.4}, "exit": 1}, 60),  # the probe itself was refused, the number is still good
    ({"lines": [event_line({"utilization": 0.1}), "not json", "[]", event_line({"utilization": 0.6})]}, 40),
    ({"lines": [event_line({"utilization": 0.3}), json.dumps({"type": "rate_limit_event", "rate_limit_info": {}})]}, 70),
    ({"five_hour": None}, None),
    ({"five_hour": {"status": "allowed"}}, None),
    ({"five_hour": {"utilization": -0.1}}, None),
    ({"five_hour": {"utilization": "0.2"}}, None),
    ({"five_hour": {"utilization": True}}, None),
    ({"lines": [event_line({"utilization": float("nan")})]}, None),
    ({"lines": [json.dumps({"type": "rate_limit_event", "rate_limit_info": None})]}, None),
    ({"lines": []}, None),
    ({"lines": [], "exit": 1}, None),
])
def test_probe_answers(m, tmp_path, monkeypatch, answer, expected):
    usage(monkeypatch, answer)
    assert m.probe_remaining(tmp_path) == expected


def test_probe_that_cannot_start_or_takes_too_long_is_unknown(m, tmp_path, monkeypatch):
    usage(monkeypatch, {"sleep": 20})
    monkeypatch.setattr(m, "PROBE_SECONDS", 0.5)
    assert m.probe_remaining(tmp_path) is None
    monkeypatch.setenv("SDD_DRIVE_CLAUDE", json.dumps([str(tmp_path / "missing")]))
    assert m.probe_remaining(tmp_path) is None
    monkeypatch.setattr(m, "claude_command", lambda: None)
    assert m.probe_remaining(tmp_path) is None


def test_seven_day_usage_does_not_matter(m, tmp_path, monkeypatch):
    root = implementing(tmp_path)
    usage(monkeypatch, {"five_hour": {"utilization": 0.1}, "seven_day": {"utilization": 0.99, "status": "rejected"}})
    with hold_lock(root):
        data = started(m, root, candidate("T004"))
    assert (data["remaining_percent"], data["cap"]) == (90, None)


def test_unknown_usage_is_recorded_and_nothing_else_of_the_probe_is_kept(m, tmp_path, monkeypatch):
    root = implementing(tmp_path)
    usage(monkeypatch, {"lines": ["PROBE-OUTPUT"]})
    with hold_lock(root):
        data = started(m, root, candidate("T004"), candidate("T005"), candidate("T006"))
    assert (data["remaining_percent"], data["cap"], len(data["launch"])) == (None, 2, 2)
    assert read_batches(root)["batches"][0]["remaining_percent"] is None
    assert "PROBE-OUTPUT" not in batches_file(root).read_text(encoding="utf-8")


# ======================================================== T014 batch-start and batch-end


def test_batch_start_output_and_record(m, tmp_path, monkeypatch):
    root = implementing(tmp_path)
    usage(monkeypatch, 42)
    with hold_lock(root):
        data = started(m, root, candidate("T004", "./src/a.py", "tests\\test_a.py", model="haiku"),
                       candidate("T005", "SRC/A.py"), candidate("T006", model="opus"), candidate("T007"))
    assert data == {
        "batch": 1, "remaining_percent": 42, "cap": 2,
        "launch": [{"id": "T004", "model": "haiku", "files": ["src/a.py", "tests/test_a.py"]},
                   {"id": "T006", "model": "inherit", "files": ["src/t006.py"]}],
        "deferred": [{"id": "T005", "why": "file-conflict"}, {"id": "T007", "why": "cap"}]}
    record = read_batches(root)["batches"][0]
    assert list(record) == list(m.BATCH_KEYS)
    assert (record["attempt"], record["head"], record["branch"], record["ended_at"], record["warnings"]) == (
        1, head_of(root), SPEC, None, [])
    assert record["tasks_hash"] == m.tasks_hash(root, SPEC)
    assert record["tasks"] == [dict(t, result=None, code=None) for t in data["launch"]]
    assert git_run(root, "status", "--porcelain").strip() == ""


def test_file_conflict_wins_over_cap(m):
    tasks = [candidate("T004", "src"), candidate("T005", "src/x.py"), candidate("T006", "lib")]
    launch, deferred = m.choose_tasks(tasks, 1)
    assert [t["id"] for t in launch] == ["T004"]
    assert deferred == [{"id": "T005", "why": "file-conflict"}, {"id": "T006", "why": "cap"}]


@pytest.mark.parametrize("remaining,count", [(90, 6), (60, 5), (40, 2), (5, 1)])
def test_batch_never_exceeds_the_cap(m, tmp_path, monkeypatch, remaining, count):
    root = implementing(tmp_path)
    usage(monkeypatch, remaining)
    with hold_lock(root):
        data = started(m, root, *[candidate(f"T{i:03d}") for i in range(4, 10)])
    assert len(data["launch"]) == count and len(data["deferred"]) == 6 - count


def test_every_batch_probes_again(m, tmp_path, monkeypatch, probe_log):
    root = implementing(tmp_path)
    usage(monkeypatch, 85, 45)
    with hold_lock(root):
        first = started(m, root, candidate("T004"), candidate("T005"), candidate("T006"))
        assert end(m, root, done="T004,T005,T006").json["next"] == "continue"
        second = started(m, root, candidate("T007"), candidate("T008"), candidate("T009"))
    assert (first["cap"], second["cap"]) == (None, 2)
    assert (second["batch"], len(second["launch"])) == (2, 2)
    assert len(probes(probe_log)) == 2


@pytest.mark.parametrize("raw", [
    b"", b"{", b"[]", b"{}", b'{"tasks": []}', b'{"tasks": {}}', b'{"tasks": ["T004"]}', b"\xff",
    b'{"tasks": [{"id": "T004", "model": "haiku"}]}',
    b'{"tasks": [{"id": "T4", "model": "haiku", "files": ["a"]}]}',
    b'{"tasks": [{"id": "T004", "model": null, "files": ["a"]}]}',
    b'{"tasks": [{"id": "T004", "model": "haiku", "files": "a"}]}',
    b'{"tasks": [{"id": "T004", "model": "haiku", "files": [1]}]}',
    b'{"tasks": [{"id": "T004", "model": "haiku", "files": ["a"], "x": 1}]}',
    b'{"tasks": [{"id": "T004", "model": "haiku", "files": ["a"]}], "x": 1}',
])
def test_bad_json(m, tmp_path, probe_log, raw):
    root = implementing(tmp_path)
    with hold_lock(root):
        assert refused(start_raw(m, root, raw)) == ("bad-json", [])
    assert not batches_file(root).exists() and probes(probe_log) == []


def test_byte_order_mark_is_accepted(m, tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        raw = b"\xef\xbb\xbf" + json.dumps({"tasks": [candidate("T004")]}).encode()
        assert start_raw(m, root, raw).code == 0


@pytest.mark.parametrize("model,tasks,expected", [
    ("opus", [candidate("T004"), candidate("T005"), candidate("T004", "x")], ("duplicate", ["T004"])),
    ("opus", [candidate("T004"), candidate("T099")], ("unknown-task", ["T099"])),
    ("opus", [candidate("T001"), candidate("T004")], ("already-done", ["T001"])),
    ("opus", [candidate("T002"), candidate("T003"), candidate("T004")], ("not-parallel", ["T002", "T003"])),
    ("opus", [candidate("T004", model="fable"), candidate("T005", model="")], ("bad-model", ["T004", "T005"])),
    ("sonnet", [candidate("T004", model="opus"), candidate("T005")], ("model-too-strong", ["T004"])),
    ("claude-haiku-5-5", [candidate("T004", model="sonnet")], ("model-too-strong", ["T004"])),
    ("mystery", [candidate("T004"), candidate("T005", model="haiku")], ("model-too-strong", ["T005"])),
])
def test_refused_candidates(m, tmp_path, probe_log, model, tasks, expected):
    root = implementing(tmp_path, model=model)
    with hold_lock(root):
        assert refused(start(m, root, *tasks)) == expected
    assert not batches_file(root).exists() and probes(probe_log) == []


@pytest.mark.parametrize("files", [
    [], [""], ["."], ["/etc/passwd"], ["\\\\server\\x"], ["C:\\x"], ["c:x"], ["../x"], ["src/../../x"], [".specify"],
    [".SPECIFY/memory/constitution.md"], ["./.specify/feature.json"], ["specs/001-alpha/tasks.md"],
    ["Specs/002-other/Tasks.md"], ["specs/001-alpha"], ["specs"], ["src/ok.py", SECRET_VALUE],
])
def test_bad_files(m, tmp_path, probe_log, files):
    root = implementing(tmp_path)
    with hold_lock(root):
        result = start(m, root, {"id": "T004", "model": "inherit", "files": files}, candidate("T005"))
    assert refused(result) == ("bad-files", ["T004"])
    assert SECRET_VALUE.encode() not in result.out + result.err
    assert not batches_file(root).exists() and probes(probe_log) == []


def test_spec_documents_other_than_tasks_are_allowed(m, tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        assert started(m, root, candidate("T004", "specs/001-alpha/quickstart.md"))["launch"]


@pytest.mark.parametrize("model,given,launched", [
    ("opus", "opus", "inherit"), ("claude-opus-5-5", "opus", "inherit"), ("claude-opus-5-5", "sonnet", "sonnet"),
    ("fable", "opus", "opus"), ("sonnet[1m]", "sonnet", "inherit"), ("haiku", "haiku", "inherit"),
    ("mystery", "inherit", "inherit"),
])
def test_allowed_models(m, tmp_path, model, given, launched):
    root = implementing(tmp_path, model=model)
    with hold_lock(root):
        assert started(m, root, candidate("T004", model=given))["launch"][0]["model"] == launched


@pytest.mark.parametrize("case", ["no-lock", "no-records", "no-driver", "waiting", "plan", "finished"])
def test_not_implementing(m, tmp_path, case):
    root = implementing(tmp_path)
    state = read_state(root)
    if case == "no-records":
        (root / ".specify/sdd-drive/state.json").unlink()
    elif case == "no-driver":
        state["driver"] = None
    elif case == "waiting":
        state["driver"]["phase"] = "waiting"
    elif case == "plan":
        state["attempts"][0]["phase"] = "plan"
    elif case == "finished":
        state["attempts"][0].update(outcome="succeeded", ended_at=T1)
    if case != "no-records":
        write_state(root, state)
    with contextlib.nullcontext() if case == "no-lock" else hold_lock(root):
        for result in (start(m, root, candidate("T004")), end(m, root, done="T004")):
            assert (result.code, result.json["reason"]) == (1, "not-implementing"), result.describe()
    assert not batches_file(root).exists()


def test_batch_also_starts_after_an_automatic_resume(m, tmp_path):
    root = implementing(tmp_path)
    write_state(root, dict(read_state(root), driver=driver_record(phase="resuming")))
    with hold_lock(root):
        assert started(m, root, candidate("T004"))["batch"] == 1


def test_batch_open_and_no_batch(m, tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        result = end(m, root, done="T004")
        assert (result.code, result.json["reason"]) == (1, "no-batch")
        started(m, root, candidate("T004"))
        result = start(m, root, candidate("T005"))
        assert (result.code, result.json["reason"]) == (1, "batch-open")
        assert end(m, root, done="T004").code == 0
        assert end(m, root, done="T004").json["reason"] == "no-batch"
        assert started(m, root, candidate("T005"))["batch"] == 2


def test_a_batch_that_appears_during_the_probe_is_not_overwritten(m, tmp_path, monkeypatch):
    root = implementing(tmp_path)

    def probe(_root):
        m.save_batches(root, records(open_batch()))
        return 90.0

    monkeypatch.setattr(m, "probe_remaining", probe)
    with hold_lock(root):
        assert start(m, root, candidate("T005")).json["reason"] == "batch-open"
    assert read_batches(root) == records(open_batch())


@pytest.mark.parametrize("results,expected", [
    ({"done": "T004"}, ("missing-result", ["T005"])),
    ({}, ("missing-result", ["T004", "T005"])),
    ({"done": "T004,T005", "failed": "T004"}, ("duplicate", ["T004"])),
    ({"done": "T004,T004", "failed": "T005"}, ("duplicate", ["T004"])),
    ({"done": "T004,T005", "interrupted": "T006"}, ("unknown-task", ["T006"])),
])
def test_batch_end_needs_every_task_exactly_once(m, tmp_path, results, expected):
    root = implementing(tmp_path)
    with hold_lock(root):
        started(m, root, candidate("T004"), candidate("T005"))
        before = read_batches(root)
        assert refused(end(m, root, **results)) == expected
        assert read_batches(root) == before


@pytest.mark.parametrize("argv", [["batch-start", "x"], ["batch-end", "--done"], ["batch-end", "--done", "T4"],
                                  ["batch-end", "--other", "T004"], ["batch-end", "--done", "T004", "--done", "T005"]])
def test_batch_usage_errors(m, tmp_path, argv):
    result = drive(m, make_project(tmp_path), *argv)
    assert (result.code, result.json["reason"]) == (1, "usage")


def test_batch_end_output_and_record(m, tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        started(m, root, candidate("T004"), candidate("T005"), candidate("T006"))
        data = end(m, root, done="T006, T004", interrupted="T005", failed="").json
    assert data == {"batch": 1, "done": ["T004", "T006"], "failed": [], "interrupted": ["T005"], "warnings": [],
                    "next": "continue"}
    record = read_batches(root)["batches"][0]
    assert [t["result"] for t in record["tasks"]] == ["done", "interrupted", "done"] and record["ended_at"]


def test_warnings(m, tmp_path):
    root = implementing(tmp_path)
    tasks = root / "specs" / SPEC / "tasks.md"
    with hold_lock(root):
        started(m, root, candidate("T004"))
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        data = end(m, root, done="T004").json
        assert (data["warnings"], data["next"]) == (["tasks-changed"], "continue")
        started(m, root, candidate("T005"))
        commit_all(root, "a subagent committed")
        data = end(m, root, done="T005").json
        assert (data["warnings"], data["next"]) == (["head-moved"], "continue")
        started(m, root, candidate("T006"))
        git_run(root, "switch", "--quiet", "-c", "elsewhere")
        data = end(m, root, done="T006").json
        assert (data["warnings"], data["next"]) == (["branch-changed"], "stop")
        assert start(m, root, candidate("T007")).json["reason"] == "batch-stopped"


def test_batches_outside_git(m, tmp_path):
    root = implementing(tmp_path, git=False)
    with hold_lock(root):
        started(m, root, candidate("T004"))
        record = read_batches(root)["batches"][0]
        assert (record["head"], record["branch"]) == (None, None)
        assert end(m, root, done="T004").json["warnings"] == []


# ======================================================== T019 failures and interruptions


def test_nothing_starts_after_a_failure_in_the_same_attempt(m, tmp_path, probe_log):
    root = implementing(tmp_path)
    with hold_lock(root):
        started(m, root, candidate("T004"), candidate("T005"))
        data = end(m, root, done="T004", failed="T005").json
        assert (data["failed"], data["next"]) == (["T005"], "stop")
        for task in ("T005", "T006"):
            result = start(m, root, candidate(task))
            assert (result.code, result.json["reason"]) == (1, "batch-stopped")
    assert len(probes(probe_log)) == 1 and len(read_batches(root)["batches"]) == 1


def test_a_new_attempt_may_start_again_but_not_redo_checked_tasks(m, tmp_path):
    root = implementing(tmp_path, attempt_id=2)
    failed = dict(TASK, id="T005", files=["src/b.py"], result="failed")
    write_batches(root, records(batch(1, 1, tasks=[TASK, failed])))
    tasks = root / "specs" / SPEC / "tasks.md"
    tasks.write_text(tasks.read_text(encoding="utf-8").replace("[ ] T004", "[x] T004"), encoding="utf-8")
    with hold_lock(root):
        assert refused(start(m, root, candidate("T004"), candidate("T005"))) == ("already-done", ["T004"])
        assert started(m, root, candidate("T005"))["batch"] == 2


def test_interrupted_tasks_may_run_again_and_do_not_count_as_failures(m, tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        started(m, root, candidate("T004"))
        assert end(m, root, interrupted="T004").json["next"] == "continue"
        assert started(m, root, candidate("T004"))["launch"][0]["id"] == "T004"
        assert status(m, root)["specs"][0]["failures"] == {}


def test_batch_start_closes_the_open_batch_of_an_earlier_attempt(m, tmp_path):
    root = implementing(tmp_path, attempt_id=2)
    write_batches(root, records(open_batch(1, 1)))
    with hold_lock(root):
        assert end(m, root, done="T004").json["reason"] == "no-batch"
        assert started(m, root, candidate("T004"))["batch"] == 2
    old, new = read_batches(root)["batches"]
    assert old["tasks"][0]["result"] == "interrupted" and old["ended_at"] is not None
    assert (new["attempt"], new["ended_at"]) == (2, None)


def test_driver_bookkeeping_before_and_after_the_child(m, tmp_path):
    root = implementing(tmp_path, attempt_id=2)
    write_batches(root, records(open_batch(1, 1), runs=[{"attempt": 1, "parallel_open": ["T004"], "unbatched": None}]))
    current = read_state(root)["attempts"][1]
    m.begin_batch_run(root, current)
    data = read_batches(root)
    assert data["batches"][0]["tasks"][0]["result"] == "interrupted"
    assert data["runs"][0]["unbatched"] is None  # the driver of attempt 1 disappeared
    assert data["runs"][1] == {"attempt": 2, "unbatched": None,
                               "parallel_open": ["T004", "T005", "T006", "T007", "T008", "T009"]}
    data["batches"].append(open_batch(2, 2))
    write_batches(root, data)
    tasks = root / "specs" / SPEC / "tasks.md"
    text = tasks.read_text(encoding="utf-8")
    for task in ("T002", "T004", "T005"):
        text = text.replace(f"[ ] {task}", f"[x] {task}")
    tasks.write_text(text, encoding="utf-8")
    m.end_batch_run(root, current)
    data = read_batches(root)
    assert data["batches"][1]["tasks"][0]["result"] == "interrupted"
    assert data["runs"][1]["unbatched"] == ["T005"]  # T002 is not [P], T004 was in a batch


def test_records_of_a_lost_state_file_are_dropped(m, tmp_path):
    root = implementing(tmp_path)
    write_batches(root, records(batch(1, 1), batch(2, 5), runs=[{"attempt": 1, "parallel_open": [], "unbatched": []}]))
    m.begin_batch_run(root, read_state(root)["attempts"][0])
    data = read_batches(root)
    assert data["batches"] == [] and [r["attempt"] for r in data["runs"]] == [1]


def test_real_command_reads_candidates_from_stdin(tmp_path):
    root = implementing(tmp_path)
    with hold_lock(root):
        done = subprocess.run([sys.executable, str(SCRIPT), "batch-start"], cwd=root, capture_output=True,
                              input=json.dumps({"tasks": [candidate("T004", "src/檔案 a.py")]}).encode("utf-8"))
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.decode("utf-8"))["launch"][0]["files"] == ["src/檔案 a.py"]
