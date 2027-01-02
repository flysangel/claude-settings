"""Unit tests for how claude/skills/sdd-drive/scripts/sdd_drive.py treats specs/<name>/checklists/ (spec 015).

The contract is specs/015-document-checks/contracts/ (cli.md, skill.md "work brief") and data-model.md; the commands
are those of specs/019-sdd-drive-slim/contracts/cli.md. The fake projects and the isolation of HOME and git come from
test_sdd_drive.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import git_run, tree_snapshot, write_tree
from test_sdd_drive import (  # noqa: F401  (drive_env and drive_module are fixtures)
    AGENTS, FAILED, attempt, blank_state, both, branch_of, commit_all, drive, drive_env, drive_module, finish_step,
    good_work, head_of, hash_of, make_project, run_phase, start_step, state_file, status, test_record, write_state,
)

SPEC = "001-alpha"
OTHER = "002-beta"
UX = f"specs/{SPEC}/checklists/ux.md"
QUALITY = f"specs/{SPEC}/checklists/requirements.md"
IMPLEMENT = {"plan": True, "tasks": (2, 0)}
FLAG = "--ignore-checklists"


@pytest.fixture
def m(drive_module):  # noqa: F811
    return drive_module


def items(total: int, open_: int) -> str:
    return "# Checklist\n\n" + "".join(f"- [{' ' if i < open_ else 'x'}] CHK{i:03d} item\n" for i in range(total))


def project(tmp_path: Path, files: dict | None = None, git: bool = True, **options) -> Path:
    root = make_project(tmp_path, git=git, specs={SPEC: options or IMPLEMENT, OTHER: {}})
    write_tree(root, files or {})
    if git:
        commit_all(root)
    return root


def without_own(root: Path) -> dict:
    return {k: v for k, v in tree_snapshot(root).items() if not k.startswith(".specify/sdd-drive")}


def start(m, root: Path, *extra: str, phase: str = "implement", agent: str = "claude"):
    return start_step(m, root, SPEC, phase, agent, *extra)


# ======================================================== status


def test_status_lists_every_unfinished_checklist_by_path(m, tmp_path):
    root = project(tmp_path, {
        UX: items(5, 2), QUALITY: items(4, 1), f"specs/{SPEC}/checklists/api.md": items(3, 0),
        f"specs/{SPEC}/checklists/deep/more.md": "  - [ ] nested\r\n- [X] done\r\n",
        f"specs/{SPEC}/checklists/notes.txt": items(1, 1), f"specs/{OTHER}/checklists/ux.md": items(1, 1)})
    data = status(m, root)
    assert (data["next"]["action"], data["next"]["phase"], data["next"]["failures"]) == ("start", "implement", {})
    assert data["next"]["checklists"] == [
        {"path": f"specs/{SPEC}/checklists/deep/more.md", "total": 2, "open": 1},
        {"path": QUALITY, "total": 4, "open": 1},
        {"path": UX, "total": 5, "open": 2}]


@pytest.mark.parametrize("files", [{}, {UX: items(3, 0)}, {UX: "# no items\n"}])
def test_status_is_empty_when_nothing_is_open(m, tmp_path, files):
    assert status(m, project(tmp_path, files))["next"]["checklists"] == []


@pytest.mark.parametrize("options,phase", [({"plan": False}, "plan"), ({"plan": True}, "tasks"),
                                           ({"plan": True, "tasks": (1, 1)}, "test")])
def test_status_is_null_in_other_phases(m, tmp_path, options, phase):
    nxt = status(m, project(tmp_path, {UX: items(1, 1)}, **options))["next"]
    assert (nxt["phase"], nxt["checklists"]) == (phase, None)


def test_status_when_a_step_is_repeated_and_while_one_is_open(m, tmp_path):
    root = project(tmp_path, {UX: items(1, 1)})
    write_state(root, blank_state(attempts=[attempt(1, phase="implement", outcome="abandoned")]))
    nxt = status(m, root)["next"]
    assert (nxt["action"], nxt["retry"], nxt["checklists"]) == (
        "start", "abandoned", [{"path": UX, "total": 1, "open": 1}])
    write_state(root, blank_state(attempts=[attempt(1, phase="implement", outcome=None)]))
    nxt = status(m, root)["next"]
    assert (nxt["action"], nxt["checklists"]) == ("step-open", None)


def test_an_unreadable_checklist_counts_as_unfinished(m, tmp_path):
    root = project(tmp_path)
    path = root / UX
    path.parent.mkdir()
    path.write_bytes(b"- [x] \xff\xfe\n")
    assert status(m, root)["next"]["checklists"] == [{"path": UX, "total": None, "open": None}]


def test_a_path_that_looks_like_a_secret_is_not_shown(m, tmp_path):
    name = "sk-" + "a" * 24
    root = project(tmp_path, {f"specs/{SPEC}/checklists/{name}.md": items(1, 1)})
    result = drive(m, root, "status")
    assert name not in result.text
    assert result.json["next"]["checklists"] == [{"path": m.SECRET_PATH, "total": 1, "open": 1}]
    refusal = start(m, root)
    assert name not in refusal.text and refusal.json["checklists"] == result.json["next"]["checklists"]


# ======================================================== start


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("git", [True, False])
def test_start_refuses_and_changes_nothing(m, tmp_path, git, agent):
    root = project(tmp_path, {UX: items(3, 2)}, git=git)
    before = without_own(root)
    where = (branch_of(root), head_of(root)) if git else None
    result = start(m, root, agent=agent)
    assert (result.code, result.json["reason"], result.json["spec"]) == (1, "checklists-open", SPEC)
    assert result.json["checklists"] == [{"path": UX, "total": 3, "open": 2}]
    assert without_own(root) == before and not state_file(root).exists()
    assert not (root / ".specify/sdd-drive/brief.md").exists()
    if git:
        assert (branch_of(root), head_of(root)) == where
    data = status(m, root)
    assert data["next"]["failures"] == {} and data["last_attempt"] is None and data["open_step"] is None


def test_refusing_does_not_add_a_failure(m, tmp_path):
    root = project(tmp_path, {UX: items(1, 1)})
    write_state(root, blank_state(attempts=[attempt(1, phase="implement", outcome="failed", report={
        "status": "failed", "summary": "s", "failure": {"kind": "other", "step": "a", "reason": "b"}})]))
    before = state_file(root).read_bytes()
    assert start(m, root).json["reason"] == "checklists-open"
    assert state_file(root).read_bytes() == before
    assert status(m, root)["next"]["failures"] == {"implement": 1}


@pytest.mark.parametrize("agent", AGENTS)
def test_the_flag_holds_for_one_start_only(m, tmp_path, agent):
    root = project(tmp_path, {UX: items(1, 1)})
    first = start(m, root, FLAG, agent=agent)
    assert first.code == 0, first.describe()
    assert finish_step(m, root, *FAILED, status="failed").json["outcome"] == "failed"
    again = start(m, root, agent=agent)
    assert (again.code, again.json["reason"]) == (1, "checklists-open")
    retried = start(m, root, FLAG, agent=agent)
    assert retried.code == 0 and retried.json["continues"] is True, retried.describe()
    good_work(root, SPEC, "implement")
    commit_all(root)
    assert finish_step(m, root).json["outcome"] == "succeeded"
    assert (root / UX).read_bytes() == items(1, 1).encode("utf-8")


def test_start_works_once_everything_is_checked(m, tmp_path):
    root = project(tmp_path, {UX: items(2, 1)})
    assert start(m, root).json["reason"] == "checklists-open"
    write_tree(root, {UX: items(2, 0)})
    commit_all(root)
    assert run_phase(m, root, SPEC, "implement")["outcome"] == "succeeded"


def test_the_flag_does_nothing_in_another_phase(m, tmp_path):
    root = project(tmp_path, {UX: items(1, 1)}, plan=True)
    result = run_phase(m, root, SPEC, "tasks", "claude", good_work, True, "converged", FLAG)
    assert result["outcome"] == "succeeded"


def test_the_flag_belongs_to_start_only_and_once(m, tmp_path):
    root = project(tmp_path)
    assert drive(m, root, "status", FLAG).json["reason"] == "usage"
    assert drive(m, root, "finish", "--id", "1", "--status", "completed", "--summary", "s", FLAG).json["reason"] == (
        "usage")
    twice = start(m, root, FLAG, FLAG)
    assert twice.json["reason"] == "usage" and FLAG in twice.json["error"]


def test_the_checks_before_the_checklists_come_first(m, tmp_path):
    root = project(tmp_path, {UX: items(1, 1)})
    write_tree(root, {"mine.txt": "x"})
    write_state(root, blank_state(attempts=[attempt(1, phase="implement", outcome=None)]))
    assert start(m, root).json["reason"] == "step-open"
    write_state(root, blank_state())
    assert start(m, root, phase="tasks").json["reason"] == "not-next"
    assert start(m, root).json["reason"] == "dirty"
    (root / "mine.txt").unlink()
    assert start(m, root).json["reason"] == "checklists-open"


def test_the_checklists_come_before_the_branch(m, tmp_path):
    root = project(tmp_path, {UX: items(1, 1)})
    first = branch_of(root)
    git_run(root, "switch", "--quiet", "-c", SPEC)
    commit_all(root, "diverged")
    git_run(root, "switch", "--quiet", first)
    commit_all(root, "moved on")
    assert start(m, root).json["reason"] == "checklists-open"
    assert start(m, root, FLAG).json["reason"] == "branch-diverged"
    assert branch_of(root) == first


# ======================================================== protected files


@pytest.mark.parametrize("phase,change,agent", [
    ("plan", "change", "claude"), ("tasks", "add", "agy"), ("implement", "change", "claude"),
    ("implement", "delete", "agy"), ("check", "change", "claude")])
@pytest.mark.parametrize("spec,name", [(SPEC, "ux.md"), (OTHER, "deep/notes.txt")])
def test_changing_a_checklist_is_protected_changed(m, tmp_path, phase, change, agent, spec, name):
    options = {"plan": {"plan": False}, "tasks": {"plan": True}, "implement": {"plan": True, "tasks": (1, 0)},
               "check": {"plan": True, "tasks": (1, 1)}}[phase]
    rel = f"specs/{spec}/checklists/{name}"
    root = project(tmp_path, {} if change == "add" else {rel: items(2, 0)}, **options)
    if phase == "check":
        write_state(root, blank_state(attempts=[attempt(1, phase="implement")],
                                      tests=[test_record(SPEC, hash_of(m, root, SPEC), head=head_of(root))]))

    def touch(root, spec, phase):
        if change == "delete":
            (root / rel).unlink()
        else:
            write_tree(root, {rel: items(3, 0)})

    # A check may not commit anything when it appends nothing, so the commit of the change is a problem of its own.
    work = touch if phase == "check" else both(good_work, touch)
    expected = [("protected-changed", [rel])]
    if phase == "check":
        expected.insert(0, ("check-touched-files", []))
    result = run_phase(m, root, SPEC, phase, agent, work)
    assert result["outcome"] == "verify-failed"
    assert [(p["code"], p["paths"]) for p in result["problems"]] == expected


def test_a_file_that_cannot_be_read_does_not_stop_the_protection(m, tmp_path, monkeypatch):
    root = project(tmp_path, {UX: items(1, 1), QUALITY: items(1, 0)})
    real = m.file_sha

    def refuse(path):
        if path.name == "ux.md":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(m, "file_sha", refuse)
    before = m.protected_hashes(root)
    assert before[UX] == m.UNREADABLE == "unreadable" and before[QUALITY].startswith("sha256:")
    assert m.changed_keys(before, m.protected_hashes(root)) == []


# ======================================================== work brief


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", ["plan", "tasks", "implement", "check"])
def test_brief_protects_the_checklists_and_explains_the_decision(m, tmp_path, git, phase, agent):
    root = project(tmp_path, git=git)
    record = attempt(1, spec=SPEC, phase=phase, agent=agent, outcome=None)
    for continues in (False, True):
        text = " ".join(m.brief_text(root, record, git, continues=continues).split())
        assert "MUST NOT create, modify or delete anything in the checklists/ folder of any spec" in text
        assert "or check off its items" in text
        for words in ("sdd-drive checked the checklists of this spec before this phase started",
                      f"specs/{SPEC}/checklists/", "the maintainer has already decided to continue",
                      "answered with yes", "do not report it as a failure"):
            assert (words in text) is (phase == "implement"), words
