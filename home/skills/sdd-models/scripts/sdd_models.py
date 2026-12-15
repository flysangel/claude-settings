# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Test the models of other tools and keep the list that sdd-drive may use on this machine.

Usage:
    uv run sdd_models.py check                                the settings, this project, the tools and their models
    uv run sdd_models.py apply --model <tool>/<model> ...     test the models in order and save those that pass
    uv run sdd_models.py exclude [--project <path>]           mark a project as Claude only
    uv run sdd_models.py include [--project <path>]           remove that mark
    uv run sdd_models.py reset                                back up and rebuild invalid settings

Run it from the project. Output is one JSON object on stdout. Nothing runs when this file is imported.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_STATE = 3

TEST_SECONDS = 300
LIST_SECONDS = 60
GIT_SECONDS = 60
SHARING_SECONDS = 5.0
MAX_MODELS = 10

TOOL = "sdd-models"
SCHEMA = 1
CONFIG_NAME = "sdd-models.json"
CONFIG_KEYS = ("tool", "schema", "updated_at", "models", "excluded")
MODEL_KEYS = ("tool", "model", "tested_at")
EXCLUDED_KEYS = ("path", "root_commit", "added_at")
SELECTABLE = ("agy", "copilot")

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
TIME_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

SECRET_TEXT = "(not shown: looks like a secret)"
WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000
# These would make git answer for another repository than the one the folder belongs to.
GIT_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES", "GIT_SHALLOW_FILE")

USAGE = (
    "usage: sdd_models.py check | apply --model <tool>/<model> ... | exclude [--project <path>] | "
    "include [--project <path>] | reset"
)
MESSAGES = {
    "dependency": "sdd-models needs the sdd-grill skill installed next to it",
    "conflict": "the settings path holds something sdd-models did not create; nothing was written",
    "invalid": "the settings file is not valid; reset backs it up and rebuilds it",
    "project-unknown": "could not tell which project this is because git is missing or failed; nothing was changed",
    "os-error": "could not read or write: {}",
}


class Usage(Exception):
    pass


class Failure(Exception):
    """An expected failure: reason, message and exit code, plus fields for the output."""

    def __init__(self, reason: str, *args, **fields):
        super().__init__(MESSAGES[reason].format(*args))
        self.reason = reason
        self.code = EXIT_STATE if reason in ("conflict", "invalid", "dependency") else EXIT_FAILED
        self.fields = fields


class ProjectUnknown(Exception):
    """The project could not be identified. Callers MUST NOT treat this as "not excluded"."""


# ------------------------------------------------------------------ neighbour

_cache: dict[str, object] = {}


def neighbour_path() -> Path:
    return Path(os.path.abspath(__file__)).parents[2] / "sdd-grill" / "scripts" / "sdd_grill.py"


def grill():
    """sdd-grill's script, loaded on first use: the secret patterns and atomic_write are its own."""
    if "grill" not in _cache:
        path = neighbour_path()
        if not path.is_file():
            raise Failure("dependency")
        spec = importlib.util.spec_from_file_location("_sdd_models_sdd_grill", path)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception:
            raise Failure("dependency") from None
        _cache["grill"] = module
    return _cache["grill"]


def secret(text: str) -> bool:
    return grill().looks_like_secret(text)


# --------------------------------------------------------------------- output


def clean(value):
    """value with every string that looks like a secret replaced."""
    if isinstance(value, str):
        return SECRET_TEXT if secret(value) else value
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item) for item in value]
    return value


def dumps(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "replace")


class Io:
    """What a command works with: the folders, the tools, the time limits and the output."""

    def __init__(self, home: Path, cwd: Path, tools: dict, test_seconds: float, list_seconds: float, stdout, stderr):
        self.home = home
        self.cwd = cwd
        self.tools = tools
        self.test_seconds = test_seconds
        self.list_seconds = list_seconds
        self.stdout = stdout
        self.stderr = stderr

    def emit(self, data: dict, code: int = EXIT_OK) -> int:
        # Without sdd-grill there are no patterns to check against; that message is fixed text.
        if data.get("reason") != "dependency":
            data = clean(data)
        self.stdout.write(dumps(data))
        if "error" in data:
            self.stderr.write((data["error"] + "\n").encode("utf-8", "replace"))
        return code


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------- settings


