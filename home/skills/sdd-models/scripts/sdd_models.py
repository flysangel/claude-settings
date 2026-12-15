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
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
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
ALL_TOOLS = (*SELECTABLE, "claude")  # claude is only listed: it is always sdd-drive's last resort

# Short and free of characters cmd.exe changes (copilot is a .cmd on Windows); the work itself is in TASK.md.
PROMPT = "Read TASK.md in the current directory and do exactly what it says."
LIST_ARGS = {"agy": ("models",), "copilot": ("help", "config")}

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
TIME_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

COPILOT_SETTING = re.compile(r"\s*`[^`]+`:")
COPILOT_VALUE = re.compile(r'\s*- "([^"]+)"\s*')
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.DOTALL)
TAIL_BYTES = 65536
TAIL_LINES = 5
TAIL_CHARS = 500

NOTE_BEFORE = "sdd-models test note\nstatus: pending\nowner: nobody\n"
NOTE_AFTER = NOTE_BEFORE.replace("pending", "done")
TASK = """# Task

Work only in the folder that contains this file.

1. Edit note.txt: change the line `status: pending` to `status: done`. Change nothing else in it.
2. After that edit, run this command in this folder: `uv run --no-project proof.py`
   It creates proof.txt. Do not write proof.txt yourself and do not change proof.py.

Then stop.
"""
PROOF = """import hashlib
from pathlib import Path

here = Path(__file__).resolve().parent
note = (here / "note.txt").read_bytes().decode("utf-8").replace("\\r\\n", "\\n").rstrip("\\n")
(here / "proof.txt").write_bytes(hashlib.sha256(("{nonce}" + note).encode("utf-8")).hexdigest().encode("ascii"))
"""

SECRET_LINE = "(line not shown: looks like a secret)"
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
    "all-failed": "no model passed; the settings were not changed",
    "still-excluded": "the project is still excluded by the entry in excluded_by, which covers more than this project",
    "nothing-to-reset": "the settings are not invalid, so there is nothing to reset",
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


# ---------------------------------------------------------------------- tools


def find_tools() -> dict[str, list[str] | None]:
    """The command of every tool, None when it is not on PATH.

    A relative result is not used: on Windows the search starts in the current folder, which is the project.
    """
    found = {name: shutil.which(name) for name in ALL_TOOLS}
    return {name: [path] if path and os.path.isabs(path) else None for name, path in found.items()}


def kill_tree(process: subprocess.Popen) -> None:
    """End process and everything it started."""
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        process.kill()
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_tool(args: list[str], cwd: Path, output: Path, seconds: float) -> int | None:
    """Run a tool with its output in a file; its exit code, or None after the time limit. OSError: not started.

    A file, not a pipe: a process the tool leaves behind cannot keep this script waiting.
    """
    options = {"creationflags": NO_WINDOW} if WINDOWS else {"start_new_session": True}
    with open(output, "wb") as handle:
        process = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                   **options)
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        return None
    except BaseException:
        kill_tree(process)
        raise


def parse_models(tool: str, text: str) -> list[dict]:
    """[{"id", "name"}] from `agy models` or `copilot help config`, without names that could not be chosen."""
    pairs = []
    if tool == "agy":
        pairs = [line.split("\t", 1) for line in text.splitlines() if "\t" in line]
    else:
        inside = False
        for line in text.splitlines():
            if COPILOT_SETTING.match(line):
                inside = line.strip().startswith("`model`:")
            elif inside and (match := COPILOT_VALUE.fullmatch(line)):
                pairs.append([match.group(1), match.group(1)])
    models = {}
    for name, shown in pairs:
        if model_name_ok(name.strip()):
            models.setdefault(name.strip(), shown.strip())
    return [{"id": name, "name": shown} for name, shown in models.items()]


