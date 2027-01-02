"""Shared fixtures: a temporary home directory and a temporary deploy source."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPLOY_PY = REPO_ROOT / "tools" / "deploy.py"

# Newer git versions start maintenance in the background after some commands. It creates and removes
# files such as .git/objects/maintenance.lock while a test is taking a snapshot of the folder, which
# made snapshot tests fail at random. Every git process the tests start, directly or through the
# scripts under test, inherits these settings; they do not touch any configuration file.
_GIT_TEST_CONFIG = {"maintenance.auto": "false", "gc.auto": "0", "gc.autoDetach": "false"}
if "GIT_CONFIG_COUNT" not in os.environ:
    os.environ["GIT_CONFIG_COUNT"] = str(len(_GIT_TEST_CONFIG))
    for _index, (_key, _value) in enumerate(_GIT_TEST_CONFIG.items()):
        os.environ[f"GIT_CONFIG_KEY_{_index}"] = _key
        os.environ[f"GIT_CONFIG_VALUE_{_index}"] = _value


def _load_deploy():
    spec = importlib.util.spec_from_file_location("deploy", DEPLOY_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules["deploy"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def deploy():
    return _load_deploy()


def on_this_platform(names):
    """Drop the folder names Windows cannot create (it forbids < > : " / \\ | ? * in a name)."""
    if os.name != "nt":
        return list(names)
    return [name for name in names if not set(name) & set('<>:"/\\|?*')]


def folder_sets_for_this_platform(sets):
    """The same sets with the impossible names removed, without the duplicates that leaves behind."""
    result = []
    for names in sets:
        usable = on_this_platform(names)
        if usable not in result:
            result.append(usable)
    return result


def write_tree(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)


def snapshot(root: Path, with_mtime: bool = False) -> dict:
    """Map every file and directory under root to its content (and mtime)."""
    result: dict = {}
    if not root.exists():
        return result
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            result[rel + "/"] = None
        else:
            data = path.read_bytes()
            result[rel] = (data, path.stat().st_mtime_ns) if with_mtime else data
    return result


DEFAULT_SOURCE = {
    "CLAUDE.md": "# Global preferences\n",
    "skills/sdd-init/SKILL.md": "---\nname: sdd-init\n---\ninit\n",
    "skills/sdd-init/README.md": "sdd-init 簡述\n",
    "skills/sdd-grill/SKILL.md": "---\nname: sdd-grill\n---\ngrill\n",
}


# What the repo keeps under agy/plugins/, in a small version.
DEFAULT_AGY_SOURCE = {
    "agent-settings/plugin.json": '{"name": "agent-settings"}\n',
    "agent-settings/hooks.json": "{}\n",
    "agent-settings/hooks/block_push.py": "print('{}')\n",
}


# What the repo keeps under orca/project-supervisor/, in a small version.
DEFAULT_ORCA_SOURCE = {
    "SOUL.md": "# 專案監督\n\n你負責監督各專案的進度。\n有需要決定的事情時，回報給維護者。\n",
    "skills/sdd-watch/SKILL.md": "---\nname: sdd-watch\n---\nwatch\n",
    "skills/sdd-watch/README.md": "sdd-watch 簡述\n",
    "skills/sdd-watch/scripts/check.py": "print('ok')\n",
}


def path_without_agy(shims: Path) -> str:
    """The current PATH without any folder that has an agy command.

    Such a folder can also hold commands the tests need (uv is often installed next to agy); those
    stay available through shims, a folder this function creates.
    """
    folders = [f for f in os.environ.get("PATH", "").split(os.pathsep) if f]
    kept = os.pathsep.join(f for f in folders if not shutil.which("agy", path=f))
    shims.mkdir(parents=True, exist_ok=True)
    for name in ("git", "uv", "bash"):
        original = shutil.which(name)
        if original is None or shutil.which(name, path=kept):
            continue
        shim = shims / Path(original).name
        if shim.exists():
            continue
        if os.name == "nt":
            shutil.copy2(original, shim)  # symbolic links need extra rights on Windows
        else:
            shim.symlink_to(original)
    return os.pathsep.join([str(shims), kept])


def make_fake_agy(folder: Path) -> Path:
    """Create an agy command in folder. It is only ever looked up; running it fails."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        (folder / "agy.cmd").write_bytes(b"@exit /b 1\r\n")
    else:
        command = folder / "agy"
        command.write_bytes(b"#!/bin/sh\nexit 1\n")
        command.chmod(0o755)
    return folder


def make_fake_bot(home: Path, folder: str = "project-supervisor", name: str = "Project Supervisor") -> Path:
    """Create a bot folder the way Orca keeps it, holding only its bot.json, and return it."""
    bot = home / ".orca" / "bots" / folder
    write_tree(bot, {"bot.json": json.dumps({"id": folder, "name": name}, indent=2) + "\n"})
    return bot


class Env:
    def __init__(self, deploy, tmp_path: Path, capsys, monkeypatch):
        self.deploy = deploy
        self.monkeypatch = monkeypatch
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.source = tmp_path / "repo" / "claude"
        self.target = self.home / ".claude"
        self.state = self.target / ".agent-settings"
        self.clone = self.home / ".agent-settings"
        self.agy_source = tmp_path / "repo" / "agy" / "plugins"
        self.agy_target = self.home / ".gemini" / "config"
        self.agy_state = self.agy_target / ".agent-settings"
        self.orca_source = tmp_path / "repo" / "orca" / "project-supervisor"
        # Not created: there is no .orca until a test makes a bot.
        self.bots = self.home / ".orca" / "bots"
        self.capsys = capsys
        write_tree(self.source, DEFAULT_SOURCE)
        write_tree(self.agy_source, DEFAULT_AGY_SOURCE)
        write_tree(self.orca_source, DEFAULT_ORCA_SOURCE)
        # Whether agy is installed never depends on the machine: it is not, until a test says so.
        self._path = path_without_agy(tmp_path / "shims")
        self._agy_bin = make_fake_agy(tmp_path / "agy-bin")
        self.uninstall_agy()

    def install_agy(self) -> None:
        self.monkeypatch.setenv("PATH", os.pathsep.join([str(self._agy_bin), self._path]))

    def uninstall_agy(self) -> None:
        self.monkeypatch.setenv("PATH", self._path)

    def make_bot(self, folder: str = "project-supervisor", name: str = "Project Supervisor") -> Path:
        return make_fake_bot(self.home, folder, name)

    def run(self, *args: str) -> tuple[int, str]:
        self.capsys.readouterr()
        code = self.deploy.main(list(args), source=self.source, target=self.target)
        captured = self.capsys.readouterr()
        return code, captured.out

    def lines(self, out: str, action: str) -> list[str]:
        return [l for l in out.splitlines() if l.split(" ", 1)[0] == action]


@pytest.fixture
def env(deploy, tmp_path, capsys, monkeypatch):
    e = Env(deploy, tmp_path, capsys, monkeypatch)
    monkeypatch.setenv("HOME", str(e.home))
    monkeypatch.setenv("USERPROFILE", str(e.home))
    return e


# ------------------------------------------ temporary projects and real runs

def git_run(cwd: Path, *args: str) -> str:
    import subprocess

    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    return done.stdout.decode("utf-8")


@pytest.fixture
def make_project(tmp_path, monkeypatch):
    """Factory for temporary projects; HOME points at a temporary directory."""
    home = tmp_path / "fake-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # An identity for every repository a test creates, also without this factory.
    config = home / "gitconfig"
    config.write_bytes(b"[user]\n\tname = test\n\temail = test@example.invalid\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    counter = {"n": 0}

    def factory(git: bool = True, name: str | None = None) -> Path:
        counter["n"] += 1
        root = tmp_path / (name or f"project{counter['n']}")
        root.mkdir()
        if git:
            git_run(root, "init", "--quiet")
            git_run(root, "config", "user.name", "test")
            git_run(root, "config", "user.email", "test@example.invalid")
        return root

    return factory


def real_run_env(home: Path) -> dict[str, str]:
    """Environment for running a real script: a temporary home, uv's real cache."""
    import os
    import subprocess

    env = dict(os.environ)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    for variable, command in (("UV_CACHE_DIR", ["uv", "cache", "dir"]), ("UV_PYTHON_INSTALL_DIR", ["uv", "python", "dir"])):
        if variable not in env:
            env[variable] = subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()
    return env


# --------------------------------------------------------------- sdd-grill

SDD_GRILL_PY = REPO_ROOT / "claude" / "skills" / "sdd-grill" / "scripts" / "sdd_grill.py"

# research.md R4 "Spec Kit 缺少能力": besides the .specify/ folder itself, these files must exist.
SPECKIT_REQUIRED_FILES = [
    *(f"{folder}/{name}/SKILL.md" for folder in (".claude/skills", ".agents/skills")
      for name in ("speckit-clarify", "speckit-constitution", "speckit-specify")),
    ".specify/scripts/bash/resolve-template.sh",
    ".specify/templates/constitution-template.md",
    ".specify/templates/spec-template.md",
]

CONSTITUTION_TEMPLATE = "# [PROJECT_NAME] Constitution\n\n## Core Principles\n\n### [PRINCIPLE_1_NAME]\n\n[PRINCIPLE_1_DESCRIPTION]\n"
WRITTEN_CONSTITUTION = "# Demo Constitution\n\n## Core Principles\n\n### I. Keep it small\n\n- Every feature MUST be small.\n"

# Spec Kit's own .specify/.gitignore lists feature.json as local state.
SPECKIT_GITIGNORE = "# Local state written by Spec Kit\nfeature.json\n"


def _load_sdd_grill():
    spec = importlib.util.spec_from_file_location("sdd_grill", SDD_GRILL_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules["sdd_grill"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def sdd_grill():
    return _load_sdd_grill()


def write_fake_speckit(
    root: Path,
    *,
    omit: tuple[str, ...] = (),
    constitution: str | None = None,
    init_options: str | None = None,
    specs: dict[str, str] | None = None,
) -> None:
    """Write a stand-in for a project with Spec Kit: the required files plus optional extras.

    omit leaves out some of SPECKIT_REQUIRED_FILES; constitution is the content of
    .specify/memory/constitution.md (None: no file); specs maps folder names under specs/ to spec.md content.
    """
    files: dict[str, str] = {rel: f"stand-in for {rel}\n" for rel in SPECKIT_REQUIRED_FILES if rel not in omit}
    if ".specify/templates/constitution-template.md" in files:
        files[".specify/templates/constitution-template.md"] = CONSTITUTION_TEMPLATE
    files[".specify/.gitignore"] = SPECKIT_GITIGNORE
    if constitution is not None:
        files[".specify/memory/constitution.md"] = constitution
    if init_options is not None:
        files[".specify/init-options.json"] = init_options
    for name, content in (specs or {}).items():
        files[f"specs/{name}/spec.md"] = content
    write_tree(root, files)
    (root / ".specify").mkdir(exist_ok=True)


def git_commit_all(root: Path, message: str = "commit") -> None:
    git_run(root, "add", "-A")
    git_run(root, "commit", "--quiet", "--allow-empty", "-m", message)


@pytest.fixture
def grill_project(make_project):
    """Factory: a temporary project, optionally a git repository, optionally with a fake Spec Kit."""

    def factory(git: bool = True, speckit: bool = True, **speckit_options) -> Path:
        root = make_project(git=git)
        if speckit:
            write_fake_speckit(root, **speckit_options)
        return root

    return factory


class GrillResult:
    def __init__(self, code: int, stdout: bytes, stderr: bytes):
        import json

        self.code = code
        self.raw = stdout
        self.err = stderr.decode("utf-8")
        self.out = json.loads(stdout.decode("utf-8")) if stdout.strip() else None


def run_grill(module, root: Path, *argv: str, stdin: str | bytes | None = None) -> GrillResult:
    """Call sdd_grill.main the way `uv run sdd_grill.py <argv>` would, with root as the current directory."""
    import io

    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    out, err = io.BytesIO(), io.BytesIO()
    code = module.main(list(argv), root=root, stdin=io.BytesIO(stdin or b""), stdout=out, stderr=err)
    return GrillResult(code, out.getvalue(), err.getvalue())


def run_grill_real(root: Path, env: dict[str, str], *argv: str, stdin: str | None = None):
    """Run the real script through uv in root."""
    import subprocess

    return subprocess.run(
        ["uv", "run", str(SDD_GRILL_PY), *argv],
        cwd=root,
        env=env,
        input=(stdin or "").encode("utf-8"),
        capture_output=True,
    )



@pytest.fixture
def export_env(tmp_path, monkeypatch):
    """HOME and USERPROFILE point at a temporary folder; global and system git settings are ignored.

    Not autouse for the whole suite (that would change the other features' tests); the sdd-export
    test modules turn it on for every test they hold.
    """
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
    return home


def make_old_project(
    parent: Path,
    name: str = "my-tool",
    *,
    git: bool = False,
    constitution: str | None = None,
    specs: dict[str, str] | None = None,
    files: dict[str, str | bytes] | None = None,
) -> Path:
    """A fake old project: optionally a git repository, a constitution, specs/<name>/spec.md and any files."""
    root = parent / name
    root.mkdir(parents=True)
    tree: dict[str, str | bytes] = dict(files or {})
    if constitution is not None:
        tree[".specify/memory/constitution.md"] = constitution
    for folder, content in (specs or {}).items():
        tree[f"specs/{folder}/spec.md"] = content
    write_tree(root, tree)
    if git:
        git_run(root, "init", "--quiet")
        git_run(root, "config", "user.name", "test")
        git_run(root, "config", "user.email", "test@example.invalid")
    return root


def tree_snapshot(root: Path, exclude: tuple[str, ...] = ()) -> dict[str, tuple]:
    """Relative path -> (type, sha256 of the content, mode); directories and symlinks included.

    Paths in exclude (relative, with /) are left out without being opened.
    """
    import hashlib
    import os
    import stat as stat_module

    result: dict[str, tuple] = {}
    if not root.exists():
        return result
    for current, dirs, names in os.walk(root, followlinks=False):
        for name in sorted(dirs + names):
            path = Path(current) / name
            rel = path.relative_to(root).as_posix()
            if rel in exclude:
                continue
            info = path.lstat()
            if stat_module.S_ISLNK(info.st_mode):
                result[rel] = ("link", os.readlink(path), None)
            elif stat_module.S_ISDIR(info.st_mode):
                result[rel] = ("dir", None, None)
            else:
                result[rel] = ("file", hashlib.sha256(path.read_bytes()).hexdigest(), stat_module.S_IMODE(info.st_mode))
    return result


def tree_changes(before: dict[str, tuple], after: dict[str, tuple]) -> dict[str, list[str]]:
    return {
        "added": sorted(set(after) - set(before)),
        "removed": sorted(set(before) - set(after)),
        "changed": sorted(rel for rel in set(before) & set(after) if before[rel] != after[rel]),
    }


# ------------------------------------------------------------- sdd-rebuild

SDD_REBUILD_PY = REPO_ROOT / "claude" / "skills" / "sdd-rebuild" / "scripts" / "sdd_rebuild.py"
# A fixed text that is not a secret; the fake secrets of the tests are put together at run time.
OLD_CONSTITUTION = "# Old Constitution\n\n## Principle One\n\nAlways keep things simple.\n"
OLD_SPEC = "# Feature Specification: {name}\n\n## Requirements\n\n- FR-001: The tool MUST do {name}.\n"


def _load_sdd_rebuild():
    spec = importlib.util.spec_from_file_location("sdd_rebuild", SDD_REBUILD_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules["sdd_rebuild"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def sdd_rebuild(sdd_grill):
    # sdd_grill is loaded first, so the script shares that very module (and the tests' patches).
    module = _load_sdd_rebuild()
    assert module.neighbours() == []
    return module


def make_rebuild_old(
    parent: Path,
    *,
    name: str = "old-tool",
    constitution: str | None = OLD_CONSTITUTION,
    specs: dict[str, str] | None = None,
    git: bool = False,
    extra: dict[str, str | bytes] | None = None,
) -> Path:
    """A fake old project: a constitution, specs/<name>/spec.md and any extra files; no Spec Kit files besides."""
    files: dict[str, str | bytes] = {"README.md": "# old\n"}
    files.update(extra or {})
    return make_old_project(parent, name, git=git, constitution=constitution, specs=specs, files=files)


def make_rebuild_new(
    parent: Path,
    name: str = "new-tool",
    *,
    git: bool = True,
    constitution: str | None = None,
    specs: dict[str, str] | None = None,
    **speckit_options,
) -> Path:
    """A fake new project with Spec Kit set up (the files sdd-grill's speckit_state requires)."""
    root = parent / name
    root.mkdir(parents=True)
    write_fake_speckit(root, constitution=constitution, specs=specs, **speckit_options)
    if git:
        git_run(root, "init", "--quiet")
        git_run(root, "config", "user.name", "test")
        git_run(root, "config", "user.email", "test@example.invalid")
    return root


def simulate_specify(root: Path, short_name: str, content: str | None = None) -> str:
    """What speckit-specify leaves behind: specs/<next number>-<short name>/spec.md and .specify/feature.json."""
    import json
    import re

    numbers = [int(m.group(1)) for p in (root / "specs").glob("*") if (m := re.match(r"^(\d{3,})-", p.name))] \
        if (root / "specs").is_dir() else []
    folder = f"specs/{(max(numbers) + 1 if numbers else 1):03d}-{short_name}"
    write_tree(root, {f"{folder}/spec.md": content or f"# Feature Specification: {short_name}\n"})
    (root / ".specify" / "feature.json").write_bytes(
        (json.dumps({"feature_directory": folder}, indent=2) + "\n").encode("utf-8"))
    return folder


def simulate_constitution(root: Path, content: str | None = None) -> None:
    """What speckit-constitution leaves behind: a filled-in constitution."""
    write_tree(root, {".specify/memory/constitution.md": content or WRITTEN_CONSTITUTION})


class RebuildResult:
    def __init__(self, code: int, stdout: bytes, stderr: bytes):
        import json

        self.code = code
        self.raw = stdout
        self.err = stderr.decode("utf-8")
        self.out = json.loads(stdout.decode("utf-8")) if stdout.strip() else None


def run_rebuild(module, root: Path, *argv: str, stdin: str | bytes | dict | None = None) -> RebuildResult:
    """Call sdd_rebuild.main the way `uv run sdd_rebuild.py <argv>` would, with root as the new project."""
    import io
    import json

    if isinstance(stdin, dict):
        stdin = json.dumps(stdin, ensure_ascii=False)
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    out, err = io.BytesIO(), io.BytesIO()
    code = module.main(list(argv), root=root, stdin=io.BytesIO(stdin or b""), stdout=out, stderr=err)
    return RebuildResult(code, out.getvalue(), err.getvalue())


def run_rebuild_real(root: Path, env: dict[str, str], *argv: str, stdin: str | None = None, script: Path | None = None):
    """Run the real script through uv in root."""
    import subprocess

    return subprocess.run(
        ["uv", "run", str(script or SDD_REBUILD_PY), *argv],
        cwd=root,
        env=env,
        input=(stdin or "").encode("utf-8"),
        capture_output=True,
    )


def feature_id_of(spec_path: str) -> str:
    """The feature id keep_all_progress gives specs/<name>/spec.md: the folder name."""
    return spec_path.split("/")[1]


def keep_all_progress(old_project: Path | str, old_specs: list[str], constitution: bool = True, **overrides) -> dict:
    """A progress (phase deciding, stage items) that keeps the old constitution and every old spec as it is.

    old_specs are folder names under specs/ of the old project, in the order they are rebuilt.
    """
    items = []
    target_principles = []
    if constitution:
        items.append({"id": "principles", "kind": "principle", "title": "Principles", "origin": "document",
                      "document": ".specify/memory/constitution.md", "derived": [], "decision": "keep"})
        target_principles.append({"id": "principles", "title": "Principles", "from": ["principles"], "changes": []})
    features = []
    for name in old_specs:
        items.append({"id": name, "kind": "feature", "title": name, "origin": "document",
                      "document": f"specs/{name}/spec.md", "derived": [], "decision": "keep"})
        features.append({"id": name, "title": name, "from": [name], "changes": [], "depends_on": [],
                         "existing_spec": None, "spec_dir": None, "reviewed": False})
    progress = {
        "schema": 3,
        "tool": "sdd-rebuild",
        "old_project": str(old_project),
        "language": "zh-TW",
        "phase": "deciding",
        "stage": "items",
        "scope": {"derive": False, "paths": []},
        "items": items,
        "doubts": [],
        "technical": [],
        "constitution": {"action": "create" if constitution else "none"},
        "target": {"principles": target_principles, "governance": [], "features": features},
        "generation": {"constitution": "pending" if constitution else "not-needed"},
    }
    progress.update(overrides)
    return progress


# --------------------------------------------------------- the bot: supervise.py

SUPERVISE_PY = REPO_ROOT / "orca" / "project-supervisor" / "skills" / "sdd-watch" / "scripts" / "supervise.py"
SDD_DRIVE_PY = REPO_ROOT / "claude" / "skills" / "sdd-drive" / "scripts" / "sdd_drive.py"
START_TIME = 1_600_000_000  # when the clock of a test starts
TEST_COMMAND = "git --version"  # passes on every platform and holds no path


def load_script(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def uv_folders() -> dict[str, str]:
    """uv's real cache and Python folders: with a temporary HOME it would download everything again."""
    import subprocess

    found = {}
    for variable, command in (("UV_CACHE_DIR", ["uv", "cache", "dir"]), ("UV_PYTHON_INSTALL_DIR", ["uv", "python", "dir"])):
        found[variable] = os.environ.get(variable) or subprocess.run(
            command, capture_output=True, text=True, check=True).stdout.strip()
    return found


@pytest.fixture(scope="session")
def drive_script():
    """sdd_drive.py as a module of its own: tests play the executor through it without starting uv each time."""
    return load_script(SDD_DRIVE_PY, "sdd_drive_for_the_bot")


class Interrupted(BaseException):
    """The supervisor's process ends in the middle of a command (Bot.interrupt)."""


class FakeGitHub:
    """gh: pull requests in memory, their branches and merges in the real bare repository."""

    def __init__(self, origin: Path, scratch: Path):
        self.origin = origin
        self.scratch = scratch
        self.prs: dict[int, dict] = {}
        self.method = "MERGE"  # viewerDefaultMergeMethod: MERGE, SQUASH or REBASE
        self.offline = False  # every gh command fails
        self.merges = 0
        self.conflicts: dict[int, tuple] = {}  # the commits of a pull request and of main that could not be merged
        self.refuse_updates = False  # a pull request cannot be changed
        self.updates = 0

    def tip(self, branch: str) -> str | None:
        import subprocess

        done = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=self.origin,
                              capture_output=True, text=True)
        return done.stdout.strip() or None

    def open_pr(self, branch: str, base: str = "main", title: str = "", body: str = "") -> dict:
        number = len(self.prs) + 1
        self.prs[number] = {
            "number": number, "state": "OPEN", "isDraft": False, "baseRefName": base, "headRefName": branch,
            "headRefOid": self.tip(branch), "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": "",
            "mergeCommit": None, "statusCheckRollup": [], "isCrossRepository": False, "title": title, "body": body,
            "url": f"https://github.example/demo/pull/{number}",
        }
        return self.prs[number]

    def check(self, number: int, conclusion: str | None = "SUCCESS", name: str = "test (ubuntu-latest)") -> None:
        """Add a check result to a pull request; None: it is still running."""
        self.prs[number]["statusCheckRollup"].append({
            "__typename": "CheckRun", "name": name, "workflowName": "CI",
            "status": "COMPLETED" if conclusion else "IN_PROGRESS", "conclusion": conclusion or ""})

    def merge(self, number: int, method: str) -> bool:
        """What GitHub does on a merge. The branch stays. With a conflict nothing is merged and the pull request says so."""
        import subprocess

        try:
            self._merge(number, method)
        except subprocess.CalledProcessError:
            self.prs[number]["mergeable"] = "CONFLICTING"
            self.conflicts[number] = (self.tip(self.prs[number]["headRefName"]), self.tip("main"))
            self.merges -= 1
            return False
        return True

    def _merge(self, number: int, method: str) -> None:
        pr = self.prs[number]
        self.merges += 1
        work = Path(tempfile.mkdtemp(prefix="merge", dir=self.scratch)) / "work"
        git_run(self.scratch, "clone", "--quiet", "--branch", "main", str(self.origin), str(work))
        branch = f"origin/{pr['headRefName']}"
        if method == "merge":
            git_run(work, "merge", "--quiet", "--no-ff", "-m", f"Merge pull request #{number}", branch)
        elif method == "squash":
            git_run(work, "merge", "--quiet", "--squash", branch)
            git_run(work, "commit", "--quiet", "-m", f"{pr['title']} (#{number})")
        else:
            # Another committer: GitHub rewrites the commits of a rebase merge, so they never keep their IDs.
            git_run(work, "-c", "user.name=GitHub", "cherry-pick", f"main..{branch}")
        git_run(work, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        pr.update(state="MERGED", mergeCommit={"oid": git_run(work, "rev-parse", "HEAD").strip()})

    def handle(self, args: list[str], stdin: bytes | None) -> tuple[int, str]:
        """(exit code, stdout) of gh <args>."""
        if self.offline:
            return 1, ""
        for pr in self.prs.values():
            if pr["state"] == "OPEN":
                pr["headRefOid"] = self.tip(pr["headRefName"]) or pr["headRefOid"]
                if self.conflicts.get(pr["number"]) not in (None, (pr["headRefOid"], self.tip("main"))):
                    del self.conflicts[pr["number"]]
                    pr["mergeable"] = "MERGEABLE"  # one side has moved: until the next attempt to merge
        option = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("-")}
        what = tuple(args[:2])
        if what == ("repo", "view"):
            return 0, json.dumps({"viewerDefaultMergeMethod": self.method})
        if what == ("pr", "list"):
            state = option.get("--state", "open").upper()
            found = [pr for pr in self.prs.values() if option.get("--head") in (None, pr["headRefName"])
                     and state in ("ALL", pr["state"])]
            return 0, json.dumps(found[::-1], ensure_ascii=False)
        if what == ("pr", "view"):
            pr = self.prs.get(int(args[2]))
            return (0, json.dumps(pr, ensure_ascii=False)) if pr else (1, "")
        if what == ("pr", "create"):
            if any(pr["state"] == "OPEN" and pr["headRefName"] == option["--head"] for pr in self.prs.values()):
                return 1, ""
            assert self.tip(option["--head"]), "the branch was not pushed"
            assert (option["--body-file"], stdin is None) == ("-", False)
            pr = self.open_pr(option["--head"], option["--base"], option["--title"], stdin.decode("utf-8"))
            return 0, pr["url"] + "\n"
        if args[0] == "api" and option.get("--method") == "PATCH":
            if self.refuse_updates:
                return 1, ""
            self.updates += 1
            path = next(a for a in args if a.startswith("repos/"))
            self.prs[int(path.rsplit("/", 1)[1])].update(json.loads(stdin.decode("utf-8")))
            return 0, "{}"
        if what == ("pr", "merge"):
            number = int(args[2])
            pr = self.prs[number]
            method = next(a[2:] for a in args if a in ("--merge", "--squash", "--rebase"))
            if pr["state"] != "OPEN" or option["--match-head-commit"] != pr["headRefOid"]:
                return 1, ""
            return (0, "") if self.merge(number, method) else (1, "")
        raise AssertionError(f"unexpected gh command: {args}")


class BotResult:
    def __init__(self, code: int, stdout: bytes):
        self.code = code
        self.raw = stdout
        self.out = json.loads(stdout.decode("utf-8"))  # exactly one JSON document


class Bot:
    """supervise.py with a project: git and uv are real; gh, orca and the clock are not.

    source      the maintainer's project, on the branch main (commit there with commit_source)
    origin      the bare repository both the maintainer and the bot use
    workspace   where the bot's clone belongs, <source>-bot
    github      the FakeGitHub behind gh
    agents      {session: state} that `orca agent list` prints; None: the command does not exist
    calls       every command the script started, as (args, cwd)
    """

    def __init__(self, tmp_path: Path, module, drive, monkeypatch, specs: dict[str, str]):
        self.tmp, self.module, self.drive_module = tmp_path, module, drive
        self.time: float = START_TIME
        self.agents: dict[str, str] | None = {}
        self.calls: list[tuple[list[str], str]] = []
        self._interrupt = None
        self.quick = False  # sdd_drive.py runs in this process instead of through uv
        self.records = tmp_path / "bot" / "records"
        self.source = tmp_path / "我的 專案"
        self.workspace = tmp_path / "我的 專案-bot"
        self.origin = tmp_path / "origin.git"
        self._make_project(specs)
        self.github = FakeGitHub(self.origin, tmp_path)
        self._run = module.run
        monkeypatch.setattr(module, "run", self._fake_run)
        monkeypatch.setattr(module, "now", lambda: self.time)
        monkeypatch.setattr(module, "RECORDS", self.records)

    def _make_project(self, specs: dict[str, str]) -> None:
        shutil.copytree(REPO_ROOT / ".specify" / "templates", self.source / ".specify" / "templates")
        files = {".specify/memory/constitution.md": "# Constitution\n\nTests run with pytest.\n",
                 ".gitignore": ".specify/feature.json\n", "app.txt": "app\n"}
        for folder in (".claude/skills", ".agents/skills"):
            for skill in ("speckit-plan", "speckit-tasks", "speckit-implement", "speckit-converge"):
                files[f"{folder}/{skill}/SKILL.md"] = f"---\nname: {skill}\n---\n{skill}\n"
        write_tree(self.source, files)
        for name, state in specs.items():
            write_tree(self.source, self.spec_files(name, state))
        git_run(self.source, "init", "--quiet", "--initial-branch=main")
        git_commit_all(self.source, "initial")
        git_run(self.tmp, "init", "--quiet", "--bare", "--initial-branch=main", str(self.origin))
        git_run(self.source, "remote", "add", "origin", str(self.origin))
        git_run(self.source, "push", "--quiet", "origin", "main")

    @staticmethod
    def spec_files(name: str, state: str) -> dict[str, str]:
        """The files of specs/<name>: "spec" only the spec; "tasks" also a plan and two open tasks; "done" both checked."""
        folder = f"specs/{name}"
        files = {f"{folder}/spec.md": f"# Feature Specification: {name} 功能\n\n- **FR-001**: requirement\n"}
        if state != "spec":
            mark = "x" if state == "done" else " "
            files[f"{folder}/plan.md"] = f"# Implementation Plan: {name}\n\n**Testing**: `{TEST_COMMAND}`\n"
            files[f"{folder}/tasks.md"] = f"# Tasks: {name}\n\n- [{mark}] T001 Do one\n- [{mark}] T002 Do two\n"
        return files

    def _fake_run(self, args, cwd, **options):
        import subprocess

        args = [str(a) for a in args]
        self.calls.append((args, str(cwd)))
        match, after = self._interrupt or (None, False)
        hit = match is not None and match(args)
        if hit:
            self._interrupt = None
            if not after:
                raise Interrupted
        if args[0] == "gh":
            code, out = self.github.handle(args[1:], options.get("stdin"))
            done = subprocess.CompletedProcess(args, code, out.encode("utf-8"), b"")
        elif args[0] == "orca":
            assert args[1:3] == ["agent", "list"], args
            if self.agents is None:
                raise FileNotFoundError("orca")
            agents = [{"orcaSessionId": session, "state": state} for session, state in self.agents.items()]
            done = subprocess.CompletedProcess(
                args, 0, json.dumps({"ok": True, "result": {"agents": agents}}).encode("utf-8"), b"")
        elif args[0] == "uv" and self.quick:
            import io

            assert args[-1] == "status", args
            out = io.BytesIO()
            code = self.drive_module.main(["status"], root=Path(cwd), stdout=out, stderr=io.BytesIO())
            done = subprocess.CompletedProcess(args, code, out.getvalue(), b"")
        else:
            done = self._run(args, cwd, **options)
        if hit:
            raise Interrupted
        return done

    def interrupt(self, *words: str, after: bool = False) -> None:
        """End the process at the next command whose arguments contain all words: before it runs, or right after."""
        self._interrupt = (lambda args: all(any(word in arg for arg in args) for word in words), after)

    # the command line

    def run(self, *args, project: Path | None = None) -> BotResult:
        import io

        out = io.BytesIO()
        code = self.module.main([str(args[0]), "--project", str(project or self.source), *map(str, args[1:])], stdout=out)
        return BotResult(code, out.getvalue())

    def ok(self, *args, **options) -> dict:
        """Run a command that must succeed; its output."""
        result = self.run(*args, **options)
        assert result.code == 0 and "error" not in result.out, result.out
        return result.out

    def refused(self, reason: str, *args, **options) -> dict:
        """Run a command that must be refused with this reason; its output."""
        result = self.run(*args, **options)
        assert result.code != 0 and result.out.get("error") and result.out["reason"] == reason, result.out
        return result.out

    # records

    def record_file(self) -> Path:
        """The only record."""
        (path,) = self.records.glob("*.jsonl")
        return path

    def events(self, kind: str | None = None) -> list[dict]:
        lines = self.record_file().read_text(encoding="utf-8").splitlines()
        return [e for e in map(json.loads, lines) if kind in (None, e["type"])]

    def ask(self, kind: str = "decision", spec: str | None = "001-alpha", background: str = "要用哪一種做法？",
            scope: str = "technical", stage: str | None = None) -> int:
        """Register a question with the options 甲 and 乙, recommending 乙; its event ID."""
        about = [*(["--spec", spec] if spec else []), *(["--stage", stage] if stage else [])]
        return self.ok("ask", "--kind", kind, *about, "--background", background, "--option", "甲", "--option", "乙",
                       "--recommended", "2", "--scope", scope)["event"]["id"]

    def answered(self, kind: str, spec: str | None = "001-alpha", text: str = "可以") -> int:
        """A question of this kind that the maintainer has answered; its event ID."""
        question = self.ask(kind, spec, background=f"{kind} 要怎麼處理？")
        self.ok("answer", "--question", question, "--text", text)
        return question

    def confirm_args(self, condition: str, question: int, target: str = "001-alpha", text: str = "可以") -> list:
        about = ["--docs"] if target == "docs" else ["--spec", target]
        return ["confirm", *about, "--condition", condition, "--question", question, "--text", text]

    def confirm(self, condition: str, target: str = "001-alpha", text: str = "可以") -> dict:
        """The maintainer is asked about a condition of the gate and agrees; the event."""
        kind = {"protected": "protected-or-diverged", "secrets": "protected-or-diverged",
                "pushed": "protected-or-diverged", "spec-version": "spec-change"}.get(condition, "merge-confirmation")
        question = self.answered(kind, None if target == "docs" else target, text)
        return self.ok(*self.confirm_args(condition, question, target, text))["event"]

    # the projects

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return git_run(cwd or self.workspace, *args).strip()

    def commit_source(self, files: dict[str, str | bytes], push: bool = False) -> str:
        """The maintainer commits files in their own folder; push also sends their branch main to origin."""
        write_tree(self.source, files)
        git_commit_all(self.source, "maintainer")
        if push:
            git_run(self.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        return self.git("rev-parse", "HEAD", cwd=self.source)

    def drive(self, *args: str) -> dict:
        """sdd_drive.py <args> in the clone."""
        import io

        out = io.BytesIO()
        code = self.drive_module.main(list(args), root=self.workspace, stdout=out, stderr=io.BytesIO())
        result = json.loads(out.getvalue().decode("utf-8"))
        assert code == 0, result
        return result

    def start(self, spec: str, phase: str = "implement") -> int:
        """Register a step in the clone; its ID."""
        return self.drive("start", "--spec", spec, "--phase", phase, "--agent", "claude")["id"]

    def finish(self, step: int, *more: str) -> dict:
        return self.drive("finish", "--id", str(step), "--status", "completed", "--summary", "Done.", *more)

    def complete(self, spec: str, files: dict[str, str | bytes] | None = None) -> str:
        """Take a spec with open tasks through implement, test and check; the commit of its branch afterwards."""
        step = self.start(spec)
        tasks = self.workspace / "specs" / spec / "tasks.md"
        tasks.write_bytes(tasks.read_bytes().replace(b"- [ ]", b"- [x]"))
        write_tree(self.workspace, files if files is not None else {f"src/{spec}.txt": f"{spec}\n"})
        git_commit_all(self.workspace, f"implement {spec}")
        assert self.finish(step)["outcome"] == "succeeded"
        assert self.drive("test", "--spec", spec, "--agent", "claude")["passed"]
        assert self.finish(self.start(spec, "check"), "--convergence", "converged")["outcome"] == "succeeded"
        return self.git("rev-parse", "HEAD")

    def judge_all(self, target: str) -> None:
        """Every judgement of the gate passes. target: a spec, or "docs"."""
        about = ["--docs"] if target == "docs" else ["--spec", target]
        for item in ("platforms",) if target == "docs" else ("platforms", "leftovers", "acceptance", "risk"):
            self.ok("judge", *about, "--item", item, "--value", "low" if item == "risk" else "pass", "--why", "看過差異")

    def deliver_ready(self, spec: str = "001-alpha") -> int:
        """Hand over, complete a spec and deliver it with passing CI and judgements; the number of its PR."""
        self.ok("handover")
        self.complete(spec)
        number = self.ok("deliver", "--spec", spec)["pr"]
        self.github.check(number)
        self.judge_all(spec)
        return number

    def conditions(self, target: str = "001-alpha") -> dict[str, str]:
        """The result of every condition of the gate by name."""
        about = ["--docs"] if target == "docs" else ["--spec", target]
        return {c["name"]: c["result"] for c in self.ok("gate", *about)["conditions"]}


@pytest.fixture
def make_bot(tmp_path, monkeypatch, uv_folders, drive_script):
    """Factory: a Bot whose project has these specs on main, {name: "spec", "tasks" or "done"}. One per test."""
    home = tmp_path / "bot-home"
    shutil.copytree(REPO_ROOT / "claude" / "skills" / "sdd-drive", home / ".claude" / "skills" / "sdd-drive",
                    ignore=shutil.ignore_patterns("__pycache__"))
    write_tree(home, {"gitconfig": "[user]\n\tname = test\n\temail = test@example.invalid\n[core]\n\tautocrlf = false\n"})
    for name, value in {"HOME": str(home), "USERPROFILE": str(home), "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_GLOBAL": str(home / "gitconfig"), **uv_folders}.items():
        monkeypatch.setenv(name, value)
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(variable, raising=False)

    def factory(specs: dict[str, str] | None = None) -> Bot:
        module = load_script(SUPERVISE_PY, "supervise_under_test")
        return Bot(tmp_path, module, drive_script, monkeypatch, {"001-alpha": "tasks"} if specs is None else specs)

    return factory


@pytest.fixture
def bot(make_bot):
    """A Bot whose project has the spec 001-alpha with two open tasks on main; not handed over yet."""
    return make_bot()
