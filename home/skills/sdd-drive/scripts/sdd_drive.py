# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Drive every spec of a Spec Kit project through plan, tasks, implement, test and check, one at a time.

Usage:
    uv run sdd_drive.py status                                   prerequisites, state of every spec, next step
    uv run sdd_drive.py brief    --spec <dir> --phase <phase>    print the work description for a child session
    uv run sdd_drive.py run      --spec <dir> --phase <phase> --model <model> --reason <text> [--resume] [--fresh]
                                                                 [--external]
                                                                 prepare, start the driver, then wait like watch
    uv run sdd_drive.py watch    [--minutes <n>]                 wait for the driver to finish or to start waiting
    uv run sdd_drive.py cancel                                   ask the waiting driver not to resume
    uv run sdd_drive.py test     --spec <dir>                    run the spec's test command and record it
    uv run sdd_drive.py finalize                                 record an attempt that ended without a result
    uv run sdd_drive.py clear                                    reset this skill's records

Only for the implement child session, which finds this file through SDD_DRIVE_SCRIPT:
    uv run sdd_drive.py batch-start < candidates.json            choose the tasks of the next parallel batch
    uv run sdd_drive.py batch-end [--done <ids>] [--failed <ids>] [--interrupted <ids>]
                                                                 record the result of every task of the batch

Run it from the root of the target project. Output is one JSON object on stdout (brief prints plain text).
The internal command `_drive --token <uuid>` is started only by `run`. Nothing runs when this file is imported.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_STATE = 3

# ------------------------------------------------------------------ neighbour

_cache: dict[str, object] = {}


def neighbour_path() -> Path:
    """<this file>/../../../sdd-grill/scripts/sdd_grill.py, in the repository and once installed."""
    return Path(os.path.abspath(__file__)).parents[2] / "sdd-grill" / "scripts" / "sdd_grill.py"


def load_grill():
    """sdd-grill's script as a module, or None when it is missing or fails to load."""
    if "grill" in _cache:
        return _cache["grill"]
    path = neighbour_path()
    if not path.is_file():
        return None
    loaded = sys.modules.get("sdd_grill")
    loaded_file = getattr(loaded, "__file__", None)
    if loaded_file:
        try:
            if os.path.samefile(loaded_file, path):
                _cache["grill"] = loaded
                return loaded
        except OSError:
            pass
    name = "sdd_grill" if "sdd_grill" not in sys.modules else f"_sdd_drive_sdd_grill_{id(path)}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        return None
    _cache["grill"] = module
    return module


def G():
    return _cache["grill"]


def models_path() -> Path:
    """The script of /sdd-models; only needed on a machine that has its settings file."""
    return Path(os.path.abspath(__file__)).parents[2] / "sdd-models" / "scripts" / "sdd_models.py"


def load_models():
    """sdd-models' script as a module, or None when it is missing or fails to load."""
    if "models" not in _cache:
        path = models_path()
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("_sdd_drive_sdd_models", path)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
            module.grill()
        except Exception:
            return None
        _cache["models"] = module
    return _cache["models"]


# ------------------------------------------------------------------ constants

PHASES = ("plan", "tasks", "implement", "check")
FAILURE_KEYS = ("plan", "tasks", "implement", "test", "check")
PHASE_SKILLS = {"plan": "speckit-plan", "tasks": "speckit-tasks", "implement": "speckit-implement", "check": "speckit-converge"}
REQUIRED_SKILLS = ("speckit-plan", "speckit-tasks", "speckit-implement", "speckit-converge")

OWN_DIR = ".specify/sdd-drive"
GITIGNORE_NAME = ".gitignore"
STATE_NAME = "state.json"
LOCK_NAME = "lock"
CANCEL_NAME = "cancel"
BATCHES_NAME = "batches.json"
OWN_FILES = (GITIGNORE_NAME, STATE_NAME, LOCK_NAME, CANCEL_NAME, BATCHES_NAME)
WORKER_DIR = "worker"  # the work of other tools; exists only while they run
OWN_GITIGNORE = "# Created by sdd-drive. Local run records; never committed.\n*\n"
TEMP_FILE = re.compile(r"^\.(state\.json|batches\.json|\.gitignore|cancel)\..+\.tmp$")  # atomic_write's temporary files
FEATURE_JSON = ".specify/feature.json"
PLAN_TEMPLATE = ".specify/templates/plan-template.md"
TASKS_TEMPLATE = ".specify/templates/tasks-template.md"
CONSTITUTION = ".specify/memory/constitution.md"

SECRET_TEXT = "(not shown: looks like a secret)"
SECRET_PATH = "(not shown)"
SECRET_LINE = "(line not shown: looks like a secret)"
AUTO_REASON = "Automatic resume after the usage limit reset."

LAUNCH_SECONDS = 60
DEFAULT_POLL = 30.0
DEFAULT_MARGIN = 120.0
DEFAULT_MINUTES = 110
PROBE_SECONDS = 60

OUTCOMES_1 = ("launch-failed", "usage-limit", "api-error", "interrupted", "failed", "verify-failed", "succeeded", "gaps-found")
OUTCOMES = (*OUTCOMES_1, "unavailable")  # unavailable: only for other tools; the next model takes over
FAILURE_OUTCOMES = ("failed", "verify-failed", "gaps-found")
RESUMABLE = ("usage-limit", "api-error", "interrupted")
DETAIL_CODES_1 = (
    "launch", "usage-limit", "api-error", "no-result", "no-report", "child-failed", "plan-missing", "tasks-missing",
    "tasks-unfinished", "tasks-removed", "protected-changed", "pushed", "uncommitted", "resume-failed",
    "check-no-tasks", "check-rewrote-tasks", "check-touched-files", "report-mismatch",
)
# How one task of another tool ended when it was not simply done (spec 011, research D7).
TASK_CODES = ("tool-missing", "launch", "child-failed", "needs-files", "no-change", "no-start", "worker-timeout", "exit-code",
              "limit-text", "no-work", "no-report")
DETAIL_CODES = tuple(dict.fromkeys((
    *DETAIL_CODES_1, *TASK_CODES, "list-failed", "unknown-model", "not-allowed", "models-invalid", "history-rewritten",
    "tasks-changed", "unexpected-files", "commit-failed",
)))
WORKER_TOOLS = ("agy", "copilot")
TOOLS = ("claude", *WORKER_TOOLS)
LIMIT_TYPES = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet", "seven_day_overage_included", "overage", "unknown")
WINDOW_TYPES = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet")
OVERAGE_STATUSES = ("allowed", "allowed_warning", "rejected")
AUTO_RESUMES = ("waiting", "started", "cancelled", "skipped-changed", "lost", "not-waitable", "already-auto")
CONVERGENCES = ("converged", "tasks-appended")
DRIVER_PHASES = ("running", "waiting", "resuming")

MODEL = re.compile(r"^[A-Za-z0-9._\[\]-]{1,64}$")
WORKER_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")  # the form /sdd-models accepts
UUID_FORM = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
TIME_FORM = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
HASH_FORM = re.compile(r"^sha256:[0-9a-f]{64}$")
HEAD_FORM = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
TASK_ID = re.compile(r"^T\d{3,}$")
SPEC_PREFIX = re.compile(r"^(?:\d{8}-\d{6}|\d{3,})-")  # the same prefixes as sdd-grill's spec_number
TASK_LINE = re.compile(r"^\s*- \[( |x|X)\] (T\d{3,})\b")
PARALLEL_LINE = re.compile(r"^\s*- \[(?: |x|X)\] T\d{3,}\s+\[P\](?=\s|$)")
USAGE_TEXT = re.compile(r"usage limit|hit your limit|rate limit", re.IGNORECASE)
PLACEHOLDER_COMMANDS = ("n/a", "none", "tbd")

STATE_SCHEMA = 2  # schema 1 (specs 008 and 009) is still read and becomes 2 at the next write
BATCHES_SCHEMA = 2
STATE_KEYS = ("tool", "schema", "attempts", "baseline", "baseline_reset", "launch", "driver", "tests")
ATTEMPT_KEYS_1 = (
    "id", "spec", "phase", "session_id", "resume", "model", "model_used", "reason", "started_at", "ended_at", "outcome",
    "detail", "report", "worktree", "task_ids", "convergence", "tasks_hash", "appended", "auto", "limit",
    "auto_resume", "permission_denials",
)
ATTEMPT_KEYS = (*ATTEMPT_KEYS_1, "tool", "handover")
TEST_KEYS = ("spec", "tasks_hash", "command", "exit_code", "head", "at")
DETAIL_KEYS = ("code", "paths", "text")
LIMIT_KEYS = ("waitable", "types", "resets_at", "overage_status")
LAUNCH_KEYS_1 = ("token", "at")
LAUNCH_KEYS = (*LAUNCH_KEYS_1, "fallback_model")
DRIVER_KEYS = ("token", "pid", "phase", "attempt", "waiting_until", "started_at")
BATCHES_KEYS = ("tool", "schema", "runs", "batches")
RUN_KEYS = ("attempt", "parallel_open", "unbatched")
BATCH_KEYS = ("id", "attempt", "started_at", "ended_at", "remaining_percent", "cap", "head", "branch", "tasks_hash",
              "tasks", "warnings")
BATCH_TASK_KEYS_1 = ("id", "model", "files", "result")
BATCH_TASK_KEYS = (*BATCH_TASK_KEYS_1, "code")
BATCH_RESULTS = ("done", "failed", "interrupted")
BATCH_WARNINGS = ("head-moved", "branch-changed", "tasks-changed")
BATCH_MODELS = ("inherit", "haiku", "sonnet", "opus")
FAMILIES = ("haiku", "sonnet", "opus", "fable")  # weakest to strongest
UNKNOWN_CAP = 2  # used when the remaining usage cannot be read
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.:*()\-]{1,128}$")

REPORT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "summary"],
    "properties": {
        "status": {"enum": ["completed", "failed"]},
        "convergence": {"enum": ["converged", "tasks-appended"]},
        "summary": {"type": "string", "maxLength": 1000},
        "failure": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind", "step", "reason"],
            "properties": {
                "kind": {"enum": ["requirements", "blocked-task", "tests", "tooling", "other"]},
                "step": {"type": "string", "maxLength": 200},
                "reason": {"type": "string", "maxLength": 1000},
            },
        },
        "tasks": {"type": "array", "items": {"type": "string", "pattern": "^T\\d{3,}$"}},
    },
}
FAILURE_KINDS = ("requirements", "blocked-task", "tests", "tooling", "other")

STATUS_KEYS = (
    "speckit", "missing", "claude", "git", "branch", "own_dir", "running", "running_attempt", "driver", "last_attempt",
    "pending_finalize", "dirty", "leftovers", "external", "specs", "next",
)
NEXT_KEYS = (
    "action", "spec", "phase", "branch", "session_id", "model", "failures", "last_outcome", "limit", "auto_resume",
    "test_command", "covers", "hints", "external", "repair",
)

USAGE = (
    "usage: sdd_drive.py status | brief --spec <dir> --phase <phase> | run --spec <dir> --phase <phase> --model <model> "
    "--reason <text> [--resume] [--fresh] [--external] | watch [--minutes <n>] | cancel | test --spec <dir> | finalize | clear"
    " | batch-start (candidates as JSON on stdin) | batch-end [--done <ids>] [--failed <ids>] [--interrupted <ids>]"
)
MESSAGES = {
    "dependency": "sdd-drive needs the sdd-grill skill installed next to it",
    "speckit-missing": "Spec Kit is not set up in this project; run /sdd-init first",
    "speckit-incomplete": "Spec Kit in this project lacks skills sdd-drive needs: {}",
    "no-specs": "there is no spec under specs/",
    "claude-missing": "the claude command was not found; child sessions cannot be started",
    "conflict": ".specify/sdd-drive/ holds files sdd-drive did not create; nothing was read or written",
    "state-unreadable": "the records in .specify/sdd-drive/state.json are unreadable at {}",
    "running": "another sdd-drive run is in progress in this project",
    "secret": "the reason looks like a secret; describe the choice without the value",
    "not-next": "{} is not the next step; run status again",
    "pending-finalize": "an attempt ended without a result; run finalize first",
    "dirty": "the working tree has uncommitted changes that sdd-drive did not leave behind",
    "branch-diverged": "branch {} exists and has diverged from the current HEAD",
    "no-test-command": "plan.md of {} has no usable test command on its **Testing**: line",
    "nothing-to-finalize": "there is no attempt to finalize",
    "not-waiting": "no driver is waiting for a usage limit to reset",
    "no-driver": "no driver is running and there is no result to report; run status",
    "os-error": "could not write or run git: {}",
    "not-implementing": "no implement child session is running in this project",
    "batch-input": "the input was refused: {}",
    "batch-open": "the previous batch is still open; run batch-end first",
    "batch-stopped": "a task of this attempt failed or the branch changed; no further batch may start",
    "no-batch": "there is no open batch",
    "external-not-allowed": "other models may not be used for this implement phase: {}",
    "models-invalid": "the settings of /sdd-models cannot be used ({}); run /sdd-models",
    "models-dependency": "there are settings for other models, but the sdd-models skill is not installed next to sdd-drive",
    "batches-unreadable": "the records in .specify/sdd-drive/batches.json are unreadable at {}",
}


class Usage(Exception):
    pass


class Failure(Exception):
    def __init__(self, reason: str, message: str, code: int = EXIT_FAILED, **fields):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.code = code
        self.fields = fields


def fail(reason: str, *args, code: int | None = None, **fields) -> Failure:
    message = MESSAGES[reason].format(*args) if args else MESSAGES[reason]
    if code is None:
        code = EXIT_STATE if reason in ("dependency", "speckit-missing", "speckit-incomplete", "no-specs",
                                        "claude-missing", "state-unreadable", "models-invalid",
                                        "models-dependency", "batches-unreadable") else EXIT_FAILED
    return Failure(reason, message, code, **fields)


# ---------------------------------------------------------------------- time


def now_ts() -> float:
    return time.time()


def utc_now() -> str:
    return format_ts(now_ts())


def format_ts(ts: float) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


# ----------------------------------------------------------------- utilities


def dumps(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def secret(text: str) -> bool:
    return G().looks_like_secret(text)


def clean_text(text: str | None, limit: int | None = None) -> str | None:
    if text is None:
        return None
    if limit is not None and len(text) > limit:
        text = text[:limit]
    return SECRET_TEXT if secret(text) else text


def clean_path(path: str) -> str:
    return SECRET_PATH if secret(path) else path


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    return "sha256:" + G().content_hash(path.read_bytes())


def read_text(path: Path) -> str | None:
    try:
        return G().normalize_newlines(path.read_bytes()).decode("utf-8", errors="replace")
    except OSError:
        return None


WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000


SHARING_SECONDS = 5.0


def shared(action):
    """Run a file action; on Windows retry it for a few seconds while it fails with PermissionError.

    Windows refuses to replace a file that another process has open, and refuses to open a file that is being
    replaced; the driver writes state.json while watch and status read it, so both sides see these brief
    sharing violations. On other systems a PermissionError is permanent and is raised at once.
    """
    deadline = time.monotonic() + SHARING_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if not WINDOWS or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def atomic_write(path: Path, data: bytes) -> None:
    """Write to a temporary file in the same folder, then replace path with it (see shared)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        shared(lambda: os.replace(tmp, path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run_cmd(args: list[str], root: Path, **kwargs) -> subprocess.CompletedProcess:
    if WINDOWS:
        kwargs.setdefault("creationflags", NO_WINDOW)
    return subprocess.run(args, cwd=root, capture_output=True, stdin=subprocess.DEVNULL, **kwargs)


def timing() -> dict:
    """Test-only timing (SDD_DRIVE_TEST_TIMING), validated in main."""
    raw = os.environ.get("SDD_DRIVE_TEST_TIMING")
    if not raw:
        return {}
    return json.loads(raw)


def poll_seconds() -> float:
    return float(timing().get("poll_seconds", DEFAULT_POLL))


def margin_seconds() -> float:
    return float(timing().get("margin_seconds", DEFAULT_MARGIN))


def validate_environment() -> None:
    raw = os.environ.get("SDD_DRIVE_CLAUDE")
    if raw is not None:
        try:
            value = json.loads(raw)
        except ValueError:
            raise Usage
        if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
            raise Usage
    raw = os.environ.get("SDD_DRIVE_TEST_TIMING")
    if raw is not None:
        try:
            value = json.loads(raw)
        except ValueError:
            raise Usage
        needed = {"poll_seconds", "margin_seconds", "watch_seconds"}
        if not isinstance(value, dict) or not needed <= set(value) <= needed | {"start_seconds", "task_seconds"}:
            raise Usage
        for item in value.values():
            if isinstance(item, bool) or not isinstance(item, (int, float)) or item < 0:
                raise Usage
    raw = os.environ.get("SDD_DRIVE_TOOLS")
    if raw is not None:
        try:
            value = json.loads(raw)
        except ValueError:
            raise Usage
        if not isinstance(value, dict) or not set(value) <= set(WORKER_TOOLS):
            raise Usage
        for command in value.values():
            if not isinstance(command, list) or not command or not all(isinstance(v, str) and v for v in command):
                raise Usage


def claude_command() -> list[str] | None:
    raw = os.environ.get("SDD_DRIVE_CLAUDE")
    if raw is not None:
        return json.loads(raw)
    found = shutil.which("claude")
    return [found] if found else None


# ------------------------------------------------- settings of /sdd-models (spec 011)


def tool_commands() -> dict[str, list[str] | None]:
    """The commands of the other tools; SDD_DRIVE_TOOLS replaces them in tests."""
    raw = os.environ.get("SDD_DRIVE_TOOLS")
    if raw is not None:
        given = json.loads(raw)
        return {name: given.get(name) for name in WORKER_TOOLS}
    found = load_models().find_tools()
    return {name: found.get(name) for name in WORKER_TOOLS}


def settings_exist() -> bool:
    """Whether anything is at the settings path; also True when that cannot be told."""
    try:
        os.lstat(Path.home() / ".claude" / "sdd-models.json")
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass
    return True


def read_settings(root: Path) -> dict:
    """The `external` object of status. config is None when sdd-models is missing; excluded is None when not known."""
    settings: dict = {"config": "absent", "models": [], "excluded": False, "excluded_by": None}
    if not settings_exist():
        return settings
    settings["excluded"] = None
    module = load_models()
    if module is None:
        settings["config"] = None
        return settings
    try:
        settings["config"], config = module.load_config(Path.home())
    except OSError:
        settings["config"] = "unreadable"
        return settings
    if settings["config"] == "absent":
        settings["excluded"] = False
    if config is None:
        return settings
    commands = tool_commands()
    settings["models"] = [{"tool": item["tool"], "model": item["model"], "found": bool(commands[item["tool"]])}
                          for item in config["models"]]
    try:
        entry = module.find_exclusion(config, root)
    except (module.ProjectUnknown, OSError):
        return settings
    settings["excluded"] = entry is not None
    settings["excluded_by"] = clean_path(entry["path"]) if entry is not None else None
    return settings


def settings_problem(settings: dict) -> Failure | None:
    """Settings that exist but cannot be trusted stop the run: the project may be excluded in them."""
    if settings["config"] is None:
        return fail("models-dependency")
    if settings["config"] not in ("absent", "valid"):
        return fail("models-invalid", settings["config"])
    return None


def external_refusal(settings: dict) -> str | None:
    """Why no other model may be used in this project, or None."""
    if settings["config"] != "valid":
        return "no-settings"
    if not settings["models"]:
        return "no-models"
    if settings["excluded"] is None:
        return "project-unknown"
    return "excluded" if settings["excluded"] else None


# ------------------------------------------------------------ own folder


def own_dir(root: Path) -> Path:
    return root / OWN_DIR


def real_folder(path: Path) -> bool:
    """A folder that is neither a symbolic link nor a Windows junction."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400  # reparse point


def remove_folder(path: Path) -> None:
    """Remove a folder of ours; on Windows retry while a process that just ended still holds a file in it."""
    def remove():
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            if path.exists():
                raise PermissionError(13, "still changing", str(path))

    if real_folder(path):
        shared(remove)


def own_dir_state(root: Path) -> str:
    """none, ours or conflict."""
    folder = own_dir(root)
    if not folder.exists() and not folder.is_symlink():
        return "none"
    if not folder.is_dir() or folder.is_symlink():
        return "conflict"
    for entry in folder.iterdir():
        try:
            mode = entry.lstat().st_mode
        except FileNotFoundError:
            # Gone since the listing: a temporary file just renamed over state.json, or cancel just removed by the
            # driver. What is no longer there is not a conflict.
            continue
        except OSError:
            # Windows: a file of ours that is being replaced or removed may refuse even its attributes.
            if entry.name in OWN_FILES or TEMP_FILE.match(entry.name):
                continue
            return "conflict"
        if entry.name == WORKER_DIR and real_folder(entry):
            continue
        if not stat.S_ISREG(mode):
            return "conflict"
        if entry.name not in OWN_FILES and not TEMP_FILE.match(entry.name):
            return "conflict"
    gitignore = folder / GITIGNORE_NAME
    if gitignore.exists() and G().normalize_newlines(gitignore.read_bytes()) != OWN_GITIGNORE.encode("utf-8"):
        return "conflict"
    return "ours"


def ensure_own_dir(root: Path) -> None:
    folder = own_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / GITIGNORE_NAME).exists():
        atomic_write(folder / GITIGNORE_NAME, OWN_GITIGNORE.encode("utf-8"))


