"""Unit tests for home/skills/sdd-models/scripts/sdd_models.py.

The contract is specs/010-sdd-models/contracts/cli.md and data-model.md. Home, project and tools are always
temporary or fake (fixtures/sdd_models/fake_tool.py): the real ~/.claude, agy and copilot are never used.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from conftest import REPO_ROOT, git_run, tree_snapshot

SCRIPT = REPO_ROOT / "home" / "skills" / "sdd-models" / "scripts" / "sdd_models.py"
FAKE_TOOL = REPO_ROOT / "tests" / "unit" / "fixtures" / "sdd_models" / "fake_tool.py"
SECRET_VALUE = "ghp_" + "a" * 30
SECRET_TEXT = "(not shown: looks like a secret)"
TIME = "2026-01-02T03:04:05Z"
FAKE_TOOLS = {name: [sys.executable, str(FAKE_TOOL), name] for name in ("agy", "copilot")}


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sdd_models():
    return load(SCRIPT, "sdd_models_under_test")


class Result:
    def __init__(self, code: int, out: bytes, err: bytes):
        self.code = code
        self.out = out
        self.err = err
        self.json = json.loads(out.decode("utf-8"))


class Machine:
    """A temporary home folder and a project, with fake tools."""

    def __init__(self, module, tmp_path: Path, monkeypatch):
        self.module = module
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.home = tmp_path / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.project = tmp_path / "project"
        self.project.mkdir()
        self.config = self.home / ".claude" / "sdd-models.json"
        self.log = tmp_path / "calls.jsonl"
        self.tools = {**FAKE_TOOLS, "claude": None}
        monkeypatch.setenv("SDD_MODELS_FAKE_LOG", str(self.log))

    def fake(self, **scenario) -> None:
        self.monkeypatch.setenv("SDD_MODELS_FAKE", json.dumps(scenario))

    def run(self, *args: str, cwd: Path | None = None, **kwargs) -> Result:
        out, err = io.BytesIO(), io.BytesIO()
        kwargs.setdefault("tools", self.tools)
        code = self.module.main(list(args), home=self.home, cwd=cwd or self.project, stdout=out, stderr=err, **kwargs)
        return Result(code, out.getvalue(), err.getvalue())

    def write(self, data) -> bytes:
        raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        self.config.write_bytes(raw)
        return raw

    def read(self) -> dict:
        return json.loads(self.config.read_bytes().decode("utf-8"))

    def calls(self) -> list[dict]:
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def model_runs(self) -> list[str]:
        return [c["argv"][c["argv"].index("--model") + 1] for c in self.calls() if "--model" in c["argv"]]


@pytest.fixture
def machine(sdd_models, tmp_path, monkeypatch):
    empty = tmp_path / "empty-gitconfig"
    empty.write_bytes(b"")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "SDD_MODELS_FAKE", "SDD_MODELS_FAKE_CHILD"):
        monkeypatch.delenv(name, raising=False)
    return Machine(sdd_models, tmp_path, monkeypatch)


def model(name: str = "agy-good", tool: str = "agy") -> dict:
    return {"tool": tool, "model": name, "tested_at": TIME}


def exclusion(path, commit: str | None = None) -> dict:
    return {"path": str(path), "root_commit": commit, "added_at": TIME}


def settings(models=(), excluded=(), **changes) -> dict:
    return {"tool": "sdd-models", "schema": 1, "updated_at": TIME, "models": list(models),
            "excluded": list(excluded), **changes}


def make_repo(path: Path, text: str = "one") -> Path:
    """A repository with one commit; text makes its history different from other repositories."""
    path.mkdir(parents=True, exist_ok=True)
    git_run(path, "init", "-q", "-b", "main")
    (path / "file.txt").write_bytes(text.encode("utf-8"))
    commit(path, text)
    return path


def commit(path: Path, message: str) -> None:
    git_run(path, "add", "-A")
    git_run(path, "-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", "commit", "-q", "-m", message)


def root_of(path: Path) -> str:
    return git_run(path, "rev-list", "--max-parents=0", "HEAD").strip()


# ---------------------------------------------------------------- foundation


def test_output_is_one_json_object_with_lf_and_unicode(machine):
    project = machine.tmp / "專案"
    project.mkdir()
    machine.write(settings(excluded=[exclusion(project)]))

    result = machine.run("check")

    assert result.code == 0 and result.err == b""
    assert result.out.endswith(b"}\n") and b"\r" not in result.out
    assert result.out.startswith(b'{\n  "config"')
    assert "專案".encode("utf-8") in result.out


@pytest.mark.parametrize("args", [
    [], ["nope"], ["check", "extra"], ["apply"], ["apply", "--model"], ["exclude", "--nope"], ["reset", "x"], ["--help"],
])
def test_wrong_arguments_are_usage(machine, args):
    result = machine.run(*args)

    assert result.code == 1 and result.json["reason"] == "usage"
    assert "usage: sdd_models.py" in result.json["error"]
    assert result.err.decode("utf-8") == result.json["error"] + "\n"
    assert not machine.config.exists() and machine.calls() == []


def test_output_never_repeats_a_secret(machine):
    result = machine.run("check", SECRET_VALUE)

    assert result.json == {"error": SECRET_TEXT, "reason": "usage"}
    assert SECRET_VALUE.encode() not in result.out + result.err


def test_loading_the_script_has_no_side_effects(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    before = set(sys.modules)

    module = load(SCRIPT, "sdd_models_loaded_alone")

    assert list(tmp_path.iterdir()) == []
    assert not [name for name in set(sys.modules) - before if "sdd_" in name]
    assert capsys.readouterr() == ("", "")
    assert module.load_config(tmp_path) == ("absent", None)


def test_dependency_is_reported_without_sdd_grill(machine, tmp_path):
    copy = tmp_path / "skills" / "sdd-models" / "scripts" / "sdd_models.py"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(SCRIPT, copy)
    machine.module = load(copy, "sdd_models_alone")

    for command in (["check"], ["apply", "--model", "agy/agy-good"], ["exclude"], ["include"], ["reset"]):
        result = machine.run(*command)
        assert result.code == 3 and result.json["reason"] == "dependency"
    assert machine.calls() == [] and not machine.config.exists()


def test_absent_and_valid_settings(machine):
    assert machine.module.load_config(machine.home) == ("absent", None)
    assert machine.run("check").json["config"] == {
        "state": "absent", "path": str(machine.config), "updated_at": None, "models": [], "excluded": []}

    data = settings([model(), model("cop-good", "copilot")], [exclusion(machine.project, "a" * 40)])
    raw = machine.write(data)

    assert machine.module.load_config(machine.home) == ("valid", data)
    shown = machine.run("check").json["config"]
    assert shown == {"state": "valid", "path": str(machine.config), "updated_at": TIME, "models": data["models"],
                     "excluded": data["excluded"]}
    assert machine.config.read_bytes() == raw


ABSOLUTE = os.path.abspath("somewhere")
INVALID = {
    "schema": settings(schema=2),
    "schema-bool": settings(schema=True),
    "extra-field": settings(extra=1),
    "missing-field": {"tool": "sdd-models", "schema": 1},
    "updated-at": settings(updated_at="2026-13-01T00:00:00Z"),
    "models-type": settings(models={}) | {"models": {}},
    "model-tool": settings([model(tool="claude")]),
    "model-name": settings([model("-x")]),
    "model-name-newline": settings([model("x\n")]),
    "model-secret": settings([model(SECRET_VALUE)]),
    "model-extra": settings([{**model(), "x": 1}]),
    "model-time": settings([{**model(), "tested_at": None}]),
    "model-twice": settings([model(), model()]),
    "eleven-models": settings([model(f"m{n}") for n in range(11)]),
    "excluded-type": settings() | {"excluded": None},
    "relative-path": settings(excluded=[exclusion("a/b")]),
    "path-surrogate": settings(excluded=[exclusion(ABSOLUTE + "\ud800")]),
    "commit": settings(excluded=[exclusion(ABSOLUTE, "A" * 40)]),
    "path-twice": settings(excluded=[exclusion(ABSOLUTE), exclusion(ABSOLUTE, "a" * 40)]),
}


@pytest.mark.parametrize("name", INVALID)
def test_settings_that_break_the_data_model_are_invalid(machine, name):
    raw = machine.write(INVALID[name])

    assert machine.module.load_config(machine.home) == ("invalid", None)
    shown = machine.run("check")
    assert shown.code == 0
    assert shown.json["config"] | {"path": ""} == {
        "state": "invalid", "path": "", "updated_at": None, "models": [], "excluded": []}
    assert machine.config.read_bytes() == raw


@pytest.mark.parametrize("raw", [b"{}", b"[]", b"", b"not json", b"\xff\xfe", b'{"tool": "other"}', b"[" * 100000])
def test_files_without_the_ownership_mark_are_a_conflict(machine, raw):
    machine.write(raw)

    assert machine.module.load_config(machine.home) == ("conflict", None)
    result = machine.run("check")
    assert result.code == 0 and result.json["config"]["state"] == "conflict"
    assert machine.config.read_bytes() == raw


def test_a_folder_or_a_symlink_is_a_conflict(machine):
    machine.config.mkdir()
    assert machine.module.load_config(machine.home) == ("conflict", None)
    machine.config.rmdir()

    target = machine.tmp / "elsewhere.json"
    target.write_bytes(json.dumps(settings()).encode("utf-8"))
    try:
        machine.config.symlink_to(target)
    except OSError:
        pytest.skip("symlinks are not available")
    assert machine.module.load_config(machine.home) == ("conflict", None)
    target.unlink()
    assert machine.module.load_config(machine.home) == ("conflict", None)


def test_settings_are_written_whole_or_not_at_all(machine, monkeypatch):
    shutil.rmtree(machine.home / ".claude")
    machine.module.write_config(machine.home, [model()], [])
    raw = machine.config.read_bytes()
    assert machine.module.load_config(machine.home)[0] == "valid"
    assert raw.startswith(b'{\n  "tool": "sdd-models",\n  "schema": 1,\n') and raw.endswith(b"}\n")

    def refuse(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError):
        machine.module.write_config(machine.home, [], [])
    assert machine.config.read_bytes() == raw
    assert [p.name for p in machine.config.parent.iterdir()] == ["sdd-models.json"]


def test_project_identity(machine):
    identity = machine.module.project_identity
    plain = os.path.realpath(machine.project)
    assert identity(machine.project) == {"cwd": plain, "path": plain, "root_commit": None}

    git_run(machine.project, "init", "-q")
    assert identity(machine.project) == {"cwd": plain, "path": plain, "root_commit": None}

    repo = make_repo(machine.tmp / "repo")
    (repo / "sub").mkdir()
    inner = identity(repo / "sub")
    assert inner == {"cwd": os.path.realpath(repo / "sub"), "path": os.path.realpath(repo), "root_commit": root_of(repo)}


def test_project_identity_ignores_git_variables_of_the_caller(machine, monkeypatch):
    other = make_repo(machine.tmp / "other", "other")
    repo = make_repo(machine.tmp / "repo")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))

    assert machine.module.project_identity(repo)["path"] == os.path.realpath(repo)


def test_project_that_git_cannot_read_is_unknown_not_allowed(machine, monkeypatch):
    broken = machine.tmp / "broken"
    (broken / ".git").mkdir(parents=True)
    with pytest.raises(machine.module.ProjectUnknown):
        machine.module.find_exclusion(settings(), broken)

    repo = make_repo(machine.tmp / "repo")
    monkeypatch.setenv("PATH", str(machine.tmp / "nothing"))
    with pytest.raises(machine.module.ProjectUnknown):
        machine.module.find_exclusion(settings(), repo)


# --------------------------------------------------------------------- check


def test_check_lists_the_three_tools_in_order(machine):
    result = machine.run("check")

    assert result.code == 0
    agy, copilot, claude = result.json["tools"]
    assert agy == {"name": "agy", "found": True, "selectable": True, "models_error": None, "models": [
        {"id": "agy-good", "name": "Agy Good"}, {"id": "agy-other", "name": "Agy Other"},
        {"id": "agy-bad", "name": "Agy Bad"}]}
    assert copilot["found"] and copilot["models_error"] is None
    assert [m["id"] for m in copilot["models"]] == ["cop-good", "cop-other", "cop-bad"]
    assert claude == {"name": "claude", "found": False, "selectable": False, "models": [], "models_error": None}
    assert result.json["selectable_found"] == 2
    assert machine.model_runs() == [] and not machine.config.exists()


def test_check_without_other_tools_counts_none(machine):
    result = machine.run("check", tools={"agy": None, "copilot": None, "claude": ["claude-is-never-started"]})

    assert result.code == 0 and result.json["selectable_found"] == 0
    assert [(t["name"], t["found"]) for t in result.json["tools"]] == [
        ("agy", False), ("copilot", False), ("claude", True)]
    assert machine.calls() == []


@pytest.mark.parametrize("listing", ["fail", "garbage", "hang"])
def test_check_survives_a_missing_model_list(machine, listing):
    machine.fake(list=listing)

    result = machine.run("check", list_seconds=1.5 if listing == "hang" else 60)

    assert result.code == 0 and result.json["selectable_found"] == 2
    for row in result.json["tools"][:2]:
        assert row["found"] and row["models"] == [] and row["models_error"]


def test_check_with_a_tool_that_does_not_start(machine):
    missing = [str(machine.tmp / "gone")]

    row = machine.run("check", tools={"agy": missing}).json["tools"][0]

    assert row["found"] and row["models"] == [] and "could not be started" in row["models_error"]


def test_tools_are_found_on_path_but_not_in_the_current_folder(machine, monkeypatch):
    fake_tool = load(FAKE_TOOL, "fake_tool_for_path")
    folder = machine.tmp / "bin with space"
    folder.mkdir()
    fake_tool.write_wrapper(folder, "agy")
    fake_tool.write_wrapper(folder, "copilot")
    fake_tool.write_wrapper(machine.project, "claude")
    monkeypatch.chdir(machine.project)
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + ".")

    found = machine.module.find_tools()

    assert found["claude"] is None
    assert Path(found["agy"][0]).parent == folder and Path(found["copilot"][0]).parent == folder


# --------------------------------------------------------------------- apply


def results(result: Result) -> list[tuple]:
    return [(r["model"], r["passed"], r["code"]) for r in result.json["results"]]


def test_apply_tests_in_order_and_saves_the_models_that_pass(machine):
    machine.fake(models={"agy-bad": "fail"})
    before = tree_snapshot(machine.project)

    result = machine.run("apply", "--model", "copilot/cop-good", "--model", "agy/agy-bad", "--model", "agy/nope",
                         "--model", "agy/agy-good")

    assert result.code == 0 and result.json["written"] is True
    assert results(result) == [("cop-good", True, None), ("agy-bad", False, "exit-code"),
                               ("nope", False, "unknown-model"), ("agy-good", True, None)]
    saved = machine.read()
    assert [(m["tool"], m["model"]) for m in saved["models"]] == [("copilot", "cop-good"), ("agy", "agy-good")]
    assert saved["models"] == result.json["models"] and saved["excluded"] == []
    assert machine.module.load_config(machine.home)[0] == "valid"
    assert machine.model_runs() == ["cop-good", "agy-bad", "agy-good"]
    assert tree_snapshot(machine.project) == before
    for call in machine.calls():
        assert not os.path.exists(call["cwd"])
        assert Path(call["cwd"]) != machine.project
    passed, failed, unknown, _ = result.json["results"]
    assert passed["output_tail"] is None and unknown["output_tail"] is None
    assert failed["output_tail"] == "cannot do it"
    assert all(type(r["seconds"]) is int for r in result.json["results"])


def test_apply_works_through_a_command_file_on_path(machine, monkeypatch):
    """On Windows the tools are .cmd files, so the arguments pass through cmd.exe."""
    fake_tool = load(FAKE_TOOL, "fake_tool_for_command_file")
    folder = machine.tmp / "bin with space"
    folder.mkdir()
    tools = {name: [str(fake_tool.write_wrapper(folder, name))] for name in ("agy", "copilot")}

    result = machine.run("apply", "--model", "agy/agy-good", "--model", "copilot/cop-good", tools=tools)

    assert results(result) == [("agy-good", True, None), ("cop-good", True, None)]


@pytest.mark.parametrize(("behaviour", "code"), [
    ("crlf", None),
    ("lie", "file-not-edited"),
    ("no-command", "command-not-run"),
    ("wrong-order", "command-not-run"),
    ("fake-proof", "command-not-run"),
    ("tamper", "command-not-run"),
    ("fail", "exit-code"),
])
def test_the_files_decide_not_what_the_model_says(machine, behaviour, code):
    machine.fake(models={"agy-good": behaviour})

    result = machine.run("apply", "--model", "agy/agy-good")

    assert results(result) == [("agy-good", code is None, code)]
    assert machine.config.exists() is (code is None)
    if code:
        assert result.code == 1 and result.json["reason"] == "all-failed"
        assert result.json["written"] is False and result.json["models"] == []


def test_all_failed_leaves_the_settings_unchanged(machine):
    raw = machine.write(settings([model("agy-other")], [exclusion(machine.project)]))
    machine.fake(models={"agy-good": "login"})

    result = machine.run("apply", "--model", "agy/agy-good")

    assert result.code == 1 and result.json["reason"] == "all-failed"
    assert result.json["models"] == [model("agy-other")]
    assert result.json["results"][0]["output_tail"] == "\n".join(f"Login step {n}" for n in range(1, 6))
    assert machine.config.read_bytes() == raw


def test_timeout_ends_the_tool_and_everything_it_started(machine, monkeypatch):
    marker = machine.tmp / "child-was-alive"
    monkeypatch.setenv("SDD_MODELS_FAKE_CHILD", str(marker))
    machine.fake(models={"agy-good": "hang"}, output="waiting for sign in")

    result = machine.run("apply", "--model", "agy/agy-good", test_seconds=2.5)

    assert results(result) == [("agy-good", False, "timeout")]
    assert result.json["results"][0]["output_tail"] == "waiting for sign in"
    time.sleep(4.5)
    assert not marker.exists()


def test_tool_missing_and_launch_failed(machine):
    result = machine.run("apply", "--model", "agy/agy-good", tools={"agy": None})
    assert results(result) == [("agy-good", False, "tool-missing")]

    result = machine.run("apply", "--model", "copilot/cop-good", tools={"copilot": [str(machine.tmp / "gone")]})
    assert results(result) == [("cop-good", False, "launch-failed")]
    assert result.json["results"][0]["output_tail"] is None
    assert not machine.config.exists()


def test_without_a_list_agy_fails_and_copilot_is_tested(machine):
    machine.fake(list="garbage")

    result = machine.run("apply", "--model", "agy/agy-good", "--model", "copilot/not-in-help")

    assert results(result) == [("agy-good", False, "list-failed"), ("not-in-help", True, None)]


@pytest.mark.parametrize("models", [
    ["agy-good"], ["claude/opus"], ["other/x"], ["agy/"], ["agy/-flag"], ["agy/a b"], ["agy/a\n"], ["agy/a&b"],
    ["agy/" + "a" * 129], ["agy/" + SECRET_VALUE], ["agy/agy-good", "agy/agy-good"], [f"agy/m{n}" for n in range(11)],
])
def test_apply_rejects_wrong_models_before_starting_anything(machine, models):
    args = [part for name in models for part in ("--model", name)]

    result = machine.run("apply", *args)

    assert result.code == 1 and result.json["reason"] == "usage" and "results" not in result.json
    assert SECRET_VALUE.encode() not in result.out + result.err
    assert machine.calls() == [] and not machine.config.exists()


def test_secrets_in_the_output_of_a_tool_are_replaced(machine):
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIEfakefakefake\n-----END RSA PRIVATE KEY-----"
    colour = "ghp_\x1b[31m" + "a" * 30 + "\x1b[0m"
    machine.fake(models={"agy-good": "fail"}, output=f"token {SECRET_VALUE}\n{colour}\n{key}\nplain")

    result = machine.run("apply", "--model", "agy/agy-good")

    line = "(line not shown: looks like a secret)"
    assert result.json["results"][0]["output_tail"].split("\n") == [line] * 3 + ["plain", "cannot do it"]


def test_a_long_output_is_cut(machine):
    machine.fake(models={"agy-good": "fail"}, fill=200000, output="y" * 600)

    tail = machine.run("apply", "--model", "agy/agy-good").json["results"][0]["output_tail"]

    assert len(tail) <= 500 and "x" not in tail and tail.endswith("cannot do it")


def test_an_interrupted_test_changes_nothing(machine, monkeypatch):
    raw = machine.write(settings([model("agy-other")]))
    folders = []

    def interrupt(args, cwd, output, seconds):
        folders.append(cwd)
        if "--model" in args:
            raise KeyboardInterrupt
        return original(args, cwd, output, seconds)

    original = machine.module.run_tool
    monkeypatch.setattr(machine.module, "run_tool", interrupt)
    with pytest.raises(KeyboardInterrupt):
        machine.run("apply", "--model", "agy/agy-good")

    assert machine.config.read_bytes() == raw
    assert len(folders) == 2 and not any(folder.exists() for folder in folders)


def test_a_write_error_still_reports_the_results(machine, monkeypatch):
    raw = machine.write(settings([model("agy-other")]))

    def refuse(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(machine.module, "write_config", refuse)
    result = machine.run("apply", "--model", "agy/agy-good")

    assert result.code == 1 and result.json["reason"] == "os-error"
    assert results(result) == [("agy-good", True, None)]
    assert result.json["written"] is False and result.json["models"] == [model("agy-other")]
    assert machine.config.read_bytes() == raw


# ------------------------------------------------------- exclude and include


def project_state(machine, cwd: Path) -> dict:
    return machine.run("check", cwd=cwd, tools={}).json["project"]


def test_a_project_is_allowed_until_it_is_excluded(machine):
    repo = make_repo(machine.tmp / "repo")
    other = make_repo(machine.tmp / "repo-other", "other")
    path = os.path.realpath(repo)
    assert project_state(machine, repo) == {"state": "known", "path": path, "excluded": False, "excluded_by": None}
    before = tree_snapshot(repo)

    result = machine.run("exclude", cwd=repo)

    assert result.code == 0 and result.json["changed"] is True
    saved = machine.read()
    assert saved["models"] == [] and len(saved["excluded"]) == 1
    entry = saved["excluded"][0]
    assert (entry["path"], entry["root_commit"]) == (path, root_of(repo))
    assert result.json["project"] == {"state": "known", "path": path, "excluded": True, "excluded_by": entry}
    assert project_state(machine, repo) == result.json["project"]
    assert project_state(machine, other)["excluded"] is False
    assert project_state(machine, machine.project)["excluded"] is False
    assert tree_snapshot(repo) == before

    back = machine.run("include", cwd=repo)
    assert back.code == 0 and back.json["changed"] is True and back.json["project"]["excluded"] is False
    assert machine.read()["excluded"] == []


def test_repeating_exclude_and_include_writes_nothing(machine):
    assert machine.run("include").json["changed"] is False
    assert not machine.config.exists()

    machine.run("exclude")
    raw, written = machine.config.read_bytes(), machine.config.stat().st_mtime_ns
    again = machine.run("exclude")
    assert again.code == 0 and again.json["changed"] is False and again.json["project"]["excluded"] is True
    assert (machine.config.read_bytes(), machine.config.stat().st_mtime_ns) == (raw, written)


def test_exclude_keeps_the_models(machine):
    machine.write(settings([model()]))

    machine.run("exclude")
    assert machine.read()["models"] == [model()]
    machine.run("include")
    assert machine.read()["models"] == [model()]


def test_apply_keeps_the_exclusions(machine):
    machine.run("exclude")
    entry = machine.read()["excluded"]

    machine.run("apply", "--model", "agy/agy-good")

    assert machine.read()["excluded"] == entry


def test_worktrees_subfolders_moves_and_clones_stay_excluded(machine):
    repo = make_repo(machine.tmp / "repo")
    (repo / "sub").mkdir()
    worktree = machine.tmp / "elsewhere" / "tree"
    git_run(repo, "worktree", "add", "-q", "-b", "side", str(worktree))
    clone = machine.tmp / "clone"
    git_run(machine.tmp, "clone", "-q", str(repo), str(clone))

    assert machine.run("exclude", cwd=worktree).json["project"]["path"] == os.path.realpath(repo)

    for folder in (repo, repo / "sub", worktree, clone):
        assert project_state(machine, folder)["excluded"] is True, folder
    moved = machine.tmp / "moved"
    clone.rename(moved)
    assert project_state(machine, moved)["excluded"] is True

    assert machine.run("include", cwd=moved).json["project"]["excluded"] is False
    assert project_state(machine, repo)["excluded"] is False


def test_merging_the_same_library_does_not_link_two_projects(machine):
    library = make_repo(machine.tmp / "library", "library")
    projects = [make_repo(machine.tmp / name, name) for name in ("first", "second")]
    for repo in projects:
        (repo / "file.txt").rename(repo / f"{repo.name}.txt")
        commit(repo, "rename")
        git_run(repo, "-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", "pull", "-q", "--no-rebase",
                "--no-edit", "--allow-unrelated-histories", str(library), "main")

    machine.run("exclude", cwd=projects[0])

    assert project_state(machine, projects[1])["excluded"] is False
    assert project_state(machine, library)["excluded"] is False


def test_a_shallow_clone_is_known_by_path_only(machine):
    repo = make_repo(machine.tmp / "repo")
    (repo / "more.txt").write_bytes(b"more")
    commit(repo, "more")
    shallow = machine.tmp / "shallow"
    git_run(machine.tmp, "clone", "-q", "--depth", "1", repo.as_uri(), str(shallow))

    machine.run("exclude", cwd=shallow)

    assert machine.read()["excluded"][0]["root_commit"] is None
    assert project_state(machine, shallow)["excluded"] is True
    assert project_state(machine, repo)["excluded"] is False


def test_a_folder_without_git_covers_what_is_inside_but_not_its_neighbours(machine):
    inner = make_repo(machine.project / "inner")
    neighbour = machine.tmp / "project-two"
    neighbour.mkdir()

    machine.run("exclude")

    assert machine.read()["excluded"][0]["root_commit"] is None
    assert project_state(machine, inner)["excluded"] is True
    assert project_state(machine, neighbour)["excluded"] is False


def test_include_reports_a_folder_above_that_still_excludes(machine):
    inner = make_repo(machine.project / "inner")
    machine.run("exclude")
    machine.run("exclude", cwd=inner)
    assert len(machine.read()["excluded"]) == 2

    result = machine.run("include", cwd=inner)

    assert result.code == 1 and result.json["reason"] == "still-excluded" and result.json["changed"] is True
    assert result.json["project"]["excluded_by"]["path"] == os.path.realpath(machine.project)
    assert [e["path"] for e in machine.read()["excluded"]] == [os.path.realpath(machine.project)]


def test_include_after_the_folder_became_part_of_a_repository(machine):
    sub = machine.project / "sub"
    sub.mkdir()
    machine.run("exclude", cwd=sub)
    make_repo(machine.project)

    result = machine.run("include", cwd=sub)

    assert result.code == 0 and result.json["project"]["excluded"] is False


def test_project_option_names_another_folder(machine):
    other = machine.tmp / "other"
    other.mkdir()

    assert machine.run("exclude", "--project", "../other").json["project"]["path"] == os.path.realpath(other)
    assert project_state(machine, machine.project)["excluded"] is False

    other.rmdir()
    result = machine.run("include", "--project", str(other))
    assert result.code == 0 and result.json["changed"] is True and machine.read()["excluded"] == []


def test_exclude_needs_an_existing_folder(machine):
    (machine.project / "file").write_bytes(b"")
    for value in ("", "gone", "file"):
        result = machine.run("exclude", "--project", value)
        assert result.code == 1 and result.json["reason"] == "usage"
    assert not machine.config.exists()


def test_an_unknown_project_is_never_shown_as_allowed(machine):
    (machine.project / ".git").mkdir()
    raw = machine.write(settings())

    assert project_state(machine, machine.project) == {
        "state": "unknown", "path": None, "excluded": None, "excluded_by": None}
    for command in ("exclude", "include"):
        result = machine.run(command)
        assert result.code == 1 and result.json["reason"] == "project-unknown"
    assert machine.config.read_bytes() == raw


def test_find_exclusion_for_sdd_drive(machine):
    entry = exclusion(os.path.realpath(machine.project))
    find = machine.module.find_exclusion

    assert find(settings(excluded=[entry]), machine.project) == entry
    assert find(settings(), machine.project) is None


def test_a_secret_in_a_project_path_is_not_shown(machine):
    project = machine.tmp / SECRET_VALUE
    project.mkdir()

    result = machine.run("exclude", cwd=project)

    assert result.code == 0 and SECRET_VALUE.encode() not in result.out
    assert result.json["project"]["path"] == SECRET_TEXT
    assert project_state(machine, project)["excluded"] is True


# ------------------------------------------------- reset and existing settings


def backups(machine) -> list[Path]:
    return sorted(machine.config.parent.glob("sdd-models.json.*.bak"))


def test_reset_backs_up_and_keeps_the_valid_exclusions(machine):
    good = [exclusion(machine.project), exclusion(machine.tmp / "other", "b" * 40)]
    raw = machine.write(settings([model()], [good[0], exclusion("relative"), good[1], "x", good[0]], schema=9))

    result = machine.run("reset")

    assert result.code == 0
    assert result.json == {"backup": str(backups(machine)[0]), "excluded": good, "dropped_exclusions": 3}
    assert len(backups(machine)) == 1 and backups(machine)[0].read_bytes() == raw
    assert machine.module.load_config(machine.home)[0] == "valid"
    assert machine.read()["models"] == [] and machine.read()["excluded"] == good
    assert project_state(machine, machine.project)["excluded"] is True


@pytest.mark.parametrize("data", [settings() | {"excluded": "x"}, {"tool": "sdd-models"}])
def test_reset_says_when_the_exclusions_could_not_be_counted(machine, data):
    machine.write(data)

    result = machine.run("reset")

    assert result.code == 0 and result.json["dropped_exclusions"] is None and result.json["excluded"] == []


def test_reset_never_replaces_an_earlier_backup(machine):
    raws = []
    for number in (7, 8, 9):
        raws.append(machine.write(settings(schema=number)))
        assert machine.run("reset").code == 0

    assert sorted(path.read_bytes() for path in backups(machine)) == sorted(raws)


def test_reset_only_works_on_invalid_settings(machine):
    result = machine.run("reset")
    assert result.code == 1 and result.json["reason"] == "nothing-to-reset" and not machine.config.exists()

    raw = machine.write(settings([model()]))
    assert machine.run("reset").json["reason"] == "nothing-to-reset"
    assert machine.config.read_bytes() == raw and backups(machine) == []


def test_a_failed_reset_keeps_the_settings(machine, monkeypatch):
    raw = machine.write(settings(schema=9))

    def refuse(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    result = machine.run("reset")

    assert result.code == 1 and result.json["reason"] == "os-error"
    assert machine.config.read_bytes() == raw


COMMANDS = [["apply", "--model", "agy/agy-good"], ["exclude"], ["include"], ["reset"]]


@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: c[0])
def test_a_conflict_stops_every_command_that_writes(machine, command):
    raw = machine.write(b"{}")

    result = machine.run(*command)

    assert result.code == 3 and result.json["reason"] == "conflict"
    assert machine.config.read_bytes() == raw and [p.name for p in machine.config.parent.iterdir()] == [machine.config.name]
    assert machine.calls() == []


@pytest.mark.parametrize("command", COMMANDS[:3], ids=lambda c: c[0])
def test_invalid_settings_stop_everything_but_reset(machine, command):
    raw = machine.write(settings(schema=9))

    result = machine.run(*command)

    assert result.code == 3 and result.json["reason"] == "invalid"
    assert machine.config.read_bytes() == raw and machine.calls() == []


def test_a_symlink_is_never_written_through(machine):
    target = machine.tmp / "elsewhere.json"
    target.write_bytes(json.dumps(settings()).encode("utf-8"))
    raw = target.read_bytes()
    try:
        machine.config.symlink_to(target)
    except OSError:
        pytest.skip("symlinks are not available")

    for command in COMMANDS:
        assert machine.run(*command).json["reason"] == "conflict"
    assert target.read_bytes() == raw and machine.config.is_symlink()


@pytest.mark.parametrize("data", [b"{}", settings(schema=9)], ids=["conflict", "invalid"])
def test_check_does_not_claim_a_project_is_allowed_when_settings_are_unusable(machine, data):
    machine.write(data)

    result = machine.run("check")

    assert result.code == 0 and result.json["project"]["state"] == "known"
    assert result.json["project"]["excluded"] is None and result.json["project"]["excluded_by"] is None


def test_applying_again_replaces_the_list(machine):
    machine.run("apply", "--model", "agy/agy-good", "--model", "agy/agy-other")

    machine.run("apply", "--model", "copilot/cop-other", "--model", "agy/agy-other")

    assert [m["model"] for m in machine.read()["models"]] == ["cop-other", "agy-other"]


def test_exclusions_added_during_the_test_are_kept(machine):
    entry = exclusion(machine.tmp / "added-meanwhile")
    machine.write(settings([model("agy-other")]))
    machine.fake(before={str(machine.config): json.dumps(settings([model("agy-other")], [entry]))})

    result = machine.run("apply", "--model", "agy/agy-good")

    assert result.code == 0
    assert machine.read()["excluded"] == [entry] and [m["model"] for m in machine.read()["models"]] == ["agy-good"]


@pytest.mark.parametrize(("text", "reason"), [("{}", "conflict"), (json.dumps(settings(schema=9)), "invalid")])
def test_settings_broken_during_the_test_are_not_replaced(machine, text, reason):
    machine.fake(before={str(machine.config): text})

    result = machine.run("apply", "--model", "agy/agy-good")

    assert result.code == 3 and result.json["reason"] == reason
    assert results(result) == [("agy-good", True, None)]
    assert result.json["written"] is False and result.json["models"] == []
    assert machine.config.read_bytes() == text.encode("utf-8")


# ---------------------------------------------------------------- model args


def test_model_args_without_prompt_keep_the_default_command(sdd_models, tmp_path):
    command = ["tool-command"]

    assert sdd_models.model_args("agy", command, "agy-good", tmp_path) == [
        "tool-command", "--model", "agy-good", "--add-dir", str(tmp_path), "--dangerously-skip-permissions",
        "--print", sdd_models.PROMPT]
    assert sdd_models.model_args("copilot", command, "cop-good", tmp_path) == [
        "tool-command", "--model", "cop-good", "--allow-all-tools", "--no-ask-user", "--no-custom-instructions",
        "--disable-builtin-mcps", "--no-auto-update", "--no-color", "--silent", "--prompt", sdd_models.PROMPT]


@pytest.mark.parametrize(("tool", "model"), [("agy", "agy-good"), ("copilot", "cop-good")])
def test_model_args_with_prompt_change_only_the_prompt(sdd_models, tmp_path, tool, model):
    command = ["tool-command"]

    default = sdd_models.model_args(tool, command, model, tmp_path)
    custom = sdd_models.model_args(tool, command, model, tmp_path, prompt="Do it.")

    assert default[-1] == sdd_models.PROMPT
    assert custom == [*default[:-1], "Do it."]
