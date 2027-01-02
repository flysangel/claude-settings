# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Decide the next step of every spec of a Spec Kit project, register it, verify it and run the tests.

The steps of a spec are plan, tasks, implement, test and check. This script never starts a model: an executor (a
subagent or a worker) does a step, and the coordinator calls start before it and finish after it.

Usage:
    uv run sdd_drive.py status                                   prerequisites, state of every spec, next step
    uv run sdd_drive.py start    --spec <dir> --phase plan|tasks|implement|check --agent claude|agy
                                 [--ignore-checklists]
                                                                 register a step and write its work brief
    uv run sdd_drive.py finish   --id <n> --status completed|failed --summary <text>
                                 [--convergence converged|tasks-appended]
                                 [--kind <kind> --step <text> --failure-reason <text>] [--tasks <ids>]
                                                                 verify the open step and record its result
    uv run sdd_drive.py abandon  --id <n>                        give up the open step; every change stays
    uv run sdd_drive.py test     --spec <dir> --agent claude|agy
                                                                 run the spec's test command and record it

Run it from the root of the target project. Output is one JSON object on stdout.
Nothing runs when this file is imported.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_STATE = 3

# ------------------------------------------------------------------ constants

PHASES = ("plan", "tasks", "implement", "check")
FAILURE_KEYS = ("plan", "tasks", "implement", "test", "check")
PHASE_SKILLS = {"plan": "speckit-plan", "tasks": "speckit-tasks", "implement": "speckit-implement",
                "check": "speckit-converge"}
REQUIRED_SKILLS = tuple(PHASE_SKILLS.values())
AGENT_SKILLS = {"claude": ".claude/skills", "agy": ".agents/skills"}  # where each agent's project skills are

OWN_DIR = ".specify/sdd-drive"
GITIGNORE_NAME = ".gitignore"
STATE_NAME = "state.json"
LOCK_NAME = "lock"
PLAN_INPUTS_NAME = "plan-inputs.json"  # of earlier versions: known, never read, removed
OPEN_STEP_NAME = "open-step.json"
BRIEF_NAME = "brief.md"
TEST_RUN_NAME = "test-run.json"  # who runs the tests, while they run
OWN_FILES = (GITIGNORE_NAME, STATE_NAME, LOCK_NAME, PLAN_INPUTS_NAME, OPEN_STEP_NAME, BRIEF_NAME, TEST_RUN_NAME)
OWN_GITIGNORE = "# Created by sdd-drive. Local run records; never committed.\n*\n"
# atomic_write's temporary files
TEMP_FILE = re.compile(r"^\.(" + "|".join(re.escape(name) for name in OWN_FILES if name != LOCK_NAME) + r")\..+\.tmp$")
FEATURE_JSON = ".specify/feature.json"
PLAN_TEMPLATE = ".specify/templates/plan-template.md"
TASKS_TEMPLATE = ".specify/templates/tasks-template.md"
CONSTITUTION = ".specify/memory/constitution.md"
SPECS_DIR = "specs"
PLAN_INPUT_NAME = "plan-input.md"
DECISIONS_NAME = "decisions.md"

SECRET_TEXT = "(not shown: looks like a secret)"
SECRET_PATH = "(not shown)"
SECRET_LINE = "(line not shown: looks like a secret)"

OUTCOMES = ("succeeded", "failed", "verify-failed", "gaps-found", "abandoned")
FAILURE_OUTCOMES = ("failed", "verify-failed", "gaps-found")
RETRY_OUTCOMES = ("failed", "verify-failed", "abandoned")
PROBLEM_CODES = (
    "plan-missing", "tasks-missing", "tasks-unfinished", "tasks-removed", "protected-changed", "branch-changed",
    "pushed", "uncommitted", "check-no-tasks", "check-rewrote-tasks", "check-touched-files", "report-mismatch",
)
HINT_CODES = ("report-mismatch",)  # problems that do not make a step fail
CONVERGENCES = ("converged", "tasks-appended")
FAILURE_KINDS = ("requirements", "blocked-task", "tests", "tooling", "other")
STEP_LIMIT, TEXT_LIMIT = 200, 1000

ID_FORM = re.compile(r"^[1-9][0-9]{0,8}\Z")
TIME_FORM = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
HASH_FORM = re.compile(r"^sha256:[0-9a-f]{64}$")
HEAD_FORM = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
TASK_ID = re.compile(r"^T\d{3,}$")
SPEC_PREFIX = re.compile(r"^(?:\d{8}-\d{6}|\d{3,})-")  # the same prefixes as spec_number
TASK_LINE = re.compile(r"^\s*- \[( |x|X)\] (T\d{3,})\b")
TIMESTAMP_PREFIX = re.compile(r"^(\d{8}-\d{6})-")
SEQUENTIAL_PREFIX = re.compile(r"^(\d{3,})-")
CHECKLIST_ITEM = re.compile(r"\s*- \[([ xX])\](.*)")
LINE_BREAK = re.compile(r"\r\n|\r|\n")
PLACEHOLDER_COMMANDS = ("n/a", "none", "tbd")

STATE_KEYS = ("tool", "schema", "attempts", "tests")
ATTEMPT_KEYS = (
    "id", "spec", "phase", "agent", "started_at", "ended_at", "outcome", "report", "problems", "worktree", "task_ids",
    "convergence", "tasks_hash", "appended",
)
PROBLEM_KEYS = ("code", "paths")
TEST_KEYS = ("spec", "tasks_hash", "command", "exit_code", "head", "at")
TEST_RUN_KEYS = ("agent", "spec", "started_at")  # test-run.json and holder
OPEN_STEP_KEYS = ("tool", "schema", "attempt", "branch", "head", "refs", "protected", "tasks", "tree")
STATUS_KEYS = (
    "speckit", "agents", "git", "branch", "own_dir", "locked", "holder", "open_step", "last_attempt", "dirty", "leftovers",
    "specs", "next",
)
NEXT_KEYS = (
    "action", "spec", "phase", "branch", "retry", "failures", "test_command", "covers", "checklists",
)
OPEN_KEYS = ("id", "spec", "phase", "agent", "started_at")
LAST_KEYS = ("id", "spec", "phase", "agent", "outcome", "ended_at")

USAGE = (
    "usage: sdd_drive.py status"
    " | start --spec <dir> --phase plan|tasks|implement|check --agent claude|agy"
    " [--ignore-checklists]"
    " | finish --id <n> --status completed|failed --summary <text> [--convergence converged|tasks-appended]"
    " [--kind requirements|blocked-task|tests|tooling|other --step <text> --failure-reason <text>] [--tasks <ids>]"
    " | abandon --id <n> | test --spec <dir> --agent claude|agy"
)
MESSAGES = {
    "speckit-missing": "Spec Kit is not set up in this project; run /sdd-init first",
    "speckit-incomplete": "Spec Kit in this project lacks skills sdd-drive needs ({}); run /sdd-update",
    "no-specs": "there is no spec under specs/",
    "conflict": ".specify/sdd-drive/ holds files sdd-drive did not create; nothing was read or written",
    "state-unreadable": "the records in .specify/sdd-drive/ are unreadable at {}; nothing was changed. When no step is "
                        "running, the maintainer deletes .specify/sdd-drive/ by hand; every spec is then tested and "
                        "checked once more",
    "locked": "another sdd-drive command is running in this project",
    "step-open": "step {} ({} of {}) was started by {} at {} and has not ended; finish or abandon it first",
    "no-open-step": "there is no open step with this id",
    "snapshot-unreadable": "the recorded start of step {} is missing or damaged, so it cannot be verified; abandon it",
    "not-next": "{} is not the next step; run status again",
    "dirty": "the working tree has uncommitted changes that an abandoned step did not leave behind",
    "checklists-open": "checklists of {} are not finished",
    "branch-diverged": "branch {} exists and has diverged from the current HEAD",
    "no-test-command": "plan.md of {} has no usable test command on its **Testing**: line",
    "os-error": "could not write or run git: {}",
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
        code = EXIT_STATE if reason in ("speckit-missing", "speckit-incomplete", "no-specs",
                                        "state-unreadable") else EXIT_FAILED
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


# ------------------------------------------------------------------- secrets

# A safety net, not a replacement for the skill's instructions.
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?<![A-Za-z0-9])ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])xox[abpr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}"),
    # A URL with a user and a password. The scheme is the whole run of scheme characters before "://" and holds a
    # letter; starting only where that run starts scans a long run once, not once per character.
    re.compile(r"(?<![A-Za-z0-9+.-])[0-9+.-]*[A-Za-z][A-Za-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@"),
    re.compile(r"(?i)(?<![A-Za-z])(password|secret|token|api[_-]?key)\s*[=:]\s*\S"),
]