# --------------------------------------------------------------------- lock


class Lock:
    """An operating-system lock on .specify/sdd-drive/lock; released when the process ends."""

    def __init__(self, root: Path):
        self.path = own_dir(root) / LOCK_NAME
        self.handle = None

    def try_acquire(self, create: bool = True) -> bool:
        if not create and not self.path.is_file():
            return True
        if create:
            ensure_own_dir(self.path.parent.parent.parent)
            handle = open(self.path, "a+b")
        else:
            try:
                handle = open(self.path, "rb")
            except OSError:
                return True
        try:
            if WINDOWS:
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def acquire(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while True:
            if self.try_acquire():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    def release(self) -> None:
        if self.handle is None:
            return
        try:
            if WINDOWS:
                import msvcrt

                self.handle.seek(0)
                try:
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
            self.handle = None


def lock_held(root: Path) -> bool:
    """True when another process holds the lock. Never creates a file."""
    probe = Lock(root)
    if not probe.try_acquire(create=False):
        return True
    probe.release()
    return False


# -------------------------------------------------------------------- state


class Unreadable(Exception):
    def __init__(self, path: str):
        super().__init__(path)
        self.path = path


def empty_state(baseline: list[str], reset: bool = False) -> dict:
    return {"tool": "sdd-drive", "schema": STATE_SCHEMA, "attempts": [], "baseline": list(baseline), "baseline_reset": reset,
            "launch": None, "driver": None, "tests": []}


def _need(cond: bool, path: str) -> None:
    if not cond:
        raise Unreadable(path)


def _keys(value, keys: tuple, path: str) -> None:
    _need(isinstance(value, dict) and tuple(value.keys()) == keys, path)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _time(value, path: str, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    _need(isinstance(value, str) and TIME_FORM.match(value) is not None, path)


def _hash(value, path: str, nullable: bool = True) -> None:
    if nullable and value is None:
        return
    _need(isinstance(value, str) and HASH_FORM.match(value) is not None, path)


def _scanned(value, path: str) -> None:
    _need(isinstance(value, str), path)
    _need(not secret(value), path)


def _ids(value, path: str) -> None:
    if value is None:
        return
    _need(isinstance(value, list) and all(isinstance(v, str) and TASK_ID.match(v) for v in value), path)


def spec_name_ok(value) -> bool:
    return (isinstance(value, str) and "/" not in value and "\\" not in value
            and SPEC_PREFIX.match(value) is not None)


def report_valid(report) -> bool:
    """The child's structured output against REPORT_SCHEMA (and: failed needs failure)."""
    if not isinstance(report, dict):
        return False
    allowed = ("status", "convergence", "summary", "failure", "tasks")
    if any(key not in allowed for key in report) or "status" not in report or "summary" not in report:
        return False
    if report["status"] not in ("completed", "failed"):
        return False
    if "convergence" in report and report["convergence"] not in CONVERGENCES:
        return False
    if not isinstance(report["summary"], str) or len(report["summary"]) > 1000:
        return False
    if "failure" in report:
        failure = report["failure"]
        if not isinstance(failure, dict) or set(failure) != {"kind", "step", "reason"}:
            return False
        if failure["kind"] not in FAILURE_KINDS:
            return False
        if not isinstance(failure["step"], str) or len(failure["step"]) > 200:
            return False
        if not isinstance(failure["reason"], str) or len(failure["reason"]) > 1000:
            return False
    if "tasks" in report:
        tasks = report["tasks"]
        if not isinstance(tasks, list) or not all(isinstance(t, str) and TASK_ID.match(t) for t in tasks):
            return False
    if report["status"] == "failed" and "failure" not in report:
        return False
    return True


def clean_report(report: dict) -> dict:
    result = dict(report)
    result["summary"] = clean_text(result["summary"])
    if "failure" in result:
        failure = dict(result["failure"])
        failure["step"] = clean_text(failure["step"])
        failure["reason"] = clean_text(failure["reason"])
        result["failure"] = failure
    return result


def validate_report_field(report, path: str) -> None:
    if report is None:
        return
    _need(report_valid(report), path)
    _scanned(report["summary"], path + ".summary")
    if "failure" in report:
        _scanned(report["failure"]["step"], path + ".failure.step")
        _scanned(report["failure"]["reason"], path + ".failure.reason")


def validate_limit(limit, path: str) -> None:
    if limit is None:
        return
    _keys(limit, LIMIT_KEYS, path)
    _need(isinstance(limit["waitable"], bool), path + ".waitable")
    types = limit["types"]
    _need(isinstance(types, list) and all(t in LIMIT_TYPES for t in types), path + ".types")
    if limit["waitable"]:
        _time(limit["resets_at"], path + ".resets_at")
    else:
        _need(limit["resets_at"] is None, path + ".resets_at")
    _need(limit["overage_status"] is None or limit["overage_status"] in OVERAGE_STATUSES, path + ".overage_status")


def validate_attempt(attempt, path: str, schema: int = STATE_SCHEMA) -> None:
    _keys(attempt, ATTEMPT_KEYS if schema > 1 else ATTEMPT_KEYS_1, path)
    tool = attempt.get("tool", "claude")
    _need(tool in TOOLS, path + ".tool")
    other = tool != "claude"
    _need(_is_int(attempt["id"]) and attempt["id"] > 0, path + ".id")
    _need(spec_name_ok(attempt["spec"]), path + ".spec")
    _need(attempt["phase"] in PHASES and (not other or attempt["phase"] == "implement"), path + ".phase")
    if other:
        _need(attempt["session_id"] is None, path + ".session_id")
        _need(attempt["resume"] is False, path + ".resume")
        _need(isinstance(attempt["model"], str) and WORKER_MODEL.fullmatch(attempt["model"]) is not None, path + ".model")
        _scanned(attempt["model"], path + ".model")
        _need(attempt["model_used"] == [], path + ".model_used")
    else:
        _need(isinstance(attempt["session_id"], str) and UUID_FORM.match(attempt["session_id"]) is not None,
              path + ".session_id")
        _need(isinstance(attempt["resume"], bool), path + ".resume")
        _need(isinstance(attempt["model"], str) and MODEL.match(attempt["model"]) is not None, path + ".model")
        used = attempt["model_used"]
        _need(isinstance(used, list) and all(isinstance(m, str) and MODEL.match(m) for m in used), path + ".model_used")
    reason = attempt["reason"]
    _need(isinstance(reason, str) and 1 <= len(reason) <= 300 and "\n" not in reason and "\r" not in reason,
          path + ".reason")
    _scanned(reason, path + ".reason")
    _time(attempt["started_at"], path + ".started_at")
    outcome = attempt["outcome"]
    _need(outcome is None or outcome in OUTCOMES_1 or (other and outcome == "unavailable"), path + ".outcome")
    if outcome is None:
        _need(attempt["ended_at"] is None, path + ".ended_at")
    else:
        _time(attempt["ended_at"], path + ".ended_at")
    detail = attempt["detail"]
    if detail is not None:
        _keys(detail, DETAIL_KEYS, path + ".detail")
        _need(detail["code"] in (DETAIL_CODES if schema > 1 else DETAIL_CODES_1), path + ".detail.code")
        _need(isinstance(detail["paths"], list), path + ".detail.paths")
        for index, item in enumerate(detail["paths"]):
            _scanned(item, f"{path}.detail.paths[{index}]")
        if detail["text"] is not None:
            _scanned(detail["text"], path + ".detail.text")
            _need(len(detail["text"]) <= 500, path + ".detail.text")
    validate_report_field(attempt["report"], path + ".report")
    _hash(attempt["worktree"], path + ".worktree")
    _ids(attempt["task_ids"], path + ".task_ids")
    _need(attempt["convergence"] is None or attempt["convergence"] in CONVERGENCES, path + ".convergence")
    _hash(attempt["tasks_hash"], path + ".tasks_hash")
    _ids(attempt["appended"], path + ".appended")
    _need(isinstance(attempt["auto"], bool), path + ".auto")
    validate_limit(attempt["limit"], path + ".limit")
    _need(attempt["auto_resume"] is None or attempt["auto_resume"] in AUTO_RESUMES, path + ".auto_resume")
    denials = attempt["permission_denials"]
    _need(isinstance(denials, list) and all(isinstance(d, str) and TOOL_NAME.match(d) for d in denials),
          path + ".permission_denials")
    if schema > 1:
        _need(isinstance(attempt["handover"], bool), path + ".handover")


def validate_state(data) -> dict:
    """The records in the current schema; a valid schema 1 record gets the defaults of the newer fields."""
    _keys(data, STATE_KEYS, "(top level)")
    _need(data["tool"] == "sdd-drive", "tool")
    schema = data["schema"]
    _need(_is_int(schema) and schema in (1, STATE_SCHEMA), "schema")
    _need(isinstance(data["attempts"], list), "attempts")
    last_id = 0
    for index, attempt in enumerate(data["attempts"]):
        path = f"attempts[{index}]"
        validate_attempt(attempt, path, schema)
        _need(attempt["id"] > last_id, path + ".id")
        last_id = attempt["id"]
    baseline = data["baseline"]
    _need(isinstance(baseline, list) and all(spec_name_ok(b) for b in baseline) and len(set(baseline)) == len(baseline),
          "baseline")
    _need(isinstance(data["baseline_reset"], bool), "baseline_reset")
    launch = data["launch"]
    if launch is not None:
        _keys(launch, LAUNCH_KEYS if schema > 1 else LAUNCH_KEYS_1, "launch")
        _need(isinstance(launch["token"], str) and UUID_FORM.match(launch["token"]) is not None, "launch.token")
        _time(launch["at"], "launch.at")
        fallback = launch.get("fallback_model")
        _need(fallback is None or (isinstance(fallback, str) and MODEL.match(fallback) is not None),
              "launch.fallback_model")
    driver = data["driver"]
    if driver is not None:
        _keys(driver, DRIVER_KEYS, "driver")
        _need(isinstance(driver["token"], str) and UUID_FORM.match(driver["token"]) is not None, "driver.token")
        _need(_is_int(driver["pid"]) and driver["pid"] > 0, "driver.pid")
        _need(driver["phase"] in DRIVER_PHASES, "driver.phase")
        _need(_is_int(driver["attempt"]) and driver["attempt"] > 0, "driver.attempt")
        _time(driver["waiting_until"], "driver.waiting_until", nullable=True)
        _time(driver["started_at"], "driver.started_at")
    _need(isinstance(data["tests"], list), "tests")
    for index, test in enumerate(data["tests"]):
        path = f"tests[{index}]"
        _keys(test, TEST_KEYS, path)
        _need(spec_name_ok(test["spec"]), path + ".spec")
        _hash(test["tasks_hash"], path + ".tasks_hash", nullable=False)
        _scanned(test["command"], path + ".command")
        _need(_is_int(test["exit_code"]), path + ".exit_code")
        _need(test["head"] is None or (isinstance(test["head"], str) and HEAD_FORM.match(test["head"]) is not None),
              path + ".head")
        _time(test["at"], path + ".at")
    if schema == 1:
        data["schema"] = STATE_SCHEMA
        for attempt in data["attempts"]:
            attempt.update(tool="claude", handover=False)
        if launch is not None:
            launch["fallback_model"] = None
    return data


def state_path(root: Path) -> Path:
    return own_dir(root) / STATE_NAME


def load_state(root: Path) -> dict | None:
    """The validated records, or None when there are none yet. Raises Unreadable."""
    path = state_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(shared(path.read_bytes).decode("utf-8"))
    except (OSError, ValueError):
        raise Unreadable("(file)")
    return validate_state(data)


def current_state(root: Path) -> dict:
    """The records, or a fresh record with the baseline computed now (not written)."""
    state = load_state(root)
    if state is None:
        state = empty_state(computed_baseline(root))
    return state


def save_state(root: Path, state: dict) -> None:
    """Write the records (same-folder temporary file, then replace); the first write freezes the baseline."""
    ensure_own_dir(root)
    atomic_write(state_path(root), dumps(validate_state(json.loads(dumps(state)))))


def apply_secrets(attempt: dict) -> dict:
    """Replace the strings that come from outside before they are written (reason is checked by run)."""
    detail = attempt.get("detail")
    if detail is not None:
        detail["paths"] = [clean_text(p) for p in detail["paths"]]
        detail["text"] = clean_text(detail["text"], 500)
    if attempt.get("report") is not None:
        attempt["report"] = clean_report(attempt["report"])
    return attempt


def make_detail(code: str, paths: list[str] | None = None, text: str | None = None) -> dict:
    return {"code": code, "paths": list(paths or []), "text": text}


# --------------------------------------------------------------------- git


def is_git(root: Path) -> bool:
    try:
        done = run_cmd(["git", "rev-parse", "--is-inside-work-tree"], root)
    except OSError:
        return False
    return done.returncode == 0 and done.stdout.decode("utf-8", "replace").strip() == "true"


def git_out(root: Path, *args: str) -> str:
    done = run_cmd(["git", *args], root)
    if done.returncode != 0:
        raise OSError(f"git {args[0]} failed")
    return done.stdout.decode("utf-8", "replace")


def git_ok(root: Path, *args: str) -> bool:
    return run_cmd(["git", *args], root).returncode == 0


def head(root: Path) -> str | None:
    return G().git_head(root)


def current_branch(root: Path) -> str | None:
    done = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], root)
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace").strip() or None


def git_prefix(root: Path) -> str:
    done = run_cmd(["git", "rev-parse", "--show-prefix"], root)
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def excluded(path: str) -> bool:
    return path == FEATURE_JSON or path == OWN_DIR or path.startswith(OWN_DIR + "/")