def list_models(tool: str, command: list[str], seconds: float) -> tuple[list[dict], str | None]:
    """(models, None), or ([], why the list is missing). Calls no model."""
    with tempfile.TemporaryDirectory(prefix="sdd-models-", ignore_cleanup_errors=True) as folder:
        output = Path(folder) / "output.txt"
        try:
            code = run_tool([*command, *LIST_ARGS[tool]], Path(folder), output, seconds)
        except OSError:
            return [], f"{tool} could not be started"
        text = ANSI.sub("", output.read_bytes().decode("utf-8", "replace"))
    if code is None:
        return [], f"{tool} did not list its models in time"
    if code != 0:
        return [], f"{tool} could not list its models; it may not be signed in, or there is no network"
    models = parse_models(tool, text)
    return models, None if models else f"no models were found in the output of {tool}"


def tool_row(io: Io, name: str) -> dict:
    command = io.tools.get(name)
    models, error = [], None
    if command and name in SELECTABLE:
        models, error = list_models(name, command, io.list_seconds)
    return {"name": name, "found": bool(command), "selectable": name in SELECTABLE, "models": models,
            "models_error": error}


# ----------------------------------------------------------------- model test


def model_args(tool: str, command: list[str], model: str, folder: Path, prompt: str = PROMPT) -> list[str]:
    """The command that lets the model do the test task in folder; sdd-drive passes its own prompt."""
    if tool == "agy":
        return [*command, "--model", model, "--add-dir", str(folder), "--dangerously-skip-permissions",
                "--print", prompt]
    return [*command, "--model", model, "--allow-all-tools", "--no-ask-user", "--no-custom-instructions",
            "--disable-builtin-mcps", "--no-auto-update", "--no-color", "--silent", "--prompt", prompt]


def output_tail(path: Path) -> str:
    """The last lines of a tool's output, without secrets, colours and control characters."""
    with open(path, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - TAIL_BYTES))
        data = handle.read()
    if size > TAIL_BYTES:
        data = data.partition(b"\n")[2]  # a line cut in the middle could hide a secret
    text = ANSI.sub("", data.decode("utf-8", "replace")).replace("\r\n", "\n").replace("\r", "\n")
    text = PRIVATE_KEY.sub(SECRET_LINE, text)
    text = "".join(char for char in text if char == "\n" or char == "\t" or char.isprintable())
    lines = [line.rstrip() for line in text.split("\n") if line.strip()]
    return "\n".join(SECRET_LINE if secret(line) else line for line in lines[-TAIL_LINES:])[-TAIL_CHARS:]


def same_text(path: Path, expected: str) -> bool:
    """Whether path holds expected, ignoring the kind of line endings and those at the end of the file."""
    try:
        if path.is_symlink() or path.stat().st_size > 10 * len(expected) + 1000:
            return False
        text = path.read_bytes().decode("utf-8")
    except (OSError, ValueError):
        return False
    return text.replace("\r\n", "\n").rstrip("\n") == expected.rstrip("\n")


def judge(work: Path, nonce: str) -> str | None:
    """None when the files prove the work was done, whatever the model said; otherwise the failure code."""
    if not same_text(work / "note.txt", NOTE_AFTER):
        return "file-not-edited"
    expected = hashlib.sha256((nonce + NOTE_AFTER.rstrip("\n")).encode("utf-8")).hexdigest()
    if not same_text(work / "proof.py", PROOF.format(nonce=nonce)) or not same_text(work / "proof.txt", expected):
        return "command-not-run"
    return None


def try_model(tool: str, command: list[str], model: str, seconds: float) -> tuple[str | None, str | None]:
    """Let the model do the small task in a new temporary folder: (failure code or None, output tail or None)."""
    with tempfile.TemporaryDirectory(prefix="sdd-models-", ignore_cleanup_errors=True) as name:
        folder = Path(os.path.realpath(name))
        work, output, nonce = folder / "work", folder / "output.txt", secrets.token_hex(16)
        work.mkdir()
        for file, text in (("TASK.md", TASK), ("note.txt", NOTE_BEFORE), ("proof.py", PROOF.format(nonce=nonce))):
            (work / file).write_bytes(text.encode("utf-8"))
        try:
            code = run_tool(model_args(tool, command, model, work), work, output, seconds)
        except OSError:
            return "launch-failed", None
        failure = "timeout" if code is None else "exit-code" if code != 0 else judge(work, nonce)
        return failure, output_tail(output) if failure else None