def looks_like_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


# ----------------------------------------------------------------- utilities


def normalize_newlines(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def content_hash(data: bytes) -> str:
    """SHA-256 of the content with CRLF and CR turned into LF, so both platforms agree."""
    return hashlib.sha256(normalize_newlines(data)).hexdigest()


def dumps(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def secret(text: str) -> bool:
    return looks_like_secret(text)


def clean_text(text: str | None, limit: int | None = None) -> str | None:
    if text is None:
        return None
    if limit is not None and len(text) > limit:
        text = text[:limit]
    return SECRET_TEXT if secret(text) else text


def clean_path(path: str) -> str:
    return SECRET_PATH if secret(path) else path


def masked(name: str) -> str:
    """The key of a path or ref in open-step.json: a name that looks like a secret is kept as its hash."""
    return f"{SECRET_PATH} {hashlib.sha256(name.encode('utf-8', 'replace')).hexdigest()}" if secret(name) else name


def shown(key: str) -> str:
    """A key made by masked, for the records and the output."""
    return SECRET_PATH if key.startswith(SECRET_PATH + " ") else key


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    return "sha256:" + content_hash(path.read_bytes())


def read_text(path: Path) -> str | None:
    try:
        return normalize_newlines(path.read_bytes()).decode("utf-8", errors="replace")
    except OSError:
        return None


WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000


SHARING_SECONDS = 5.0


def shared(action):
    """Run a file action; on Windows retry it for a few seconds while it fails with PermissionError.

    Windows refuses to replace a file that another process has open, and refuses to open a file that is being
    replaced; a command may write state.json while status reads it, so both sides see these brief sharing
    violations. On other systems a PermissionError is permanent and is raised at once.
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


# ------------------------------------------------------------ own folder


def own_dir(root: Path) -> Path:
    return root / OWN_DIR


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
            # Gone since the listing: a temporary file just renamed over state.json, or open-step.json just removed by
            # finish. What is no longer there is not a conflict.
            continue
        except OSError:
            # Windows: a file of ours that is being replaced or removed may refuse even its attributes.
            if entry.name in OWN_FILES or TEMP_FILE.match(entry.name):
                continue
            return "conflict"
        if not stat.S_ISREG(mode):
            return "conflict"
        if entry.name not in OWN_FILES and not TEMP_FILE.match(entry.name):
            return "conflict"
    gitignore = folder / GITIGNORE_NAME
    if gitignore.exists() and normalize_newlines(shared(gitignore.read_bytes)) != OWN_GITIGNORE.encode("utf-8"):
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


LOCK_SECONDS = 0.5  # longer than the probe of lock_held, which may hold the lock for a moment


def take_lock(root: Path) -> Lock:
    """The lock for a command that writes. Raises Failure while another command holds it."""
    lock = Lock(root)
    if not lock.acquire(LOCK_SECONDS):
        raise fail("locked", holder=read_holder(root))
    # No test runs while we hold the lock, so a test-run.json is left from an interrupted one. Without removing it,
    # whoever meets this command would be told that the other agent is still testing.
    try:
        if own_dir_state(root) == "ours":
            remove_own(root, (TEST_RUN_NAME,))
    except OSError:
        pass  # only a message depends on it
    return lock


def lock_held(root: Path) -> bool:
    """True when another process holds the lock. Never creates a file."""
    probe = Lock(root)
    if not probe.try_acquire(create=False):
        return True
    probe.release()
    return False


def read_holder(root: Path) -> dict | None:
    """Who runs the tests, from test-run.json; None when it cannot be told. Call it only while another process holds
    the lock: otherwise the file is a leftover of an interrupted test and means nothing."""
    path = own_dir(root) / TEST_RUN_NAME
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        data = json.loads(shared(path.read_bytes).decode("utf-8"))
        _keys(data, TEST_RUN_KEYS, TEST_RUN_NAME)
        _need(isinstance(data["agent"], str) and data["agent"] in AGENT_SKILLS, "agent")
        _need(spec_name_ok(data["spec"]), "spec")
        _time(data["started_at"], "started_at")
    except (OSError, ValueError, Unreadable):
        return None
    return {key: data[key] for key in TEST_RUN_KEYS}


# -------------------------------------------------------------------- state


class Unreadable(Exception):
    def __init__(self, path: str):
        super().__init__(path)
        self.path = path


def empty_state() -> dict:
    return {"tool": "sdd-drive", "schema": 3, "attempts": [], "tests": []}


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


def text_ok(value, limit: int) -> bool:
    """One line that is not blank and not longer than limit."""
    return (isinstance(value, str) and 1 <= len(value) <= limit and value.strip() != ""
            and "\n" not in value and "\r" not in value)


def report_valid(report) -> bool:
    """Whether a report has the recorded form (and: failed needs failure)."""
    if not isinstance(report, dict):
        return False
    allowed = ("status", "convergence", "summary", "failure", "tasks")
    if any(key not in allowed for key in report) or "status" not in report or "summary" not in report:
        return False
    if report["status"] not in ("completed", "failed"):
        return False
    if "convergence" in report and report["convergence"] not in CONVERGENCES:
        return False
    if not isinstance(report["summary"], str) or len(report["summary"]) > TEXT_LIMIT:
        return False
    if "failure" in report:
        failure = report["failure"]
        if not isinstance(failure, dict) or set(failure) != {"kind", "step", "reason"}:
            return False
        if failure["kind"] not in FAILURE_KINDS:
            return False
        if not isinstance(failure["step"], str) or len(failure["step"]) > STEP_LIMIT:
            return False
        if not isinstance(failure["reason"], str) or len(failure["reason"]) > TEXT_LIMIT:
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


def validate_problems(problems, path: str) -> None:
    _need(isinstance(problems, list), path)
    for index, problem in enumerate(problems):
        where = f"{path}[{index}]"
        _keys(problem, PROBLEM_KEYS, where)
        _need(problem["code"] in PROBLEM_CODES, where + ".code")
        _need(isinstance(problem["paths"], list), where + ".paths")
        for number, item in enumerate(problem["paths"]):
            _scanned(item, f"{where}.paths[{number}]")


def validate_attempt(attempt, path: str, last: bool) -> None:
    _keys(attempt, ATTEMPT_KEYS, path)
    _need(_is_int(attempt["id"]) and attempt["id"] > 0, path + ".id")
    _need(spec_name_ok(attempt["spec"]), path + ".spec")
    _need(attempt["phase"] in PHASES, path + ".phase")
    _need(isinstance(attempt["agent"], str) and attempt["agent"] in AGENT_SKILLS, path + ".agent")
    _time(attempt["started_at"], path + ".started_at")
    outcome = attempt["outcome"]
    _need(outcome in OUTCOMES or (outcome is None and last), path + ".outcome")  # only the last one may be open
    if outcome is None:
        _need(attempt["ended_at"] is None, path + ".ended_at")
    else:
        _time(attempt["ended_at"], path + ".ended_at")
    validate_report_field(attempt["report"], path + ".report")
    validate_problems(attempt["problems"], path + ".problems")
    _hash(attempt["worktree"], path + ".worktree")
    _need(attempt["worktree"] is None or outcome == "abandoned", path + ".worktree")
    _ids(attempt["task_ids"], path + ".task_ids")
    _need(attempt["convergence"] is None or attempt["convergence"] in CONVERGENCES, path + ".convergence")
    _hash(attempt["tasks_hash"], path + ".tasks_hash")
    _ids(attempt["appended"], path + ".appended")


def validate_state(data) -> dict:
    _keys(data, STATE_KEYS, "(top level)")
    _need(data["tool"] == "sdd-drive", "tool")
    _need(_is_int(data["schema"]) and data["schema"] == 3, "schema")
    _need(isinstance(data["attempts"], list), "attempts")
    last_id = 0
    for index, attempt in enumerate(data["attempts"]):
        path = f"attempts[{index}]"
        validate_attempt(attempt, path, index == len(data["attempts"]) - 1)
        _need(attempt["id"] > last_id, path + ".id")
        last_id = attempt["id"]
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
    return data


def convert_schema2(data: dict) -> dict:
    """The records of the version before in the form of schema 3: without the fields that are gone."""
    def without(value, *keys: str):
        return {k: v for k, v in value.items() if k not in keys} if isinstance(value, dict) else value

    state = dict(without(data, "baseline", "baseline_reset"), schema=3)
    if isinstance(state.get("attempts"), list):
        state["attempts"] = [without(attempt, "model", "reason") for attempt in state["attempts"]]
    return state


def state_path(root: Path) -> Path:
    return own_dir(root) / STATE_NAME


def load_state(root: Path) -> dict | None:
    """The validated records, or None when there are none yet. Nothing is written. Raises Unreadable."""
    path = state_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(shared(path.read_bytes).decode("utf-8"))
    except (OSError, ValueError):
        raise Unreadable("(file)")
    if isinstance(data, dict) and _is_int(data.get("schema")) and data["schema"] == 2:
        data = convert_schema2(data)
    return validate_state(data)


def open_attempt(state: dict) -> dict | None:
    """The step that was started and has not ended."""
    last = state["attempts"][-1] if state["attempts"] else None
    return last if last is not None and last["outcome"] is None else None


def save_state(root: Path, state: dict) -> None:
    """Write the records (same-folder temporary file, then replace)."""
    ensure_own_dir(root)
    validate_state(json.loads(dumps(state)))
    atomic_write(state_path(root), dumps(state))
    remove_own(root, (PLAN_INPUTS_NAME,))


def remove_own(root: Path, names: tuple[str, ...]) -> None:
    for name in names:
        path = own_dir(root) / name
        shared(lambda path=path: path.unlink(missing_ok=True))


# ---------------------------------------------------------------- open step
#
# What the project looked like when the open step started; finish and abandon compare with it (data-model.md 2).
# state.json alone says whether a step is open, so a file left over from a failed start means nothing.


def validate_open_step(data, attempt: dict) -> dict:
    _keys(data, OPEN_STEP_KEYS, "(top level)")
    _need(data["tool"] == "sdd-drive", "tool")
    _need(_is_int(data["schema"]) and data["schema"] == 2, "schema")
    _need(_is_int(data["attempt"]) and data["attempt"] == attempt["id"], "attempt")
    _need(data["branch"] is None or (isinstance(data["branch"], str) and data["branch"] != ""), "branch")
    _need(data["head"] is None or (isinstance(data["head"], str) and HEAD_FORM.match(data["head"]) is not None), "head")
    _need(isinstance(data["refs"], dict)
          and all(isinstance(v, str) and HEAD_FORM.match(v) for v in data["refs"].values()), "refs")
    _need(isinstance(data["protected"], dict) and CONSTITUTION in data["protected"], "protected")
    for value in data["protected"].values():
        if value != UNREADABLE:
            _hash(value, "protected")
    if attempt["phase"] != "check":
        _need(data["tasks"] is None, "tasks")
        _need(data["tree"] is None, "tree")
        return data
    _keys(data["tasks"], ("length", "hash", "ids"), "tasks")
    _need(_is_int(data["tasks"]["length"]) and data["tasks"]["length"] >= 0, "tasks.length")
    _hash(data["tasks"]["hash"], "tasks.hash", nullable=False)
    _need(data["tasks"]["ids"] is not None, "tasks.ids")
    _ids(data["tasks"]["ids"], "tasks.ids")
    _need(isinstance(data["tree"], dict), "tree")
    for value in data["tree"].values():
        _hash(value, "tree", nullable=False)
    return data


def take_snapshot(root: Path, attempt: dict, git: bool) -> dict:
    """The content of open-step.json for an attempt that is about to start."""
    check = attempt["phase"] == "check"
    tasks = None
    if check:
        text = read_text(root / "specs" / attempt["spec"] / "tasks.md") or ""
        tasks = {"length": len(text), "hash": sha(text.encode("utf-8")), "ids": [i for i, _ in task_entries(text)]}
    return {"tool": "sdd-drive", "schema": 2, "attempt": attempt["id"],
            "branch": current_branch(root) if git else None, "head": head(root) if git else None,
            "refs": remote_refs(root) if git else {}, "protected": protected_hashes(root),
            "tasks": tasks, "tree": tree_hashes(root, git) if check else None}


def save_open_step(root: Path, step: dict, attempt: dict) -> None:
    validate_open_step(json.loads(dumps(step)), attempt)
    atomic_write(own_dir(root) / OPEN_STEP_NAME, dumps(step))


def load_open_step(root: Path, attempt: dict) -> dict | None:
    """The recorded start of the open attempt; None when it is missing, damaged or belongs to another attempt."""
    try:
        data = json.loads(shared((own_dir(root) / OPEN_STEP_NAME).read_bytes).decode("utf-8"))
        return validate_open_step(data, attempt)
    except (OSError, ValueError, Unreadable):
        return None


# --------------------------------------------------------------------- git


def is_git(root: Path) -> bool:
    try:
        done = run_cmd(["git", "rev-parse", "--is-inside-work-tree"], root)
    except OSError:
        return False
    return done.returncode == 0 and done.stdout.decode("utf-8", "replace").strip() == "true"


def git_ok(root: Path, *args: str) -> bool:
    return run_cmd(["git", *args], root).returncode == 0


def git_head(root: Path) -> str | None:
    """The commit HEAD points at; None outside a git repository, without commits, or without git."""
    try:
        done = run_cmd(["git", "rev-parse", "--verify", "--quiet", "HEAD"], root, text=True, encoding="utf-8")
    except OSError:
        return None
    head = done.stdout.strip()
    return head if done.returncode == 0 and head else None


def head(root: Path) -> str | None:
    return git_head(root)


def current_branch(root: Path) -> str | None:
    """The branch, also before its first commit; HEAD when it is detached."""
    for args in (("symbolic-ref", "--quiet", "--short", "HEAD"), ("rev-parse", "--abbrev-ref", "HEAD")):
        done = run_cmd(["git", *args], root)
        if done.returncode == 0:
            return done.stdout.decode("utf-8", "replace").strip() or None
    return None


def git_prefix(root: Path) -> str:
    done = run_cmd(["git", "rev-parse", "--show-prefix"], root)
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def excluded(path: str) -> bool:
    return path == FEATURE_JSON or path == OWN_DIR or path.startswith(OWN_DIR + "/")


def status_entries(root: Path) -> list[tuple[str, str]]:
    """(XY, path relative to the project root) from git status, excluding feature.json and our folder."""
    # Without the optional locks git does not refresh .git/index, so status really writes nothing.
    out = run_cmd(["git", "--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all"], root)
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
    return sorted({path for _, path in status_entries(root)})


def worktree_fingerprint(root: Path) -> str | None:
    """SHA-256 over the status entries and the content of each path; None outside git."""
    if not is_git(root):
        return None
    digest = hashlib.sha256()
    for code, path in sorted(status_entries(root)):
        target = root / path
        content = content_hash(target.read_bytes()) if target.is_file() else "absent"
        digest.update(f"{code}\0{content}\0".encode("utf-8"))
        digest.update(hashlib.sha256(path.encode("utf-8")).digest())
    return "sha256:" + digest.hexdigest()


def remote_refs(root: Path) -> dict[str, str]:
    """The commit of every ref under refs/remotes, by masked name."""
    done = run_cmd(["git", "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes"], root)
    lines = done.stdout.decode("utf-8", "replace").splitlines()
    return {masked(name): commit for name, commit in (line.rsplit(" ", 1) for line in lines)}


def commits(root: Path, *revisions: str) -> set[str] | None:
    done = run_cmd(["git", "rev-list", *revisions, "--"], root)
    return set(done.stdout.decode("ascii", "replace").split()) if done.returncode == 0 else None


def run_pushed(root: Path, before: dict) -> bool:
    """Whether this step pushed: its branch changed on a remote, or a changed ref holds a commit made since before.

    All worktrees share refs/remotes, so another session's push or fetch changes them too and does not count.
    """
    old, new = before["refs"], remote_refs(root)
    changed = changed_keys(old, new)
    if not changed:
        return False
    remotes = run_cmd(["git", "remote"], root).stdout.decode("utf-8", "replace").splitlines()
    if any(masked(f"refs/remotes/{remote}/{before['branch']}") in changed for remote in remotes):
        return True
    since = [f"^{before['head']}"] if before["head"] else []
    own = f"refs/heads/{before['branch']}"  # the step may have left its branch after committing to it
    made = commits(root, "HEAD", *([own] if git_ok(root, "rev-parse", "--verify", "--quiet", own) else []), *since)
    if made is None:
        return True  # cannot tell: report it rather than miss a push
    for value in {new[ref] for ref in changed if ref in new}:
        held = commits(root, value, *since)
        if held is None or held & made:
            return True
    return False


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


PROTECTED_DIRS = (".specify/templates", ".specify/scripts", ".specify/integrations", ".specify/workflows")
PROTECTED_FILES = (CONSTITUTION, ".specify/integration.json", ".specify/init-options.json")
UNREADABLE = "unreadable"


def protected_hashes(root: Path) -> dict[str, str | None]:
    """The hash of every file an executor must not change, by masked path; None for one that does not exist."""
    paths = {rel: root / rel for rel in PROTECTED_FILES}
    found: list[Path] = []
    specs = root / "specs"
    if specs.is_dir():
        for folder in sorted(specs.iterdir()):
            if folder.is_dir():
                for name in ("spec.md", PLAN_INPUT_NAME):
                    paths[f"specs/{folder.name}/{name}"] = folder / name
                found += checklist_files(root, folder.name)[0]
    bases = [root / d for d in PROTECTED_DIRS]
    for skills in (root / where for where in AGENT_SKILLS.values()):
        if skills.is_dir():
            bases += [p for p in sorted(skills.iterdir()) if p.is_dir() and p.name.startswith("speckit-")]
    for base in bases:
        if base.is_dir():
            found += [path for path in base.rglob("*") if path.is_file()]
    for path in found:
        rel = path.relative_to(root)
        if "__pycache__" not in rel.parts:  # running the official scripts may make it
            paths[rel.as_posix()] = path
    result: dict[str, str | None] = {}
    for rel in sorted(paths):
        try:
            result[masked(rel)] = file_sha(paths[rel])
        except OSError:
            result[masked(rel)] = UNREADABLE
    return result


def changed_keys(before: dict, after: dict) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def tree_hashes(root: Path, git: bool) -> dict[str, str]:
    """Content hash of every file that is not ignored (outside .git, our folder and feature.json), by masked path."""
    ignored_dirs: set[str] = set()
    ignored_files: set[str] = set()
    if git:
        done = run_cmd(["git", "--no-optional-locks", "status", "--porcelain=v1", "-z", "--ignored",
                        "--untracked-files=normal"], root)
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
                result[masked(rel)] = file_sha(path)
    return result


# --------------------------------------------------------------- spec state


def spec_folders(root: Path) -> list[str]:
    """Names of the folders directly under specs/ that hold a spec.md, sorted by name."""
    specs = root / SPECS_DIR
    if not specs.is_dir():
        return []
    return sorted(p.name for p in specs.iterdir() if p.is_dir() and (p / "spec.md").is_file())


def spec_number(name: str) -> str | None:
    """The number a spec folder name starts with: a timestamp, three or more digits, or None."""
    match = TIMESTAMP_PREFIX.match(name) or SEQUENTIAL_PREFIX.match(name)
    return match.group(1) if match else None


def spec_dirs(root: Path) -> list[str]:
    names = [n for n in spec_folders(root) if spec_number(n) is not None]

    def key(name: str):
        number = spec_number(name)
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


class Context:
    """Everything status needs, computed once from the files and the records."""

    def __init__(self, root: Path, state: dict):
        self.root = root
        self.state = state
        self.git = is_git(root)
        self.head = head(root) if self.git else None

    def attempts_for(self, spec: str, phase: str | None = None) -> list[dict]:
        return [a for a in self.state["attempts"] if a["spec"] == spec and (phase is None or a["phase"] == phase)]

    def failures(self, spec: str) -> dict:
        counts = {key: 0 for key in FAILURE_KEYS}
        for attempt in self.attempts_for(spec):
            if attempt["outcome"] in FAILURE_OUTCOMES:
                counts[attempt["phase"]] += 1
        counts["test"] = sum(1 for t in self.state["tests"] if t["spec"] == spec and t["exit_code"] != 0)
        return {key: value for key, value in counts.items() if value}

    def last_attempt(self, spec: str) -> dict | None:
        attempts = self.attempts_for(spec)
        return attempts[-1] if attempts else None

    def done(self, spec: str) -> bool:
        """All tasks checked, and tasks.md as it is now passed a convergence check."""
        total, open_, _ = task_counts(self.root, spec)
        if not tasks_generated(self.root, spec) or open_:
            return False
        current = tasks_hash(self.root, spec)
        return any(a["outcome"] == "succeeded" and a["convergence"] == "converged" and a["tasks_hash"] == current
                   for a in self.attempts_for(spec, "check"))

    def tests_for(self, spec: str, current: str | None) -> list[dict]:
        return [t for t in self.state["tests"] if t["spec"] == spec and t["tasks_hash"] == current]

    def phase_by_files(self, spec: str) -> str:
        """The next step of a spec that is not done, judged from its files and its tests."""
        total, open_, _ = task_counts(self.root, spec)
        if not plan_generated(self.root, spec):
            return "plan"
        if not tasks_generated(self.root, spec):
            return "tasks"
        if open_:
            return "implement"
        tests = self.tests_for(spec, tasks_hash(self.root, spec))
        if self.git:
            tests = [t for t in tests if t["head"] == self.head]
        if tests and tests[-1]["exit_code"] == 0:
            return "check"
        return "test"

    def must_repeat(self, spec: str, phase: str) -> bool:
        """Whether a step that did not pass is done again although the files look finished (research.md R7). Not when
        the maintainer went on by hand, nor when what the step builds on is gone (a plan that is to be made again)."""
        plan, tasks = plan_generated(self.root, spec), tasks_generated(self.root, spec)
        total, open_, _ = task_counts(self.root, spec)
        if phase == "plan":
            return not tasks
        if phase == "tasks":
            return plan and not (tasks and open_ < total)
        return phase == "implement" and plan and tasks

    def next_phase(self, spec: str) -> tuple[str | None, str | None]:
        """(the outcome that makes the next step a repetition, the next step; None when the spec is done)."""
        last = self.last_attempt(spec)
        if last is not None and last["outcome"] is None:
            return None, last["phase"]
        if self.done(spec):
            return None, None
        phase = self.phase_by_files(spec)
        if last is None or last["outcome"] not in RETRY_OUTCOMES:
            return None, phase
        if self.must_repeat(spec, last["phase"]):
            phase = last["phase"]
        return (last["outcome"] if phase == last["phase"] else None), phase

    def spec_state(self, spec: str) -> dict:
        total, open_, _ = task_counts(self.root, spec) if tasks_generated(self.root, spec) else (0, 0, [])
        retry, phase = self.next_phase(spec)
        if phase in (None, "plan", "tasks"):
            state = {None: "done", "plan": "not-started", "tasks": "planned"}[phase]
        else:
            state = "tasked" if phase == "implement" and total == open_ else "implementing"
        if retry in ("failed", "verify-failed"):
            state = "failed"
        if phase == "test":
            tests = [t for t in self.state["tests"] if t["spec"] == spec]
            if tests and tests[-1]["exit_code"] != 0:
                state = "failed"
        return {"spec": spec, "state": state, "next_phase": phase, "tasks_total": total, "tasks_open": open_,
                "failures": self.failures(spec)}

    def specs(self) -> list[dict]:
        return [self.spec_state(spec) for spec in spec_dirs(self.root)]


def checklist_files(root: Path, spec: str) -> tuple[list[Path], list[Path]]:
    """(every file under the spec's checklists/, the folders in it that cannot be listed)."""
    files: list[Path] = []
    unlisted: list[Path] = []
    for current, _, names in os.walk(root / "specs" / spec / "checklists",
                                     onerror=lambda error: unlisted.append(Path(error.filename))):
        files += [Path(current) / name for name in names]
    return files, [path for path in unlisted if path.is_dir()]


def checklist_items(text: str) -> list[tuple[bool, str]]:
    """The (checked, text) of every checklist item, in order."""
    matches = (CHECKLIST_ITEM.match(line) for line in LINE_BREAK.split(text))
    return [(match.group(1) != " ", match.group(2).strip()) for match in matches if match]


def open_checklists(root: Path, spec: str) -> list[dict]:
    """The checklists of a spec that are not finished, by path. One that cannot be read counts as not finished."""
    files, unlisted = checklist_files(root, spec)
    counts: dict[str, tuple[int | None, int | None]] = {p.relative_to(root).as_posix(): (None, None) for p in unlisted}
    for path in files:
        if path.suffix.lower() != ".md":
            continue
        try:
            items = checklist_items(path.read_bytes().decode("utf-8-sig"))
            count = (len(items), sum(1 for checked, _ in items if not checked))
        except (OSError, UnicodeDecodeError):
            count = (None, None)
        counts[path.relative_to(root).as_posix()] = count
    return [{"path": clean_path(rel), "total": total, "open": open_}
            for rel, (total, open_) in sorted(counts.items()) if open_ != 0]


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


def attempt_summary(attempt: dict | None, keys: tuple) -> dict | None:
    if attempt is None:
        return None
    return {key: attempt[key] for key in keys}


def blank_next(action: str) -> dict:
    return {key: (action if key == "action" else None) for key in NEXT_KEYS}


def compute_status(root: Path, state: dict, ctx: Context, locked: bool = False,
                   holder: dict | None = None) -> dict:
    """The status object (after the prerequisites passed)."""
    attempts = state["attempts"]
    opened = open_attempt(state)
    finished = [a for a in attempts if a["outcome"] is not None]
    dirty = dirty_paths(root) if ctx.git else []
    rows = ctx.specs()
    current = next((row for row in rows if row["state"] != "done"), None)
    if opened is not None:
        nxt = blank_next("step-open")
        nxt["spec"], nxt["phase"] = opened["spec"], opened["phase"]
    elif current is None:
        nxt = blank_next("none")
    else:
        spec, phase = current["spec"], current["next_phase"]
        nxt = blank_next("test" if phase == "test" else "start")
        nxt["spec"], nxt["phase"] = spec, phase
        nxt["branch"] = spec if ctx.git else None
        nxt["failures"] = current["failures"]
        if phase == "test":
            command, _ = test_command(root, spec)
            nxt["test_command"] = command
            nxt["covers"] = covers(ctx, rows, spec, command) if command else [spec]
        else:
            nxt["retry"] = ctx.next_phase(spec)[0]
            if phase == "implement":
                nxt["checklists"] = open_checklists(root, spec)
    leftovers = False
    last = attempts[-1] if attempts else None
    if (dirty and last is not None and last["outcome"] == "abandoned" and nxt["action"] == "start"
            and nxt["spec"] == last["spec"] and nxt["phase"] != "check"):
        leftovers = last["worktree"] is not None and last["worktree"] == worktree_fingerprint(root)
    return {
        "speckit": "ok",
        "agents": agents_missing(root),
        "git": ctx.git,
        "branch": current_branch(root) if ctx.git else None,
        "own_dir": own_dir_state(root),
        "locked": locked,
        "holder": holder,
        "open_step": attempt_summary(opened, OPEN_KEYS),
        "last_attempt": attempt_summary(finished[-1] if finished else None, LAST_KEYS),
        "dirty": [clean_path(p) for p in dirty],
        "leftovers": leftovers,
        "specs": rows,
        "next": nxt,
    }


# ----------------------------------------------------------- prerequisites


def agents_missing(root: Path) -> dict:
    """For every agent, the Spec Kit skills this project does not have for it."""
    return {agent: {"missing": [name for name in REQUIRED_SKILLS if not (root / where / name / "SKILL.md").is_file()]}
            for agent, where in AGENT_SKILLS.items()}


def speckit_check(root: Path) -> str:
    """ok when at least one agent has every skill, incomplete or missing."""
    if not (root / ".specify").is_dir():
        return "missing"
    return "ok" if any(not found["missing"] for found in agents_missing(root).values()) else "incomplete"


def check_speckit(root: Path, agent: str | None = None) -> None:
    """Spec Kit is set up, for agent or (None) for at least one of them. Raises Failure."""
    speckit = speckit_check(root)
    if speckit == "missing":
        raise fail("speckit-missing")
    agents = agents_missing(root)
    if speckit == "incomplete" or (agent is not None and agents[agent]["missing"]):
        names = ", ".join(f"{name}: {' '.join(agents[name]['missing'])}" for name in agents
                          if agents[name]["missing"] and agent in (None, name))
        raise fail("speckit-incomplete", names, agents=agents)


def read_records(root: Path) -> dict:
    """The records, or empty ones. Raises Failure."""
    if own_dir_state(root) == "conflict":
        raise fail("conflict")
    try:
        state = load_state(root)
    except Unreadable as error:
        raise fail("state-unreadable", error.path, detail=error.path)
    return empty_state() if state is None else state


# ------------------------------------------------------------- work brief

BRIEF_COMMON = """\
Step {id}: {phase} of {spec_path}

The maintainer of this project started this work through sdd-drive. Begin right away and work on your own: nobody will
answer questions or approve anything.

Project root: . (the current directory)
Spec directory: {spec_path}
Phase: {phase}
Branch: {branch}

## Goal

Do only the {phase} phase of the spec in {spec_path}, and nothing for any other spec or phase.
The only way to do this phase is the Spec Kit skill `{skill}`, in {skill_file}. When you have a tool that runs skills,
run `{skill}` with it for this spec. Otherwise read {skill_file} and follow all of it, step by step.
You MUST NOT write or edit the artifacts of `{skill}` by hand instead of following the skill.

## Decisions

- Do not ask questions and do not wait for approval; there is nobody to answer.
- Make technical decisions yourself from the constitution (.specify/memory/constitution.md), the spec and the existing
  design, and write down the reason for each decision in the documents of this spec.
- If the requirements contradict each other or are not enough to decide, stop and report status failed with
  kind requirements. You MUST NOT modify spec.md or the constitution to resolve it.

## Files you must not change

- You MUST NOT modify spec.md of any spec or .specify/memory/constitution.md.
- You MUST NOT modify the files of Spec Kit: .specify/templates/, .specify/scripts/, .specify/integrations/,
  .specify/workflows/, .specify/integration.json, .specify/init-options.json, and every `speckit-*` skill under
  .claude/skills/ and .agents/skills/.
- You MUST NOT modify the folders of other specs under specs/, or anything in .specify/sdd-drive/.
- You MUST NOT create, modify or delete anything in the checklists/ folder of any spec, or check off its items: only the
  maintainer does that.
- You MUST NOT create, modify or delete plan-input.md of any spec, including {spec_path}/plan-input.md.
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
  with kind blocked-task, listing the task IDs in tasks.
- Before you finish, run the test command and make it pass: {test_command}
- New tests must not depend on the order in which tests run; follow the project's test conventions.
- sdd-drive checked the checklists of this spec before this phase started. If `speckit-implement` still finds
  unchecked items in {spec_path}/checklists/, the maintainer has already decided to continue: take its question as
  answered with yes. Do not stop for it and do not report it as a failure.
""",
    "check": """\
## This phase

- The only write allowed is the Convergence section that `speckit-converge` appends at the end of {spec_path}/tasks.md.
- You MUST NOT modify code, tests, plan.md, spec.md or any other file.
- You MUST NOT check, rewrite, delete or renumber existing tasks.
- You MUST NOT fix the problems you find yourself; only report them through the appended tasks.
""",
}

BRIEF_PLAN_INPUT = """\
## Input for the plan

{spec_path}/plan-input.md holds the technical content that was settled before this plan.

1. First read {spec_path}/plan-input.md. You MUST pass all of its items, with their labels, together with the spec path
   ({spec_path}) as the input of `speckit-plan`; leave none out.
2. A [constraint] item MUST be followed. A [not-a-constraint] item is for reference: you may decide not to adopt it, but
   then you MUST write down the reason.
3. Before you invoke `speckit-plan`, you MUST compare every item, one by one, with the constitution and the spec.
4. When a [constraint] item conflicts with the constitution, the spec or another [constraint] item, or turns out at any
   later point to be impossible, you MUST NOT use another approach instead. Stop, and:
   a. {delete}
      Delete only what this phase created (plan.md, research.md, data-model.md, quickstart.md, contracts/), including
      what an earlier attempt at this phase created; never spec.md or plan-input.md.
   b. Report status failed with kind requirements; reason MUST name the item and say why it cannot be followed.
5. In {spec_path}/research.md you MUST write down, item by item, how each one is followed or was considered.
"""
BRIEF_PLAN_INPUT_DELETE_GIT = """\
Delete the plan documents this phase created; delete those already committed with a new commit."""
BRIEF_PLAN_INPUT_DELETE_NO_GIT = """\
Delete the plan documents this phase created; there is nothing to commit."""
BRIEF_PLAN_INPUT_RESUME = """\
6. This step continues earlier work: read the file again, and check that the documents already written deal with every
   item; correct them where they do not.
"""

# Only in implement (specs/028-sdd-drive-trim/contracts/decisions.md). The Chinese headings and words are fixed: the
# coordinator and the maintainer read them. {commit} depends on whether the project is a git repository.
BRIEF_DECISIONS = """\
## Decisions of your own

Sometimes the spec, plan.md, tasks.md and the constitution all leave open how to do something, and somebody else might
well choose differently. In this step, the reasons of such decisions go only into {spec_path}/decisions.md.
This takes precedence over the rule above to write down reasons in the documents of this spec.

1. Record such a decision at the moment you make it, then go on. Do not stop and do not ask.
2. Do not record what has only one reasonable way, what follows the existing conventions of the project, or what a
   document already settles.
3. As alternatives, write only what you really compared when you decided. When you compared nothing, say so with
   `沒有比較過其他做法`; never make up alternatives afterwards.
4. Give each decision exactly one category; when you are not sure, take the one that comes first in this list:
   - A: how you read a requirement: the spec can be read in two ways or does not mention the case
   - B: an external interface: names and parameters of commands, output fields, exit codes, settings
   - C: stored data: the format and place of records, file names
   - D: secrets and permissions: what counts as a secret, credentials, behaviour that affects something outside
   - E: default values and error handling
   - F: trade-offs in the tests
   - G: internal structure
5. A decision that affects several files is one entry that lists all of them.
6. When the only workable way would violate the spec or the constitution, it is not a decision of your own: do not
   record it, stop, and report status failed with kind requirements.
7. Keep the entries that are already there, add new ones at the end, number them on from D001, and never renumber.
8. When there is no entry at the end of this step, the file says so as shown below; do not invent any. Remove that line
   when you add the first entry.
9. Write the entries in Traditional Chinese, without secret values, personal e-mail addresses or paths of this machine.
{commit}
The format, with the headings and labels exactly as they are here:

```markdown
# 自行決定的事項

## D001 [B] <short title>

- 決定：<what you decided>
- 檔案：<every file it affects, in backticks>
- 文件的空白：<which document does not settle what>
- 比較過的做法：<what you compared and why not, or 沒有比較過其他做法>
- 理由：<why>
```

Without any entry:

```markdown
# 自行決定的事項

沒有自行決定的事項。
```
"""
BRIEF_DECISIONS_COMMIT = """\
10. Commit an entry together with the task it belongs to, and have the file committed when you finish, also when you
    report status failed.
"""

# Only in implement (research.md R9). {commit}, {failed} and {state} depend on whether the project is a git repository.
BRIEF_PARALLEL = """\
## Parallel tasks

A task is parallel only when [P] comes right after its ID. Before you start any unchecked task, first check the current
state of its files: part of it may already be done.

1. Tasks without [P]: one after the other, never at the same time as any other task.
2. Tasks with [P]: when the tasks they depend on are done, give them to subagents of your own that work at the same
   time. At any moment at most {limit} tasks may be running, and two tasks that change the same file, test files
   included, MUST NOT run at the same time.
3. When you have no tool that starts subagents, or starting one fails, do the tasks yourself one after the other. That
   is not a failure.
4. A subagent does exactly one task. Its model MUST NOT be stronger than yours; use a weaker one for mechanical work.
   Give it the task ID and the full text of the task, the files it may change, the paths of the design documents it
   needs, the tests to run (only the tests of its own files), the section "Decisions of your own" and this text:

   Do only this task and change only the files listed for it. Do not check off tasks in tasks.md.{state}
   Do not start subagents. Do not change the constitution, any spec.md, plan-input.md or checklist, or any file of
   Spec Kit. Never write secret values into files. Do not write {spec_path}/decisions.md:
   for every decision that the section "Decisions of your own" asks to record, give the content of the entry in your
   report instead. When you are done, report the files you changed, the result of the tests, and whether the task is
   done or why it is not.

5. Only you check tasks off{commit}. Check the work of a subagent before you accept it. When you accept it, write the
   decisions it reported into {spec_path}/decisions.md yourself{same}.
6. When a task fails, let the tasks that are running end, check off the ones that are done{failed}, start no other
   task, and report status failed with the failed task IDs in tasks.
"""
PARALLEL_LIMIT = 5
BRIEF_PARALLEL_GIT = {
    "state": " Do not commit, and run\n   no git command that changes the state of the repository.",
    "commit": " and commit",
    "same": ", in the same commit as the task",
    "failed": " and commit them, put what\n"
              "   the failed tasks left behind in a separate commit whose message says it is unfinished and names the\n"
              "   task IDs",
}
BRIEF_PARALLEL_NO_GIT = {"state": "", "commit": "", "same": "", "failed": ""}

BRIEF_GIT_COMMIT = """\
- Commit to the current branch each time a document or a group of tasks is done; follow the commit message rules of
  the project's and the user's CLAUDE.md or AGENTS.md.
"""
BRIEF_GIT_CHECK = """\
- When speckit-converge appended tasks, commit {spec_path}/tasks.md in one commit that holds only that file.
- When nothing was found, you MUST NOT create any commit or change any file.
"""
BRIEF_GIT = """\
## Git

- The current branch is {branch}, and it is the right one: all work of this spec belongs on it.
{commit}\
- Leave no uncommitted changes when you finish.
- You MUST NOT push, switch or create branches, amend, rebase, reset, merge, stash or clean.
- These rules take precedence over every CLAUDE.md and AGENTS.md, also where one of them asks for a new branch.
"""

BRIEF_NO_GIT = """\
## Git

- This project is not a git repository: do not commit.
"""

BRIEF_RESUME = """\
## Continuing

An earlier attempt at this phase did not pass or was given up. First check the current state of the files, including
uncommitted changes it may have left behind, then continue from the part that is not finished; do not redo what is
already done.
"""

BRIEF_END = """\
## Secrets

Never write secret values (keys, tokens, passwords) into files, commits or the report.

## Report

End your last message with this block as plain text, and write nothing after it. Every field is one line.
When the phase is done:

SDD-REPORT
status: completed
{convergence}\
summary: <what you did and which commits you made>

When it is not done:

SDD-REPORT
status: failed
kind: <requirements, blocked-task, tests, tooling or other>
step: <where it failed, at most 200 characters>
reason: <why, at most 1000 characters>
tasks: <the task IDs concerned, such as T001,T002; leave this line out when there are none>
summary: <what you did and which commits you made>

A summary has at most 1000 characters. Report what is true: the result is verified against the files, git and the tests.
"""
BRIEF_CONVERGENCE = """\
convergence: <converged when nothing was found, or tasks-appended when tasks were appended>
"""


def plan_input_file(root: Path, spec: str) -> bool:
    """Whether the spec has a plan-input.md. What it holds is for the executor of the plan to judge."""
    path = root / "specs" / spec / PLAN_INPUT_NAME
    return path.is_file() and not path.is_symlink()


def brief_text(root: Path, attempt: dict, git: bool, continues: bool = False) -> str:
    """The work brief of an attempt. Only the path of the skill depends on the agent."""
    spec, phase = attempt["spec"], attempt["phase"]
    command, _ = test_command(root, spec)
    skill = PHASE_SKILLS[phase]
    values = {
        "id": attempt["id"],
        "spec_path": f"specs/{spec}",
        "phase": phase,
        "branch": spec if git else "(not a git repository)",
        "skill": skill,
        "skill_file": f"{AGENT_SKILLS[attempt['agent']]}/{skill}/SKILL.md",
        "test_command": f"`{command}`" if command else "(plan.md has no test command; report failed, kind tooling)",
    }
    parts = [BRIEF_COMMON.format(**values), BRIEF_PHASE[phase].format(**values)]
    if phase == "plan" and plan_input_file(root, spec):
        delete = BRIEF_PLAN_INPUT_DELETE_GIT if git else BRIEF_PLAN_INPUT_DELETE_NO_GIT
        parts.append(BRIEF_PLAN_INPUT.format(delete=delete, **values) + (BRIEF_PLAN_INPUT_RESUME if continues else ""))
    if phase == "implement":
        parts.append(BRIEF_DECISIONS.format(commit=BRIEF_DECISIONS_COMMIT if git else "", **values))
        wording = BRIEF_PARALLEL_GIT if git else BRIEF_PARALLEL_NO_GIT
        parts.append(BRIEF_PARALLEL.format(limit=PARALLEL_LIMIT, **wording, **values))
    if git:
        commit = BRIEF_GIT_CHECK if phase == "check" else BRIEF_GIT_COMMIT
        parts.append(BRIEF_GIT.format(commit=commit.format(**values), **values))
    else:
        parts.append(BRIEF_NO_GIT)
    if continues:
        parts.append(BRIEF_RESUME)
    parts.append(BRIEF_END.format(convergence=BRIEF_CONVERGENCE if phase == "check" else ""))
    return "\n".join(parts)


# -------------------------------------------------------------- arguments

# command: (required options, optional options, flags)
ARGUMENTS: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    "status": ((), (), ()),
    "start": (("--spec", "--phase", "--agent"), (), ("--ignore-checklists",)),
    "finish": (("--id", "--status", "--summary"),
               ("--convergence", "--kind", "--step", "--failure-reason", "--tasks"), ()),
    "abandon": (("--id",), (), ()),
    "test": (("--spec", "--agent"), (), ()),
}
VALUES = {
    "--spec": spec_name_ok,
    "--phase": lambda value: value in PHASES,
    "--agent": lambda value: value in AGENT_SKILLS,
    "--id": lambda value: ID_FORM.match(value) is not None,
    "--status": lambda value: value in ("completed", "failed"),
    "--summary": lambda value: text_ok(value, TEXT_LIMIT),
    "--convergence": lambda value: value in CONVERGENCES,
    "--kind": lambda value: value in FAILURE_KINDS,
    "--step": lambda value: text_ok(value, STEP_LIMIT),
    "--failure-reason": lambda value: text_ok(value, TEXT_LIMIT),
    "--tasks": lambda value: all(re.fullmatch(r"T[0-9]{3,}", task.strip()) for task in value.split(",")),
}
FAILED_OPTIONS = ("--kind", "--step", "--failure-reason")


def parse_args(argv: list[str]) -> tuple[str, dict]:
    if not argv or argv[0] not in ARGUMENTS:
        raise Usage
    command, rest = argv[0], argv[1:]
    required, optional, flags = ARGUMENTS[command]
    options: dict = {}
    index = 0
    while index < len(rest):
        name = rest[index]
        if name in options:
            raise Usage
        if name in flags:
            options[name] = True
            index += 1
        elif name in required or name in optional:
            if index + 1 >= len(rest) or not VALUES[name](rest[index + 1]):
                raise Usage
            options[name] = rest[index + 1]
            index += 2
        else:
            raise Usage
    if any(name not in options for name in required):
        raise Usage
    if command == "finish":
        check_finish_options(options)
    return command, options


def check_finish_options(options: dict) -> None:
    """Which options belong together (contracts/cli.md, finish); --convergence also depends on the open step."""
    given = [name in options for name in FAILED_OPTIONS]
    if options["--status"] == "failed":
        if not all(given) or "--convergence" in options:
            raise Usage
    elif any(given) or "--tasks" in options:
        raise Usage


# --------------------------------------------------------------------- Io


class Io:
    def __init__(self, root: Path, stdout, stderr):
        self.root = root
        self.stdout = stdout
        self.stderr = stderr

    def emit(self, data: dict, code: int = EXIT_OK) -> int:
        self.stdout.write(dumps(data))
        self.stdout.flush()
        if "error" in data:
            self.stderr.write((data["error"] + "\n").encode("utf-8"))
            self.stderr.flush()
        return code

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
    base["speckit"] = speckit_check(root)
    base["agents"] = agents_missing(root)
    try:
        check_speckit(root)
        if not spec_dirs(root):
            raise fail("no-specs")
        locked = lock_held(root)
        holder = read_holder(root) if locked else None
        state = read_records(root)
        status = compute_status(root, state, Context(root, state), locked, holder)
    except Failure as error:
        if error.reason in ("conflict", "state-unreadable"):
            base["own_dir"] = own_dir_state(root)
        return io.failure(error, base)
    return io.emit(status)


# ------------------------------------------------------------------- start


def refuse_open_step(state: dict) -> None:
    opened = open_attempt(state)
    if opened is not None:
        raise fail("step-open", opened["id"], opened["phase"], opened["spec"], opened["agent"], opened["started_at"],
                   open_step=attempt_summary(opened, OPEN_KEYS))


def check_next(status: dict, spec: str, phase: str) -> None:
    """The checks start and test share: not-next and dirty, in this order."""
    if (status["next"]["spec"], status["next"]["phase"]) != (spec, phase):
        raise fail("not-next", f"{spec} {phase}")
    if status["dirty"] and not status["leftovers"]:
        raise fail("dirty", dirty=status["dirty"])


def new_attempt(state: dict, options: dict) -> dict:
    """An attempt without a result, not yet added to the records."""
    attempt = {key: None for key in ATTEMPT_KEYS}
    attempt.update({
        "id": state["attempts"][-1]["id"] + 1 if state["attempts"] else 1, "spec": options["--spec"],
        "phase": options["--phase"], "agent": options["--agent"], "started_at": utc_now(),
        "problems": [],
    })
    return attempt


def command_start(io: Io, options: dict) -> int:
    root = io.root
    spec, phase = options["--spec"], options["--phase"]
    check_speckit(root, options["--agent"])
    if not spec_dirs(root):
        raise fail("no-specs")
    read_records(root)
    lock = take_lock(root)
    try:
        state = read_records(root)
        refuse_open_step(state)
        ctx = Context(root, state)
        status = compute_status(root, state, ctx)
        check_next(status, spec, phase)
        checklists = status["next"]["checklists"]
        if checklists and "--ignore-checklists" not in options:
            raise fail("checklists-open", spec, spec=spec, checklists=checklists)
        if ctx.git:
            prepare_branch(root, spec)
        set_feature_directory(root, spec)
        attempt = new_attempt(state, options)
        continues = status["next"]["retry"] is not None
        atomic_write(own_dir(root) / BRIEF_NAME, brief_text(root, attempt, ctx.git, continues).encode("utf-8"))
        save_open_step(root, take_snapshot(root, attempt, ctx.git), attempt)
        state["attempts"].append(attempt)
        save_state(root, state)  # last: only this makes the step open
    finally:
        lock.release()
    brief = f"{OWN_DIR}/{BRIEF_NAME}"
    return io.emit({
        "id": attempt["id"], "spec": spec, "phase": phase, "branch": spec if ctx.git else None,
        "agent": attempt["agent"], "started_at": attempt["started_at"], "continues": continues, "brief": brief,
        "prompt": f"Read {brief} in the project root and do exactly what it says. It must be for step {attempt['id']};"
                  " otherwise stop and say so.",
    })


# ------------------------------------------------------------ verification


def recorded_task_ids(state: dict, spec: str) -> list[str]:
    ids = [a["task_ids"] for a in state["attempts"] if a["spec"] == spec and a["task_ids"] is not None]
    return ids[-1] if ids else []


def problem(code: str, paths: list[str] | tuple[str, ...] = ()) -> dict:
    return {"code": code, "paths": [clean_path(shown(path)) for path in paths]}


def verify_always(root: Path, step: dict, git: bool) -> list[dict]:
    """What no step may do, whatever its executor reports."""
    found = []
    protected = changed_keys(step["protected"], protected_hashes(root))
    if protected:
        found.append(problem("protected-changed", protected))
    if step["branch"] is not None:
        if (current_branch(root) if git else None) != step["branch"]:
            found.append(problem("branch-changed"))
        if git and run_pushed(root, step):
            found.append(problem("pushed"))
    return found


def verify_artifacts(root: Path, state: dict, spec: str, phase: str) -> list[dict]:
    """What plan, tasks and implement must leave behind."""
    if phase == "plan":
        return [] if plan_generated(root, spec) else [problem("plan-missing")]
    if phase == "tasks":
        return [] if tasks_generated(root, spec) else [problem("tasks-missing")]
    found = []
    _, open_, ids = task_counts(root, spec)
    if not tasks_generated(root, spec) or open_:
        found.append(problem("tasks-unfinished"))
    if any(task_id not in ids for task_id in recorded_task_ids(state, spec)):
        found.append(problem("tasks-removed", [f"specs/{spec}/tasks.md"]))
    return found


def verify_check(root: Path, step: dict, spec: str, said: str, git: bool) -> tuple[list[dict], list[str] | None]:
    """(problems of a convergence check, the IDs of the tasks it appended)."""
    tasks_rel = f"specs/{spec}/tasks.md"
    found, ids = [], None
    new = read_text(root / tasks_rel) or ""
    length = step["tasks"]["length"]
    kept = sha(new[:length].encode("utf-8")) == step["tasks"]["hash"]
    unchanged = kept and len(new) == length
    if not unchanged:
        ids = appended_ids(new[:length], new) if kept else None
        if ids is None:
            found.append(problem("check-rewrote-tasks", [tasks_rel]))
    reported = {masked(tasks_rel), *step["protected"], *protected_hashes(root)}  # the others have their own problem
    changed = changed_keys(step["tree"], tree_hashes(root, git))
    decisions = masked(f"specs/{spec}/{DECISIONS_NAME}")  # information for the maintainer; changing it is no failure
    other = [key for key in changed if key not in reported and key != decisions]
    if other or (unchanged and git and head(root) != step["head"] and decisions not in changed):
        found.append(problem("check-touched-files", other))
    if unchanged and said == "tasks-appended":
        found.append(problem("check-no-tasks"))
    if ids and said == "converged":
        found.append(problem("report-mismatch"))
    return found, ids


CONVERGENCE_HEADING = re.compile(r"^## Phase \d+: Convergence\s*$")
RULE = re.compile(r"^---\s*$")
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
    rules = headings = 0
    ids: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        if RULE.match(line):  # speckit-converge often separates its section with one rule
            if rules or headings:
                return None
            rules += 1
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
                item = {"id": match.group(1), "text": tail.group(1), "source_ref": tail.group(2),
                        "gap_type": tail.group(3)}
            else:
                item = {"id": match.group(1), "text": body, "source_ref": None, "gap_type": None}
            item["text"] = clean_text(item["text"][:300])
            if item["source_ref"] is not None:
                item["source_ref"] = clean_text(item["source_ref"][:300])
            items.append(item)
    return items[:50], len(items)


# ------------------------------------------------------------------ finish


def ending_attempt(state: dict, options: dict) -> dict:
    """The open attempt when --id names it. Raises Failure."""
    opened = open_attempt(state)
    if opened is None:
        raise fail("no-open-step")
    if opened["id"] != int(options["--id"]):
        raise fail("no-open-step", open_step=attempt_summary(opened, OPEN_KEYS))
    return opened


def given_report(options: dict) -> dict:
    """What the executor said, in the recorded form."""
    report: dict = {"status": options["--status"], "summary": options["--summary"]}
    if "--convergence" in options:
        report["convergence"] = options["--convergence"]
    if options["--status"] == "failed":
        report["failure"] = {"kind": options["--kind"], "step": options["--step"],
                             "reason": options["--failure-reason"]}
    if "--tasks" in options:
        report["tasks"] = [task.strip() for task in options["--tasks"].split(",")]
    return clean_report(report)


def end_attempt(root: Path, state: dict, attempt: dict, outcome: str, **fields) -> None:
    """Record the result; the step is no longer open."""
    attempt.update(fields, outcome=outcome, ended_at=utc_now(), tasks_hash=tasks_hash(root, attempt["spec"]))
    save_state(root, state)
    remove_own(root, (OPEN_STEP_NAME, BRIEF_NAME))


def ended_view(root: Path, state: dict, attempt: dict, git: bool) -> dict:
    """The output of finish and abandon."""
    report = attempt["report"]
    failure = None
    if attempt["outcome"] == "failed":
        failure = dict(report["failure"], tasks=report.get("tasks", []))
    found, total = findings(root, attempt)
    row = Context(root, state).spec_state(attempt["spec"])
    return {
        **{key: attempt[key] for key in ("id", "spec", "phase", "agent", "outcome")},
        "counts_as_failure": attempt["outcome"] in FAILURE_OUTCOMES,
        "duration_seconds": max(0, int(parse_ts(attempt["ended_at"]) - parse_ts(attempt["started_at"]))),
        "summary": report["summary"] if report is not None else None,
        "failure": failure,
        "problems": attempt["problems"],
        "convergence": attempt["convergence"],
        "findings": found,
        "findings_total": total,
        "dirty": [clean_path(p) for p in dirty_paths(root)] if git else [],
        "state_after": {key: row[key] for key in ("state", "next_phase", "tasks_total", "tasks_open")},
    }


def command_finish(io: Io, options: dict) -> int:
    root = io.root
    read_records(root)
    lock = take_lock(root)
    try:
        state = read_records(root)
        attempt = ending_attempt(state, options)
        spec, phase = attempt["spec"], attempt["phase"]
        completed = options["--status"] == "completed"
        if ("--convergence" in options) != (completed and phase == "check"):
            raise Usage
        step = load_open_step(root, attempt)
        if step is None:
            raise fail("snapshot-unreadable", attempt["id"])
        git = is_git(root)
        versioned = git and step["branch"] is not None
        found, appended = [], None
        if completed and phase == "check":
            found, appended = verify_check(root, step, spec, options["--convergence"], versioned)
        elif completed:
            found = verify_artifacts(root, state, spec, phase)
        found += verify_always(root, step, git)
        if completed and versioned:
            dirty = dirty_paths(root)
            if dirty:
                found.append(problem("uncommitted", dirty))
        fields: dict = {"report": given_report(options), "problems": found}
        if not completed:
            outcome = "failed"
        elif any(item["code"] not in HINT_CODES for item in found):
            outcome = "verify-failed"
        elif appended:
            outcome = "gaps-found"
            fields.update(convergence="tasks-appended", appended=appended, task_ids=step["tasks"]["ids"] + appended)
        else:
            outcome = "succeeded"
            if phase == "check":
                fields["convergence"] = "converged"
            elif phase == "tasks":
                fields["task_ids"] = task_counts(root, spec)[2]
        end_attempt(root, state, attempt, outcome, **fields)
        view = ended_view(root, state, attempt, git)
    finally:
        lock.release()
    return io.emit(view)


# ----------------------------------------------------------------- abandon


def command_abandon(io: Io, options: dict) -> int:
    """Give up the open step. Works without a readable snapshot: it is the only way out."""
    root = io.root
    read_records(root)
    lock = take_lock(root)
    try:
        state = read_records(root)
        attempt = ending_attempt(state, options)
        step = load_open_step(root, attempt)
        git = is_git(root)
        found = verify_always(root, step, git) if step is not None else []
        end_attempt(root, state, attempt, "abandoned", problems=found, worktree=worktree_fingerprint(root))
        view = ended_view(root, state, attempt, git)
    finally:
        lock.release()
    return io.emit(view)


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
    if speckit_check(root) == "missing":
        raise fail("speckit-missing")
    read_records(root)
    lock = take_lock(root)
    try:
        state = read_records(root)
        refuse_open_step(state)
        ctx = Context(root, state)
        status = compute_status(root, state, ctx)
        nxt = status["next"]
        check_next(status, spec, "test")
        command, cause = test_command(root, spec)
        if command is None:
            detail = {"missing": "no backtick command on the **Testing**: line",
                      "placeholder": "the **Testing**: command is a placeholder",
                      "secret": "the **Testing**: command looks like a secret and was not run"}[cause]
            raise fail("no-test-command", spec, detail=detail)
        started = now_ts()
        running = {"agent": options["--agent"], "spec": spec, "started_at": format_ts(started)}
        atomic_write(own_dir(root) / TEST_RUN_NAME, dumps(running))
        try:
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
            remove_own(root, (TEST_RUN_NAME,))  # before the lock is released
    finally:
        lock.release()
    lines = output.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    tail = [SECRET_LINE if secret(line) else line for line in lines[-40:]]
    return io.emit({"spec": spec, "command": command, "exit_code": exit_code, "passed": exit_code == 0,
                    "covers": targets if exit_code == 0 else [spec], "duration_seconds": duration,
                    "output_tail": tail})


# -------------------------------------------------------------------- main

HANDLERS = {
    "status": command_status, "start": command_start, "finish": command_finish,
    "abandon": command_abandon, "test": command_test,
}


def main(argv: list[str] | None = None, root: Path | None = None, stdout=None, stderr=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    io = Io(Path(root) if root is not None else Path.cwd(),
            stdout if stdout is not None else sys.stdout.buffer,
            stderr if stderr is not None else sys.stderr.buffer)
    try:
        command, options = parse_args(argv)
    except Usage:
        return io.emit({"error": USAGE, "reason": "usage"}, EXIT_FAILED)
    try:
        return HANDLERS[command](io, options)
    except Usage:
        return io.emit({"error": USAGE, "reason": "usage"}, EXIT_FAILED)
    except Failure as error:
        return io.failure(error)
    except OSError as error:
        return io.emit({"error": MESSAGES["os-error"].format(error.strerror or error), "reason": "os-error"},
                       EXIT_FAILED)


if __name__ == "__main__":
    sys.exit(main())