def config_path(home: Path) -> Path:
    return Path(home) / ".claude" / CONFIG_NAME


def is_time(value) -> bool:
    if not isinstance(value, str) or not TIME_FORM.fullmatch(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def has_keys(value, keys: tuple[str, ...]) -> bool:
    return isinstance(value, dict) and set(value) == set(keys)


def model_name_ok(name) -> bool:
    return isinstance(name, str) and MODEL_NAME.fullmatch(name) is not None and not secret(name)


def model_ok(item) -> bool:
    return (has_keys(item, MODEL_KEYS) and item["tool"] in SELECTABLE and model_name_ok(item["model"])
            and is_time(item["tested_at"]))


def exclusion_ok(item) -> bool:
    if not has_keys(item, EXCLUDED_KEYS) or not is_time(item["added_at"]):
        return False
    commit = item["root_commit"]
    if commit is not None and not (isinstance(commit, str) and COMMIT.fullmatch(commit)):
        return False
    path = item["path"]
    return isinstance(path, str) and "\0" not in path and encodable(path) and os.path.isabs(path)


def encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def unique(values: list) -> bool:
    return len(set(values)) == len(values)


def config_ok(data: dict) -> bool:
    if not has_keys(data, CONFIG_KEYS) or type(data["schema"]) is not int or data["schema"] != SCHEMA:
        return False
    models, excluded = data["models"], data["excluded"]
    return (
        is_time(data["updated_at"])
        and isinstance(models, list) and len(models) <= MAX_MODELS and all(map(model_ok, models))
        and unique([(item["tool"], item["model"]) for item in models])
        and isinstance(excluded, list) and all(map(exclusion_ok, excluded))
        and unique([os.path.normcase(item["path"]) for item in excluded])
    )


def read_settings(home: Path) -> tuple[str, dict | None]:
    """The state, with the content when it is valid or invalid. Raises OSError when it cannot be read."""
    path = config_path(home)
    if not os.path.lexists(path):
        return "absent", None
    if path.is_symlink() or not path.is_file():
        return "conflict", None
    try:
        data = json.loads(shared(path.read_bytes).decode("utf-8"))
    except (ValueError, RecursionError):
        return "conflict", None
    if not isinstance(data, dict) or data.get("tool") != TOOL:
        return "conflict", None
    return ("valid" if config_ok(data) else "invalid"), data


def load_config(home: Path) -> tuple[str, dict | None]:
    """("absent" | "valid" | "invalid" | "conflict", the settings only when valid). Also used by sdd-drive."""
    state, data = read_settings(home)
    return state, data if state == "valid" else None


def writable_config(home: Path) -> dict:
    """The current settings, or empty ones when there is no file; conflict and invalid are failures."""
    state, config = load_config(home)
    if state in ("conflict", "invalid"):
        raise Failure(state)
    return config or {"models": [], "excluded": []}


def shared(action):
    """Run a file action; on Windows retry briefly while another process has the file open."""
    deadline = time.monotonic() + SHARING_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if not WINDOWS or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def write_config(home: Path, models: list, excluded: list) -> None:
    path = config_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"tool": TOOL, "schema": SCHEMA, "updated_at": utc_now(), "models": models, "excluded": excluded}
    shared(lambda: grill().atomic_write(path, dumps(data)))


# -------------------------------------------------------------------- project


def git(cwd: str, *args: str) -> tuple[int, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() not in GIT_VARIABLES}
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=GIT_SECONDS, creationflags=NO_WINDOW if WINDOWS else 0)
    except (OSError, subprocess.TimeoutExpired):
        raise ProjectUnknown("git could not be run") from None
    return done.returncode, done.stdout.decode("utf-8", "surrogateescape").rstrip("\r\n")


def git_ok(cwd: str, *args: str) -> str:
    code, out = git(cwd, *args)
    if code != 0:
        raise ProjectUnknown("git failed")
    return out


def root_commit(cwd: str) -> str | None:
    """The root commit of the main line; None without commits and in a shallow clone, where it is not the real one."""
    code, _ = git(cwd, "rev-parse", "--verify", "--quiet", "HEAD")
    if code == 1:
        return None
    if code != 0:
        raise ProjectUnknown("git failed")
    if git_ok(cwd, "rev-parse", "--is-shallow-repository") != "false":
        return None
    commit = git_ok(cwd, "rev-list", "--first-parent", "--max-parents=0", "HEAD")
    if not COMMIT.fullmatch(commit):
        raise ProjectUnknown("git gave no root commit")
    return commit