def run_tests(io: Io, chosen: list[tuple[str, str]], results: list[dict], passed: list[dict]) -> None:
    """Test the chosen models in order; results and passed are filled as it goes."""
    lists: dict[str, tuple[list[dict], str | None]] = {}
    for tool, model in chosen:
        started = time.monotonic()
        command, tail = io.tools.get(tool), None
        if not command:
            code = "tool-missing"
        else:
            if tool not in lists:
                lists[tool] = list_models(tool, command, io.list_seconds)
            models, error = lists[tool]
            # A tool may silently use its default model for a name it does not know, so the list decides first.
            # copilot's list is read from its help text; without one its models are tested all the same.
            if error and tool == "agy":
                code = "list-failed"
            elif not error and model not in [item["id"] for item in models]:
                code = "unknown-model"
            else:
                code, tail = try_model(tool, command, model, io.test_seconds)
        results.append({"tool": tool, "model": model, "passed": code is None, "code": code, "output_tail": tail,
                        "seconds": int(time.monotonic() - started)})
        if code is None:
            passed.append({"tool": tool, "model": model, "tested_at": utc_now()})


# ------------------------------------------------------------------- commands


def project_row(state: str, config: dict | None, identity: dict | None) -> dict:
    """The project as shown to the maintainer; excluded is None (not False) when it cannot be told."""
    known = identity is not None
    row = {"state": "known" if known else "unknown", "path": identity["path"] if known else None,
           "excluded": None, "excluded_by": None}
    if known and state in ("absent", "valid"):
        row["excluded_by"] = match_exclusion(config, identity) if config else None
        row["excluded"] = row["excluded_by"] is not None
    return row


def command_check(io: Io, options: argparse.Namespace) -> int:
    state, config = load_config(io.home)
    try:
        identity = project_identity(io.cwd)
    except ProjectUnknown:
        identity = None
    shown = config or {"updated_at": None, "models": [], "excluded": []}
    with ThreadPoolExecutor() as pool:
        tools = list(pool.map(lambda name: tool_row(io, name), ALL_TOOLS))
    return io.emit({
        "config": {"state": state, "path": str(config_path(io.home)),
                   **{key: shown[key] for key in ("updated_at", "models", "excluded")}},
        "project": project_row(state, config, identity),
        "tools": tools,
        "selectable_found": sum(row["found"] and row["selectable"] for row in tools),
    })


def parse_chosen(values: list[str]) -> list[tuple[str, str]]:
    chosen = []
    for number, value in enumerate(values, 1):
        tool, _, model = value.partition("/")
        if tool not in SELECTABLE:
            raise Usage(f"model {number}: the tool must be one of {', '.join(SELECTABLE)}")
        if not model_name_ok(model):
            raise Usage(f"model {number}: the model name has characters that are not allowed")
        chosen.append((tool, model))
    if len(chosen) > MAX_MODELS:
        raise Usage(f"at most {MAX_MODELS} models")
    if not unique(chosen):
        raise Usage("the same model was given twice")
    return chosen


def command_apply(io: Io, options: argparse.Namespace) -> int:
    chosen = parse_chosen(options.model)
    writable_config(io.home)
    results: list[dict] = []
    passed: list[dict] = []
    saved: list[dict] = []
    try:
        run_tests(io, chosen, results, passed)
        # Read again: the tests take minutes and another session may have changed the exclusions.
        config = writable_config(io.home)
        saved = config["models"]
        if not passed:
            raise Failure("all-failed")
        write_config(io.home, passed, config["excluded"])
    except Failure as error:
        error.fields.update(results=results, written=False, models=saved)
        raise
    except OSError as error:
        raise Failure("os-error", error.strerror or error, results=results, written=False, models=saved) from None
    return io.emit({"results": results, "written": True, "models": passed})