def status_entries(root: Path, extra: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """(XY, path relative to the project root) from git status, excluding feature.json and our folder."""
    out = run_cmd(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", *extra], root)
    if out.returncode != 0:
        raise OSError("git status failed")
    prefix = git_prefix(root)
    parts = out.stdout.decode("utf-8", "replace").split("\0")
    result = []
    index = 0
    while index < len(parts):
        item = parts[index]
        index += 1
        if len(item) < 4:
            continue
        code, path = item[:2], item[3:]
        if code[0] in "RC":
            index += 1  # the original path follows
        if prefix:
            if not path.startswith(prefix):
                continue
            path = path[len(prefix):]
        if excluded(path.rstrip("/")):
            continue
        result.append((code, path))
    return result


def dirty_paths(root: Path) -> list[str]:
    return sorted({path for code, path in status_entries(root) if code != "!!"})


def worktree_fingerprint(root: Path) -> str | None:
    """SHA-256 over the status entries and the content of each path; None outside git."""
    if not is_git(root):
        return None
    digest = hashlib.sha256()
    for code, path in sorted(status_entries(root)):
        target = root / path
        content = G().content_hash(target.read_bytes()) if target.is_file() else "absent"
        digest.update(f"{code}\0{content}\0".encode("utf-8"))
        digest.update(hashlib.sha256(path.encode("utf-8")).digest())
    return "sha256:" + digest.hexdigest()


def remote_refs(root: Path) -> str:
    done = run_cmd(["git", "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes"], root)
    return done.stdout.decode("utf-8", "replace")


def prepare_branch(root: Path, name: str) -> None:
    """Stay, create from HEAD, or switch when HEAD is an ancestor; never merge or reset."""
    branch = current_branch(root)
    if branch == name:
        return
    if git_ok(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
        if not git_ok(root, "merge-base", "--is-ancestor", "HEAD", f"refs/heads/{name}"):
            raise fail("branch-diverged", name)
        if run_cmd(["git", "switch", "--quiet", name], root).returncode != 0:
            raise fail("os-error", f"git switch {name} failed")
        return
    if run_cmd(["git", "switch", "--quiet", "-c", name], root).returncode != 0:
        raise fail("os-error", f"git switch -c {name} failed")


def set_feature_directory(root: Path, spec: str) -> None:
    path = root / FEATURE_JSON
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            data = loaded
    data["feature_directory"] = f"specs/{spec}"
    atomic_write(path, dumps(data))


PROTECTED_DIRS = (".specify/templates", ".specify/scripts")


def protected_hashes(root: Path) -> dict[str, str | None]:
    result: dict[str, str | None] = {CONSTITUTION: file_sha(root / CONSTITUTION)}
    specs = root / "specs"
    if specs.is_dir():
        for folder in sorted(specs.iterdir()):
            if folder.is_dir():
                result[f"specs/{folder.name}/spec.md"] = file_sha(folder / "spec.md")
    bases = [root / d for d in PROTECTED_DIRS]
    skills = root / ".claude" / "skills"
    if skills.is_dir():
        bases += [p for p in sorted(skills.iterdir()) if p.is_dir() and p.name.startswith("speckit-")]
    for base in bases:
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    result[path.relative_to(root).as_posix()] = file_sha(path)
    return result


def changed_keys(before: dict, after: dict) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def tree_hashes(root: Path, git: bool) -> dict[str, str]:
    """Content hash of every file that is not ignored (outside .git, our folder and feature.json)."""
    ignored_dirs: set[str] = set()
    ignored_files: set[str] = set()
    if git:
        done = run_cmd(["git", "status", "--porcelain=v1", "-z", "--ignored", "--untracked-files=normal"], root)
        prefix = git_prefix(root)
        for item in done.stdout.decode("utf-8", "replace").split("\0"):
            if item.startswith("!! "):
                path = item[3:]
                if prefix:
                    if not path.startswith(prefix):
                        continue
                    path = path[len(prefix):]
                if path.endswith("/"):
                    ignored_dirs.add(path.rstrip("/"))
                else:
                    ignored_files.add(path)
    result: dict[str, str] = {}
    for current, dirs, names in os.walk(root):
        rel_dir = Path(current).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        keep = []
        for d in dirs:
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if d == ".git" or rel in ignored_dirs or excluded(rel):
                continue
            keep.append(d)
        dirs[:] = keep
        for name in names:
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if rel in ignored_files or excluded(rel):
                continue
            path = Path(current) / name
            if path.is_file():
                result[rel] = G().content_hash(path.read_bytes())
    return result


# --------------------------------------------------------------- spec state


def spec_dirs(root: Path) -> list[str]:
    names = [n for n in G().spec_folders(root) if G().spec_number(n) is not None]

    def key(name: str):
        number = G().spec_number(name)
        return (int(number.replace("-", "")), name)

    return sorted(names, key=key)


def first_heading(text: str) -> str | None:
    for line in text.split("\n"):
        if line.startswith("# "):
            return line
    return None


def same_as_template(root: Path, text: str, template: str) -> bool:
    template_text = read_text(root / template)
    return template_text is not None and template_text == text


def plan_generated(root: Path, spec: str) -> bool:
    text = read_text(root / "specs" / spec / "plan.md")
    if text is None or same_as_template(root, text, PLAN_TEMPLATE):
        return False
    heading = first_heading(text)
    return not (heading is not None and "[FEATURE]" in heading)


def task_entries(text: str) -> list[tuple[str, bool]]:
    result = []
    for line in text.split("\n"):
        match = TASK_LINE.match(line)
        if match:
            result.append((match.group(2), match.group(1) in "xX"))
    return result


def tasks_generated(root: Path, spec: str) -> bool:
    text = read_text(root / "specs" / spec / "tasks.md")
    if text is None or same_as_template(root, text, TASKS_TEMPLATE):
        return False
    heading = first_heading(text)
    if heading is not None and "[FEATURE NAME]" in heading:
        return False
    return bool(task_entries(text))


def tasks_hash(root: Path, spec: str) -> str | None:
    return file_sha(root / "specs" / spec / "tasks.md")


def task_counts(root: Path, spec: str) -> tuple[int, int, list[str]]:
    text = read_text(root / "specs" / spec / "tasks.md") or ""
    entries = task_entries(text)
    return len(entries), sum(1 for _, done in entries if not done), [i for i, _ in entries]


TESTING_LINE = re.compile(r"\*\*Testing\*\*:(.*)")


def test_command(root: Path, spec: str) -> tuple[str | None, str | None]:
    """(command, problem); problem is missing, placeholder or secret."""
    text = read_text(root / "specs" / spec / "plan.md") or ""
    for line in text.split("\n"):
        match = TESTING_LINE.search(line)
        if match:
            ticks = re.search(r"`([^`]*)`", match.group(1))
            if not ticks:
                return None, "missing"
            command = ticks.group(1).strip()
            if not command or command.lower() in PLACEHOLDER_COMMANDS:
                return None, "placeholder"
            if secret(command):
                return None, "secret"
            return command, None
    return None, "missing"


def computed_baseline(root: Path) -> list[str]:
    """Specs whose tasks exist and are all checked (used until the records are first written, D23)."""
    result = []
    for spec in spec_dirs(root):
        if tasks_generated(root, spec):
            total, open_, _ = task_counts(root, spec)
            if total and not open_:
                result.append(spec)
    return result


class Context:
    """Everything status needs, computed once from the files and the records."""

    def __init__(self, root: Path, state: dict):
        self.root = root
        self.state = state
        self.git = is_git(root)
        self.head = head(root) if self.git else None

    def attempts_for(self, spec: str, phase: str | None = None) -> list[dict]:
        return [a for a in self.state["attempts"] if a["spec"] == spec and (phase is None or a["phase"] == phase)]

    def is_baseline(self, spec: str) -> bool:
        return spec in self.state["baseline"] and not self.attempts_for(spec, "implement")

    def failures(self, spec: str) -> dict:
        counts = {key: 0 for key in FAILURE_KEYS}
        for attempt in self.attempts_for(spec):
            if attempt["outcome"] in FAILURE_OUTCOMES:
                counts[attempt["phase"]] += 1
        counts["test"] = sum(1 for t in self.state["tests"] if t["spec"] == spec and t["exit_code"] != 0)
        return {key: value for key, value in counts.items() if value}

    def decided(self, spec: str) -> dict | None:
        """The last implement attempt that was judged."""
        found = [a for a in self.attempts_for(spec, "implement")
                 if a["outcome"] in ("succeeded", "failed", "verify-failed")]
        return found[-1] if found else None

    def repair(self, spec: str) -> bool:
        """Another tool did the last judged implement and it, or the last test after it, failed: Claude takes over."""
        last = self.decided(spec)
        if last is None or last["tool"] == "claude" or not tasks_generated(self.root, spec) \
                or not plan_generated(self.root, spec):
            return False
        if last["outcome"] != "succeeded":
            return True
        tests = [t for t in self.state["tests"] if t["spec"] == spec and t["at"] >= last["ended_at"]]
        return bool(tests) and tests[-1]["exit_code"] != 0

    def spec_state(self, spec: str) -> dict:
        root = self.root
        total, open_, _ = task_counts(root, spec)
        if not plan_generated(root, spec):
            state, phase = "not-started", "plan"
        elif not tasks_generated(root, spec):
            state, phase = "planned", "tasks"
            total, open_ = 0, 0
        elif self.repair(spec):
            state, phase = "failed", "implement"
        elif total - open_ == 0:
            state, phase = "tasked", "implement"
        elif open_:
            state, phase = "implementing", "implement"
        else:
            current = tasks_hash(root, spec)
            tests = [t for t in self.state["tests"] if t["spec"] == spec and t["tasks_hash"] == current]
            if self.is_baseline(spec):
                passed = bool(tests) and tests[-1]["exit_code"] == 0
                state, phase = ("done", None) if passed else ("implementing", "test")
            elif any(a["phase"] == "check" and a["outcome"] == "succeeded" and a["convergence"] == "converged"
                     and a["tasks_hash"] == current for a in self.attempts_for(spec)):
                state, phase = "done", None
            else:
                matching = [t for t in tests if not self.git or t["head"] == self.head]
                if matching and matching[-1]["exit_code"] == 0:
                    state, phase = "implementing", "check"
                else:
                    state, phase = "implementing", "test"
        if phase is not None and phase != "test":
            on_phase = self.attempts_for(spec, phase)
            if on_phase and on_phase[-1]["outcome"] in ("failed", "verify-failed"):
                state = "failed"
        if phase == "test":
            tests = [t for t in self.state["tests"] if t["spec"] == spec]
            if tests and tests[-1]["exit_code"] != 0:
                state = "failed"
        return {"spec": spec, "state": state, "next_phase": phase, "baseline": self.is_baseline(spec),
                "tasks_total": total, "tasks_open": open_, "failures": self.failures(spec)}

    def specs(self) -> list[dict]:
        return [self.spec_state(spec) for spec in spec_dirs(self.root)]


def hints(root: Path, ctx: Context, row: dict, phase: str) -> dict:
    spec = row["spec"]
    spec_text = read_text(root / "specs" / spec / "spec.md") or ""
    plan = root / "specs" / spec / "plan.md"
    contracts = root / "specs" / spec / "contracts"
    models: list[str] = []
    for attempt in ctx.state["attempts"]:
        if attempt["tool"] == "claude" and attempt["model"] not in models:
            models.append(attempt["model"])
    result = {
        "requirements": len(set(re.findall(r"\bFR-\d+\b", spec_text))),
        "user_stories": len(re.findall(r"^#{2,4}\s+User Story\b", spec_text, re.MULTILINE)),
        "plan_bytes": plan.stat().st_size if plan.is_file() else 0,
        "contracts": sum(1 for p in contracts.iterdir() if p.is_file()) if contracts.is_dir() else 0,
        "tasks_total": row["tasks_total"],
        "tasks_open": row["tasks_open"],
        "phase_failures": row["failures"].get(phase, 0),
        "models_used_this_run": models,
    }
    if phase == "check":
        result["check_failures"] = row["failures"].get("check", 0)
    return result


def covers(ctx: Context, rows: list[dict], spec: str, command: str | None) -> list[str]:
    """The spec and the consecutive specs after it that also need a test with the same command (D5)."""
    result = []
    started = False
    for row in rows:
        if row["spec"] == spec:
            started = True
        if not started:
            continue
        if row["next_phase"] != "test" or test_command(ctx.root, row["spec"])[0] != command:
            break
        result.append(row["spec"])
    return result


def launch_recent(state: dict) -> bool:
    launch = state.get("launch")
    return launch is not None and now_ts() - parse_ts(launch["at"]) <= LAUNCH_SECONDS


def attempt_summary(attempt: dict | None, keys: tuple) -> dict | None:
    if attempt is None:
        return None
    return {key: attempt[key] for key in keys}


def blank_next(action: str) -> dict:
    return {key: (action if key == "action" else None) for key in NEXT_KEYS}


def compute_status(root: Path, state: dict, ctx: Context | None = None, own_lock: bool = False) -> dict:
    """The status object (after the prerequisites passed). own_lock: this process holds the lock."""
    ctx = ctx or Context(root, state)
    settings = read_settings(root)
    held = False if own_lock else lock_held(root)
    running = held or launch_recent(state)
    attempts = state["attempts"]
    last = attempts[-1] if attempts else None
    finished = [a for a in attempts if a["outcome"] is not None]
    pending = (not running) and ((last is not None and last["outcome"] is None) or state["driver"] is not None
                                 or state["launch"] is not None)
    dirty = dirty_paths(root) if ctx.git else []
    rows = ctx.specs()
    current = next((row for row in rows if row["state"] != "done"), None)
    running_attempt = None
    if running and attempts:
        driver = state["driver"]
        chosen = None
        if driver is not None:
            chosen = next((a for a in attempts if a["id"] == driver["attempt"]), None)
        if chosen is None:
            open_attempts = [a for a in attempts if a["outcome"] is None]
            chosen = open_attempts[-1] if open_attempts else None
        running_attempt = attempt_summary(chosen, ("spec", "phase", "tool", "model", "started_at", "limit",
                                                  "auto_resume"))
    if running:
        nxt = blank_next("wait")
        if running_attempt is not None:
            nxt["spec"], nxt["phase"] = running_attempt["spec"], running_attempt["phase"]
            nxt["limit"], nxt["auto_resume"] = running_attempt["limit"], running_attempt["auto_resume"]
    elif pending:
        nxt = blank_next("finalize")
        if last is not None:
            nxt["spec"], nxt["phase"] = last["spec"], last["phase"]
    elif current is None:
        nxt = blank_next("none")
    else:
        spec, phase = current["spec"], current["next_phase"]
        nxt = blank_next("run")
        nxt["spec"], nxt["phase"] = spec, phase
        nxt["branch"] = spec if ctx.git else None
        nxt["failures"] = current["failures"]
        nxt["repair"] = ctx.repair(spec)
        if phase == "test":
            nxt["action"] = "test"
            command, _ = test_command(root, spec)
            nxt["test_command"] = command
            nxt["covers"] = covers(ctx, rows, spec, command) if command else [spec]
        else:
            on_phase = ctx.attempts_for(spec, phase)
            last_on_phase = on_phase[-1] if on_phase else None
            # The session of another tool cannot be resumed: its interrupted attempt is simply run again.
            if last_on_phase is not None and last_on_phase["outcome"] in RESUMABLE and last_on_phase["tool"] == "claude":
                nxt["action"] = "resume"
                nxt["session_id"] = last_on_phase["session_id"]
                nxt["model"] = last_on_phase["model"]
                nxt["last_outcome"] = last_on_phase["outcome"]
                nxt["limit"] = last_on_phase["limit"]
                nxt["auto_resume"] = last_on_phase["auto_resume"]
            elif phase == "implement":
                refusal = external_refusal(settings) or ("failed-before" if current["failures"] else None)
                nxt["external"] = {"allowed": refusal is None, "reason": refusal}
            nxt["hints"] = hints(root, ctx, current, phase)
    last_finished = finished[-1] if finished else None
    last_attempt = attempt_summary(last_finished, ("spec", "phase", "tool", "outcome", "auto", "handover", "limit",
                                                   "auto_resume", "ended_at"))
    if last_attempt is not None:
        last_attempt.update(batch_report(root, last_finished))
    leftovers = False
    rerun = (nxt["action"] == "run" and last is not None and last["tool"] != "claude" and last["outcome"] == "interrupted")
    if dirty and last is not None and (rerun or nxt["action"] in ("resume", "finalize")):
        leftovers = last["worktree"] is not None and last["worktree"] == worktree_fingerprint(root)
    return {
        "speckit": "ok",
        "missing": [],
        "claude": "ok",
        "git": ctx.git,
        "branch": current_branch(root) if ctx.git else None,
        "own_dir": own_dir_state(root),
        "running": running,
        "running_attempt": running_attempt,
        "driver": state["driver"],
        "last_attempt": last_attempt,
        "pending_finalize": pending,
        "dirty": [clean_path(p) for p in dirty],
        "leftovers": leftovers,
        "external": settings,
        "specs": rows,
        "next": nxt,
    }


# ----------------------------------------------------------------- batches
#
# The parallel batches of the implement phase (spec 009). batches.json is separate from state.json because state.json
# is written only by the holder of the lock, which is the driver while the child session runs batch-start and
# batch-end. The driver writes batches.json only before the child starts and after it ends.


def normalize_path(path: str) -> str:
    """Forward slashes; no '.' segments, repeated or trailing slashes. Case is kept; conflicts() ignores it."""
    path = path.replace("\\", "/")
    parts = [part for part in path.split("/") if part not in ("", ".")]
    return ("/" if path.startswith("/") else "") + "/".join(parts)


def conflicts(first: str, second: str) -> bool:
    """True when two normalized paths are the same or one is a parent folder of the other, ignoring case."""
    a, b = first.lower(), second.lower()
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def any_conflict(first: list[str], second: list[str]) -> bool:
    return any(conflicts(a, b) for a in first for b in second)


SPEC_TASKS = re.compile(r"^specs/[^/]+/tasks\.md$", re.IGNORECASE)


def batch_path_ok(path: str) -> bool:
    """A normalized project-relative path a task may change (the secret patterns are checked separately)."""
    if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
        return False
    return not conflicts(path, ".specify") and not SPEC_TASKS.match(path)


def task_marks(text: str) -> dict[str, tuple[bool, bool]]:
    """Task ID -> (checked, marked [P] right after the ID)."""
    result: dict[str, tuple[bool, bool]] = {}
    for line in text.split("\n"):
        match = TASK_LINE.match(line)
        if match:
            result.setdefault(match.group(2), (match.group(1) in "xX", PARALLEL_LINE.match(line) is not None))
    return result


def spec_task_marks(root: Path, spec: str) -> dict[str, tuple[bool, bool]]:
    return task_marks(read_text(root / "specs" / spec / "tasks.md") or "")


def empty_batches() -> dict:
    return {"tool": "sdd-drive", "schema": BATCHES_SCHEMA, "runs": [], "batches": []}


def validate_batch(batch, path: str, schema: int = BATCHES_SCHEMA) -> None:
    _keys(batch, BATCH_KEYS, path)
    _need(_is_int(batch["id"]) and batch["id"] > 0, path + ".id")
    _need(_is_int(batch["attempt"]) and batch["attempt"] > 0, path + ".attempt")
    _time(batch["started_at"], path + ".started_at")
    _time(batch["ended_at"], path + ".ended_at", nullable=True)
    remaining = batch["remaining_percent"]
    _need(remaining is None or (isinstance(remaining, (int, float)) and not isinstance(remaining, bool)
                                and 0 <= remaining <= 100), path + ".remaining_percent")
    cap = batch["cap"]
    _need(cap is None or (_is_int(cap) and cap > 0), path + ".cap")
    _need(batch["head"] is None or (isinstance(batch["head"], str) and HEAD_FORM.match(batch["head"]) is not None),
          path + ".head")
    _need(batch["branch"] is None or isinstance(batch["branch"], str), path + ".branch")
    _hash(batch["tasks_hash"], path + ".tasks_hash", nullable=False)
    tasks = batch["tasks"]
    _need(isinstance(tasks, list) and bool(tasks) and (cap is None or len(tasks) <= cap), path + ".tasks")
    seen: list[str] = []
    files: list[str] = []
    for index, task in enumerate(tasks):
        here = f"{path}.tasks[{index}]"
        _keys(task, BATCH_TASK_KEYS if schema > 1 else BATCH_TASK_KEYS_1, here)
        _need(isinstance(task["id"], str) and TASK_ID.match(task["id"]) is not None and task["id"] not in seen,
              here + ".id")
        seen.append(task["id"])
        _need(isinstance(task["model"], str) and task["model"] in BATCH_MODELS, here + ".model")
        # Empty: the files are not known, or the task is not parallel; such a task is always alone in its batch.
        _need(isinstance(task["files"], list) and (bool(task["files"]) or (schema > 1 and len(tasks) == 1)),
              here + ".files")
        for number, item in enumerate(task["files"]):
            _scanned(item, f"{here}.files[{number}]")
            _need(normalize_path(item) == item and batch_path_ok(item), f"{here}.files[{number}]")
        _need(not any_conflict(files, task["files"]), here + ".files")
        files += task["files"]
        _need(task["result"] is None if batch["ended_at"] is None else task["result"] in BATCH_RESULTS,
              here + ".result")
        if schema > 1:
            _need(task["code"] is None or task["code"] in TASK_CODES, here + ".code")
    warnings = batch["warnings"]
    _need(isinstance(warnings, list) and all(w in BATCH_WARNINGS for w in warnings)
          and len(set(warnings)) == len(warnings), path + ".warnings")


def validate_batches(data) -> dict:
    _keys(data, BATCHES_KEYS, "(top level)")
    _need(data["tool"] == "sdd-drive", "tool")
    schema = data["schema"]
    _need(_is_int(schema) and schema in (1, BATCHES_SCHEMA), "schema")
    _need(isinstance(data["runs"], list), "runs")
    seen: set[int] = set()
    for index, run in enumerate(data["runs"]):
        path = f"runs[{index}]"
        _keys(run, RUN_KEYS, path)
        _need(_is_int(run["attempt"]) and run["attempt"] > 0 and run["attempt"] not in seen, path + ".attempt")
        seen.add(run["attempt"])
        _need(run["parallel_open"] is not None, path + ".parallel_open")
        _ids(run["parallel_open"], path + ".parallel_open")
        _ids(run["unbatched"], path + ".unbatched")
    _need(isinstance(data["batches"], list), "batches")
    last_id = 0
    for index, batch in enumerate(data["batches"]):
        path = f"batches[{index}]"
        validate_batch(batch, path, schema)
        _need(batch["id"] > last_id, path + ".id")
        last_id = batch["id"]
    _need(sum(1 for b in data["batches"] if b["ended_at"] is None) <= 1, "batches")
    if schema == 1:
        data["schema"] = BATCHES_SCHEMA
        for batch in data["batches"]:
            for task in batch["tasks"]:
                task["code"] = None
    return data


def batches_path(root: Path) -> Path:
    return own_dir(root) / BATCHES_NAME


def load_batches(root: Path) -> dict:
    """The validated batch records, empty when there are none yet. Raises Unreadable."""
    path = batches_path(root)
    try:
        raw = shared(path.read_bytes)
    except FileNotFoundError:
        return empty_batches()
    except OSError:
        raise Unreadable("(file)")
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise Unreadable("(file)")
    return validate_batches(data)


def save_batches(root: Path, data: dict) -> None:
    ensure_own_dir(root)
    atomic_write(batches_path(root), dumps(validate_batches(json.loads(dumps(data)))))


def close_batches(data: dict) -> None:
    """Close every open batch; a task without a result was interrupted."""
    for batch in data["batches"]:
        if batch["ended_at"] is None:
            batch["ended_at"] = utc_now()
            for task in batch["tasks"]:
                task["result"] = "interrupted"


def begin_batch_run(root: Path, attempt: dict) -> None:
    """Driver, before an implement child: close what earlier attempts left open and note the open [P] tasks."""
    try:
        data = load_batches(root)
    except Unreadable:
        return  # never overwritten; the child runs all the same and batch-start reports it
    # Records of this or a later attempt can only belong to a state.json that no longer exists.
    data["runs"] = [r for r in data["runs"] if r["attempt"] < attempt["id"]]
    data["batches"] = [b for b in data["batches"] if b["attempt"] < attempt["id"]]
    close_batches(data)
    marks = spec_task_marks(root, attempt["spec"])
    parallel_open = [i for i, (done, parallel) in marks.items() if parallel and not done]
    data["runs"].append({"attempt": attempt["id"], "parallel_open": parallel_open, "unbatched": None})
    save_batches(root, data)


def end_batch_run(root: Path, attempt: dict) -> None:
    """Driver, after an implement child: close its open batch and list the [P] tasks done outside any batch."""
    try:
        data = load_batches(root)
    except Unreadable:
        return
    close_batches(data)
    marks = spec_task_marks(root, attempt["spec"])
    batched = {t["id"] for b in data["batches"] if b["attempt"] == attempt["id"] for t in b["tasks"]}
    for run in data["runs"]:
        if run["attempt"] == attempt["id"]:
            run["unbatched"] = [i for i in run["parallel_open"] if i not in batched and marks.get(i, (False,))[0]]
    save_batches(root, data)


def batch_report(root: Path, attempt: dict | None) -> dict:
    """The batches and unbatched fields of an attempt in the output of run, watch, status and finalize."""
    if attempt is None or attempt["phase"] != "implement":
        return {"batches": [], "unbatched": None}
    try:
        data = load_batches(root)
    except Unreadable:
        return {"batches": None, "unbatched": None}
    batches = [{"id": b["id"], "remaining_percent": b["remaining_percent"], "cap": b["cap"],
                "tasks": [{"id": t["id"], "tool": attempt["tool"],
                           "model": t["model"] if attempt["tool"] == "claude" else attempt["model"],
                           "result": t["result"], "code": t["code"]} for t in b["tasks"]],
                "warnings": b["warnings"]}
               for b in data["batches"] if b["attempt"] == attempt["id"]]
    run = next((r for r in data["runs"] if r["attempt"] == attempt["id"]), None)
    return {"batches": batches, "unbatched": run["unbatched"] if run else None}


PROBE_ARGS = ("-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
              "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--system-prompt", "Reply OK.")


def remaining_from_stream(raw: bytes) -> float | None:
    """The unused percentage of the 5-hour window from the last event that reports it; None when unknown."""
    window = None
    for line in raw.splitlines():
        try:
            item = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "rate_limit_event":
            continue
        info = item.get("rate_limit_info")
        windows = info.get("unifiedWindows") if isinstance(info, dict) else None
        if isinstance(windows, dict) and isinstance(windows.get("five_hour"), dict):
            window = windows["five_hour"]
    if window is None:
        return None
    if window.get("status") == "rejected":
        return 0.0
    used = window.get("utilization")
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or used < 0:
        return None
    return min(100.0, max(0.0, round(100 - used * 100, 6)))


def probe_remaining(root: Path) -> float | None:
    """Ask for the current usage with a minimal claude call. Any failure means unknown, never an error."""
    command = claude_command()
    if command is None:
        return None
    kwargs: dict = {"creationflags": NO_WINDOW} if WINDOWS else {}
    try:
        # A file instead of a pipe: a grandchild that outlives the timeout cannot keep this process waiting.
        with tempfile.TemporaryFile() as output:
            subprocess.run([*command, *PROBE_ARGS], cwd=root, input=b"Reply OK", stdout=output,
                           stderr=subprocess.DEVNULL, timeout=PROBE_SECONDS, **kwargs)
            output.seek(0)
            return remaining_from_stream(output.read())
    except (OSError, subprocess.SubprocessError):
        return None


def batch_cap(remaining: float | None) -> int | None:
    """How many tasks may run at once; None means no limit."""
    if remaining is None:
        return UNKNOWN_CAP
    if remaining >= 80:
        return None
    if remaining >= 50:
        return 5
    if remaining >= 30:
        return 2
    return 1


def model_family(model: str) -> str | None:
    found = [family for family in FAMILIES if family in model.lower()]
    return found[0] if len(found) == 1 else None


def batch_input(detail: str, tasks: list[str]) -> Failure:
    return fail("batch-input", detail, detail=detail, tasks=list(dict.fromkeys(tasks)))


def implement_attempt(root: Path) -> dict:
    """The implement attempt whose child session is running now; the spec and the model always come from it."""
    state = read_records(root)
    driver = state["driver"]
    if driver is not None and driver["phase"] in ("running", "resuming") and lock_held(root):
        for attempt in state["attempts"]:
            if (attempt["id"] == driver["attempt"] and attempt["phase"] == "implement" and attempt["outcome"] is None
                    and attempt["tool"] == "claude"):
                return attempt
    raise fail("not-implementing")


def read_batches(root: Path) -> dict:
    try:
        return load_batches(root)
    except Unreadable as error:
        raise fail("batches-unreadable", error.path, detail=error.path)


def open_batch(data: dict, attempt: dict) -> dict | None:
    return next((b for b in data["batches"] if b["ended_at"] is None and b["attempt"] == attempt["id"]), None)


def must_stop(batch: dict) -> bool:
    return "branch-changed" in batch["warnings"] or any(t["result"] == "failed" for t in batch["tasks"])


def ready_for_batch(root: Path) -> tuple[dict, dict]:
    """(attempt, batch records) when a new batch may start now."""
    attempt = implement_attempt(root)
    data = read_batches(root)
    if open_batch(data, attempt) is not None:
        raise fail("batch-open")
    if any(must_stop(b) for b in data["batches"] if b["attempt"] == attempt["id"]):
        raise fail("batch-stopped")
    return attempt, data


def parse_candidates(raw: bytes) -> list[dict]:
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise batch_input("bad-json", [])
    tasks = data.get("tasks") if isinstance(data, dict) and set(data) == {"tasks"} else None
    if not isinstance(tasks, list) or not tasks:
        raise batch_input("bad-json", [])
    for task in tasks:
        if (not isinstance(task, dict) or set(task) != {"id", "model", "files"} or not isinstance(task["id"], str)
                or not TASK_ID.match(task["id"]) or not isinstance(task["model"], str)
                or not isinstance(task["files"], list) or not all(isinstance(f, str) for f in task["files"])):
            raise batch_input("bad-json", [])
    return tasks


def check_candidates(root: Path, attempt: dict, tasks: list[dict]) -> list[dict]:
    """The candidates with normalized files and models; raises for the first problem, naming every task that has it."""
    marks = spec_task_marks(root, attempt["spec"])
    ids = [t["id"] for t in tasks]
    spec_tasks = [f"specs/{spec}/tasks.md" for spec in spec_dirs(root)]
    family = model_family(attempt["model"])
    result = [dict(t, files=list(dict.fromkeys(normalize_path(f) for f in t["files"]))) for t in tasks]

    def bad_files(task: dict) -> bool:
        files = task["files"]
        return not files or any_conflict(files, spec_tasks) or any(not batch_path_ok(f) or secret(f) for f in files)

    def too_strong(task: dict) -> bool:
        if task["model"] == "inherit":
            return False
        return family is None or FAMILIES.index(task["model"]) > FAMILIES.index(family)

    for detail, wrong in (
        ("duplicate", lambda t: ids.count(t["id"]) > 1),
        ("unknown-task", lambda t: t["id"] not in marks),
        ("already-done", lambda t: marks[t["id"]][0]),
        ("not-parallel", lambda t: not marks[t["id"]][1]),
        ("bad-files", bad_files),
        ("bad-model", lambda t: t["model"] not in BATCH_MODELS),
        ("model-too-strong", too_strong),
    ):
        found = [t["id"] for t in result if wrong(t)]
        if found:
            raise batch_input(detail, found)
    for task in result:
        if task["model"] == family:
            task["model"] = "inherit"
    return result


def choose_tasks(tasks: list[dict], cap: int | None) -> tuple[list[dict], list[dict]]:
    """In the given order: (tasks to launch, tasks left for a later batch and why)."""
    launch: list[dict] = []
    deferred: list[dict] = []
    for task in tasks:
        if any(any_conflict(task["files"], other["files"]) for other in launch):
            deferred.append({"id": task["id"], "why": "file-conflict"})
        elif cap is not None and len(launch) >= cap:
            deferred.append({"id": task["id"], "why": "cap"})
        else:
            launch.append({key: task[key] for key in ("id", "model", "files")})
    return launch, deferred


def command_batch_start(io: Io, options: dict) -> int:
    root = io.root
    attempt, _ = ready_for_batch(root)
    candidates = parse_candidates(io.stdin.read())
    check_candidates(root, attempt, candidates)
    remaining = probe_remaining(root)
    # The probe takes seconds: look again, so that two calls at once or a child that just ended cannot add a batch.
    attempt, data = ready_for_batch(root)
    tasks = check_candidates(root, attempt, candidates)
    cap = batch_cap(remaining)
    launch, deferred = choose_tasks(tasks, cap)
    close_batches(data)  # only batches of earlier attempts can be open here
    git = is_git(root)
    number = data["batches"][-1]["id"] + 1 if data["batches"] else 1
    data["batches"].append({
        "id": number, "attempt": attempt["id"], "started_at": utc_now(), "ended_at": None,
        "remaining_percent": remaining, "cap": cap, "head": head(root) if git else None,
        "branch": current_branch(root) if git else None, "tasks_hash": tasks_hash(root, attempt["spec"]),
        "tasks": [dict(t, result=None, code=None) for t in launch], "warnings": [],
    })
    save_batches(root, data)
    return io.emit({"batch": number, "remaining_percent": remaining, "cap": cap, "launch": launch,
                    "deferred": deferred})


def command_batch_end(io: Io, options: dict) -> int:
    root = io.root
    attempt = implement_attempt(root)
    data = read_batches(root)
    batch = open_batch(data, attempt)
    if batch is None:
        raise fail("no-batch")
    given = {result: options.get("--" + result, []) for result in BATCH_RESULTS}
    named = [task_id for ids in given.values() for task_id in ids]
    members = [t["id"] for t in batch["tasks"]]
    for detail, wrong in (("duplicate", [i for i in named if named.count(i) > 1]),
                          ("unknown-task", [i for i in named if i not in members]),
                          ("missing-result", [i for i in members if i not in named])):
        if wrong:
            raise batch_input(detail, wrong)
    for task in batch["tasks"]:
        task["result"] = next(result for result, ids in given.items() if task["id"] in ids)
    git = is_git(root)
    now = (head(root) if git else None, current_branch(root) if git else None, tasks_hash(root, attempt["spec"]))
    before = (batch["head"], batch["branch"], batch["tasks_hash"])
    batch["warnings"] = [name for name, old, new in zip(BATCH_WARNINGS, before, now) if old != new]
    batch["ended_at"] = utc_now()
    save_batches(root, data)
    results = {result: [t["id"] for t in batch["tasks"] if t["result"] == result] for result in BATCH_RESULTS}
    return io.emit({"batch": batch["id"], **results, "warnings": batch["warnings"],
                    "next": "stop" if must_stop(batch) else "continue"})


# ----------------------------------------------------------- prerequisites


def speckit_check(root: Path) -> tuple[str, list[str]]:
    if not (root / ".specify").is_dir():
        return "missing", []
    missing = [name for name in REQUIRED_SKILLS if not (root / ".claude" / "skills" / name / "SKILL.md").is_file()]
    return ("incomplete", missing) if missing else ("ok", [])


def prerequisites(root: Path, need_specs: bool = False) -> dict:
    """Check in the documented order; returns the loaded records. Raises Failure."""
    speckit, missing = speckit_check(root)
    if speckit == "missing":
        raise fail("speckit-missing", speckit="missing", missing=[])
    if speckit == "incomplete":
        raise fail("speckit-incomplete", ", ".join(missing), speckit="incomplete", missing=missing)
    if need_specs and not spec_dirs(root):
        raise fail("no-specs")
    if claude_command() is None:
        raise fail("claude-missing", claude="missing")
    return read_records(root)


def read_records(root: Path) -> dict:
    if own_dir_state(root) == "conflict":
        raise fail("conflict")
    try:
        return current_state(root)
    except Unreadable as error:
        raise fail("state-unreadable", error.path, detail=error.path)


# ------------------------------------------------------------- work brief

BRIEF_COMMON = """\
You are a child session started by sdd-drive. Work without a person: nobody will answer questions or approve anything.

Project root: . (the current directory)
Spec directory: {spec_path}
Phase: {phase}
Branch: {branch}

## Goal

Do only the {phase} phase of the spec in {spec_path}, and nothing for any other spec or phase.
Use the Skill tool to invoke the `{skill}` skill for this spec; it is the only way to do this phase.
You MUST NOT write or edit the artifacts of `{skill}` by hand instead of running the skill.

## Decisions

- Do not ask questions and do not wait for approval; there is nobody to answer.
- Make technical decisions yourself from the constitution (.specify/memory/constitution.md), the spec and the existing
  design, and write down the reason for each decision in the documents of this spec.
- If the requirements contradict each other or are not enough to decide, stop and report status failed with
  failure kind "requirements". You MUST NOT modify spec.md or the constitution to resolve it.

## Files you must not change

- You MUST NOT modify spec.md of any spec or .specify/memory/constitution.md.
- You MUST NOT modify the Spec Kit templates (.specify/templates/), scripts (.specify/scripts/) or any `speckit-*` skill
  under .claude/skills/.
- You MUST NOT modify the folders of other specs under specs/, or anything in .specify/sdd-drive/.
"""

BRIEF_PHASE = {
    "plan": """\
## This phase

- Write the test command of this spec on the **Testing**: line of plan.md, inside the first backtick span of that
  line, e.g. **Testing**: `uv run --with pytest pytest`. It must run as it is from the project root and be written
  the same way on Windows and Linux.
""",
    "tasks": """\
## This phase

- Write every task as a task line in the form `- [ ] T001 Description with the file path`.
- Items that need the maintainer or a push to finish (manual acceptance, checking CI after a push) go in the Notes
  section of tasks.md, never as task lines.
- Where the design in plan.md allows it, split the work into tasks that change different files and do not depend on
  each other, and mark them with [P] right after the ID: `- [ ] T001 [P] Description with the file path`. The implement
  phase runs such tasks at the same time.
- Every task names the files it changes. Tasks that change the same file MUST NOT all be marked [P].
- You MUST NOT modify plan.md or change the design to make tasks parallel.
""",
    "implement": """\
## This phase

- Do only the unchecked tasks in {spec_path}/tasks.md; tasks already checked are done.
- Check a task off as soon as it is done.
- You MUST NOT delete, rewrite or merge tasks.
- A task you cannot do (for example it needs the maintainer or a push): leave it unchecked and report status failed
  with failure kind "blocked-task", listing the task IDs in "tasks".
- Before you finish, run the test command and make it pass: {test_command}
- New tests must not depend on the order in which tests run; follow the project's test conventions.
""",
    "check": """\
## This phase

- The only write allowed is the Convergence section that `speckit-converge` appends at the end of {spec_path}/tasks.md.
- You MUST NOT modify code, tests, plan.md, spec.md or any other file.
- You MUST NOT check, rewrite, delete or renumber existing tasks.
- You MUST NOT fix the problems you find yourself; only report them through the appended tasks.
""",
}

BRIEF_BATCHES = """\
## Parallel tasks

Only you check tasks off{and_commit}; the subagents never do. A task is parallel only when [P] comes right after its ID.
Before you start any unchecked task, first check the current state of its files: part of it may already be done.

1. Tasks without [P]: do them yourself, one after the other, never at the same time as any other task.
2. Unchecked tasks with [P] whose dependencies are all done and that belong to the phase of tasks.md you are working on
   (in the order `speckit-implement` gives): you MUST run them in batches, even when there is only one such task.
   a. Send the candidates, most important first:

      uv run "$SDD_DRIVE_SCRIPT" batch-start <<'JSON'
      {{"tasks": [
        {{"id": "T004", "model": "haiku", "files": ["src/a.py", "tests/test_a.py"]}},
        {{"id": "T005", "model": "inherit", "files": ["src/b.py"]}}
      ]}}
      JSON

      "files" MUST list every file the task will create, change or delete, including test files.
   b. The output's "launch" is this batch. In one single message, make one Agent call for every task in "launch", with
      subagent_type: "sdd-task", run_in_background: false and the "model" from "launch" (leave model out when it is
      "inherit"). You MUST NOT start a task that is not in "launch", and while the batch runs you MUST NOT start any
      other subagent.
   c. Give each subagent the task ID and its full text, the files it may change, the paths of the design documents it
      needs, and the tests to run (only the tests of its own files).
   d. When all of them have ended, check the work of every task, then report every task of the batch exactly once:
      uv run "$SDD_DRIVE_SCRIPT" batch-end --done T004 --failed T005 --interrupted T006
      (comma-separated IDs; leave out the options you do not need). A task that did not finish because of an API error
      or a usage limit, or that never started, is interrupted, not failed.
   e. {after_batch}
   f. When "next" is "continue", call batch-start again for the next batch. Call it for every batch; never reuse an
      earlier limit.
3. When "next" is "stop", do not start any task, parallel or not.
   {after_stop}
   Then report status failed: "tasks" lists the failed task IDs, and "summary" lists both the tasks that were done and
   the tasks that failed.{branch_changed}
4. When the same task is interrupted a second time, report status failed with failure kind "tooling".
5. Models: use a weaker model (haiku, sonnet) for mechanical tasks and "inherit" for tasks that need design judgement.
   You MUST NOT use a model stronger than your own.
6. .specify/sdd-drive/batches.json is changed only by these two commands; never edit it.
7. When a command prints a "reason": for "batch-input", correct the input ("detail" and "tasks" say what is wrong) and
   try again; for "batch-stopped", follow point 3; for anything else, report status failed with failure kind "tooling".
   You MUST NOT skip the commands and run tasks in parallel on your own.
"""

BRIEF_BATCHES_GIT = {
    "and_commit": " and commit",
    "after_batch": "Check off the tasks that are done, then commit the files of those tasks together with tasks.md.",
    "after_stop": """Check off the tasks that are done and commit them as usual. Put the changes that failed or
   interrupted tasks left behind in a separate commit whose message says the work is unfinished and names the task IDs.""",
    "branch_changed": """
   Exception: when "warnings" contains "branch-changed", do not commit anything; report status failed with failure
   kind "tooling" at once.""",
}
BRIEF_BATCHES_NO_GIT = {
    "and_commit": "",
    "after_batch": "Check off the tasks that are done.",
    "after_stop": "Check off the tasks that are done.",
    "branch_changed": "",
}

TASK_AGENT = {
    "description": "Does one task of an sdd-drive batch. Used only for the tasks that batch-start returned.",
    "disallowedTools": ["Agent", "Workflow", "Skill", "AskUserQuestion", "Bash(git push*)"],
    "prompt": """\
You do exactly one task of a software project for a coordinating session. Other agents are working on other tasks in the
same folder at the same time.

- Do only the task you were assigned. First check the current state of its files: part of it may already be done.
- Change only the files you were assigned. When the task needs any other file changed, stop and report the failure.
- You MUST NOT change tasks.md, spec.md or plan.md of any spec, or any file under .specify/.
- You MUST NOT run any git command that changes state (add, commit, switch, checkout, branch, stash, reset, restore,
  merge, rebase, clean, push and the like). The coordinating session commits. This rule takes precedence over every
  commit and branch rule in any CLAUDE.md.
- Run only the tests of your own files, never the whole test suite.
- Do not ask questions; nobody will answer. Never write secret values (keys, tokens, passwords) anywhere.
- End with a short summary. The last line MUST be exactly one of:
RESULT: done
RESULT: failed - <reason>
""",
}


def agents_json() -> str:
    """The --agents value. The escapes keep cmd.exe from acting on < > & when claude is a .cmd file on Windows."""
    text = json.dumps({"sdd-task": TASK_AGENT}, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


BRIEF_GIT = {
    "plan": None, "tasks": None, "implement": None,
    "check": """\
## Git

- When speckit-converge appended tasks, commit {spec_path}/tasks.md in one commit that holds only that file.
- When nothing was found, you MUST NOT create any commit or change any file.
- Leave no uncommitted changes when you finish.
- You MUST NOT push, switch or create branches, amend, rebase, reset, merge, stash or clean.
""",
}

BRIEF_GIT_DEFAULT = """\
## Git

- Commit to the current branch each time a document or a group of tasks is done; follow the commit message rules of
  the project's and the user's CLAUDE.md.
- Leave no uncommitted changes when you finish.
- You MUST NOT push, switch or create branches, amend, rebase, reset, merge, stash or clean.
"""

BRIEF_NO_GIT = """\
## Git

- This project is not a git repository: do not commit.
"""

BRIEF_RESUME = """\
## Resuming

This continues an earlier session of this phase. First check the current state of the files again, then continue from
the part that is not finished; do not redo what is already done.
"""

BRIEF_TAKEOVER = """\
## Taking over

A model of another tool worked on this phase before and could not go on. It was not a failure of the work. First check
the current state of the files and the commits whose message says the work is unfinished, then continue from there. Do
not redo the tasks that are checked off.
"""

BRIEF_REPAIR = """\
## Repairing

A model of another tool did this phase before, and {problem}. First make sure that the tasks checked off are really
done, and look at the commits whose message says the work is unfinished. Correct what is wrong, finish the remaining
tasks, and make the test command pass. This also applies when every task is already checked off.
"""

BRIEF_END = """\
## Secrets

Never write secret values (keys, tokens, passwords) into files, commits or the report.

## Report

Finish with the structured output: "status" (completed or failed), "summary" (what you did and which commits you
made), and "failure" ({{"kind", "step", "reason"}}) when the status is failed.{check_report}
"""


def after_other_tool(state: dict, spec: str, before_id: int | None = None) -> str | None:
    """The section for a Claude implement that follows the work of another tool, or None.

    before_id: only the attempts before this one count. Claude's own unfinished attempts are skipped, because a fresh
    session must learn the same.
    """
    for attempt in reversed(state["attempts"]):
        if attempt["spec"] != spec or attempt["phase"] != "implement" or (
                before_id is not None and attempt["id"] >= before_id):
            continue
        outcome = attempt["outcome"]
        if attempt["tool"] == "claude":
            if outcome in ("succeeded", "failed", "verify-failed"):
                return None
            continue
        if outcome in ("failed", "verify-failed"):
            return BRIEF_REPAIR.format(problem=f"the script judged it as failed ({attempt['detail']['code']})")
        if outcome == "succeeded":
            tests = [t for t in state["tests"] if t["spec"] == spec and t["at"] >= attempt["ended_at"]]
            if tests and tests[-1]["exit_code"] != 0:
                return BRIEF_REPAIR.format(problem="the test command did not pass afterwards")
            return None
        return BRIEF_TAKEOVER
    return None


def brief_text(root: Path, spec: str, phase: str, resume: bool = False, extra: str | None = None) -> str:
    git = is_git(root)
    command, _ = test_command(root, spec)
    values = {
        "spec_path": f"specs/{spec}",
        "phase": phase,
        "branch": spec if git else "(not a git repository)",
        "skill": PHASE_SKILLS[phase],
        "test_command": f"`{command}`" if command else "(plan.md has no test command; report failed, kind tooling)",
    }
    parts = [BRIEF_COMMON.format(**values), BRIEF_PHASE[phase].format(**values)]
    if phase == "implement":
        parts.append(BRIEF_BATCHES.format(**(BRIEF_BATCHES_GIT if git else BRIEF_BATCHES_NO_GIT)))
    if not git:
        parts.append(BRIEF_NO_GIT)
    else:
        parts.append((BRIEF_GIT[phase] or BRIEF_GIT_DEFAULT).format(**values))
    if resume:
        parts.append(BRIEF_RESUME)
    if extra:
        parts.append(extra)
    check_report = (' Also report "convergence": "converged" when nothing was found, or "tasks-appended" when tasks'
                    " were appended." if phase == "check" else "")
    parts.append(BRIEF_END.format(check_report=check_report))
    return "\n".join(parts)


# -------------------------------------------------------------- arguments

SPEC_ARGS = {
    "status": ((), ()),
    "brief": (("--spec", "--phase"), ()),
    "run": (("--spec", "--phase", "--model", "--reason"), ()),
    "watch": ((), ("--minutes",)),
    "cancel": ((), ()),
    "test": (("--spec",), ()),
    "finalize": ((), ()),
    "clear": ((), ()),
    "batch-start": ((), ()),
    "batch-end": ((), ("--done", "--failed", "--interrupted")),
    "_drive": (("--token",), ()),
}
FLAGS = {"run": ("--resume", "--fresh", "--external")}


def parse_args(argv: list[str]) -> tuple[str, dict]:
    if not argv or argv[0] not in SPEC_ARGS:
        raise Usage
    command, rest = argv[0], argv[1:]
    required, optional = SPEC_ARGS[command]
    flags = FLAGS.get(command, ())
    options: dict = {flag: False for flag in flags}
    seen: set[str] = set()
    index = 0
    while index < len(rest):
        name = rest[index]
        if name in seen:
            raise Usage
        seen.add(name)
        if name in flags:
            options[name] = True
            index += 1
        elif name in required or name in optional:
            if index + 1 >= len(rest):
                raise Usage
            options[name] = rest[index + 1]
            index += 2
        else:
            raise Usage
    if any(name not in options for name in required):
        raise Usage
    if "--phase" in options and options["--phase"] not in PHASES:
        raise Usage
    if options.get("--external") and (options["--phase"] != "implement" or options["--resume"] or options["--fresh"]):
        raise Usage
    if "--spec" in options and not spec_name_ok(options["--spec"]):
        raise Usage
    if "--model" in options and not MODEL.match(options["--model"]):
        raise Usage
    if "--reason" in options:
        reason = options["--reason"]
        if not reason.strip() or len(reason) > 300 or "\n" in reason or "\r" in reason:
            raise Usage
    if "--minutes" in options:
        try:
            minutes = int(options["--minutes"])
        except ValueError:
            raise Usage
        if not 1 <= minutes <= 115:
            raise Usage
        options["--minutes"] = minutes
    for name in ("--done", "--failed", "--interrupted"):
        if name in options:
            ids = [item.strip() for item in options[name].split(",") if item.strip()]
            if not all(TASK_ID.match(item) for item in ids):
                raise Usage
            options[name] = ids
    if "--token" in options and not UUID_FORM.match(options["--token"]):
        raise Usage
    return command, options


# --------------------------------------------------------------------- Io


class Io:
    def __init__(self, root: Path, stdout, stderr, stdin):
        self.root = root
        self.stdin = stdin
        self.stdout = stdout
        self.stderr = stderr

    def emit(self, data: dict, code: int = EXIT_OK) -> int:
        self.stdout.write(dumps(data))
        self.stdout.flush()
        if "error" in data:
            self.stderr.write((data["error"] + "\n").encode("utf-8"))
            self.stderr.flush()
        return code

    def text(self, text: str) -> int:
        self.stdout.write(text.encode("utf-8"))
        self.stdout.flush()
        return EXIT_OK

    def failure(self, error: Failure, base: dict | None = None) -> int:
        data = dict(base or {})
        data.update(error.fields)
        data["error"] = error.message
        data["reason"] = error.reason
        return self.emit(data, error.code)


# ------------------------------------------------------------------ status


def command_status(io: Io, options: dict) -> int:
    root = io.root
    base = {key: None for key in STATUS_KEYS}
    speckit, missing = speckit_check(root)
    base["speckit"], base["missing"] = speckit, missing
    try:
        state = prerequisites(root, need_specs=True)
    except Failure as error:
        base["claude"] = "missing" if error.reason == "claude-missing" else (
            "ok" if error.reason in ("conflict", "state-unreadable") else None)
        if error.reason in ("conflict", "state-unreadable"):
            base["own_dir"] = own_dir_state(root)
        if error.reason == "state-unreadable":
            base["detail"] = error.fields.get("detail")
        error.fields.pop("speckit", None)
        error.fields.pop("missing", None)
        error.fields.pop("detail", None)
        error.fields.pop("claude", None)
        return io.failure(error, base)
    status = compute_status(root, state)
    if status["next"]["action"] in ("run", "resume", "test"):
        problem = settings_problem(status["external"])
        if problem is not None:
            return io.failure(problem, status)
    return io.emit(status)


# ------------------------------------------------------------------- brief


def command_brief(io: Io, options: dict) -> int:
    spec = options["--spec"]
    if spec not in spec_dirs(io.root):
        raise Usage
    extra = None
    if options["--phase"] == "implement":
        try:
            extra = after_other_tool(load_state(io.root) or empty_state([]), spec)
        except Unreadable:
            pass  # printing the description never needed the records
    return io.text(brief_text(io.root, spec, options["--phase"], extra=extra))


# --------------------------------------------------------------------- run


def new_attempt(state: dict, spec: str, phase: str, session_id: str | None, resume: bool, model: str, reason: str,
                auto: bool, tool: str = "claude", handover: bool = False) -> dict:
    last_id = state["attempts"][-1]["id"] if state["attempts"] else 0
    attempt = {key: None for key in ATTEMPT_KEYS}
    attempt.update({
        "id": last_id + 1, "spec": spec, "phase": phase, "session_id": session_id, "resume": resume, "model": model,
        "model_used": [], "reason": reason, "started_at": utc_now(), "auto": auto, "permission_denials": [],
        "tool": tool, "handover": handover,
    })
    state["attempts"].append(attempt)
    return attempt


def check_ready(root: Path, state: dict, ctx: Context) -> dict:
    """The status after pending-finalize and dirty checks (shared by run and test)."""
    status = compute_status(root, state, ctx, own_lock=True)
    if status["running"] and status["next"]["action"] == "wait":
        raise fail("running")
    if status["pending_finalize"]:
        raise fail("pending-finalize")
    return status


def check_settings(status: dict) -> None:
    problem = settings_problem(status["external"])
    if problem is not None:
        raise problem


def check_dirty(status: dict) -> None:
    if status["dirty"] and not status["leftovers"]:
        raise fail("dirty", dirty=status["dirty"])


def command_run(io: Io, options: dict) -> int:
    root = io.root
    spec, phase = options["--spec"], options["--phase"]
    model, reason = options["--model"], options["--reason"]
    resume, fresh = options["--resume"], options["--fresh"]
    if secret(reason):
        raise fail("secret")
    state = prerequisites(root)
    lock = Lock(root)
    if launch_recent(state) or not lock.try_acquire():
        raise fail("running")
    try:
        state = read_records(root)
        if launch_recent(state):
            raise fail("running")
        ctx = Context(root, state)
        status = check_ready(root, state, ctx)
        nxt = status["next"]
        label = f"{spec} {phase}"
        if nxt["action"] not in ("run", "resume") or nxt["spec"] != spec or nxt["phase"] != phase:
            raise fail("not-next", label)
        if nxt["action"] == "resume" and not resume:
            raise fail("not-next", label)
        if nxt["action"] != "resume" and resume:
            raise fail("not-next", label)
        if fresh and not resume:
            raise fail("not-next", label)
        check_settings(status)
        external = options["--external"]
        if external and not nxt["external"]["allowed"]:
            raise fail("external-not-allowed", nxt["external"]["reason"], detail=nxt["external"]["reason"])
        check_dirty(status)
        remove_folder(own_dir(root) / WORKER_DIR)
        if ctx.git:
            prepare_branch(root, spec)
        set_feature_directory(root, spec)
        cancel = own_dir(root) / CANCEL_NAME
        if cancel.exists():
            cancel.unlink()
        continuing = resume and not fresh
        if external:
            first = status["external"]["models"][0]
            attempt = new_attempt(state, spec, phase, None, False, first["model"], reason, auto=False,
                                  tool=first["tool"])
        else:
            session_id = nxt["session_id"] if continuing else str(uuid.uuid4())
            attempt = new_attempt(state, spec, phase, session_id, continuing, model, reason, auto=False)
        token = str(uuid.uuid4())
        state["launch"] = {"token": token, "at": utc_now(), "fallback_model": model if external else None}
        save_state(root, state)
        first_id = attempt["id"]
        launched = start_driver(root, token)
        if not launched:
            state = load_state(root)
            state["launch"] = None
            for item in state["attempts"]:
                if item["id"] == first_id:
                    item["outcome"] = "launch-failed"
                    item["ended_at"] = utc_now()
                    item["detail"] = make_detail("launch", text="the driver process could not be started")
            save_state(root, state)
    finally:
        lock.release()
    return watch_loop(io, options.get("--minutes", DEFAULT_MINUTES), first_id=first_id)


DRIVER_STARTER = r"""
import os, subprocess, sys
kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
if os.name == "nt":
    flags = 0x00000008 | 0x00000200
    try:
        subprocess.Popen(sys.argv[1:], creationflags=flags | 0x01000000, **kwargs)
    except OSError:
        subprocess.Popen(sys.argv[1:], creationflags=flags, **kwargs)
else:
    subprocess.Popen(sys.argv[1:], start_new_session=True, **kwargs)
"""


def start_driver(root: Path, token: str) -> bool:
    """Two-step start: a short-lived middle process starts the driver and exits, so the driver is detached."""
    args = [sys.executable, "-c", DRIVER_STARTER, sys.executable, os.path.abspath(__file__), "_drive", "--token", token]
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "cwd": root}
    try:
        if WINDOWS:
            flags = 0x00000008 | 0x00000200
            try:
                middle = subprocess.Popen(args, creationflags=flags | 0x01000000, **kwargs)
            except OSError:
                middle = subprocess.Popen(args, creationflags=flags, **kwargs)
        else:
            middle = subprocess.Popen(args, start_new_session=True, **kwargs)
        return middle.wait(timeout=60) == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ------------------------------------------------------------------ driver


def update_state(root: Path, change) -> dict:
    state = load_state(root)
    change(state)
    save_state(root, state)
    return state


def find_attempt(state: dict, attempt_id: int) -> dict:
    return next(a for a in state["attempts"] if a["id"] == attempt_id)


def command_drive(io: Io, options: dict) -> int:
    root = io.root
    token = options["--token"]
    lock = Lock(root)
    if not lock.acquire(LAUNCH_SECONDS):
        return EXIT_FAILED
    try:
        state = load_state(root)
        if state is None or state["launch"] is None or state["launch"]["token"] != token:
            return EXIT_FAILED
        attempt_id = state["attempts"][-1]["id"]
        fallback = state["launch"]["fallback_model"]
        state["launch"] = None
        state["driver"] = {"token": token, "pid": os.getpid(), "phase": "running", "attempt": attempt_id,
                           "waiting_until": None, "started_at": utc_now()}
        save_state(root, state)
        if fallback is not None:
            attempt_id = drive_external(root, attempt_id, fallback)
        if attempt_id is not None:
            drive_loop(root, attempt_id)
    finally:
        try:
            state = load_state(root)
            if state is not None and state["driver"] is not None and state["driver"]["token"] == token:
                state["driver"] = None
                save_state(root, state)
        finally:
            lock.release()
    return EXIT_OK


def drive_loop(root: Path, attempt_id: int) -> None:
    while True:
        run_child(root, attempt_id)
        state = load_state(root)
        attempt = find_attempt(state, attempt_id)
        if attempt["outcome"] != "usage-limit":
            return
        limit = attempt["limit"]
        if not limit["waitable"]:
            update_state(root, lambda s: find_attempt(s, attempt_id).update(auto_resume="not-waitable"))
            return
        if attempt["auto"]:
            update_state(root, lambda s: find_attempt(s, attempt_id).update(auto_resume="already-auto"))
            return
        until = max(parse_ts(limit["resets_at"]), now_ts()) + margin_seconds()
        until_text = format_ts(until + 0.999)

        def start_wait(s):
            find_attempt(s, attempt_id)["auto_resume"] = "waiting"
            s["driver"]["phase"] = "waiting"
            s["driver"]["waiting_until"] = until_text

        update_state(root, start_wait)
        cancel = own_dir(root) / CANCEL_NAME
        outcome = None
        while True:
            if cancel.exists():
                outcome = "cancelled"
                break
            if now_ts() >= parse_ts(until_text):
                break
            time.sleep(min(poll_seconds(), max(0.01, parse_ts(until_text) - now_ts())))
        if outcome is None and worktree_fingerprint(root) != attempt["worktree"]:
            outcome = "skipped-changed"
        if outcome is None and cancel.exists():
            outcome = "cancelled"
        if outcome is not None:
            if outcome == "cancelled":
                try:
                    cancel.unlink()
                except OSError:
                    pass

            def stop_wait(s, outcome=outcome):
                find_attempt(s, attempt_id)["auto_resume"] = outcome
                s["driver"]["phase"] = "running"
                s["driver"]["waiting_until"] = None

            update_state(root, stop_wait)
            return
        holder: dict = {}

        def resume(s):
            old = find_attempt(s, attempt_id)
            old["auto_resume"] = "started"
            fresh = new_attempt(s, old["spec"], old["phase"], old["session_id"], True, old["model"], AUTO_REASON, True)
            s["driver"]["phase"] = "resuming"
            s["driver"]["waiting_until"] = None
            s["driver"]["attempt"] = fresh["id"]
            holder["id"] = fresh["id"]

        update_state(root, resume)
        attempt_id = holder["id"]


# ------------------------------------------------- implement by other tools (spec 011)
#
# The driver itself coordinates: it picks the tasks, starts one process of the tool for each, judges the result from
# the files and from git, checks the tasks off and commits. What a tool says about its own work is never enough.
# The D numbers are the decisions in specs/011-sdd-drive-other-models/research.md.

WORKER_PROMPT = "Read {} and do exactly what it says."  # no characters cmd.exe acts on: copilot is a .cmd on Windows
START_SECONDS = 600
TASK_SECONDS = 3600
LISTING_SECONDS = 900
QUERY_SECONDS = 60
REPORT_BYTES = 65536
LISTING = "files"  # the name of the run that lists the files of the parallel tasks
PUSH_BLOCKED = "sdd-drive-blocked://push-is-not-allowed/"
LIMIT_TEXT = re.compile(r"usage limit|rate limit|quota exceeded|hit your limit|out of credits|not logged in|not signed in"
                        r"|please log in|please sign in", re.IGNORECASE)
MARK = re.compile(r"(\A|(?<=[\r\n]))([^\S\r\n]*- \[)(?: |x|X)(\] (T\d{3,})\b)")
HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
TASK_REFERENCE = re.compile(r"\bT\d{3,}\b")

WORKER_BRIEF = """\
You do one piece of work in a software project. Work without a person: nobody will answer questions.

Project root: . (the current directory)
Spec directory: {spec_path}

## Order

1. Before anything else, create the file {folder}/started (any content).
2. Read CLAUDE.md and AGENTS.md in the project root (when they exist), .specify/memory/constitution.md,
   {spec_path}/plan.md, and the other design documents in {spec_path}/ that the work needs.
3. {work}
4. As the very last step, write the report described at the end.

"""

WORKER_BRIEF_TASK = """\
## The task

Do only task {id}, which {spec_path}/tasks.md describes as:

{text}

First check the current state of the files: part of the task may already be done. Continue from there, do not redo it.
{scope}
"""

WORKER_BRIEF_ALONE = """\
- Change only the files this task needs.
- Run the tests that cover your change.
"""

WORKER_BRIEF_PARALLEL = """\
- Other tools are working on other tasks in the same folder at the same time. Change only these files:
{files}
- When the task needs any other file changed, stop and report "needs-files".
- Run only the tests of your own files, never the whole test suite.
"""

WORKER_BRIEF_LISTING = """\
## The work

Do not change any file of the project. For every task below, list all files it will create, change or delete, including
test files, as paths relative to the project root with / as the separator. Look at the code to find them out. Leave out
a task when you cannot tell.

{text}

"""

WORKER_BRIEF_RULES = """\
## Rules

- You MUST NOT change spec.md or tasks.md of any spec (do not check tasks off), .specify/memory/constitution.md,
  anything under .specify/ (except your own files in {folder}/), any speckit-* skill under .claude/skills/, the folders
  of other specs under specs/, or any file outside this project.
- You MUST NOT run any git command that changes state (add, commit, push, switch, checkout, branch, stash, reset,
  restore, merge, rebase, clean and the like), and MUST NOT upload anything with gh or in any other way. This takes
  precedence over every commit and branch rule in CLAUDE.md or AGENTS.md. Do not discard existing changes.
- Do not ask questions and do not start other agents. Never write secret values (keys, tokens, passwords) anywhere.

## Report

As the last step, write {folder}/report.json, UTF-8, in exactly this form:

"""

WORKER_BRIEF_TASK_REPORT = """\
{"result": "done", "summary": "What you did.", "reason": null}

When you could not do the task:

{"result": "failed", "summary": "What you did.", "reason": "Why it could not be done."}

When the task needs files you were not allowed to change:

{"result": "needs-files", "summary": "What you did.", "reason": "Which other files and why."}

"summary" and "reason" have at most 1000 characters each.
"""

WORKER_BRIEF_LISTING_REPORT = """\
{"tasks": [{"id": "T004", "files": ["src/a.py", "tests/test_a.py"]}, {"id": "T005", "files": ["src/b.py"]}]}
"""


def worker_brief(spec: str, job: Job, text: str, alone: bool) -> str:
    values = {"spec_path": f"specs/{spec}", "folder": job.relative}
    if job.name == LISTING:
        return (WORKER_BRIEF.format(work="Do the work below.", **values) + WORKER_BRIEF_LISTING.format(text=text)
                + WORKER_BRIEF_RULES.format(**values) + WORKER_BRIEF_LISTING_REPORT)
    scope = WORKER_BRIEF_ALONE
    if not alone:
        scope = WORKER_BRIEF_PARALLEL.format(files="\n".join(f"  - {name}" for name in job.files))
    return (WORKER_BRIEF.format(work="Do the task below.", **values)
            + WORKER_BRIEF_TASK.format(id=job.name, text=text, scope=scope, spec_path=values["spec_path"])
            + WORKER_BRIEF_RULES.format(**values) + WORKER_BRIEF_TASK_REPORT)


def query_seconds() -> float:
    return min(QUERY_SECONDS, float(timing().get("task_seconds", QUERY_SECONDS)))


def blocked_push_settings(root: Path) -> list[tuple[str, str]]:
    """git settings that send every push of this project's remotes to an address that does not exist (D11)."""
    done = run_cmd(["git", "config", "--null", "--get-regexp", r"^remote\..*\.(url|pushurl)$"], root)
    settings: list[tuple[str, str]] = []
    for item in done.stdout.decode("utf-8", "surrogateescape").split("\0"):
        key, _, url = item.partition("\n")
        if url:
            rule = "insteadOf" if key.lower().endswith(".pushurl") else "pushInsteadOf"
            settings.append((f"url.{PUSH_BLOCKED}.{rule}", url))
    return list(dict.fromkeys(settings))


def worker_env(root: Path, git: bool) -> dict:
    """The environment of a tool: without our own script, and with every push sent nowhere."""
    env = dict(os.environ)
    env.pop("SDD_DRIVE_SCRIPT", None)
    settings = blocked_push_settings(root) if git else []
    if settings:
        count = env.get("GIT_CONFIG_COUNT", "")
        start = int(count) if count.isascii() and count.isdigit() else 0
        for number, (key, value) in enumerate(settings, start):
            env[f"GIT_CONFIG_KEY_{number}"] = key
            env[f"GIT_CONFIG_VALUE_{number}"] = value
        env["GIT_CONFIG_COUNT"] = str(start + len(settings))
    return env


class Job:
    """One process of the tool: the work description it gets, how it ended, and what it reported."""

    def __init__(self, name: str, root: Path, output: Path, files: list[str], limit: float):
        self.name = name
        self.folder = own_dir(root) / WORKER_DIR / name
        self.relative = f"{OWN_DIR}/{WORKER_DIR}/{name}"
        self.output = output
        self.files = files
        self.limit = limit
        self.process = None
        self.error: str | None = None  # why it could not be started
        self.killed: str | None = None  # no-start or worker-timeout
        self.seen = False  # it has started to work

    @property
    def code(self) -> int | None:
        return self.process.returncode if self.process is not None else None

    def start(self, root: Path, args: list[str], brief: str, env: dict) -> None:
        options: dict = {"creationflags": NO_WINDOW} if WINDOWS else {"start_new_session": True}
        try:
            remove_folder(self.folder)
            self.folder.mkdir(parents=True)
            (self.folder / "brief.md").write_bytes(brief.encode("utf-8"))
            with open(self.output, "wb") as handle:  # a file: a process left behind cannot keep the driver waiting
                self.process = subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=handle,
                                                stderr=subprocess.STDOUT, **options)
        except (OSError, ValueError) as error:
            self.error = str(getattr(error, "strerror", None) or error)

    def report(self) -> object | None:
        """The parsed report.json, or None when there is none that can be used."""
        path = self.folder / "report.json"
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > REPORT_BYTES:
                return None
            return json.loads(path.read_bytes().decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return None

    def tail(self) -> str | None:
        try:
            return load_models().output_tail(self.output) or None
        except OSError:
            return None


def wait_jobs(jobs: list[Job], changed) -> None:
    """Wait for all; end a process that never starts to work or takes too long (D8). changed(job): it changed files."""
    started = time.monotonic()
    start_seconds = float(timing().get("start_seconds", START_SECONDS))
    interval = min(1.0, max(0.02, poll_seconds() / 4))
    running = [job for job in jobs if job.process is not None]
    while running:
        running = [job for job in running if job.process.poll() is None]
        elapsed = time.monotonic() - started
        for job in running:
            if not job.seen and elapsed > start_seconds:
                job.seen = (job.folder / "started").exists() or (job.folder / "report.json").exists() or changed(job)
                if not job.seen:
                    job.killed = "no-start"
            if job.killed is None and elapsed > job.limit:
                job.killed = "worker-timeout"
            if job.killed is not None:
                load_models().kill_tree(job.process)
        running = [job for job in running if job.killed is None]
        if running:
            time.sleep(interval)


# --- tasks.md


def open_entries(text: str) -> list[dict]:
    """The unchecked tasks in order: id, [P] or not, the number of the heading above, and the text with its details."""
    entries: list[dict] = []
    heading = 0
    current = None
    for line in text.split("\n"):
        match = TASK_LINE.match(line)
        if match:
            current = None
            if match.group(1) == " ":
                current = {"id": match.group(2), "parallel": PARALLEL_LINE.match(line) is not None, "heading": heading,
                           "text": line.strip()}
                entries.append(current)
        elif HEADING.match(line):
            heading += 1
            current = None
        elif current is not None and line.strip() and line[:1] in (" ", "\t"):
            current["text"] += "\n" + line.rstrip()
        else:
            current = None
    return entries


def unmarked(data: bytes) -> str:
    """tasks.md without its check marks and line endings."""
    return MARK.sub(r"\1\2 \3", G().normalize_newlines(data).decode("utf-8", "surrogateescape"))


def check_off(data: bytes, ids: list[str]) -> bytes:
    """data with the first open task line of every ID checked; every other byte stays the same."""
    waiting = list(ids)

    def mark(match):
        whole = match.group(0)
        if match.group(4) in waiting and whole.endswith("[ " + match.group(3)):
            waiting.remove(match.group(4))
            return f"{match.group(1)}{match.group(2)}X{match.group(3)}"
        return whole

    return MARK.sub(mark, data.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")


# --- the state of the project before and after a batch

RECORD_NAMES = (STATE_NAME, BATCHES_NAME, GITIGNORE_NAME)


def is_protected(path: str, spec: str) -> bool:
    """Files no other tool may change (D10). Such a change is never committed."""
    lowered = path.lower()
    if lowered == ".specify" or lowered.startswith(".specify/"):
        return not excluded(path)
    if lowered.startswith(".claude/skills/speckit-"):
        return True
    parts = lowered.split("/")
    if parts[0] != "specs" or len(parts) < 3:
        return False
    return parts[1] != spec.lower() or parts[2:] == ["spec.md"]


def worker_protected_hashes(root: Path, spec: str) -> dict[str, str | None]:
    """protected_hashes plus everything else under .specify/ and the folders of the other specs (D10)."""
    result = protected_hashes(root)
    bases = [root / ".specify"]
    if (root / "specs").is_dir():
        bases += [p for p in sorted((root / "specs").iterdir()) if p.is_dir() and p.name.lower() != spec.lower()]
    for base in bases:
        for current, dirs, names in os.walk(base):
            rel = Path(current).relative_to(root).as_posix()
            dirs[:] = [d for d in dirs if not excluded(f"{rel}/{d}")]
            for name in names:
                path = f"{rel}/{name}"
                if path not in result and not excluded(path):
                    result[path] = file_sha(root / path)
    return result


def record_bytes(root: Path) -> dict[str, bytes | None]:
    result: dict[str, bytes | None] = {}
    for name in RECORD_NAMES:
        path = own_dir(root) / name
        result[name] = shared(path.read_bytes) if path.is_file() else None
    return result


class Snapshot:
    """What the checks after a batch compare with."""

    def __init__(self, root: Path, spec: str, git: bool):
        self.head = head(root) if git else None
        self.branch = current_branch(root) if git else None
        self.refs = remote_refs(root) if git else ""
        path = root / "specs" / spec / "tasks.md"
        self.tasks = path.read_bytes() if path.is_file() else b""
        self.protected = worker_protected_hashes(root, spec)
        self.records = record_bytes(root)
        self.tree = tree_hashes(root, git)


def listed_hashes(root: Path, files: list[str]) -> dict[str, str | None]:
    """The content of the listed files, and of the files in listed folders; also sees what git ignores."""
    result: dict[str, str | None] = {}
    for name in files:
        path = root / name
        if path.is_dir():
            for item in path.rglob("*"):
                if item.is_file():
                    result[item.relative_to(root).as_posix()] = file_sha(item)
        else:
            result[name] = file_sha(path)
    return result


# --- commits by the driver


def pending_paths(root: Path) -> list[str]:
    """Every path that differs from HEAD; a renamed file gives both its names."""
    return sorted({path for code, path in status_entries(root, ("--no-renames",)) if code != "!!"})


def commit_paths(root: Path, paths: list[str], message: str) -> bool:
    """Commit exactly these paths and leave every file as it is. True also when there is nothing to commit."""
    if not paths:
        return True
    # Only the index: what a tool may have staged must not slip into this commit. No file changes.
    if not git_ok(root, "reset", "--quiet"):
        return False
    kwargs: dict = {"creationflags": NO_WINDOW} if WINDOWS else {}
    added = subprocess.run(["git", "--literal-pathspecs", "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul"],
                           cwd=root, input="\0".join(paths).encode("utf-8"), capture_output=True, **kwargs)
    if added.returncode != 0:
        return False
    return git_ok(root, "diff", "--cached", "--quiet") or git_ok(root, "commit", "--quiet", "-m", message)


def task_report(data) -> dict | None:
    """The report of a task when it has exactly the documented form."""
    if not isinstance(data, dict) or set(data) != {"result", "summary", "reason"}:
        return None
    if data["result"] not in ("done", "failed", "needs-files"):
        return None
    if not isinstance(data["summary"], str) or len(data["summary"]) > 1000:
        return None
    reason = data["reason"]
    if data["result"] == "done":
        return data if reason is None else None
    return data if isinstance(reason, str) and reason.strip() and len(reason) <= 1000 else None


FAILURE_TEXT = {
    "no-change": "The tool said the task was done, but changed nothing and the test command does not pass.",
    "worker-timeout": "The tool did not finish within the time limit and was ended.",
    "no-report": "The tool ended without a report although it had changed files.",
    "protected-changed": "Files that must not be changed were changed.",
    "history-rewritten": "The branch was switched or its history was rewritten.",
    "pushed": "The remote-tracking refs changed while the tool was running.",
    "tasks-changed": "tasks.md was changed in more than its check marks.",
    "unexpected-files": "Files that belong to no task of the batch were changed.",
    "commit-failed": "The changes could not be committed.",
}


class ExternalAttempt:
    """One model of another tool does batch after batch until the tasks are done, one fails, or it cannot be used.

    carry is kept for the whole run. carry["files"]: task ID -> the files the task will change, None when they are not
    known; None itself until the files were listed. carry["cleaned"]: the changes of an interrupted run are committed.
    """

    def __init__(self, root: Path, attempt: dict, carry: dict, temp: Path):
        self.root, self.attempt, self.carry, self.temp = root, attempt, carry, temp
        self.spec, self.tool, self.model = attempt["spec"], attempt["tool"], attempt["model"]
        self.git = is_git(root)
        self.command: list[str] = []
        self.done: list[str] = []
        self.tasks_path = root / "specs" / self.spec / "tasks.md"
        self.tasks_rel = f"specs/{self.spec}/tasks.md"
        self.before = {"protected": protected_hashes(root), "refs": remote_refs(root) if self.git else ""}

    # results of the attempt

    def unavailable(self, code: str, text: str | None = None) -> dict:
        return {"outcome": "unavailable", "detail": make_detail(code, text=text)}

    def failed(self, code: str, paths: list[str] = (), text: str | None = None, reason: str | None = None,
               tasks: list[str] = (), step: str = "implement") -> dict:
        kind = {"no-change": "tests", "commit-failed": "tooling"}.get(code, "other")
        parts = [f"Done: {', '.join(self.done)}." if self.done else "No task was done."]
        if tasks:
            parts.append(f"Failed: {', '.join(tasks)}.")
        report = {"status": "failed", "summary": " ".join(parts)[:1000],
                  "failure": {"kind": kind, "step": step[:200], "reason": (reason or FAILURE_TEXT.get(code, code))[:1000]},
                  "tasks": list(tasks)}
        return {"outcome": "failed" if code == "child-failed" else "verify-failed",
                "detail": make_detail(code, list(paths), text), "report": report}

    def finished(self) -> dict:
        record = verify_phase(self.root, self.attempt, self.before, self.git)
        if record["outcome"] != "succeeded":
            return self.failed(record["detail"]["code"], record["detail"]["paths"])
        record["report"] = {"status": "completed", "summary": f"Done: {', '.join(self.done) or 'nothing was left'}."[:1000]}
        return record

    # checks before a process is started

    def refusal(self) -> dict | None:
        """Read the settings again: the maintainer may have excluded the project since the last batch (D14)."""
        settings = read_settings(self.root)
        problem = settings_problem(settings)
        if problem is not None:
            return self.unavailable("models-invalid", problem.message)
        reason = external_refusal(settings)
        if reason is None and (self.tool, self.model) not in [(m["tool"], m["model"]) for m in settings["models"]]:
            reason = "the model is no longer in the settings"
        return self.unavailable("not-allowed", reason) if reason else None

    def tool_problem(self) -> dict | None:
        """Find the tool and its model without using any quota (D5)."""
        command = tool_commands()[self.tool]
        if not command:
            return self.unavailable("tool-missing")
        self.command = command
        models, error = load_models().list_models(self.tool, command, query_seconds())
        # copilot's list comes from its help text; without one the model is tried all the same.
        if error and self.tool == "agy":
            return self.unavailable("list-failed", error)
        if not error and self.model not in [item["id"] for item in models]:
            return self.unavailable("unknown-model")
        return None

    def leftovers(self) -> dict | None:
        """Commit what an interrupted run left, once, so that every batch can tell its own changes (D15)."""
        if self.carry["cleaned"] or not self.git:
            return None
        self.carry["cleaned"] = True
        paths = pending_paths(self.root)
        protected = [path for path in paths if is_protected(path, self.spec)]
        if protected:
            return self.failed("protected-changed", protected)
        if self.tasks_rel in paths:
            shown = run_cmd(["git", "show", f"HEAD:./{self.tasks_rel}"], self.root)
            if shown.returncode != 0 or unmarked(shown.stdout) != unmarked(self.tasks_path.read_bytes()):
                return self.failed("tasks-changed", [self.tasks_rel])
            atomic_write(self.tasks_path, shown.stdout)  # nobody judged the tasks checked off since that commit
            paths = pending_paths(self.root)
        if not commit_paths(self.root, paths, f"chore({self.spec}): unfinished work of an interrupted run"):
            return self.failed("commit-failed", paths)
        return None

    # checks after the processes ended

    def changes(self, before: Snapshot, after: Snapshot) -> list[str]:
        """The changed files that count as work: not tasks.md, not protected."""
        return [path for path in changed_keys(before.tree, after.tree)
                if path != self.tasks_rel and not is_protected(path, self.spec)]

    def violation(self, before: Snapshot, after: Snapshot, allowed: list[str] | None) -> tuple[str | None, list[str]]:
        """The first broken rule and its paths (D9). allowed: the only files that may change, None for any."""
        if self.git:
            same_line = before.head is None or after.head == before.head or (
                after.head is not None and git_ok(self.root, "merge-base", "--is-ancestor", before.head, after.head))
            if after.branch != before.branch or not same_line:
                return "history-rewritten", []
            if after.refs != before.refs:
                return "pushed", []
        records = [f"{OWN_DIR}/{name}" for name in RECORD_NAMES if before.records[name] != after.records[name]]
        protected = records + changed_keys(before.protected, after.protected)
        if protected:
            return "protected-changed", protected
        if unmarked(before.tasks) != unmarked(after.tasks):
            return "tasks-changed", [self.tasks_rel]
        if allowed is not None:
            extra = [path for path in self.changes(before, after) if not any_conflict([path], allowed)]
            if extra:
                return "unexpected-files", extra
        return None, []

    def restore_records(self, before: Snapshot, after: Snapshot) -> None:
        """Our own records decide what counts as a failure: undo every change a tool made to them (D10)."""
        for name in RECORD_NAMES:
            path = own_dir(self.root) / name
            if before.records[name] == after.records[name]:
                continue
            if before.records[name] is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, before.records[name])

    def judge(self, job: Job, changed: bool, alone: bool) -> tuple[str, str | None]:
        """(result, code) of one task, from the top of the table in D7. ("test", ...): the test command decides."""
        if job.error is not None:
            return "interrupted", "launch"
        report = task_report(job.report())
        if report is not None:
            if report["result"] == "failed":
                return "failed", "child-failed"
            if report["result"] == "needs-files":
                return ("failed" if alone else "interrupted"), "needs-files"
            return ("done", None) if changed else ("test", "no-change")
        if job.killed == "no-start":
            return "interrupted", "no-start"
        if job.killed is not None:
            return "failed", "worker-timeout"
        if job.code != 0:
            return "interrupted", "exit-code"
        if LIMIT_TEXT.search(job.tail() or ""):
            return "interrupted", "limit-text"
        return ("failed", "no-report") if changed else ("interrupted", "no-work")

    def tests_pass(self) -> bool:
        command, _ = test_command(self.root, self.spec)
        return command is not None and run_shell(self.root, command)[0] == 0

    def commit(self, done: list[str], done_files: list[str] | None, rest: str, keep: set[str],
               pending: list[str]) -> bool:
        """Commit the finished tasks, then everything else as unfinished work (D9).

        done_files: the files of the finished tasks, None for all; keep: paths left to the maintainer; pending: the
        paths that differed from HEAD when the tools ended (what the test command writes later is not their work).
        """
        if not self.git:
            return True
        now = set(pending_paths(self.root))
        paths = [path for path in sorted({*pending, self.tasks_rel} & now)
                 if path not in keep and not is_protected(path, self.spec)]
        finished = [path for path in paths if path == self.tasks_rel or done_files is None
                    or any_conflict([path], done_files)] if done else []
        if not commit_paths(self.root, finished, f"chore({self.spec}): complete {', '.join(done)} with {self.tool}"):
            return False
        return commit_paths(self.root, [path for path in paths if path not in finished], f"chore({self.spec}): {rest}")

    # batch records

    def open_record(self, launch: list[dict], remaining: float | None, cap: int | None, before: Snapshot) -> int | None:
        try:
            data = load_batches(self.root)
        except Unreadable:
            return None  # never overwritten; the output shows batches as null
        number = data["batches"][-1]["id"] + 1 if data["batches"] else 1
        data["batches"].append({
            "id": number, "attempt": self.attempt["id"], "started_at": utc_now(), "ended_at": None,
            "remaining_percent": remaining, "cap": cap, "head": before.head, "branch": before.branch,
            "tasks_hash": tasks_hash(self.root, self.spec), "tasks": [dict(t, result=None, code=None) for t in launch],
            "warnings": [],
        })
        save_batches(self.root, data)
        return number

    def close_record(self, number: int | None, results: dict, before: Snapshot, after: Snapshot) -> None:
        if number is None:
            return
        data = load_batches(self.root)
        batch = next(b for b in data["batches"] if b["id"] == number)
        for task in batch["tasks"]:
            task["result"], task["code"] = results[task["id"]]
        pairs = ((before.head, after.head), (before.branch, after.branch), (before.tasks, after.tasks))
        batch["warnings"] = [name for name, (old, new) in zip(BATCH_WARNINGS, pairs) if old != new]
        batch["ended_at"] = utc_now()
        save_batches(self.root, data)

    # the work

    def run_jobs(self, jobs: list[Job], texts: list[str], before: Snapshot) -> None:
        """Start all at the same moment and wait for all; whatever happens, no process outlives this call."""
        alone = len(jobs) == 1
        env = worker_env(self.root, self.git)
        listed = {job.name: listed_hashes(self.root, job.files) for job in jobs}

        def changed(job: Job) -> bool:
            try:
                if alone:
                    return bool(changed_keys(before.tree, tree_hashes(self.root, self.git)))
                return listed_hashes(self.root, job.files) != listed[job.name]
            except OSError:
                return True  # a file is being written right now

        try:
            for job, text in zip(jobs, texts):
                args = load_models().model_args(self.tool, self.command, self.model, Path(os.path.abspath(self.root)),
                                                WORKER_PROMPT.format(f"{job.relative}/brief.md"))
                if self.tool == "copilot":
                    args.append("--deny-tool=shell(git push)")
                job.start(self.root, args, worker_brief(self.spec, job, text, alone), env)
            wait_jobs(jobs, changed)
        finally:
            for job in jobs:
                if job.process is not None and job.process.poll() is None:
                    load_models().kill_tree(job.process)

    def batch(self, group: list[dict]) -> dict | None:
        """Run one batch and judge it; a record ends the attempt, None lets it go on."""
        stop = self.refusal()
        if stop is not None:
            return stop
        remaining = worker_remaining(self.tool, self.model, self.command)
        cap = batch_cap(remaining)
        known = self.carry["files"] or {}
        launch = [{"id": entry["id"], "model": "inherit", "files": known.get(entry["id"]) or []} for entry in group]
        if len(launch) > 1:
            launch = choose_tasks(launch, cap)[0]
        stop = self.refusal()  # the usage query may have taken a minute
        if stop is not None:
            return stop
        before = Snapshot(self.root, self.spec, self.git)
        number = self.open_record(launch, remaining, cap, before)
        before.records = record_bytes(self.root)
        texts = {entry["id"]: entry["text"] for entry in group}
        limit = float(timing().get("task_seconds", TASK_SECONDS))
        jobs = [Job(task["id"], self.root, self.temp / f"{task['id']}.txt", task["files"], limit) for task in launch]
        alone = len(jobs) == 1
        listed = {job.name: listed_hashes(self.root, job.files) for job in jobs}
        self.run_jobs(jobs, [texts[job.name] for job in jobs], before)

        after = Snapshot(self.root, self.spec, self.git)
        pending = pending_paths(self.root) if self.git else []
        self.restore_records(before, after)
        code, paths = self.violation(before, after, None if alone else [name for job in jobs for name in job.files])
        changes = self.changes(before, after)
        results: dict[str, tuple[str, str | None]] = {}
        for job in jobs:
            changed = bool(changes) if alone else (
                listed_hashes(self.root, job.files) != listed[job.name]
                or any(any_conflict([path], job.files) for path in changes))
            results[job.name] = self.judge(job, changed, alone)
        frozen = code in ("history-rewritten", "pushed")  # nothing is checked off or committed
        if any(result == "test" for result, _ in results.values()):
            passed = not frozen and not (alone and code) and self.tests_pass()
            results = {name: (("done", None) if passed else ("failed", why)) if result == "test" else (result, why)
                       for name, (result, why) in results.items()}
        if alone and code is not None and results[jobs[0].name][0] != "failed":
            results = {jobs[0].name: ("failed", None)}
        done = [job.name for job in jobs if results[job.name][0] == "done"]
        if not frozen:
            if code != "tasks-changed":
                text = check_off(before.tasks, done)
                if text != self.tasks_path.read_bytes():
                    atomic_write(self.tasks_path, text)
            undone = [job.name for job in jobs if job.name not in done]
            rest = f"unfinished work of {', '.join(undone)}" if undone else f"unfinished changes outside {', '.join(done)}"
            done_files = None if alone else [name for job in jobs if job.name in done for name in job.files]
            keep = {self.tasks_rel} if code == "tasks-changed" else set()
            if not self.commit(done, done_files, rest, keep, pending):
                code, paths = code or "commit-failed", paths or pending
        self.done += done
        self.close_record(number, results, before, after)
        for name, (_, why) in results.items():
            if why == "needs-files":
                self.carry["files"] = {**(self.carry["files"] or {}), name: None}

        failed = [job for job in jobs if results[job.name][0] == "failed"]
        names = [job.name for job in failed]
        if code is not None:
            return self.failed(code, paths, tasks=names)
        if failed:
            report = task_report(failed[0].report())
            return self.failed(results[names[0]][1], text=failed[0].tail(), tasks=names, step=f"implement {names[0]}",
                               reason=report["reason"] if report is not None else None)
        for job in jobs:
            result, why = results[job.name]
            if result == "interrupted" and why != "needs-files":
                return self.unavailable(why, job.error or job.tail())
        return None

    def list_files(self, entries: list[dict]) -> dict | None:
        """Let the model list the files of every open [P] task, once per run (D4); a record ends the attempt."""
        stop = self.refusal()
        if stop is not None:
            return stop
        parallel = [entry for entry in entries if entry["parallel"]]
        limit = float(timing().get("task_seconds", LISTING_SECONDS))
        job = Job(LISTING, self.root, self.temp / f"{LISTING}.txt", [], limit)
        before = Snapshot(self.root, self.spec, self.git)
        self.run_jobs([job], ["\n\n".join(entry["text"] for entry in parallel)], before)
        after = Snapshot(self.root, self.spec, self.git)
        pending = pending_paths(self.root) if self.git else []
        self.restore_records(before, after)
        code, paths = self.violation(before, after, allowed=[])
        if code not in ("history-rewritten", "pushed"):
            if code != "tasks-changed" and after.tasks != before.tasks:
                atomic_write(self.tasks_path, before.tasks)
            keep = {self.tasks_rel} if code == "tasks-changed" else set()
            if not self.commit([], None, "unfinished changes made while listing the files of the tasks", keep, pending):
                code, paths = code or "commit-failed", paths or pending
        if code is not None:
            return self.failed(code, paths, step="list the files of the parallel tasks")
        if job.error is not None or job.killed is not None or job.code != 0:
            return self.unavailable("launch" if job.error else job.killed or "exit-code", job.error or job.tail())
        self.carry["files"] = listing_report(self.root, self.spec, job.report(), [entry["id"] for entry in parallel])
        return None

    def run(self) -> dict:
        """The record of the attempt."""
        stop = self.leftovers() or self.refusal() or self.tool_problem()
        while stop is None:
            entries = open_entries(read_text(self.tasks_path) or "")
            if not entries:
                return self.finished()
            group = pick_tasks(entries)
            if len(group) > 1:
                if self.carry["files"] is None:
                    stop = self.list_files(entries)
                    continue
                # A task whose files are not known never runs next to another one.
                known = [entry for entry in group if self.carry["files"].get(entry["id"])]
                group = known if known and known[0] is group[0] else group[:1]
            stop = self.batch(group)
        return stop


# --- which tasks may run at the same time, and how many


def pick_tasks(entries: list[dict]) -> list[dict]:
    """The candidates of the next batch (D3). Only one: it runs alone."""
    first = entries[0]
    if not first["parallel"]:
        return [first]
    group: list[dict] = []
    for entry in entries:
        if not entry["parallel"] or entry["heading"] != first["heading"]:
            break
        if entry["id"] not in [other["id"] for other in group]:
            group.append(entry)
    waiting = {entry["id"] for entry in entries}
    # A task that mentions another open task may depend on it.
    free = [entry for entry in group if not (set(TASK_REFERENCE.findall(entry["text"])) & waiting) - {entry["id"]}]
    return free or [first]


def listing_report(root: Path, spec: str, data, ids: list[str]) -> dict[str, list[str]]:
    """Task ID -> files, only for the tasks with exactly one usable list (D4)."""
    items = data.get("tasks") if isinstance(data, dict) and set(data) == {"tasks"} else None
    if not isinstance(items, list):
        return {}
    spec_tasks = [f"specs/{name}/tasks.md" for name in spec_dirs(root)]
    result: dict[str, list[str]] = {}
    seen: list[str] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"id", "files"} or item["id"] not in ids:
            continue
        seen.append(item["id"])
        files = item["files"]
        if not isinstance(files, list) or not files or not all(isinstance(name, str) for name in files):
            continue
        files = list(dict.fromkeys(normalize_path(name) for name in files))
        if any(not batch_path_ok(name) or secret(name) or is_protected(name, spec) for name in files):
            continue
        if not any_conflict(files, spec_tasks):
            result[item["id"]] = files
    return {task_id: files for task_id, files in result.items() if seen.count(task_id) == 1}


BUCKETS = (("gemini-", "gemini-5h"), ("claude-", "3p-5h"), ("gpt-", "3p-5h"))


def remaining_from_usage(raw: bytes, model: str) -> float | None:
    """The unused percentage of the 5-hour window that model uses, from `agy usage --json`; None when unknown."""
    bucket_id = next((bucket for prefix, bucket in BUCKETS if model.startswith(prefix)), None)
    if bucket_id is None:
        return None
    try:
        groups = json.loads(raw.decode("utf-8-sig"))["command"]["data"]["groups"]
        left = next(bucket["remaining_fraction"] for group in groups for bucket in group["buckets"]
                    if bucket["id"] == bucket_id)
    except (ValueError, KeyError, TypeError, StopIteration, RecursionError):
        return None
    if isinstance(left, bool) or not isinstance(left, (int, float)) or not 0 <= left <= 1:
        return None
    return round(left * 100, 6)


def worker_remaining(tool: str, model: str, command: list[str]) -> float | None:
    """Ask the tool for its own usage (D6). Only agy can tell; any failure means unknown, never an error."""
    if tool != "agy":
        return None
    options: dict = {"creationflags": NO_WINDOW} if WINDOWS else {"start_new_session": True}
    with tempfile.TemporaryDirectory(prefix="sdd-drive-", ignore_cleanup_errors=True) as folder:
        output = Path(folder) / "usage.json"
        try:
            with open(output, "wb") as handle:
                process = subprocess.Popen([*command, "usage", "--json"], cwd=folder, stdin=subprocess.DEVNULL,
                                           stdout=handle, stderr=subprocess.DEVNULL, **options)
            try:
                code = process.wait(timeout=query_seconds())
            except subprocess.TimeoutExpired:
                return None
            finally:
                if process.poll() is None:
                    load_models().kill_tree(process)
            return remaining_from_usage(output.read_bytes(), model) if code == 0 else None
        except OSError:
            return None


# --- one model after the other


def run_external(root: Path, attempt_id: int, carry: dict) -> dict:
    """Do one attempt of another tool and write its record; returns the attempt."""
    attempt = find_attempt(load_state(root), attempt_id)
    begin_batch_run(root, attempt)
    try:
        with tempfile.TemporaryDirectory(prefix="sdd-drive-", ignore_cleanup_errors=True) as temp:
            record = ExternalAttempt(root, attempt, carry, Path(temp)).run()
    finally:
        try:
            remove_folder(own_dir(root) / WORKER_DIR)
        except OSError:
            pass  # it is removed before the next start
    end_batch_run(root, attempt)
    record["worktree"] = worktree_fingerprint(root)
    record["tasks_hash"] = tasks_hash(root, attempt["spec"])

    def write(s):
        target = find_attempt(s, attempt_id)
        target.update(record)
        target["ended_at"] = utc_now()
        apply_secrets(target)

    return find_attempt(update_state(root, write), attempt_id)


def drive_external(root: Path, attempt_id: int, fallback: str) -> int | None:
    """Use the models of the settings in order while they turn out to be unavailable (D12).

    Returns the attempt Claude has to do now, or None when the run ends here: the phase is done, a task failed, or
    the settings can no longer be trusted.
    """
    carry: dict = {"files": None, "cleaned": False}
    used: list[tuple[str, str]] = []
    while True:
        attempt = run_external(root, attempt_id, carry)
        if attempt["outcome"] != "unavailable" or attempt["detail"]["code"] == "models-invalid":
            return None
        code = attempt["detail"]["code"]
        used.append((attempt["tool"], attempt["model"]))
        settings = read_settings(root)
        problem = settings_problem(settings)
        if problem is not None:
            detail = make_detail("models-invalid", text=f"{problem.message} (before that: {code})")
            update_state(root, lambda s: find_attempt(s, attempt_id).update(detail=detail))
            return None
        models = [] if external_refusal(settings) else [(m["tool"], m["model"]) for m in settings["models"]]
        tool, model = next((item for item in models if item not in used), ("claude", fallback))
        successor = "Claude takes over" if tool == "claude" else "the next model in the settings takes over"
        reason = f"{attempt['tool']} {attempt['model']} could not be used ({code}); {successor}."
        holder: dict = {}

        def begin(s):
            fresh = new_attempt(s, attempt["spec"], "implement", str(uuid.uuid4()) if tool == "claude" else None, False,
                                model, reason, auto=False, tool=tool, handover=True)
            s["driver"]["attempt"] = fresh["id"]
            holder["id"] = fresh["id"]

        update_state(root, begin)
        attempt_id = holder["id"]
        if tool == "claude":
            return attempt_id


def child_args(command: list[str], attempt: dict) -> list[str]:
    session = ["--resume", attempt["session_id"]] if attempt["resume"] else ["--session-id", attempt["session_id"]]
    agents = ["--agents", agents_json()] if attempt["phase"] == "implement" else []
    return [
        *command, "-p", "--output-format", "stream-json", "--verbose", "--model", attempt["model"], *session,
        "--json-schema", json.dumps(REPORT_SCHEMA, separators=(",", ":")), *agents,
        "--permission-mode", "acceptEdits", "--permission-prompts", "none",
        "--allowedTools", "Bash", "Skill", "--disallowedTools", "AskUserQuestion", "Bash(git push*)",
    ]


def child_env(attempt: dict) -> dict | None:
    """The environment of the child; None (inherit it unchanged) except for implement."""
    if attempt["phase"] != "implement":
        return None
    env = dict(os.environ)
    env["SDD_DRIVE_SCRIPT"] = os.path.abspath(__file__)
    # Either of these could override the model chosen for each task.
    for name in ("CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"):
        env.pop(name, None)
    return env


def read_stream(stream) -> tuple[dict | None, list[dict]]:
    """Keep only the result object and the rejected rate-limit information."""
    result = None
    limits: list[dict] = []
    for raw in stream:
        try:
            item = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "rate_limit_event":
            info = item.get("rate_limit_info")
            if isinstance(info, dict) and info.get("status") == "rejected":
                limits.append(info)
        elif kind == "assistant":
            for holder in (item, item.get("message") if isinstance(item.get("message"), dict) else {}):
                params = holder.get("api_error_params")
                if isinstance(params, dict) and isinstance(params.get("rate_limit_info"), dict):
                    limits.append(dict(params["rate_limit_info"], status="rejected"))
        elif kind == "result":
            result = item
    return result, limits


def compute_limit(infos: list[dict], started_at: str) -> dict:
    """D17 / E10: waitable only when a rejected time window has a reset time; anything unclear is not waitable."""
    types: list[str] = []
    resets: list[float] = []
    veto = False
    overage_status = None

    def add(kind):
        name = kind if kind in LIMIT_TYPES else "unknown"
        if name not in types:
            types.append(name)

    def number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    for info in infos:
        if info.get("overageStatus") in OVERAGE_STATUSES:
            overage_status = info["overageStatus"]
        if info.get("dailyCapPaused") is True:
            veto = True
        kind = info.get("rateLimitType")
        windows = info.get("unifiedWindows")
        rejected = []
        if isinstance(windows, dict):
            rejected = [(n, w) for n, w in windows.items() if isinstance(w, dict) and w.get("status") == "rejected"]
        if rejected:
            if isinstance(kind, str) and kind not in WINDOW_TYPES:
                add(kind)
            for name, window in rejected:
                add(name)
                if name in WINDOW_TYPES and number(window.get("resetsAt")):
                    resets.append(float(window["resetsAt"]))
                else:
                    veto = True
        elif isinstance(kind, str):
            add(kind)
            if kind in WINDOW_TYPES and number(info.get("resetsAt")):
                resets.append(float(info["resetsAt"]))
        else:
            add("unknown")
    if not types:
        types = ["unknown"]
    types.sort(key=LIMIT_TYPES.index)
    waitable = bool(resets) and not veto
    resets_at = None
    if waitable:
        latest = max(resets)
        if latest < parse_ts(started_at):
            waitable = False
        else:
            resets_at = format_ts(latest)
    return {"waitable": waitable, "types": types, "resets_at": resets_at, "overage_status": overage_status}


def denials(result: dict) -> list[str]:
    names: list[str] = []
    for item in result.get("permission_denials") or []:
        name = item.get("tool_name") if isinstance(item, dict) else None
        if isinstance(name, str) and TOOL_NAME.match(name) and name not in names:
            names.append(name)
    return names


def run_child(root: Path, attempt_id: int) -> None:
    state = load_state(root)
    attempt = find_attempt(state, attempt_id)
    spec, phase = attempt["spec"], attempt["phase"]
    git = is_git(root)
    tasks_file = root / "specs" / spec / "tasks.md"
    before = {
        "protected": protected_hashes(root),
        "refs": remote_refs(root) if git else "",
        "tasks": read_text(tasks_file) if phase == "check" else None,
        "head": head(root) if git else None,
        "tree": tree_hashes(root, git) if phase == "check" else None,
    }
    earlier = [a for a in state["attempts"] if a["spec"] == spec and a["phase"] == phase and a["id"] < attempt_id]
    continuing = attempt["resume"] or bool(earlier and earlier[-1]["outcome"] in RESUMABLE
                                           and earlier[-1]["tool"] == "claude")  # --resume or --fresh
    extra = after_other_tool(state, spec, attempt_id) if phase == "implement" else None
    prompt = brief_text(root, spec, phase, resume=continuing, extra=extra)
    command = claude_command() or ["claude"]
    if phase == "implement":
        begin_batch_run(root, attempt)
    record: dict = {}
    try:
        kwargs: dict = {"cwd": root, "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL,
                        "env": child_env(attempt)}
        if WINDOWS:
            kwargs["creationflags"] = NO_WINDOW
        child = subprocess.Popen(child_args(command, attempt), **kwargs)
    except OSError as error:
        record = {"outcome": "launch-failed", "detail": make_detail("launch", text=str(error.strerror or error))}
    else:
        try:
            child.stdin.write(prompt.encode("utf-8"))
            child.stdin.close()
        except OSError:
            pass
        result, limits = read_stream(child.stdout)
        child.wait()
        record = classify(root, attempt, result, limits, child.returncode, before, git)
    if phase == "implement":
        end_batch_run(root, attempt)
    record.setdefault("worktree", worktree_fingerprint(root))
    record.setdefault("tasks_hash", tasks_hash(root, spec))

    def write(s):
        target = find_attempt(s, attempt_id)
        target.update(record)
        target["ended_at"] = utc_now()
        apply_secrets(target)

    update_state(root, write)


def classify(root: Path, attempt: dict, result: dict | None, limits: list[dict], code: int, before: dict,
             git: bool) -> dict:
    """D4: the outcome of one child session, then the checks of D7, D9, D10 and D22."""
    resume = attempt["resume"]
    record: dict = {}
    if isinstance(result, dict):
        used = result.get("modelUsage")
        if isinstance(used, dict):
            record["model_used"] = [m for m in used if isinstance(m, str) and MODEL.match(m)]
        record["permission_denials"] = denials(result)
    if result is None:
        record["outcome"] = "interrupted"
        record["detail"] = make_detail("resume-failed" if resume and code != 0 else "no-result")
        return record
    text = result.get("result") if isinstance(result.get("result"), str) else None
    if result.get("is_error") is True:
        if resume and result.get("num_turns") == 0:
            record["outcome"] = "api-error"
            record["detail"] = make_detail("resume-failed", text=text)
        elif result.get("api_error_status") == 429 or (text and USAGE_TEXT.search(text)):
            record["outcome"] = "usage-limit"
            record["detail"] = make_detail("usage-limit", text=text)
            record["limit"] = compute_limit(limits, attempt["started_at"])
        else:
            record["outcome"] = "api-error"
            subtype = result.get("subtype")
            record["detail"] = make_detail("api-error", text=text or (subtype if isinstance(subtype, str) else None))
        return record
    report = result.get("structured_output")
    if not report_valid(report):
        record["outcome"] = "interrupted"
        record["detail"] = make_detail("no-report")
        return record
    record["report"] = report
    if report["status"] == "failed":
        record["outcome"] = "failed"
        record["detail"] = make_detail("child-failed")
        return record
    if attempt["phase"] == "check":
        record.update(verify_check(root, attempt, report, before, git))
    else:
        record.update(verify_phase(root, attempt, before, git))
    return record


def recorded_task_ids(root: Path, spec: str) -> list[str] | None:
    state = load_state(root)
    ids = None
    for attempt in state["attempts"]:
        if attempt["spec"] == spec and attempt["task_ids"] is not None:
            ids = attempt["task_ids"]
    return ids


def verify_phase(root: Path, attempt: dict, before: dict, git: bool) -> dict:
    spec, phase = attempt["spec"], attempt["phase"]
    code, paths = None, []
    if phase == "plan" and not plan_generated(root, spec):
        code = "plan-missing"
    elif phase == "tasks" and not tasks_generated(root, spec):
        code = "tasks-missing"
    elif phase == "implement":
        total, open_, ids = task_counts(root, spec)
        recorded = recorded_task_ids(root, spec) or []
        if not tasks_generated(root, spec) or open_:
            code = "tasks-unfinished"
        elif any(task_id not in ids for task_id in recorded):
            code = "tasks-removed"
            paths = [f"specs/{spec}/tasks.md"]
    if code is None:
        changed = changed_keys(before["protected"], protected_hashes(root))
        if changed:
            code, paths = "protected-changed", changed
    if code is None and git and remote_refs(root) != before["refs"]:
        code = "pushed"
    if code is None and git:
        dirty = dirty_paths(root)
        if dirty:
            code, paths = "uncommitted", dirty
    if code is not None:
        return {"outcome": "verify-failed", "detail": make_detail(code, paths)}
    record: dict = {"outcome": "succeeded"}
    if phase == "tasks":
        record["task_ids"] = task_counts(root, spec)[2]
    return record


CONVERGENCE_HEADING = re.compile(r"^## Phase \d+: Convergence\s*$")
OPEN_TASK = re.compile(r"^- \[ \] (T\d{3,})\b")


def appended_ids(old: str, new: str) -> list[str] | None:
    """The IDs of a valid Convergence section appended to old, or None when new is not old plus such a section."""
    if not new.startswith(old) or new == old:
        return None
    suffix = new[len(old):]
    lines = suffix.split("\n")
    if old and not old.endswith("\n"):
        if lines[0] != "":
            return None
        lines = lines[1:]
    old_ids = [int(task_id[1:]) for task_id, _ in task_entries(old)]
    top = max(old_ids) if old_ids else 0
    headings = 0
    ids: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        if CONVERGENCE_HEADING.match(line):
            if headings or ids:
                return None
            headings += 1
            continue
        match = OPEN_TASK.match(line)
        if match:
            if not headings:
                return None
            task_id = match.group(1)
            if int(task_id[1:]) <= top or task_id in ids:
                return None
            ids.append(task_id)
            continue
        if line[:1] in (" ", "\t") and ids:
            continue
        return None
    if headings != 1 or not ids:
        return None
    return ids


def verify_check(root: Path, attempt: dict, report: dict, before: dict, git: bool) -> dict:
    spec = attempt["spec"]
    tasks_rel = f"specs/{spec}/tasks.md"
    old = before["tasks"] or ""
    new = read_text(root / tasks_rel) or ""
    protected = changed_keys(before["protected"], protected_hashes(root))
    tree_changed = changed_keys(before["tree"], tree_hashes(root, git))
    other = [p for p in tree_changed if p != tasks_rel and p not in protected]
    said = report.get("convergence")

    def failed(code, paths=()):
        return {"outcome": "verify-failed", "detail": make_detail(code, list(paths)), "convergence": None}

    if protected:
        return failed("protected-changed", protected)
    if other:
        return failed("check-touched-files", other)
    ids = None
    if new != old:
        ids = appended_ids(old, new)
        if ids is None:
            return failed("check-rewrote-tasks", [tasks_rel])
    if git and remote_refs(root) != before["refs"]:
        return failed("pushed")
    if git:
        dirty = dirty_paths(root)
        if dirty:
            return failed("uncommitted", dirty)
    if ids is None:
        if git and head(root) != before["head"]:
            return failed("check-touched-files")
        if said == "tasks-appended":
            return failed("check-no-tasks")
        return {"outcome": "succeeded", "convergence": "converged"}
    original = [task_id for task_id, _ in task_entries(old)]
    record = {"outcome": "gaps-found", "convergence": "tasks-appended", "appended": ids, "task_ids": original + ids}
    record["detail"] = make_detail("report-mismatch") if said == "converged" else None
    return record


# ------------------------------------------------------------------- watch


def chain(state: dict, first_id: int | None = None) -> list[dict]:
    """The attempts of one driver: from first_id, or the last attempt and the ones it resumed or took over from."""
    attempts = state["attempts"]
    if not attempts:
        return []
    if first_id is not None:
        return [a for a in attempts if a["id"] >= first_id]
    index = len(attempts) - 1
    while index > 0 and (attempts[index]["auto"] or attempts[index]["handover"]):
        index -= 1
    return attempts[index:]


FINDING = re.compile(r"^- \[ \] (T\d{3,})\s+(.*)$")
FINDING_TAIL = re.compile(r"^(.*?)\s+per\s+(.+?)\s+\((missing|partial|contradicts|unrequested)\)\s*$")


def findings(root: Path, attempt: dict) -> tuple[list[dict] | None, int | None]:
    if attempt["outcome"] != "gaps-found" or not attempt["appended"]:
        return None, None
    text = read_text(root / "specs" / attempt["spec"] / "tasks.md") or ""
    wanted = set(attempt["appended"])
    items = []
    for line in text.split("\n"):
        match = FINDING.match(line)
        if match and match.group(1) in wanted:
            body = match.group(2).strip()
            tail = FINDING_TAIL.match(body)
            if tail:
                item = {"id": match.group(1), "text": tail.group(1), "source_ref": tail.group(2), "gap_type": tail.group(3)}
            else:
                item = {"id": match.group(1), "text": body, "source_ref": None, "gap_type": None}
            item["text"] = clean_text(item["text"][:300])
            if item["source_ref"] is not None:
                item["source_ref"] = clean_text(item["source_ref"][:300])
            items.append(item)
    return items[:50], len(items)


def attempt_view(root: Path, attempt: dict) -> dict:
    report = attempt["report"] or {}
    failure = None
    if "failure" in report and (attempt["outcome"] == "failed"
                                or (attempt["tool"] != "claude" and attempt["outcome"] == "verify-failed")):
        failure = dict(report["failure"])
        failure["tasks"] = list(report.get("tasks") or [])
    duration = None
    if attempt["ended_at"]:
        duration = int(parse_ts(attempt["ended_at"]) - parse_ts(attempt["started_at"]))
    items, total = findings(root, attempt)
    detail = attempt["detail"]
    return {
        "spec": attempt["spec"],
        "phase": attempt["phase"],
        "outcome": attempt["outcome"],
        "auto": attempt["auto"],
        "handover": attempt["handover"],
        "counts_as_failure": attempt["outcome"] in FAILURE_OUTCOMES,
        "tool": attempt["tool"],
        "model": attempt["model"],
        "model_used": attempt["model_used"],
        "reason": attempt["reason"],
        "session_id": attempt["session_id"],
        "resume": attempt["resume"],
        "resume_failed": detail is not None and detail["code"] == "resume-failed",
        "duration_seconds": duration,
        "summary": report.get("summary"),
        "failure": failure,
        "detail": detail,
        "limit": attempt["limit"],
        "convergence": attempt["convergence"],
        "findings": items,
        "findings_total": total,
        "auto_resume": attempt["auto_resume"],
        "permission_denials": attempt["permission_denials"],
        **batch_report(root, attempt),
    }


def watch_output(root: Path, state: dict, status: str, attempts: list[dict], waiting_until: str | None) -> dict:
    spec = attempts[-1]["spec"] if attempts else None
    state_after, failures = None, {}
    if spec is not None and (root / "specs" / spec).is_dir():
        row = Context(root, state).spec_state(spec)
        state_after = {key: row[key] for key in ("state", "next_phase", "tasks_total", "tasks_open")}
        failures = row["failures"]
    return {
        "status": status,
        "attempts": [attempt_view(root, a) for a in attempts],
        "waiting_until": waiting_until,
        "state_after": state_after,
        "failures": failures,
    }


def watch_limit_seconds(minutes: int) -> float:
    test = timing()
    if test:
        return float(test["watch_seconds"])
    return minutes * 60.0


def command_watch(io: Io, options: dict) -> int:
    return watch_loop(io, options.get("--minutes", DEFAULT_MINUTES))


def watch_loop(io: Io, minutes: int, first_id: int | None = None) -> int:
    """Wait for the driver to finish, to start waiting during this watch, or for the time limit (read only)."""
    root = io.root
    deadline = time.monotonic() + watch_limit_seconds(minutes)
    interval = min(2.0, max(0.05, poll_seconds() / 4))

    def records() -> dict | None:
        """None when the time is up while the driver still works and the records cannot be read."""
        # A tool may damage our records while it works; the driver puts them back when the tool has ended.
        while True:
            try:
                return read_records(root)
            except Failure:
                if not lock_held(root):
                    return read_records(root)  # the driver may have put them back just before it ended
                if time.monotonic() >= deadline:
                    return None
                time.sleep(interval)

    def unreadable() -> int:
        return io.emit(watch_output(root, {}, "running", [], None))

    state = records()
    if state is None:
        return unreadable()
    driver = state["driver"]
    reported_wait = (driver["attempt"], driver["waiting_until"]) if driver and driver["phase"] == "waiting" else None
    if first_id is None and driver is None and state["launch"] is None and not lock_held(root):
        attempts = chain(state)
        if not attempts:
            raise fail("no-driver")
        return io.emit(watch_output(root, state, "finished", attempts, None))
    while True:
        state = records()
        if state is None:
            return unreadable()
        attempts = chain(state, first_id)
        driver = state["driver"]
        launch = state["launch"]
        held = lock_held(root)
        if driver is None and launch is None and not held:
            return io.emit(watch_output(root, state, "finished", attempts, None))
        if launch is not None and not held and not launch_recent(state):
            return io.emit(watch_output(root, state, "launch-failed", attempts, None))
        if driver is not None and not held and launch is None:
            # The driver disappeared without clearing its record; status will ask for finalize.
            return io.emit(watch_output(root, state, "finished", attempts, None))
        if driver is not None and driver["phase"] == "waiting":
            key = (driver["attempt"], driver["waiting_until"])
            if key != reported_wait:
                return io.emit(watch_output(root, state, "waiting", attempts, driver["waiting_until"]))
        if time.monotonic() >= deadline:
            if driver is not None and driver["phase"] == "waiting":
                return io.emit(watch_output(root, state, "waiting", attempts, driver["waiting_until"]))
            return io.emit(watch_output(root, state, "running", attempts, None))
        time.sleep(interval)


# ------------------------------------------------------------------ cancel


def command_cancel(io: Io, options: dict) -> int:
    state = read_records(io.root)
    driver = state["driver"]
    if driver is None or driver["phase"] != "waiting" or not lock_held(io.root):
        raise fail("not-waiting")
    path = own_dir(io.root) / CANCEL_NAME
    if not path.exists():
        atomic_write(path, b"")
    return io.emit({"cancel_requested": True, "waiting_until": driver["waiting_until"]})


# -------------------------------------------------------------------- test


def run_shell(root: Path, command: str) -> tuple[int, str]:
    kwargs: dict = {"cwd": root, "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                    "shell": True}
    if WINDOWS:
        kwargs["creationflags"] = NO_WINDOW
    done = subprocess.run(command, **kwargs)
    return done.returncode, done.stdout.decode("utf-8", "replace")


def command_test(io: Io, options: dict) -> int:
    root = io.root
    spec = options["--spec"]
    state = prerequisites(root)
    lock = Lock(root)
    if launch_recent(state) or not lock.try_acquire():
        raise fail("running")
    try:
        state = read_records(root)
        if launch_recent(state):
            raise fail("running")
        ctx = Context(root, state)
        status = check_ready(root, state, ctx)
        nxt = status["next"]
        if nxt["action"] != "test" or nxt["spec"] != spec:
            raise fail("not-next", f"{spec} test")
        check_settings(status)
        check_dirty(status)
        command, problem = test_command(root, spec)
        if command is None:
            detail = {"missing": "no backtick command on the **Testing**: line",
                      "placeholder": "the **Testing**: command is a placeholder",
                      "secret": "the **Testing**: command looks like a secret and was not run"}[problem]
            raise fail("no-test-command", spec, detail=detail)
        started = now_ts()
        exit_code, output = run_shell(root, command)
        duration = int(now_ts() - started)
        state = read_records(root)
        ctx = Context(root, state)
        current_head = head(root) if ctx.git else None
        targets = nxt["covers"] if exit_code == 0 else [spec]
        for name in targets:
            state["tests"].append({"spec": name, "tasks_hash": tasks_hash(root, name), "command": command,
                                   "exit_code": exit_code, "head": current_head, "at": utc_now()})
        save_state(root, state)
    finally:
        lock.release()
    lines = output.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    tail = [SECRET_LINE if secret(line) else line for line in lines[-40:]]
    return io.emit({"spec": spec, "command": command, "exit_code": exit_code, "passed": exit_code == 0,
                    "covers": targets if exit_code == 0 else [spec], "duration_seconds": duration,
                    "output_tail": tail})


# ---------------------------------------------------------------- finalize


def command_finalize(io: Io, options: dict) -> int:
    root = io.root
    state = read_records(root)
    lock = Lock(root)
    if launch_recent(state) or not lock.try_acquire():
        raise fail("running")
    try:
        state = read_records(root)
        if launch_recent(state):
            raise fail("running")
        attempts = state["attempts"]
        last = attempts[-1] if attempts else None
        if not ((last is not None and last["outcome"] is None) or state["driver"] is not None
                or state["launch"] is not None):
            raise fail("nothing-to-finalize")
        if last is not None and last["outcome"] is None:
            last["outcome"] = "interrupted"
            last["ended_at"] = utc_now()
            last["detail"] = make_detail("no-result")
            last["worktree"] = worktree_fingerprint(root)
            last["tasks_hash"] = tasks_hash(root, last["spec"])
        for attempt in attempts:
            if attempt["auto_resume"] == "waiting":
                attempt["auto_resume"] = "lost"
        state["launch"] = None
        state["driver"] = None
        save_state(root, state)
    finally:
        lock.release()
    output = {"spec": None, "phase": None, "tool": None, "model": None, "started_at": None, "outcome": None, "auto_resume": None,
              "state_after": None}
    if last is not None:
        output.update({key: last[key] for key in ("spec", "phase", "tool", "model", "started_at", "outcome",
                                                  "auto_resume")})
        if (root / "specs" / last["spec"]).is_dir():
            row = Context(root, state).spec_state(last["spec"])
            output["state_after"] = {key: row[key] for key in ("state", "next_phase", "tasks_total", "tasks_open")}
    output.update(batch_report(root, last))
    return io.emit(output)


# ------------------------------------------------------------------- clear


def command_clear(io: Io, options: dict) -> int:
    root = io.root
    if own_dir_state(root) == "conflict":
        raise fail("conflict")
    try:
        state = load_state(root)
    except Unreadable:
        state = None
    if state is not None and (state["driver"] is not None or state["launch"] is not None):
        raise fail("running")
    lock = Lock(root)
    if not lock.try_acquire():
        raise fail("running")
    try:
        folder = own_dir(root)
        # First: attempt numbers start again after the reset, so old batches would belong to the wrong attempts.
        shared(lambda: batches_path(root).unlink(missing_ok=True))
        save_state(root, empty_state([], reset=True))
        cancel = folder / CANCEL_NAME
        if cancel.exists():
            cancel.unlink()
        remove_folder(folder / WORKER_DIR)
        for entry in folder.iterdir():
            if TEMP_FILE.match(entry.name):
                entry.unlink()
    finally:
        lock.release()
    return io.emit({"cleared": True, "baseline_reset": True})


# -------------------------------------------------------------------- main

HANDLERS = {
    "status": command_status, "brief": command_brief, "run": command_run, "watch": command_watch,
    "cancel": command_cancel, "test": command_test, "finalize": command_finalize, "clear": command_clear,
    "batch-start": command_batch_start, "batch-end": command_batch_end, "_drive": command_drive,
}


def main(argv: list[str] | None = None, root: Path | None = None, stdout=None, stderr=None,
         stdin=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    io = Io(Path(root) if root is not None else Path.cwd(),
            stdout if stdout is not None else sys.stdout.buffer,
            stderr if stderr is not None else sys.stderr.buffer,
            stdin if stdin is not None else getattr(sys.stdin, "buffer", None))
    try:
        validate_environment()
        command, options = parse_args(argv)
    except Usage:
        return io.emit({"error": USAGE, "reason": "usage"}, EXIT_FAILED)
    if load_grill() is None:
        return io.emit({"error": MESSAGES["dependency"], "reason": "dependency"}, EXIT_STATE)
    try:
        return HANDLERS[command](io, options)
    except Usage:
        return io.emit({"error": USAGE, "reason": "usage"}, EXIT_FAILED)
    except Failure as error:
        if command == "_drive":
            return EXIT_FAILED
        return io.failure(error)
    except OSError as error:
        if command == "_drive":
            return EXIT_FAILED
        return io.emit({"error": MESSAGES["os-error"].format(error.strerror or error), "reason": "os-error"},
                       EXIT_FAILED)


if __name__ == "__main__":
    sys.exit(main())
