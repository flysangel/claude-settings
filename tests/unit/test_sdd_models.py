"""Unit tests for home/skills/sdd-models/scripts/sdd_models.py.

The contract is specs/009-sdd-models/contracts/cli.md and data-model.md. Home, project and tools are always
temporary or fake (fixtures/sdd_models/fake_tool.py): the real ~/.claude, agy and copilot are never used.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import sys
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