def chosen_folder(io: Io, options: argparse.Namespace) -> Path:
    if options.project == "":
        raise Usage("--project needs a path")
    return io.cwd / (options.project or "")


def command_exclude(io: Io, options: argparse.Namespace) -> int:
    folder = chosen_folder(io, options)
    if not folder.is_dir():
        raise Usage("--project must be an existing folder")
    config = writable_config(io.home)
    identity = project_identity(folder)
    recorded = {os.path.normcase(item["path"]) for item in config["excluded"]}
    changed = os.path.normcase(identity["path"]) not in recorded
    if changed:
        entry = {"path": identity["path"], "root_commit": identity["root_commit"], "added_at": utc_now()}
        config["excluded"].append(entry)
        write_config(io.home, config["models"], config["excluded"])
    return io.emit({"project": project_row("valid", config, identity), "changed": changed})


def command_include(io: Io, options: argparse.Namespace) -> int:
    folder = chosen_folder(io, options)
    config = writable_config(io.home)
    if folder.is_dir():
        identity = project_identity(folder)
    else:  # the folder is gone; its old entry can still be removed by path
        path = os.path.realpath(folder)
        identity = {"cwd": path, "path": path, "root_commit": None}
    own = {os.path.normcase(path) for path in (identity["path"], identity["cwd"], os.path.abspath(folder))}
    kept = [item for item in config["excluded"]
            if os.path.normcase(item["path"]) not in own and not same_history(item, identity)]
    changed = len(kept) != len(config["excluded"])
    if changed:
        config["excluded"] = kept
        write_config(io.home, config["models"], kept)
    output = {"project": project_row("valid", config, identity), "changed": changed}
    if output["project"]["excluded"]:
        raise Failure("still-excluded", **output)
    return io.emit(output)


def back_up(path: Path) -> Path:
    """Copy path to a new file next to it; never over an existing one."""
    data = shared(path.read_bytes)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    number = 1
    while True:
        target = path.with_name(f"{path.name}.{stamp}{'' if number == 1 else f'-{number}'}.bak")
        try:
            with open(target, "xb") as handle:
                handle.write(data)
            return target
        except FileExistsError:
            number += 1


def command_reset(io: Io, options: argparse.Namespace) -> int:
    state, data = read_settings(io.home)
    if state == "conflict":
        raise Failure("conflict")
    if state != "invalid":
        raise Failure("nothing-to-reset")
    listed = data.get("excluded")
    kept: list[dict] = []
    seen = set()
    for item in listed if isinstance(listed, list) else []:
        if exclusion_ok(item) and os.path.normcase(item["path"]) not in seen:
            seen.add(os.path.normcase(item["path"]))
            kept.append(item)
    # A copy, then an atomic replace: the settings are never missing, which would allow every project.
    backup = back_up(config_path(io.home))
    write_config(io.home, [], kept)
    dropped = len(listed) - len(kept) if isinstance(listed, list) else None
    return io.emit({"backup": str(backup), "excluded": kept, "dropped_exclusions": dropped})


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


HANDLERS = {"check": command_check, "apply": command_apply, "exclude": command_exclude,
            "include": command_include, "reset": command_reset}


def main(argv: list[str] | None = None, home: Path | None = None, cwd: Path | None = None,
         tools: dict[str, list[str] | None] | None = None, test_seconds: float = TEST_SECONDS,
         list_seconds: float = LIST_SECONDS, stdout=None, stderr=None) -> int:
    """The keyword arguments replace the real home, folder, tools and time limits in tests."""
    io = Io(Path(home) if home is not None else Path.home(), Path(cwd if cwd is not None else "."),
            tools if tools is not None else find_tools(), test_seconds, list_seconds,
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
    # Leave through the normal way out, so a running tool is ended and the temporary folder is removed.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(EXIT_FAILED))
    sys.exit(main())