def project_identity(root: Path) -> dict:
    """{"cwd", "path", "root_commit"} of the project root belongs to; raises ProjectUnknown when git cannot tell."""
    cwd = os.path.realpath(root)
    path, commit = cwd, None
    if os.path.isdir(cwd) and any(os.path.lexists(folder / ".git") for folder in (Path(cwd), *Path(cwd).parents)):
        common = git_ok(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if not os.path.isabs(common) or not os.path.isdir(common):
            raise ProjectUnknown("git gave no usable folder")
        path = os.path.realpath(common)
        if os.path.basename(path) == ".git":
            path = os.path.dirname(path)
        commit = root_commit(cwd)
    if not encodable(cwd + path):
        raise ProjectUnknown("the path cannot be recorded")
    return {"cwd": cwd, "path": path, "root_commit": commit}


def within(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def same_history(item: dict, identity: dict) -> bool:
    return item["root_commit"] is not None and item["root_commit"] == identity["root_commit"]


def match_exclusion(config: dict, identity: dict) -> dict | None:
    for item in config["excluded"]:
        if (within(identity["cwd"], item["path"]) or within(identity["path"], item["path"])
                or same_history(item, identity)):
            return item
    return None


def find_exclusion(config: dict, root: Path) -> dict | None:
    """The entry that makes the project of root Claude only, or None. Also used by sdd-drive.

    Raises ProjectUnknown when the project cannot be identified; callers MUST NOT treat that as "not excluded".
    """
    return match_exclusion(config, project_identity(root))


# ------------------------------------------------------------------- commands


def command_check(io: Io, options: argparse.Namespace) -> int:
    state, config = load_config(io.home)
    shown = config or {"updated_at": None, "models": [], "excluded": []}
    return io.emit({
        "config": {"state": state, "path": str(config_path(io.home)),
                   **{key: shown[key] for key in ("updated_at", "models", "excluded")}},
    })


# ----------------------------------------------------------------------- main


class Parser(argparse.ArgumentParser):
    """argparse, but a mistake raises Usage instead of printing and exiting."""

    def error(self, message):
        raise Usage(message)


def build_parser() -> Parser:
    parser = Parser(prog="sdd_models.py", add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    commands.add_parser("check", add_help=False, allow_abbrev=False)
    apply = commands.add_parser("apply", add_help=False, allow_abbrev=False)
    apply.add_argument("--model", action="append", required=True)
    for name in ("exclude", "include"):
        commands.add_parser(name, add_help=False, allow_abbrev=False).add_argument("--project")
    commands.add_parser("reset", add_help=False, allow_abbrev=False)
    return parser


HANDLERS = {"check": command_check}


def main(argv: list[str] | None = None, home: Path | None = None, cwd: Path | None = None,
         tools: dict[str, list[str] | None] | None = None, test_seconds: float = TEST_SECONDS,
         list_seconds: float = LIST_SECONDS, stdout=None, stderr=None) -> int:
    """The keyword arguments replace the real home, folder, tools and time limits in tests."""
    io = Io(Path(home) if home is not None else Path.home(), Path(cwd if cwd is not None else "."),
            tools or {}, test_seconds, list_seconds,
            stdout if stdout is not None else sys.stdout.buffer,
            stderr if stderr is not None else sys.stderr.buffer)
    try:
        grill()
        options = build_parser().parse_args(sys.argv[1:] if argv is None else list(argv))
        return HANDLERS[options.command](io, options)
    except Usage as error:
        return io.emit({"error": f"{error}; {USAGE}", "reason": "usage"}, EXIT_FAILED)
    except Failure as error:
        return io.emit({**error.fields, "error": str(error), "reason": error.reason}, error.code)
    except ProjectUnknown:
        return io.emit({"error": MESSAGES["project-unknown"], "reason": "project-unknown"}, EXIT_FAILED)
    except OSError as error:
        text = MESSAGES["os-error"].format(error.strerror or error)
        return io.emit({"error": text, "reason": "os-error"}, EXIT_FAILED)


if __name__ == "__main__":
    sys.exit(main())
