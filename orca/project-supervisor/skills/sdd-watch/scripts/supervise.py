# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""The rules of a supervised project that can be checked: deadlines, red lines, limits, the merge gate, push, pull
requests, merges, records and the material of the reports.

The bot hands out the steps, judges what needs understanding and talks with the maintainer; sdd_drive.py decides the
next step and whether a spec is done. Everything happens in a clone next to the maintainer's folder. The maintainer's
folder is only read, and the events are kept in records/ of this skill, one file for each project.

Usage: uv run supervise.py <command> --project <the maintainer's folder> [options]
SKILL.md says when to use which command. Output is one JSON object on stdout; exit code 0 means success, 1 refused or
failed, 3 a missing prerequisite. Nothing runs when this file is imported.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

RECORDS = Path(__file__).resolve().parent.parent / "records"
VERSION = 1

ANSWER_SECONDS = 180  # without an answer the recommendation may be adopted after this time
REPORT_SECONDS = 3600
CI_START_SECONDS = 600  # a pull request without any check counts as failed after this time
STEP_LIMIT = 2  # interventions for one spec and stage
COMMAND_SECONDS = 120
NETWORK_SECONDS = 900
LOCK_SECONDS = 1.0

MAIN = "main"
NO_PUSH = "no-push://only-the-supervisor-pushes"  # the push address of the clone; git has no such transport
SOURCE_REF = "refs/agent-settings/source"  # the commit the maintainer handed over
PUT_ASIDE = "refs/agent-settings/put-aside/"  # <branch>/<short commit>: work that was given up is kept here

RED_LINES = ("maintainer-changes", "protected-or-diverged", "spec-change", "checklist",
             "usage-or-repeated-failure", "merge-confirmation")
KINDS = ("decision", *RED_LINES)
ABOUT_A_SPEC = ("decision", "usage-or-repeated-failure")  # questions that always belong to one spec
SCOPES = ("technical", "requirement")
STAGES = ("plan", "tasks", "implement", "test", "check", "ci", "merge")

PREREQUISITES = ("dependency", "not-handed-over", "no-origin", "default-branch", "workspace-conflict",
                 "records-unreadable")
MESSAGES = {
    "usage": "wrong arguments: {}",
    "dependency": "{} is missing or cannot be used",
    "not-handed-over": "this project is not supervised; the maintainer has to hand it over first",
    "no-origin": "the project is not a git repository with a remote named origin",
    "default-branch": "the default branch of origin is not main",
    "workspace-conflict": "the folder of the clone is missing or holds something else; it was not changed",
    "source-dirty": "the maintainer has uncommitted changes in documents that have to be brought into main",
    "docs-conflict": "main and the maintainer's documents cannot be put together",
    "diverged": "{}",
    "remote-changed": "{}",
    "secret": "a text or a change looks like it holds a secret; it is not shown",
    "private": "the text holds an e-mail address or a path of this machine; write it without them",
    "busy": "{}",
    "pr-open": "pull request {} is not merged yet",
    "pr-closed": "pull request {} was closed without being merged",
    "red-line": "only the maintainer can decide this; keep waiting",
    "too-early": "the maintainer still has time to answer",
    "limit": "the same problem was already repaired 2 times; ask the maintainer",
    "gate": "the merge gate has not passed",
    "records-unreadable": "the records of this project are damaged; nothing was changed",
    "not-ready": "{}",
    "command-failed": "{}",
}


class Failure(Exception):
    def __init__(self, reason: str, *args, **fields):
        super().__init__(reason)
        self.reason = reason
        self.message = MESSAGES[reason].format(*args)
        self.fields = fields


class Unreadable(Exception):
    """A record that is damaged."""


# ------------------------------------------------------------------ processes and time


def now() -> float:
    return time.time()


def run(args: list[str], cwd: Path, *, stdin: bytes | None = None, env: dict[str, str] | None = None,
        timeout: float = COMMAND_SECONDS) -> subprocess.CompletedProcess:
    """Every process this script starts. Raises FileNotFoundError when the command does not exist."""
    command = shutil.which(args[0])  # Windows needs the full name of a .cmd file
    if command is None:
        raise FileNotFoundError(args[0])
    extra = {"creationflags": 0x08000000} if os.name == "nt" else {}  # no console window
    source = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(
        [command, *args[1:]], cwd=cwd, capture_output=True, timeout=timeout,
        # Without optional locks git does not refresh the index of a folder that is only read.
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", **(env or {})}, **source, **extra)


def call(args: list[str], cwd: Path, **options) -> subprocess.CompletedProcess:
    """run for a command that has to exist and to end in time."""
    name = " ".join(args[:2]) if args[0] != "git" else f"git {next((a for a in args[1:] if a[0] != '-'), '')}"
    try:
        return run(args, cwd, **options)
    except FileNotFoundError:
        if not Path(cwd).is_dir():
            raise Failure("workspace-conflict")
        raise Failure("dependency", args[0])
    except NotADirectoryError:
        raise Failure("workspace-conflict")
    except subprocess.TimeoutExpired:
        raise Failure("command-failed", f"{name} took too long")


def git_try(cwd: Path, *args: str, **options) -> str | None:
    """The output of git without the last newline, or None when it failed."""
    done = call(["git", *args], cwd, **options)
    return done.stdout.decode("utf-8", "replace").removesuffix("\n") if done.returncode == 0 else None


def git(cwd: Path, *args: str, **options) -> str:
    out = git_try(cwd, *args, **options)
    if out is None:
        # The message of git is not repeated: it can hold an address with a password.
        raise Failure("command-failed", f"git {args[0]} failed")
    return out


def format_time(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text: str) -> float:
    """Raises ValueError."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


# ------------------------------------------------------------------ the deployed skills

_drive: dict[Path, object] = {}


def drive_path() -> Path:
    return Path.home() / ".claude" / "skills" / "sdd-drive" / "scripts" / "sdd_drive.py"


def drive():
    """The deployed sdd_drive.py as a module. Used for its lists, its checks and the forms of its files; its commands
    are always run as the command line."""
    path = drive_path()
    if path not in _drive:
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec = importlib.util.spec_from_file_location(f"_supervise_sdd_drive_{len(_drive)}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception:
            raise Failure("dependency", "the deployed sdd-drive skill")
        finally:
            sys.dont_write_bytecode = keep
        _drive[path] = module
    return _drive[path]


# ------------------------------------------------------------------ texts

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MACHINE_PATH = re.compile(r"(?<![\w.])/(?:home|Users|root|mnt|media)/\w|\b[A-Za-z]:[\\/]\w")


def is_private(text: str, folders: list[Path]) -> bool:
    if EMAIL.search(text) or MACHINE_PATH.search(text):
        return True
    return any(len(form) > 3 and form in text for folder in folders for form in (str(folder), folder.as_posix()))


def check_text(text: str, folders: list[Path]) -> None:
    """Every text that the bot writes, and everything that goes to the maintainer or to GitHub."""
    if drive().looks_like_secret(text):
        raise Failure("secret")
    if is_private(text, [*folders, Path.home()]):
        raise Failure("private")


# ------------------------------------------------------------------ records

EVENT_FIELDS = {
    "handover": ("source", "workspace", "commit", "specs"),
    "dispatch": ("spec", "phase", "step", "started_at", "agent", "model", "session", "reason"),
    "push": ("branch", "head"),
    "delivery": ("branch", "spec", "pr", "head", "files"),
    "question": ("kind", "spec", "stage", "background", "options", "recommended", "scope", "covers"),
    "answer": ("question", "text"),
    "adoption": ("question", "option", "why"),
    "intervention": ("spec", "stage", "problem", "options", "action", "why", "scope", "repair_task"),
    "judgement": ("spec", "item", "value", "why", "head", "checks"),
    "confirmation": ("spec", "condition", "question", "text", "head"),
    "wait": ("until", "reason"),
    "merge": ("pr", "spec", "head", "commit", "unapplied"),
    "closed": ("pr", "branch", "spec", "head"),
    "report": ("kind",),
    "stop": ("reason",),
}


def read_events(path: Path) -> list[dict]:
    """The events of a record. An incomplete last line is left out. Raises Unreadable for anything else that is wrong."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        raise Unreadable
    events: list[dict] = []
    for line in data.split(b"\n")[:-1]:
        try:
            event = json.loads(line.decode("utf-8"))
            if not (isinstance(event, dict) and event["v"] == VERSION and type(event["id"]) is int
                    and event["id"] > (events[-1]["id"] if events else 0)
                    and all(name in event for name in EVENT_FIELDS[event["type"]])):
                raise ValueError
            parse_time(event["at"])
            if event["type"] == "wait":
                parse_time(event["until"])
        except (ValueError, KeyError, TypeError):
            raise Unreadable
        events.append(event)
    return events


def append_events(path: Path, events: list[dict], new: list[dict]) -> list[dict]:
    """Add events (type and fields) after the ones read before, in one write; returns them as they were written."""
    written = []
    number = events[-1]["id"] if events else 0
    for event in new:
        assert set(event) == {"type", *EVENT_FIELDS[event["type"]]}, event
        number += 1
        written.append({"v": VERSION, "id": number, "at": format_time(now()), **event})
    lines = "".join(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n" for event in written).encode("utf-8")
    with open(path, "a+b") as handle:
        handle.seek(0)
        data = handle.read()
        if data and not data.endswith(b"\n"):
            handle.truncate(data.rfind(b"\n") + 1)  # the rest of a write that was interrupted
        handle.seek(0, os.SEEK_END)
        handle.write(lines)
        handle.flush()
        os.fsync(handle.fileno())
    events.extend(written)
    return written


class Lock:
    """An operating-system lock on a file; released when the process ends."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        deadline = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    self.handle.seek(0)
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    self.handle.close()
                    raise Failure("busy", "another command is running for this project")
                time.sleep(0.05)

    def __exit__(self, *exc):
        if os.name == "nt":
            import msvcrt

            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        self.handle.close()


def main_work_tree(project: Path) -> Path | None:
    """The folder of the main work tree; None when project is not in a git repository. All work trees share it."""
    if not project.is_dir():
        return None
    first = (git_try(project, "worktree", "list", "--porcelain") or "").split("\n")[0]
    return Path(first.removeprefix("worktree ")).resolve() if first.startswith("worktree ") else None


def record_path(source: Path) -> Path:
    digest = hashlib.sha256(str(source).encode("utf-8", "surrogatepass")).hexdigest()
    return RECORDS / f"{source.name}-{digest[:8]}.jsonl"


# What the events say. check.py uses these functions too, so they need nothing but the events.


def of_type(events: list[dict], *kinds: str) -> list[dict]:
    return [event for event in events if event["type"] in kinds]


def active_handover(events: list[dict]) -> dict | None:
    """The latest handover, unless the tracking was stopped after it."""
    last = (of_type(events, "handover", "stop") or [None])[-1]
    return last if last is not None and last["type"] == "handover" else None


def this_period(events: list[dict]) -> list[dict]:
    """The events of this supervision, which began after the last stop."""
    stops = [index for index, event in enumerate(events) if event["type"] == "stop"]
    return events[stops[-1] + 1:] if stops else events


def open_delivery(events: list[dict]) -> dict | None:
    """The delivery whose pull request is not merged yet and was not given up."""
    return still_open(events, (of_type(events, "delivery") or [None])[-1])


def still_open(events: list[dict], delivery: dict | None) -> dict | None:
    ended = {event["pr"] for event in of_type(events, "merge", "closed")}
    return delivery if delivery is not None and delivery["pr"] not in ended else None


def last_with(events: list[dict], event_type: str, /, **fields) -> dict | None:
    found = [e for e in of_type(events, event_type) if all(e[key] == value for key, value in fields.items())]
    return found[-1] if found else None


def pending_questions(events: list[dict]) -> list[dict]:
    settled = {event["question"] for event in of_type(events, "answer", "adoption")}
    return [event for event in of_type(events, "question") if event["id"] not in settled]


def is_due(question: dict) -> bool:
    """Whether the recommendation may be adopted. Never for a red line, however long it waits."""
    return question["kind"] == "decision" and now() - parse_time(question["at"]) >= ANSWER_SECONDS


def current_wait(events: list[dict]) -> dict | None:
    """The latest wait while its time has not come."""
    last = (of_type(events, "wait") or [None])[-1]
    return last if last is not None and now() < parse_time(last["until"]) else None


def deadlines(events: list[dict]) -> list[str]:
    """What has become due, each under a name of its own: questions, the end of a wait and the hourly report."""
    found = [f"question:{event['id']}" for event in pending_questions(events) if is_due(event)]
    last = (of_type(events, "wait") or [None])[-1]
    if last is not None and current_wait(events) is None and not any(
            event["type"] != "report" and event["id"] > last["id"] and event["at"] >= last["until"] for event in events):
        found.append(f"wait:{last['id']}")  # nothing was done since it ended
    period = this_period(events)
    since = (of_type(period, "report")[-1:] or of_type(period, "handover") or [None])[0]
    if since is not None and now() - parse_time(since["at"]) >= REPORT_SECONDS:
        found.append(f"report:{since['id']}")
    return found


# ------------------------------------------------------------------ a project


class Work:
    """A supervised project: where its things are and its events."""

    def __init__(self, source: Path):
        self.source = source
        self.workspace = source.parent / f"{source.name}-bot"
        self.path = record_path(source)
        self.events: list[dict] = []

    def load(self) -> None:
        try:
            self.events = read_events(self.path)
        except Unreadable:
            raise Failure("records-unreadable")

    @property
    def handover(self) -> dict:
        found = active_handover(self.events)
        if found is None:
            raise Failure("not-handed-over")
        return found

    def check(self, *texts: str) -> None:
        for text in texts:
            check_text(text, [self.source, self.workspace])

    def add(self, event_type: str, /, **fields) -> dict:
        return append_events(self.path, self.events, [{"type": event_type, **fields}])[0]

    def add_once(self, event_type: str, about: tuple[str, ...], /, **fields) -> dict:
        """add, unless the latest event of this kind with the same values in about already says the same."""
        last = last_with(self.events, event_type, **{key: fields[key] for key in about})
        return last if last is not None and last_with([last], event_type, **fields) \
            else self.add(event_type, **fields)

    def is_ours(self) -> bool:
        """Whether the folder of the clone is the clone of this project."""
        if not (self.workspace / ".git").exists():
            return False
        return git_try(self.workspace, "config", "--local", "--get", "agentsettings.source") == str(self.source)

    def need_workspace(self) -> Path:
        if not self.is_ours():
            raise Failure("workspace-conflict")
        return self.workspace


# ------------------------------------------------------------------ files of a commit


def blobs(repo: Path, revision: str, paths: list[str]) -> dict[str, bytes]:
    """The content of the files at a commit; a path that does not exist there is left out."""
    if not paths:
        return {}
    request = "".join(f"{revision}:{path}\n" for path in paths).encode("utf-8", "surrogateescape")
    done = call(["git", "cat-file", "--batch"], repo, stdin=request)
    data, found = done.stdout, {}
    for path in paths:
        header, _, data = data.partition(b"\n")
        if header.endswith(b" missing"):
            continue
        size = int(header.rsplit(b" ", 1)[1])
        found[path], data = data[:size], data[size + 1:]
    return found


def specs_at(repo: Path, revision: str) -> dict[str, bool]:
    """Every spec folder at a commit, and whether all its tasks are checked."""
    names = (git_try(repo, "ls-tree", "-r", "-z", "--name-only", revision, "--", "specs/") or "").split("\0")
    folders = {name.split("/")[1] for name in names if name.count("/") >= 2}
    folders = {name for name in folders if drive().spec_number(name) is not None}
    tasks = blobs(repo, revision, [f"specs/{name}/tasks.md" for name in sorted(folders)])
    result = {}
    for name in folders:
        text = drive().normalize_newlines(tasks.get(f"specs/{name}/tasks.md", b"")).decode("utf-8", "replace")
        entries = drive().task_entries(text)
        result[name] = bool(entries) and all(checked for _, checked in entries)
    return result


def in_number_order(names) -> list[str]:
    return sorted(names, key=lambda name: (int(drive().spec_number(name).replace("-", "")), name))


SPECKIT_SKILL = re.compile(r"\.(?:claude|agents)/skills/speckit-[^/]+/")


def is_document(path: str, wanted) -> bool:
    """Whether the documents of a handover include this file. wanted(spec) tells for which specs."""
    if path.startswith(".specify/"):
        # Not the run records of the SDD skills and the local state of Spec Kit, in case they were committed.
        return path != drive().FEATURE_JSON and not re.match(r"\.specify/sdd-[^/]+/", path)
    if SPECKIT_SKILL.match(path):
        return True
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != "specs" or drive().spec_number(parts[1]) is None or not wanted(parts[1]):
        return False
    return parts[2] == "checklists" if len(parts) > 3 else parts[2] in ("spec.md", drive().PLAN_INPUT_NAME)


def changed_files(repo: Path) -> list[str]:
    """Uncommitted changes, with the untracked files; nothing in the folder is written."""
    parts = iter(git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0"))
    result = set()
    for item in parts:
        if len(item) > 3:
            result.add(item[3:])
            if item[0] in "RC":
                result.add(next(parts, ""))
    return sorted(path for path in result if path and not drive().excluded(path.rstrip("/")))


# ------------------------------------------------------------------ handover, stop


def command_handover(project: Path, options) -> dict:
    source = main_work_tree(project)
    root = git_try(project, "rev-parse", "--show-toplevel") if source else None
    url = git_try(source, "remote", "get-url", "origin") if root else None
    if not url:
        raise Failure("no-origin")
    root = Path(root)
    if git_try(root, "config", "--local", "--get", "agentsettings.source"):
        raise Failure("usage", "this folder is the clone of the supervisor, not the maintainer's project")
    default = git(source, "ls-remote", "--symref", "origin", "HEAD", timeout=NETWORK_SECONDS)
    if default.split("\n")[0] != f"ref: refs/heads/{MAIN}\tHEAD":
        raise Failure("default-branch")
    work = Work(source)
    with Lock(work.path.with_suffix(".lock")):
        work.load()
        created = make_workspace(work, url)
        clone = work.workspace
        record_put_aside(work)
        # The maintainer's folder is only read. This ref is outside refs/remotes, where sdd-drive looks for pushes.
        git(clone, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", str(root), f"+HEAD:{SOURCE_REF}",
            timeout=NETWORK_SECONDS)
        commit = git(clone, "rev-parse", f"{SOURCE_REF}^{{commit}}")
        theirs, ours = specs_at(clone, commit), specs_at(clone, f"origin/{MAIN}")
        finished = {name for state in (theirs, ours) for name, done in state.items() if done}
        dirty = [path for path in changed_files(root) if is_document(path, lambda spec: spec not in finished)]
        if dirty:
            raise Failure("source-dirty", paths=[drive().clean_path(path) for path in dirty])
        event, recorded, specs = active_handover(work.events), False, {*theirs, *ours} - finished
        same = event is not None and (event["commit"], event["workspace"]) == (commit, str(clone))
        if same:  # main may have new specs, and the maintainer wants them; one that both gave up is withdrawn
            specs |= set(event["specs"]) & {*theirs, *ours}
        if not same or specs != set(event["specs"]):
            event = work.add("handover", source=str(source), workspace=str(clone), commit=commit,
                             specs=in_number_order(specs))
            recorded = True
    return {"project": work.path.stem, **{key: event[key] for key in ("source", "workspace", "commit", "specs")},
            "created": created, "recorded": recorded}


def make_workspace(work: Work, url: str) -> bool:
    """Make the clone or bring its settings and refs up to date; whether it was made now."""
    clone, created = work.workspace, False
    if not os.path.lexists(clone):
        # The mark is set before anything is fetched, so an interrupted clone is still known as ours.
        git(work.source, "clone", "--quiet", "-c", f"agentsettings.source={work.source}",
            "-c", f"remote.origin.pushurl={NO_PUSH}", url, str(clone), timeout=NETWORK_SECONDS)
        created = True
    elif not work.is_ours():
        raise Failure("workspace-conflict")
    settings = {"remote.origin.pushurl": NO_PUSH}
    for name in ("user.name", "user.email"):
        value = git_try(work.source, "config", "--local", "--get", name)
        if value:
            settings[name] = value
    for name, value in settings.items():
        if git_try(clone, "config", "--local", "--get", name) != value:
            git(clone, "config", "--local", name, value)
    if not created:
        fetch(clone)
    if git_try(clone, "rev-parse", "--verify", "--quiet", "HEAD") is None:  # the clone was interrupted
        git(clone, "switch", "--quiet", "--force-create", MAIN, "--track", f"origin/{MAIN}")
    return created


def command_stop(work: Work, options) -> dict:
    work.handover
    work.check(options.reason)
    delivery = open_delivery(work.events)
    return {"event": work.add("stop", reason=options.reason), "open_pr": delivery["pr"] if delivery else None}


# ------------------------------------------------------------------ questions

RED_LINE_NOTE = "這件事只有你能決定，我會等你回覆。"
DECISION_NOTE = "3 分鐘內沒有回覆時，我會採用建議的選項並記錄。"


def question_text(event: dict, events: list[dict]) -> str:
    lines = [f"[{event['spec']}] {event['background']}" if event["spec"] else event["background"], ""]
    decisions = (event["covers"] or {}).get("decisions")
    if decisions:
        questions = {e["id"]: e for e in of_type(events, "question")}
        lines += ["這次確認涵蓋我自行決定的需求：",
                  *(f"- {describe_intervention(e) if e['type'] == 'intervention' else describe_adoption(e, questions)}"
                    for e in of_type(events, "adoption", "intervention") if e["id"] in decisions), ""]
    files = (event["covers"] or {}).get("files")
    if files and event["kind"] == "spec-change":
        lines += ["實作期間你修改過的文件：", *(f"- `{drive().clean_path(path)}`{'' if entry else '（已刪除）'}"
                                    for path, entry in files.items()), ""]
    if (event["covers"] or {}).get("wanted") is False:
        lines += ["這份 spec 已不在交付範圍，或已經在 `main` 完成。", ""]
    lines += [f"{number}. {option}{'（建議）' if number == event['recommended'] else ''}"
              for number, option in enumerate(event["options"], 1)]
    return "\n".join([*lines, "", DECISION_NOTE if event["kind"] == "decision" else RED_LINE_NOTE])


def facts_of(work: Work, kind: str, spec: str | None) -> dict | None:
    """What the maintainer is asked about, as it is now: an answer covers this and nothing that comes later."""
    if kind in ("merge-confirmation", "protected-or-diverged"):
        clone = work.need_workspace()
        head = {"head": branch_tip(clone, spec or docs_branch(work))}
        return head if kind != "merge-confirmation" else {
            **head, "decisions": [e["id"] for e in own_decisions(work.events, spec)] if spec else []}
    if spec and kind == "spec-change":
        return situation(work, spec)
    if spec and kind == "checklist":
        place = f"specs/{spec}/checklists/"
        return {"files": {path: list(entry) for path, entry in tree_entries(work.need_workspace(), "HEAD").items()
                          if path.startswith(place)}}
    return None


def last_end(events: list[dict], spec: str | None) -> int:
    """The event that ended the last implementation of a spec, by a merge or by giving it up; 0 without one. What the
    maintainer said before about its changes or its open items does not count for the next implementation."""
    return max((event["id"] for event in of_type(events, "merge", "closed") if event["spec"] == spec), default=0)


def command_ask(work: Work, options) -> dict:
    work.handover
    if options.kind in ABOUT_A_SPEC and not (options.spec and in_range(work, options.spec)):
        raise Failure("usage", "this kind of question needs --spec with a spec that was handed over")
    if options.stage and options.kind != "usage-or-repeated-failure":
        raise Failure("usage", "--stage belongs to a question about a repeated failure")
    work.check(options.background, *options.option)
    about = {"kind": options.kind, "spec": options.spec, "stage": options.stage, "background": options.background}
    event = last_with(pending_questions(work.events), "question", **about)
    if event is None:
        event = work.add("question", **about, options=options.option, recommended=options.recommended,
                         scope=options.scope, covers=facts_of(work, options.kind, options.spec))
    return {"event": event, "text": question_text(event, work.events)}


def question_of(work: Work, options) -> dict:
    question = last_with(work.events, "question", id=options.question)
    if question is None:
        raise Failure("usage", "there is no question with this number")
    return question


def answered_question(work: Work, number: int, spec: str | None, kind: str) -> dict:
    """A question of this kind about this spec that the maintainer has answered."""
    question = last_with(work.events, "question", id=number)
    if question is None or (question["spec"], question["kind"]) != (spec, kind):
        raise Failure("usage", f"--question has to be a question of the kind {kind} about the same")
    if not last_with(work.events, "answer", question=number):
        raise Failure("not-ready", "the maintainer has not answered this question")
    if kind == "spec-change" and question["id"] < last_end(work.events, spec):
        raise Failure("not-ready", "the question was about an earlier implementation of this spec; ask again")
    return question


def command_answer(work: Work, options) -> dict:
    """Also for a question whose recommendation was adopted: the maintainer may disagree later."""
    work.handover
    work.check(options.text)
    question = question_of(work, options)
    return {"event": work.add_once("answer", ("question",), question=question["id"], text=options.text)}


def command_adopt(work: Work, options) -> dict:
    work.handover
    work.check(options.why)
    question = question_of(work, options)
    if last_with(work.events, "answer", question=question["id"]):
        raise Failure("usage", "the maintainer has answered this question")
    if question["kind"] != "decision":
        raise Failure("red-line")
    earlier = last_with(work.events, "adoption", question=question["id"])
    if earlier is not None:
        return {"event": earlier}
    if not is_due(question):
        raise Failure("too-early")
    return {"event": work.add("adoption", question=question["id"], option=question["recommended"], why=options.why)}


# ------------------------------------------------------------------ waiting


def command_wait(work: Work, options) -> dict:
    work.handover
    work.check(options.reason)
    return {"event": work.add_once("wait", (), until=options.until, reason=options.reason)}


# ------------------------------------------------------------------ git and GitHub


def branch_tip(clone: Path, branch: str) -> str | None:
    return git_try(clone, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")


def current_branch(clone: Path) -> str | None:
    return git_try(clone, "symbolic-ref", "--quiet", "--short", "HEAD")


def is_ancestor(clone: Path, old: str, new: str) -> bool:
    return git_try(clone, "merge-base", "--is-ancestor", old, new) is not None


def fetch(clone: Path) -> None:
    git(clone, "fetch", "--quiet", "--prune", "origin", timeout=NETWORK_SECONDS)


def remote_tips(clone: Path, *branches: str) -> dict[str, str]:
    """The commits of these branches on origin right now; refs/remotes stays as it is."""
    out = git(clone, "ls-remote", "origin", *(f"refs/heads/{branch}" for branch in branches), timeout=NETWORK_SECONDS)
    return {name.removeprefix("refs/heads/"): commit
            for commit, name in (line.split("\t", 1) for line in out.splitlines() if "\t" in line)}


def push(clone: Path, *args: str) -> bool:
    """The only push. It names the address of origin, because the push address of the clone does not work."""
    return git_try(clone, "push", "--quiet", *args[:-1], git(clone, "config", "--get", "remote.origin.url"), args[-1],
                   timeout=NETWORK_SECONDS) is not None


def to_main(clone: Path) -> str:
    """Check out main at the commit of origin's main; that commit. Only ever moves main forward."""
    if branch_tip(clone, MAIN) is None:
        git(clone, "switch", "--quiet", "--create", MAIN, "--track", f"origin/{MAIN}")
    if not is_ancestor(clone, MAIN, f"origin/{MAIN}"):
        raise Failure("diverged", "main of the clone has commits that origin does not have")
    if current_branch(clone) != MAIN:
        git(clone, "switch", "--quiet", MAIN)
    if branch_tip(clone, MAIN) != git(clone, "rev-parse", f"origin/{MAIN}"):
        git(clone, "merge", "--quiet", "--ff-only", f"origin/{MAIN}")
    return git(clone, "rev-parse", "HEAD")


def tree_entries(clone: Path, revision: str) -> dict[str, tuple[str, str]]:
    """(mode, object) of every file at a commit."""
    result = {}
    for item in git(clone, "ls-tree", "-r", "-z", revision).split("\0"):
        if item:
            about, path = item.split("\t", 1)
            mode, _, name = about.split(" ")
            result[path] = (mode, name)
    return result


def changes(clone: Path, old: str, new: str) -> dict[str, tuple[tuple | None, tuple | None]]:
    """(entry before, entry after) of every file that differs; None where it does not exist."""
    parts = iter(git(clone, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-commit-id", old, new).split("\0"))
    result = {}
    for about in parts:
        if about.startswith(":"):
            old_mode, new_mode, old_name, new_name, _ = about[1:].split(" ")
            result[next(parts)] = (None if old_mode == "000000" else (old_mode, old_name),
                                   None if new_mode == "000000" else (new_mode, new_name))
    return result


def added_secrets(clone: Path, old: str, new: str) -> list[dict]:
    """File and line of every added line that looks like it holds a secret, never the line itself."""
    done = call(["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                 "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", old, new], clone)
    if done.returncode != 0:
        raise Failure("command-failed", "git diff failed")
    found, path, number, removed, added = [], "", 0, 0, 0
    for line in done.stdout.decode("utf-8", "replace").split("\n"):
        if removed or added:  # inside a hunk, where a line may look like a header
            if line.startswith("+"):
                if drive().looks_like_secret(line[1:]):
                    found.append({"path": drive().clean_path(path), "line": number})
                number += 1
                added -= 1
            elif line.startswith("-"):
                removed -= 1
        elif line.startswith("+++ "):
            path = line[4:].rstrip("\t").strip('"').removeprefix("b/")
        elif match := re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line):
            removed, number, added = int(match[1] or 1), int(match[2]), int(match[3] or 1)
    return found


def delivered_secrets(clone: Path, tip: str) -> list[dict]:
    """added_secrets for everything a push of this commit would publish: each commit that main on origin does not have
    counts, because a line that a later commit removes stays in the history."""
    main = f"origin/{MAIN}"
    found = added_secrets(clone, git(clone, "merge-base", main, tip), tip)
    for line in git(clone, "rev-list", "--reverse", "--parents", f"{main}..{tip}").splitlines():
        commit, *parents = line.split(" ")
        if not parents:
            parents = [git(clone, "hash-object", "-t", "tree", "--stdin", stdin=b"")]  # the empty tree
        first, *others = (added_secrets(clone, parent, commit) for parent in parents)
        # A merge adds only the lines that none of its parents has.
        found += [item for item in first if item not in found and all(item in other for other in others)]
    return found


PR_FIELDS = ("number,state,url,title,body,isDraft,isCrossRepository,baseRefName,headRefName,headRefOid,mergeable,"
             "reviewDecision,mergeCommit,statusCheckRollup")


def gh_json(clone: Path, *args: str):
    """The JSON gh prints, or None when it failed."""
    done = call(["gh", *args], clone, timeout=COMMAND_SECONDS)
    try:
        return json.loads(done.stdout.decode("utf-8")) if done.returncode == 0 else None
    except ValueError:
        return None


def pull_request(clone: Path, number: int) -> dict | None:
    found = gh_json(clone, "pr", "view", str(number), "--json", PR_FIELDS)
    return found if isinstance(found, dict) else None


def pulls_of(clone: Path, branch: str) -> list[dict]:
    """All pull requests of a branch of this repository, the newest first."""
    found = gh_json(clone, "pr", "list", "--head", branch, "--state", "all", "--limit", "100", "--json", PR_FIELDS)
    if not isinstance(found, list):
        raise Failure("command-failed", "gh could not list the pull requests")
    return sorted((pull for pull in found if not pull["isCrossRepository"]), key=lambda pull: -pull["number"])


# ------------------------------------------------------------------ sdd-drive and the executors


def drive_status(clone: Path) -> dict:
    """What `sdd_drive.py status` prints in the clone, also when it refuses."""
    done = call(["uv", "run", "--quiet", str(drive_path()), "status"], clone)
    try:
        found = json.loads(done.stdout.decode("utf-8"))
        if isinstance(found, dict):
            return found
    except ValueError:
        pass
    raise Failure("command-failed", "sdd-drive gave no usable status")


def last_test(clone: Path, spec: str) -> dict | None:
    """The latest test sdd-drive recorded for a spec."""
    try:
        state = json.loads((clone / drive().OWN_DIR / drive().STATE_NAME).read_text(encoding="utf-8"))
        return [test for test in state["tests"] if test["spec"] == spec][-1]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def refuse_unsettled(clone: Path) -> dict:
    """Refuse while a step or a test is going on or changes are not committed; the status of sdd-drive."""
    sdd = drive_status(clone)
    if sdd.get("locked") or sdd.get("open_step"):
        raise Failure("busy", "a step or a test is going on")
    if sdd.get("reason") in ("conflict", "state-unreadable"):  # an open step could not be seen
        raise Failure("not-ready", f"sdd-drive refuses: {sdd['reason']}")
    dirty = changed_files(clone)
    if dirty:
        raise Failure("busy", "the clone has uncommitted changes", paths=[drive().clean_path(path) for path in dirty])
    return sdd


def agent_states(folder: Path) -> dict[str, str] | None:
    """The state of every agent Orca lists, by session; None when Orca cannot tell."""
    try:
        done = run(["orca", "agent", "list", "--json"], folder, timeout=30)
        agents = json.loads(done.stdout.decode("utf-8"))["result"]["agents"]
        return {session_id(str(a["orcaSessionId"])): a["state"] for a in agents if a.get("orcaSessionId")}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return None


def session_id(text: str) -> str:
    return text.strip().removeprefix("orca_session_id:")


def worker_state(events: list[dict], step: dict, folder: Path) -> tuple[str, dict | None]:
    """(running, ended or unknown; the session and its state) of the executor of an open step."""
    mine = [e for e in of_type(events, "dispatch")
            # A new clone counts its steps from 1 again, so the number alone does not tell which step it is.
            if (e["step"], e["started_at"], e["spec"], e["phase"])
            == tuple(step.get(key) for key in ("id", "started_at", "spec", "phase"))]
    if not mine:
        return "unknown", None
    session, states = mine[-1]["session"], agent_states(folder)
    state = states.get(session) if states is not None else None
    worker = {"session": session, "state": state}
    if states is None:
        return "unknown", worker
    if state == "working":
        return "running", worker
    # A closed conversation is no longer listed.
    return "ended" if state in ("blocked", "waiting", "done", None) else "unknown", worker


def command_dispatch(work: Work, options) -> dict:
    work.handover
    step = drive_status(work.need_workspace()).get("open_step")
    if not step or step["id"] != options.step:
        raise Failure("not-ready", "this is not the open step of sdd-drive")
    session = session_id(options.session)
    work.check(session, options.model, options.reason)
    return {"event": work.add_once("dispatch", ("step", "started_at", "spec", "phase"), spec=step["spec"],
                                   phase=step["phase"], step=step["id"], started_at=step["started_at"],
                                   agent=step["agent"], model=options.model, session=session, reason=options.reason)}


# ------------------------------------------------------------------ the documents of a handover


def main_had(clone: Path, since: str | None, path: str, entry: tuple[str, str]) -> bool:
    """Whether origin's main has held this content of a file after the commit since."""
    span = f"{since}..origin/{MAIN}" if since else f"origin/{MAIN}"
    commits = git(clone, "rev-list", "--first-parent", span, "--", f":(literal){path}")
    return any(git_try(clone, "rev-parse", "--verify", "--quiet", f"{commit}:{path}") == entry[1]
               for commit in commits.splitlines())


def in_progress(work: Work) -> list[str]:
    """The specs under way, also those outside the range: with a branch in the clone or a pull request that is not
    merged. Not a branch without commits of its own whose spec is finished on main: nothing of it is left to do."""
    clone, delivery = work.workspace, open_delivery(work.events)
    delivered = {delivery["spec"]} - {None} if delivery else set()
    names = git(clone, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/").splitlines()
    branches = {name for name in names if drive().spec_number(name) is not None} - delivered
    finished = specs_at(clone, f"origin/{MAIN}") if branches else {}
    return in_number_order(delivered | {name for name in branches if not finished.get(name)
                                        or git(clone, "rev-list", f"origin/{MAIN}..refs/heads/{name}")})


def is_wanted(work: Work, spec: str) -> bool:
    """Whether the spec still has to be implemented: it is in the range and nobody has finished it on main."""
    return spec in work.handover["specs"] and not specs_at(work.workspace, f"origin/{MAIN}").get(spec)


def in_range(work: Work, spec: str) -> bool:
    """Whether the bot may work on a spec: it was handed over, or the maintainer decided to go on with it."""
    return spec in work.handover["specs"] or spec in in_progress(work) and confirmation_of(
        work, spec, "spec-version", branch_tip(work.workspace, spec)) is not None


class Document(NamedTuple):
    """The versions of a document as (mode, object), None where it does not exist. common: what the maintainer and main
    last agreed on. settled: main needs nothing from the maintainer."""

    theirs: tuple[str, str] | None
    main: tuple[str, str] | None
    common: tuple[str, str] | None
    settled: bool


def compare_documents(work: Work, fork: str | None, wanted) -> dict[str, Document]:
    """Every document of the handed over commit and of main. fork is where the two parted; a pull request that the
    maintainer does not have yet has brought later versions of its files."""
    clone = work.workspace
    theirs, main = tree_entries(clone, work.handover["commit"]), tree_entries(clone, f"origin/{MAIN}")
    common, since = tree_entries(clone, fork) if fork else {}, {}
    for merge in of_type(work.events, "merge"):
        brought = last_with(work.events, "delivery", pr=merge["pr"], head=merge["head"])
        if merge["spec"] is None and brought and not (fork and is_ancestor(clone, merge["commit"], fork)):
            common.update({path: tuple(entry) for path, entry in brought["files"].items()})
            since.update(dict.fromkeys(brought["files"], merge["commit"]))
    result = {}
    for path in sorted({*theirs, *main, *common}):
        if is_document(path, wanted):
            mine, now_main, agreed = theirs.get(path), main.get(path), common.get(path)
            settled = mine in (now_main, agreed) or mine is not None and main_had(clone, since.get(path, fork), path, mine)
            result[path] = Document(mine, now_main, agreed, settled)
    return result


def documents(work: Work) -> dict[str, tuple[str, str]]:
    """The files that have to be brought into main before the next spec starts, as (mode, object). Not those of a spec
    that is under way, which has to end first, or finished on main, where nobody would implement a new version."""
    clone, main = work.workspace, f"origin/{MAIN}"
    done = {spec for spec, finished in specs_at(clone, main).items() if finished}
    wanted = set(work.handover["specs"]) - done - set(in_progress(work))
    fork = git_try(clone, "merge-base", main, work.handover["commit"])
    if fork is None:
        raise Failure("docs-conflict", paths=[])
    open_ones = {path: document for path, document in compare_documents(work, fork, lambda spec: spec in wanted).items()
                 if not document.settled}
    conflicts = [drive().clean_path(path) for path, document in open_ones.items()
                 if document.theirs is None or document.main != document.common]
    if conflicts:
        raise Failure("docs-conflict", paths=sorted(conflicts))
    return {path: document.theirs for path, document in open_ones.items()}


def newest_documents(work: Work, spec: str, start: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str] | None]:
    """The documents of a spec as the maintainer wants them now; None for one that was deleted. start: the files where
    its branch began, because one that is gone on both sides since is in neither of them."""
    def belongs(path: str) -> bool:
        return path.startswith(f"specs/{spec}/") and is_document(path, lambda name: name == spec)

    fork = git_try(work.workspace, "merge-base", f"origin/{MAIN}", work.handover["commit"])
    newest = {path: document.main if document.settled else document.theirs
              for path, document in compare_documents(work, fork, lambda name: name == spec).items()}
    return {path: newest.get(path) for path in sorted({*newest, *start}) if belongs(path)}


def work_tip(work: Work, branch: str) -> str | None:
    """The commit of a branch, also when an interrupted put_aside has already taken the branch away."""
    return branch_tip(work.workspace, branch) or kept_tips(work).get(branch, (None, None))[1]


def changed_documents(work: Work, spec: str, tip: str | None = None) -> dict[str, list[str] | None]:
    """The documents of a spec under way that the maintainer changed since its branch began, in their newest version.
    tip: the commit to compare with, when it is not the one of the branch."""
    clone = work.workspace
    tip = tip or work_tip(work, spec)
    if tip is None:
        return {}
    base = git_try(clone, "merge-base", f"origin/{MAIN}", tip)
    ours, start = tree_entries(clone, tip), tree_entries(clone, base) if base else {}
    return {path: newest and list(newest) for path, newest in newest_documents(work, spec, start).items()
            if newest not in (ours.get(path), start.get(path))}


def situation(work: Work, spec: str, tip: str | None = None) -> dict:
    """What the maintainer may have to decide about a spec under way: its changed documents and whether it is wanted."""
    return {"files": changed_documents(work, spec, tip), "wanted": is_wanted(work, spec)}


def needs_decision(now: dict) -> bool:
    return bool(now["files"]) or not now["wanted"]


def documents_left(work: Work) -> bool:
    """Whether main still lacks documents, also those that are in conflict: the command docs tells about them."""
    try:
        return bool(documents(work))
    except Failure as error:
        if error.reason != "docs-conflict":
            raise
        return True


def docs_branch(work: Work) -> str:
    delivery = open_delivery(work.events)
    if delivery is not None and delivery["spec"] is None:
        return delivery["branch"]
    return f"{DOCS_BRANCH}{work.handover['commit'][:8]}"


def moved_on_main(start: dict[str, tuple[str, str]], now_main: dict[str, tuple[str, str]], paths) -> set[str]:
    """The paths that main has changed since a branch began at start. GitHub would merge both changes of such a file, or
    find a conflict, so main would not get the version of the branch."""
    return {path for path in paths if start.get(path) != now_main.get(path)}


def holds_documents(clone: Path, tip: str, files: dict[str, tuple[str, str]]) -> bool:
    """Whether the branch is main with exactly these files, and main has not changed them since it began."""
    main = f"origin/{MAIN}"
    start, now_main = tree_entries(clone, git(clone, "merge-base", main, tip)), tree_entries(clone, main)
    return tree_entries(clone, tip) == {**start, **files} and not moved_on_main(start, now_main, files)


def leave_branch(work: Work, branch: str | None) -> None:
    """Refuse when the clone must not leave its branch: it has commits that are not in main. A branch of documents that
    was never delivered may be left; it is kept, and the documents get a new one."""
    if not git(work.workspace, "rev-list", f"origin/{MAIN}..HEAD"):
        return
    if (branch or "").startswith(DOCS_BRANCH) \
            and still_open(work.events, last_with(work.events, "delivery", branch=branch)) is None:
        return
    raise Failure("busy", "the clone is on a branch whose commits are not in main")


def commit_files(clone: Path, base: str, parents: list[str], files: dict[str, tuple[str, str] | None], message: str) -> str:
    """A commit of base with these files; None deletes one. It is made in an index of its own, so that an interruption
    leaves nothing, and no branch is moved."""
    gone = ("0", "0" * len(base))
    lines = "".join(f"{' '.join(entry or gone)}\t{path}\0" for path, entry in files.items())
    with tempfile.TemporaryDirectory() as folder:
        index = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        git(clone, "read-tree", base, env=index)
        git(clone, "update-index", "-z", "--index-info", env=index, stdin=lines.encode("utf-8", "surrogateescape"))
        tree = git(clone, "write-tree", env=index)
    return git(clone, "commit-tree", tree, *(word for parent in parents for word in ("-p", parent)), "-m", message)


DOCS_BRANCH = "docs/sdd-"
DOCS_TITLE = "docs: 併入 constitution 與 spec"


def others_wanted(work: Work, delivery: dict | None, pull: dict | None) -> bool:
    """Whether the maintainer closed the pull request of the documents and other ones, or none, are wanted now. The same
    ones are not delivered again: the maintainer did not accept them."""
    if delivery is None or delivery["spec"] is not None or pull is None or pull["state"] != "CLOSED":
        return False
    try:
        return {path: list(entry) for path, entry in documents(work).items()} != delivery["files"]
    except Failure as error:
        if error.reason != "docs-conflict":
            raise
        return True  # the command docs tells about it


def command_docs(work: Work, options) -> dict:
    work.handover
    clone = work.need_workspace()
    refuse_unsettled(clone)
    delivery = open_delivery(work.events)
    if delivery is not None and delivery["spec"] is not None:
        raise Failure("pr-open", delivery["pr"])
    fetch(clone)
    files = documents(work)
    pull = pull_request(clone, delivery["pr"]) if delivery else None
    if pull is not None and pull["state"] == "CLOSED":
        if not others_wanted(work, delivery, pull):
            raise Failure("pr-closed", delivery["pr"])
        put_aside(work, delivery["branch"], None, delivery["pr"])
    branch, current = docs_branch(work), current_branch(clone)
    if not files:
        return {"needed": False, "branch": None, "files": []}
    if current not in (MAIN, branch):
        leave_branch(work, current)
    tip = branch_tip(clone, branch)
    if tip is None or not holds_documents(clone, tip, files):
        # Always on the newest main, which the branch takes in when it began before: otherwise they would conflict.
        main = git(clone, "rev-parse", f"origin/{MAIN}")
        parents = [main] if tip is None else [tip] if is_ancestor(clone, main, tip) else [tip, main]
        new = commit_files(clone, main, parents, files, DOCS_TITLE)
        if current == branch:
            git(clone, "merge", "--quiet", "--ff-only", new)
        else:
            git(clone, "update-ref", f"refs/heads/{branch}", new, tip or "0" * len(new))
    if current != branch:
        git(clone, "switch", "--quiet", branch)
    return {"needed": True, "branch": branch, "files": sorted(files)}


def command_redo(work: Work, options) -> dict:
    """The maintainer wants the spec under way in its newest version: bring that into its branch and take away the plan
    and the tasks, so that sdd-drive begins with the plan again. What was implemented stays."""
    work.handover
    clone, spec = work.need_workspace(), options.spec
    told = answered_question(work, options.question, spec, "spec-change")["covers"]["files"]
    refuse_unsettled(clone)
    fetch(clone)
    if not is_wanted(work, spec):
        raise Failure("not-ready", "the spec left the range or is finished on main, so it is not done again")
    tip = branch_tip(clone, spec)
    if tip is None or current_branch(clone) != spec:
        raise Failure("not-ready", "the clone is not on the branch of this spec")
    files = {path: entry and tuple(entry) for path, entry in told.items()}
    ours, changed = tree_entries(clone, tip), changed_documents(work, spec)
    if not changed and files and all(ours.get(path) == entry for path, entry in files.items()):
        return {"head": tip, "files": sorted(files), "changed": False}  # done before
    if not changed or changed != told:
        raise Failure("not-ready", "the documents are not those of the question; ask again")
    if files.get(f"specs/{spec}/spec.md", ()) is None:
        raise Failure("not-ready", "the maintainer deleted spec.md, so there is nothing to do again")
    files.update({f"specs/{spec}/{name}": None for name in ("plan.md", "tasks.md")})
    new = commit_files(clone, tip, [tip], files, f"docs: {spec} 改用修改後的文件，從 plan 重做")
    git(clone, "merge", "--quiet", "--ff-only", new)
    return {"head": new, "files": sorted(told), "changed": True}


def command_sync(work: Work, options) -> dict:
    work.handover
    clone = work.need_workspace()
    refuse_unsettled(clone)
    delivery = open_delivery(work.events)
    if delivery is not None:
        raise Failure("pr-open", delivery["pr"])
    fetch(clone)
    branch = current_branch(clone)
    if branch != MAIN:
        leave_branch(work, branch)
    head, under_way = to_main(clone), in_progress(work)
    for line in git(clone, "for-each-ref", "--format=%(objectname) %(refname:lstrip=2)", "refs/heads/").splitlines():
        tip, name = line.split(" ", 1)
        if drive().spec_number(name) is not None and name not in under_way:
            # Finished on main and without commits of its own: a later step would start from this old commit.
            git(clone, "update-ref", "-d", f"refs/heads/{name}", tip)
    return {"branch": MAIN, "head": head}


# ------------------------------------------------------------------ the merge gate

CONFIRMABLE = ("protected", "secrets", "leftovers", "acceptance", "risk", "decisions", "spec-version")
PUSHED = "pushed"  # no condition of the gate: the maintainer accepts a commit on origin that the supervisor did not push
# The kind of question that asks the maintainer about a condition; merge-confirmation for the others.
CONFIRMED_BY = {"protected": "protected-or-diverged", "secrets": "protected-or-diverged",
                "spec-version": "spec-change", PUSHED: "protected-or-diverged"}
NO_GITHUB = ("pending", "GitHub gave no answer")


def is_protected(path: str, spec: str) -> bool:
    """Files the branch of a spec must not change."""
    if path in drive().PROTECTED_FILES or path.startswith(tuple(f"{d}/" for d in drive().PROTECTED_DIRS)):
        return True
    if SPECKIT_SKILL.match(path):
        return True
    parts = path.split("/")
    if parts[0] != "specs" or len(parts) < 3:
        return False
    return parts[1] != spec or parts[2] in ("spec.md", "checklists", drive().PLAN_INPUT_NAME)


def check_results(pull: dict) -> list[tuple[str, str]]:
    """(name, result) of every check; PENDING while it runs."""
    result = []
    for check in pull.get("statusCheckRollup") or []:
        if not isinstance(check, dict):
            result.append(("?", "UNKNOWN"))
            continue
        state = check.get("conclusion") or check.get("state") or "PENDING"
        if check.get("status") not in (None, "COMPLETED") or state == "EXPECTED":
            state = "PENDING"
        result.append((str(check.get("name") or check.get("context") or "?"), state))
    return result


def ci_condition(pull: dict | None, delivery: dict) -> tuple[str, str]:
    if pull is None:
        return NO_GITHUB
    results = check_results(pull)
    detail = "; ".join(f"{name}: {state}" for name, state in results)
    states = {state for _, state in results}
    if states - {"SUCCESS", "NEUTRAL", "SKIPPED", "PENDING"}:
        return "fail", detail
    if "PENDING" in states:
        return "pending", detail
    if "SUCCESS" in states:
        return "pass", detail
    if not states and now() - parse_time(delivery["at"]) < CI_START_SECONDS:
        return "pending", "no check has appeared yet"
    return "fail", detail or "no check has appeared"


def judged_checks(pull: dict | None, delivery: dict, tip: str | None) -> list[list[str]] | None:
    """What a judgement about the platforms is based on: every check of this commit with its result. None until CI has
    passed for the commit, because a platform can still be skipped."""
    if pull is None or pull.get("headRefOid") != tip or ci_condition(pull, delivery)[0] != "pass":
        return None
    return sorted([name, state] for name, state in check_results(pull))


def pull_condition(clone: Path, pull: dict | None, delivery: dict, tip: str | None) -> tuple[str, str]:
    if pull is None:
        return NO_GITHUB
    wrong = []
    if pull.get("state") != "OPEN":
        wrong.append(f"its state is {pull.get('state')}")
    if pull.get("baseRefName") != MAIN:
        wrong.append("its base is not main")
    if pull.get("isDraft") is not False:
        wrong.append("it is a draft")
    if pull.get("mergeable") == "CONFLICTING":
        wrong.append("it has conflicts")
    if pull.get("reviewDecision") not in ("", None, "APPROVED"):
        wrong.append(f"its review is {pull['reviewDecision']}")
    try:
        remote = remote_tips(clone, delivery["branch"]).get(delivery["branch"])
    except Failure:
        return "pending", "origin gave no answer"
    if not tip or not tip == remote == delivery["head"]:
        wrong.append("the local, the delivered and the remote commit differ")
    if wrong:
        return "fail", "; ".join(wrong)
    if pull.get("headRefOid") != tip or pull.get("mergeable") != "MERGEABLE":
        return "pending", "GitHub has not finished looking at this commit"
    return "pass", ""


def secrets_condition(clone: Path, tip: str) -> tuple[str, str]:
    found = delivered_secrets(clone, tip)
    return ("fail", ", ".join(f"{item['path']}:{item['line']}" for item in found)) if found else ("pass", "")


def content_condition(work: Work, base: str, tip: str) -> tuple[str, str]:
    """The pull request of the documents changes nothing but what has to come into main now, and main gets exactly that;
    what main already holds does no harm."""
    clone = work.workspace
    try:
        files = documents(work)
    except Failure as error:
        if error.reason != "docs-conflict":
            raise
        return "fail", "in conflict with main: " + (", ".join(error.fields["paths"]) or "nothing in common")
    main, touched = tree_entries(clone, f"origin/{MAIN}"), changes(clone, base, tip)
    moved = moved_on_main(tree_entries(clone, base), main, touched)
    wrong = [path for path, (_, new) in touched.items()
             if new != main.get(path) and (new is None or new != files.get(path) or path in moved)]
    return ("fail", ", ".join(map(drive().clean_path, sorted(wrong)))) if wrong else ("pass", "")


def decisions_about(events: list[dict], spec: str) -> list[tuple[dict, dict]]:
    """(event, what holds its spec and scope) of the adoptions and interventions of a spec."""
    questions = {e["id"]: e for e in of_type(events, "question")}
    found = [(e, questions[e["question"]] if e["type"] == "adoption" else e)
             for e in of_type(events, "adoption", "intervention")]
    return [(e, about) for e, about in found if about["spec"] == spec]


def own_decisions(events: list[dict], spec: str) -> list[dict]:
    """What the bot decided about requirements itself."""
    return [e for e, about in decisions_about(events, spec) if about["scope"] == "requirement"]


def confirmation_of(work: Work, spec: str | None, condition: str, tip: str | None) -> dict | None:
    """The latest confirmation of a condition that holds for this commit. The maintainer can only have agreed to what
    the question told; the one about the version of the spec belongs to that version, not to the commit."""
    found = [e for e in of_type(work.events, "confirmation") if (e["spec"], e["condition"]) == (spec, condition)
             and (e["head"] == tip or condition == "spec-version")]
    covers = [last_with(work.events, "question", id=e["question"])["covers"] for e in found]
    if condition == "decisions":
        own = {e["id"] for e in own_decisions(work.events, spec)}
        found = [e for e, told in zip(found, covers) if own <= set(told["decisions"])]
    elif condition == "spec-version" and found:
        now_is, ended = situation(work, spec, tip), last_end(work.events, spec)
        found = [e for e, told in zip(found, covers)
                 if needs_decision(now_is) and told == now_is and e["question"] > ended]
    return found[-1] if found else None


def evaluate_gate(work: Work, delivery: dict, pull: dict | None, sdd: dict) -> dict:
    """Every condition of contracts/merge-gate.md. What cannot be found out does not pass."""
    clone, spec = work.workspace, delivery["spec"]
    tip = branch_tip(clone, delivery["branch"])
    base = git_try(clone, "merge-base", f"origin/{MAIN}", tip) if tip else None
    unknown = ("fail", "the branch is missing in the clone")
    results: dict[str, tuple[str, str]] = {}

    def judged(item: str) -> tuple[str, str]:
        event = last_with(work.events, "judgement", spec=spec, item=item, head=tip)
        if event is None:
            return "needed", "not judged for this commit"
        return "pass" if event["value"] in ("pass", "low") else "fail", event["why"]

    if spec is not None:
        rows = {row["spec"]: row for row in sdd.get("specs") or []}
        done = sdd.get("branch") == spec and rows.get(spec, {}).get("state") == "done"
        results["complete"] = ("pass", "") if done else ("fail", "sdd-drive does not call this spec done")
        test = last_test(clone, spec)
        passed = test is not None and test.get("exit_code") == 0 and test.get("head") == tip is not None
        results["tests"] = ("pass", "") if passed else ("fail", "no passed test of this commit")
    results["ci"] = ci_condition(pull, delivery)
    checks = judged_checks(pull, delivery, tip)
    if checks is None:
        results["platforms"] = "pending", "CI has not passed for this commit"
    elif (last_with(work.events, "judgement", spec=spec, item="platforms", head=tip) or {}).get("checks", checks) != checks:
        results["platforms"] = "needed", "the checks are not those that were judged"
    else:
        results["platforms"] = judged("platforms")
    results["pull-request"] = pull_condition(clone, pull, delivery, tip)
    results["secrets"] = secrets_condition(clone, tip) if base else unknown
    if spec is None:
        results["content"] = content_condition(work, base, tip) if base else unknown
    else:
        newest = newest_documents(work, spec, tree_entries(clone, base)) if base else {}  # what redo brought in is the change of the maintainer
        touched = sorted(path for path, (_, new) in changes(clone, base, tip).items()
                         if is_protected(path, spec) and newest.get(path, ()) != new) if base else []
        results["protected"] = unknown if not base else \
            ("fail", ", ".join(map(drive().clean_path, touched))) if touched else ("pass", "")
        for item in ("leftovers", "acceptance", "risk"):
            results[item] = judged(item)
        own = own_decisions(work.events, spec)
        results["decisions"] = ("fail", "events " + ", ".join(str(e["id"]) for e in own)) if own else ("pass", "")
        now_is = situation(work, spec) if base else {}
        results["spec-version"] = unknown if not base else ("fail", ", ".join([
            *([] if now_is["wanted"] else ["the spec left the range or is finished on main"]),
            *map(drive().clean_path, now_is["files"])])) if needs_decision(now_is) else ("pass", "")
    waiting = [str(e["id"]) for e in pending_questions(work.events)]
    results["questions"] = ("pending", "events " + ", ".join(waiting)) if waiting else ("pass", "")
    conditions = []
    for name, (result, detail) in results.items():
        if result != "pass" and name in CONFIRMABLE and tip and confirmation_of(work, spec, name, tip):
            result, detail = "pass", f"confirmed by the maintainer; before: {detail}"
        conditions.append({"name": name, "result": result, "detail": detail, "confirmable": name in CONFIRMABLE})
    return {"passed": all(c["result"] == "pass" for c in conditions), "pr": delivery["pr"], "head": tip,
            "conditions": conditions}


def delivery_of(work: Work, spec: str | None) -> dict:
    """The open delivery of a spec, or of the documents (None)."""
    delivery = open_delivery(work.events)
    if delivery is None or delivery["spec"] != spec:
        raise Failure("not-ready", "this has no open pull request of the supervisor")
    return delivery


def command_gate(work: Work, options) -> dict:
    work.handover
    clone = work.need_workspace()
    delivery = delivery_of(work, options.spec)
    return evaluate_gate(work, delivery, pull_request(clone, delivery["pr"]), drive_status(clone))


def command_judge(work: Work, options) -> dict:
    work.handover
    work.check(options.why)
    clone = work.need_workspace()
    delivery = delivery_of(work, options.spec)
    head, checks = branch_tip(clone, delivery["branch"]), None
    if options.item == "platforms":
        checks = judged_checks(pull_request(clone, delivery["pr"]), delivery, head)
        if checks is None:
            raise Failure("not-ready", "the platforms are judged after CI has passed for this commit")
    return {"event": work.add_once("judgement", ("spec", "item"), spec=options.spec, item=options.item,
                                   value=options.value, why=options.why, head=head, checks=checks)}


def command_confirm(work: Work, options) -> dict:
    work.handover
    work.check(options.text)
    clone = work.need_workspace()
    if options.docs and options.condition not in ("secrets", PUSHED):
        raise Failure("usage", "this condition does not belong to the pull request of the documents")
    question = answered_question(work, options.question, options.spec, CONFIRMED_BY.get(options.condition, "merge-confirmation"))
    branch = options.spec or docs_branch(work)
    if options.condition not in ("secrets", "spec-version", PUSHED):  # these can matter before there is a pull request
        delivery_of(work, options.spec)
    head = branch_tip(clone, branch)
    if head is None:
        raise Failure("not-ready", "there is no such branch in the clone")
    if question["covers"].get("head", head) != head:
        raise Failure("not-ready", "the branch has another commit since the question; ask again")
    return {"event": work.add_once("confirmation", ("spec", "condition"), spec=options.spec, condition=options.condition,
                                   question=question["id"], text=options.text, head=head)}


# ------------------------------------------------------------------ deliver


def flat(text: str) -> str:
    return " ".join(text.split())


def describe_intervention(event: dict) -> str:
    return (f"[{event['stage']}] 問題：{flat(event['problem'])}；作法：{flat(event['action'])}；理由：{flat(event['why'])}；"
            f"考慮過的選項：{'、'.join(map(flat, event['options']))}")


def describe_adoption(event: dict, questions: dict[int, dict]) -> str:
    question = questions[event["question"]]
    others = [flat(o) for number, o in enumerate(question["options"], 1) if number != event["option"]]
    return (f"{flat(question['background'])} 採用：{flat(question['options'][event['option'] - 1])}；"
            f"理由：{flat(event['why'])}；其他選項：{'、'.join(others)}")


def bullets(title: str, lines: list[str]) -> str:
    return f"## {title}\n\n" + "\n".join(f"- {line}" for line in lines or ["無"]) + "\n"


def describe_spec(work: Work, spec: str, tip: str) -> tuple[str, str]:
    """(title, description) of the pull request of a spec."""
    # From the commit, not the folder: after an interrupted merge another branch may be checked out.
    path = f"specs/{spec}/spec.md"
    text = drive().normalize_newlines(blobs(work.workspace, tip, [path]).get(path, b"")).decode("utf-8", "replace")
    heading = drive().first_heading(text) or spec
    test, events = last_test(work.workspace, spec), work.events
    result = ["沒有紀錄"] if test is None else [
        f"指令：`{test['command']}`",
        f"結果：{'通過' if test['exit_code'] == 0 else '未通過'}（commit `{str(test['head'])[:8]}`，{test['at']}）"]
    questions = {e["id"]: e for e in of_type(events, "question")}
    return heading.removeprefix("# ").removeprefix("Feature Specification: ").strip(), "\n".join([
        bullets("規格", [f"`specs/{spec}/spec.md`"]),
        bullets("測試", result),
        bullets("介入", [describe_intervention(e) for e in of_type(events, "intervention") if e["spec"] == spec]),
        bullets("採用的推薦答案", [describe_adoption(e, questions) for e, _ in decisions_about(events, spec)
                            if e["type"] == "adoption"]),
        bullets("維護者確認的項目", [f"{name}：{flat(e['text'])}" for name in (*CONFIRMABLE, PUSHED)
                             if (e := confirmation_of(work, spec, name, tip))]),
    ])


def update_pull(clone: Path, pull: dict, title: str, body: str) -> None:
    """Give a pull request this title and description, when it has others."""
    if (pull["title"], pull["body"].replace("\r\n", "\n").strip()) == (title, body.strip()):
        return
    request = json.dumps({"title": title, "body": body}).encode("utf-8")
    done = call(["gh", "api", "--method", "PATCH", f"repos/{{owner}}/{{repo}}/pulls/{pull['number']}", "--input", "-"],
                clone, stdin=request)
    if done.returncode != 0:
        raise Failure("command-failed", "gh could not update the pull request")


def find_pull(work: Work, branch: str, tip: str, known: dict | None) -> dict | None:
    """The pull request to use for the branch. Refuses when it was closed without being merged, unless that is settled."""
    pulls = open_ended_pulls(work, branch)
    for pull in pulls:
        if pull["state"] == "OPEN" or pull["state"] == "MERGED" and pull["headRefOid"] == tip:
            return pull
    for pull in pulls:
        if pull["state"] == "CLOSED" or known is not None and pull["number"] == known["pr"]:
            raise Failure("pr-closed" if pull["state"] == "CLOSED" else "remote-changed",
                          pull["number"] if pull["state"] == "CLOSED" else "the pull request was merged without this commit")
    return None


def own_pushes(events: list[dict], branch: str) -> set[str]:
    """The commits that the supervisor delivered last or was about to push since. An event is written before its push,
    so a push that was interrupted is known too."""
    last = next((e for e in reversed(of_type(events, "delivery", "closed")) if e["branch"] == branch), None)
    found = {e["head"] for e in of_type(events, "push") if e["branch"] == branch and (last is None or e["id"] > last["id"])}
    return found | ({last["head"]} if still_open(events, last) else set())


def command_deliver(work: Work, options) -> dict:
    work.handover
    clone, spec = work.need_workspace(), options.spec
    sdd = refuse_unsettled(clone)
    branch = spec or docs_branch(work)
    known = open_delivery(work.events)
    if known is not None and known["branch"] != branch:
        raise Failure("pr-open", known["pr"])
    tip = branch_tip(clone, branch)
    if current_branch(clone) != branch or tip is None:
        raise Failure("not-ready", "the clone is not on the branch to deliver")
    fetch(clone)
    if spec is not None:
        rows = {row["spec"]: row for row in sdd.get("specs") or []}
        if not in_range(work, spec) or rows.get(spec, {}).get("state") != "done":
            raise Failure("not-ready", "this spec was not handed over or sdd-drive does not call it done")
        title, body = describe_spec(work, spec, tip)
        brought = None
    else:
        files = documents(work)
        if not files or not holds_documents(clone, tip, files):
            raise Failure("not-ready", "the branch does not hold the documents; run docs again")
        title, body = DOCS_TITLE, bullets("帶入的檔案", [f"`{path}`" for path in sorted(files)])
        brought = {path: list(files[path]) for path in sorted(files)}
    work.check(title, body)

    remote = remote_tips(clone, branch).get(branch)
    pull = find_pull(work, branch, tip, known)
    found = tip if pull is not None and pull["state"] == "MERGED" else remote
    accepted = found == tip and confirmation_of(work, spec, PUSHED, tip)
    if found not in own_pushes(work.events, branch) and not accepted and (found is not None or known):
        raise Failure("remote-changed", "the branch on origin is not as the supervisor left it" if found != tip else
                      "somebody else pushed this commit; only the maintainer can accept that")
    if pull is None or pull["state"] == "OPEN":
        if known and not is_ancestor(clone, known["head"], tip):
            raise Failure("diverged", "the branch does not contain the commit delivered before")
        found = delivered_secrets(clone, tip)
        if found and not confirmation_of(work, spec, "secrets", tip):
            raise Failure("secret", findings=found)
        if remote != tip:
            work.add_once("push", ("branch",), branch=branch, head=tip)
            if not push(clone, f"{tip}:refs/heads/{branch}"):
                raise Failure("command-failed", "the push failed")
            fetch(clone)
    created = pull is None
    if created:
        call(["gh", "pr", "create", "--base", MAIN, "--head", branch, "--title", title, "--body-file", "-"], clone,
             stdin=body.encode("utf-8"))
        pull = find_pull(work, branch, tip, known)  # what counts is that it exists
        if pull is None:
            raise Failure("command-failed", "gh could not create the pull request")
    elif pull["state"] == "OPEN":
        update_pull(clone, pull, title, body)
    work.add_once("delivery", ("branch",), branch=branch, spec=spec, pr=pull["number"], head=tip, files=brought)
    return {"pr": pull["number"], "url": pull["url"], "branch": branch, "head": tip, "created": created}


# ------------------------------------------------------------------ merge


def is_merged(work: Work, spec: str, rows: dict[str, dict], on_main: dict[str, bool], under_way: list[str]) -> bool:
    """Whether a spec is finished on main, no matter who merged it or how often: sdd-drive calls it done and nothing
    of it is under way. on_main: what origin's main says, which the files of the clone may not show yet."""
    return rows.get(spec, {}).get("state") == "done" and spec not in under_way and on_main.get(spec) is not False


def merged_specs(work: Work, rows: dict[str, dict]) -> set[str]:
    on_main, under_way = specs_at(work.workspace, f"origin/{MAIN}"), in_progress(work)
    return {spec for spec in rows if is_merged(work, spec, rows, on_main, under_way)}


MERGE_OPTIONS = {"MERGE": "--merge", "SQUASH": "--squash", "REBASE": "--rebase"}


def command_merge(work: Work, options) -> dict:
    """Everything is judged from the real state, so a run that was interrupted can simply be repeated."""
    work.handover
    clone = work.need_workspace()
    earlier = last_with(work.events, "merge", spec=options.spec)
    if open_delivery(work.events) is None and earlier is not None:
        rows = {row["spec"]: row for row in drive_status(clone).get("specs") or []}
        if options.spec not in merged_specs(work, rows) if options.spec else documents_left(work):
            raise Failure("not-ready", "there is something new to merge that has no pull request yet")
        return {"merged": True, "pr": earlier["pr"], "head": earlier["head"], "main": branch_tip(clone, MAIN)}
    delivery = delivery_of(work, options.spec)
    sdd = refuse_unsettled(clone)
    fetch(clone)
    number, branch, head = delivery["pr"], delivery["branch"], delivery["head"]
    pull = pull_request(clone, number)

    def update_description() -> None:
        """What happened since the delivery belongs in it too."""
        if options.spec:
            title, body = describe_spec(work, options.spec, head)
            work.check(title, body)
            update_pull(clone, pull, title, body)

    if pull is None or pull["state"] != "MERGED":
        gate = evaluate_gate(work, delivery, pull, sdd)
        if not gate["passed"]:
            raise Failure("gate", conditions=gate["conditions"])
        method = (gh_json(clone, "repo", "view", "--json", "viewerDefaultMergeMethod") or {}).get("viewerDefaultMergeMethod")
        if method not in MERGE_OPTIONS:
            raise Failure("command-failed", "the merge method of the project is unknown")
        update_description()
        call(["gh", "pr", "merge", str(number), MERGE_OPTIONS[method], "--match-head-commit", head], clone)
        pull = pull_request(clone, number)
        if pull is None or pull["state"] != "MERGED":
            raise Failure("command-failed", "GitHub did not merge the pull request")
        fetch(clone)
    elif pull["headRefOid"] == head:
        update_description()
    if pull["headRefOid"] != head:
        raise Failure("remote-changed", "the pull request was merged with other commits than the delivered ones")
    merged = (pull.get("mergeCommit") or {}).get("oid")
    if not merged or not is_ancestor(clone, merged, f"origin/{MAIN}"):
        raise Failure("command-failed", "main on origin does not hold the merge yet")
    if branch_tip(clone, branch) not in (None, head):
        raise Failure("diverged", "the branch in the clone has commits that were not delivered")
    unapplied = sorted(changed_documents(work, options.spec, head)) if options.spec else []
    clean_up(clone, branch, {head})
    main = to_main(clone)
    if branch_tip(clone, branch):
        git(clone, "update-ref", "-d", f"refs/heads/{branch}", head)
    work.add("merge", pr=number, spec=options.spec, head=head, commit=merged, unapplied=unapplied)
    return {"merged": True, "pr": number, "head": head, "main": main}


def clean_up(clone: Path, branch: str, expected: set[str]) -> None:
    """Delete a branch on origin that has ended, only as long as it is at a commit the supervisor sent."""
    remote = remote_tips(clone, branch).get(branch)
    if remote is None:
        return
    if remote not in expected:
        raise Failure("remote-changed", "the branch on origin has new commits; it was kept")
    if not push(clone, f"--force-with-lease=refs/heads/{branch}:{remote}", f":refs/heads/{branch}") \
            and remote_tips(clone, branch).get(branch) is not None:
        raise Failure("command-failed", "the branch on origin could not be deleted")


# ------------------------------------------------------------------ work that is given up


def open_ended_pulls(work: Work, branch: str) -> list[dict]:
    """pulls_of without those whose end is recorded as closed."""
    settled = {event["pr"] for event in of_type(work.events, "closed")}
    return [pull for pull in pulls_of(work.workspace, branch) if pull["number"] not in settled]


def kept_tips(work: Work) -> dict[str, tuple[str, str]]:
    """{branch: (ref, commit)} of what was put aside without an event yet, because the command was interrupted."""
    recorded = {(event["branch"], event["head"]) for event in of_type(work.events, "closed")}
    found = {}
    for line in git(work.workspace, "for-each-ref", "--format=%(objectname) %(refname)", PUT_ASIDE).splitlines():
        commit, ref = line.split(" ", 1)
        branch = ref.removeprefix(PUT_ASIDE).rsplit("/", 1)[0]
        if (branch, commit) not in recorded and branch_tip(work.workspace, branch) is None:
            found[branch] = (ref, commit)
    return found


def put_aside(work: Work, branch: str, spec: str | None, number: int | None) -> dict:
    """Give up a branch without losing its commits: they stay under a ref of their own. Can be repeated after an
    interruption. Only a branch on origin that is as it was delivered is deleted. number: its closed pull request."""
    clone = work.workspace
    tip = branch_tip(clone, branch)
    clean_up(clone, branch, own_pushes(work.events, branch))
    to_main(clone)
    if tip is not None:
        # Both at once, so that the ref without the branch means: only the event is missing.
        git(clone, "update-ref", "--stdin", stdin=(f"update {PUT_ASIDE}{branch}/{tip[:8]} {tip}\n"
                                                   f"delete refs/heads/{branch} {tip}\n").encode("utf-8"))
    kept = kept_tips(work).get(branch)
    if kept is None:
        raise Failure("not-ready", "there is no such branch in the clone")
    work.add("closed", pr=number, branch=branch, spec=spec, head=kept[1])
    return {"branch": branch, "head": kept[1], "kept": kept[0]}


def command_drop(work: Work, options) -> dict:
    """The maintainer does not want the spec under way any more: keep its commits, and go back to main."""
    work.handover
    clone, spec = work.need_workspace(), options.spec
    ended = last_with(work.events, "closed", spec=spec)
    if ended and options.question < ended["id"] == last_end(work.events, spec) and spec not in in_progress(work) \
            and last_with(work.events, "question", id=options.question, spec=spec, kind="spec-change"):
        return {"branch": spec, "head": ended["head"], "kept": f"{PUT_ASIDE}{spec}/{ended['head'][:8]}"}  # done before
    question = answered_question(work, options.question, spec, "spec-change")
    refuse_unsettled(clone)
    fetch(clone)
    if spec not in in_progress(work) and spec not in kept_tips(work):
        raise Failure("not-ready", "this spec is not under way")
    now_is, delivery = situation(work, spec), open_delivery(work.events)
    if now_is["wanted"] or question["covers"] != now_is:
        raise Failure("not-ready", "the spec is still wanted, or this is not what the question was about; ask again")
    number = delivery["pr"] if delivery and delivery["spec"] == spec else None
    for pull in open_ended_pulls(work, spec):  # also one of a delivery that was interrupted
        if pull["state"] == "OPEN":
            raise Failure("pr-open", pull["number"])
        if pull["number"] == number and pull["state"] == "MERGED":
            raise Failure("not-ready", "the pull request was merged; merge finishes it")
        if number is None and pull["state"] == "CLOSED":
            number = pull["number"]
    return put_aside(work, spec, spec, number)


def record_put_aside(work: Work) -> None:
    """Write the event that an interrupted put_aside did not write, before a new handover changes what is wanted."""
    for branch, (_, commit) in kept_tips(work).items():
        delivery = open_delivery(work.events)
        work.add("closed", pr=delivery["pr"] if delivery and delivery["branch"] == branch else None, branch=branch,
                 spec=None if branch.startswith(DOCS_BRANCH) else branch, head=commit)


# ------------------------------------------------------------------ status


def intervention_counts(events: list[dict]) -> dict[tuple[str, str], int]:
    """How often the bot intervened for a spec and stage since the maintainer last answered a question about just that."""
    questions = {e["id"]: e for e in of_type(events, "question")}
    counts: dict[tuple[str, str], int] = {}
    for event in of_type(events, "intervention", "answer"):
        if event["type"] == "intervention":
            key = (event["spec"], event["stage"])
            counts[key] = counts.get(key, 0) + 1
        else:
            question = questions[event["question"]]  # only one about a repeated failure has a stage
            counts.pop((question["spec"], question["stage"]), None)
    return counts


def needs_documents(work: Work, branch: str | None) -> bool:
    """Whether documents have to be brought into main now; not in the middle of a spec."""
    if branch != MAIN and not (branch or "").startswith("docs/"):
        return False
    if in_progress(work):
        return False
    return documents_left(work)


def is_settled(work: Work, delivery: dict, pull: dict | None, nxt: dict, dirty: list) -> bool:
    """Whether an open pull request holds all there is, so that only the gate matters."""
    if pull is not None and pull["state"] != "OPEN":
        return True
    tip = branch_tip(work.workspace, delivery["branch"])
    if dirty or tip != delivery["head"]:
        return False
    if delivery["spec"] is not None:
        return nxt.get("spec") != delivery["spec"]
    try:
        files = documents(work)
        # Without any left, nothing can be delivered; the condition content tells when the branch holds too much.
        return not files or holds_documents(work.workspace, tip, files)
    except Failure:
        return True  # the condition content tells about it


def decide(work: Work, sdd: dict, delivery: dict | None, pull: dict | None,
           under_way: dict[str, dict]) -> tuple[str, dict | None]:
    """(the action of contracts/cli.md, the executor of the open step). under_way: the situation of every spec under way."""
    clone, nxt, refused = work.workspace, sdd.get("next") or {}, "error" in sdd
    branch, spec = current_branch(clone), nxt.get("spec")
    pending = pending_questions(work.events)
    if any(map(is_due, pending)):
        return "question-due", None
    rows = {row["spec"]: row for row in sdd.get("specs") or []}
    if sdd.get("open_step"):
        state, worker = worker_state(work.events, sdd["open_step"], clone)
        return f"worker-{state}", worker
    if sdd.get("locked"):
        return "testing", None
    if pending or current_wait(work.events):
        return "waiting", None
    if to_decide(work, under_way) and not (pull is not None and pull["state"] == "MERGED"):
        return "spec-changed", None
    if others_wanted(work, delivery, pull):
        return "docs", None
    dirty = [] if sdd.get("leftovers") else changed_files(clone)
    if delivery is not None and is_settled(work, delivery, pull, nxt, dirty):
        return "pr", None
    if needs_documents(work, branch):
        return "docs", None
    if dirty:
        return "dirty", None
    if branch in under_way and rows.get(branch, {}).get("state") == "done":
        return "deliver", None
    if branch not in under_way if refused else spec not in under_way:
        # The next spec begins at the newest main. A branch of it that is not under way may be there, but only there.
        head, own = git(clone, "rev-parse", "HEAD"), branch_tip(clone, spec) if spec else None
        if branch not in (MAIN, spec) or own not in (None, head) or head != remote_tips(clone, MAIN).get(MAIN):
            return "sync", None
    if refused:
        nothing = sdd.get("reason") == "no-specs" and not work.handover["specs"] and not under_way
        return "final-report" if nothing else "blocked", None
    if spec and not in_range(work, spec) and not specs_at(clone, f"origin/{MAIN}").get(spec):
        return "not-handed-over-spec", None
    if delivery is not None and spec != delivery["spec"]:
        return "pr", None  # never the next spec before the merge
    if nxt.get("checklists"):
        return "checklists", None
    if nxt.get("action") == "none" and not unmerged(work, rows) and not under_way:
        return "final-report", None
    return nxt["action"] if nxt.get("action") in ("start", "test") else "blocked", None


def to_decide(work: Work, under_way: dict[str, dict]) -> str | None:
    """The spec under way that was changed or is not wanted any more, without a decision of the maintainer about that."""
    return next((spec for spec, now_is in under_way.items() if needs_decision(now_is) and not confirmation_of(
        work, spec, "spec-version", branch_tip(work.workspace, spec))), None)


ASKED_ABOUT = {"checklists": "checklist", "spec-changed": "spec-change"}  # the kind of question about an action


def latest_decision(work: Work, action: str, spec: str | None) -> dict | None:
    """What the maintainer last answered about what stops this implementation of a spec, as that is now."""
    if action not in ASKED_ABOUT:
        return None
    kind, ended = ASKED_ABOUT[action], last_end(work.events, spec)
    asked = [e for e in of_type(work.events, "question") if (e["kind"], e["spec"]) == (kind, spec)
             and e["id"] > ended]
    now_is = facts_of(work, kind, spec) if asked else None
    about = {e["id"] for e in asked if e["covers"] == now_is}
    return ([e for e in of_type(work.events, "answer") if e["question"] in about] or [None])[-1]


def command_status(work: Work, options) -> dict:
    handover, clone = work.handover, work.need_workspace()
    sdd = drive_status(clone)
    delivery = open_delivery(work.events)
    pull = pull_request(clone, delivery["pr"]) if delivery else None
    under_way = {spec: situation(work, spec) for spec in in_progress(work)}
    action, worker = decide(work, sdd, delivery, pull, under_way)
    about = to_decide(work, under_way) if action == "spec-changed" else (sdd.get("next") or {}).get("spec")
    merged = merged_specs(work, {row["spec"]: row for row in sdd.get("specs") or []})
    return {
        "action": action,
        "specs": [{**row, "handed_over": row["spec"] in handover["specs"], "merged": row["spec"] in merged}
                  for row in sdd.get("specs") or []],
        "pr": delivery and {"number": delivery["pr"], "branch": delivery["branch"], "spec": delivery["spec"],
                            "head": delivery["head"], "state": pull and pull["state"], "url": pull and pull["url"]},
        "gate": evaluate_gate(work, delivery, pull, sdd) if action == "pr" and delivery else None,
        "questions": [{**event, "due": is_due(event)} for event in pending_questions(work.events)],
        "interventions": [{"spec": spec, "stage": stage, "count": count}
                          for (spec, stage), count in intervention_counts(work.events).items()],
        "workspace": str(clone),
        "sdd_drive": {key: sdd.get(key) for key in ("next", "open_step", "dirty", "reason", "error")},
        "worker": worker,
        "answer": latest_decision(work, action, about),
        "changed_documents": [drive().clean_path(path) for now_is in under_way.values() for path in now_is["files"]],
        "unwanted": [spec for spec, now_is in under_way.items() if not now_is["wanted"]],
    }


# ------------------------------------------------------------------ interventions


def append_task(clone: Path, spec: str, text: str, recorded: set[str]) -> str:
    """Append an unchecked task to tasks.md and commit it; its ID. One that an interrupted run left, so that no event
    has recorded it, is used again."""
    path = clone / "specs" / spec / "tasks.md"
    data = path.read_bytes()
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    lines = data.decode("utf-8", "replace").splitlines()
    entries = drive().task_entries("\n".join(lines))
    last = next((line for line in reversed(lines) if line.strip()), "")
    if entries and entries[-1][0] not in recorded and last == f"- [ ] {entries[-1][0]} {text}":
        return entries[-1][0]
    task = f"T{max((int(name[1:]) for name, _ in entries), default=0) + 1:03d}"
    gap = b"" if data.endswith(b"\n") else newline
    if not drive().TASK_LINE.match(last):
        gap += newline
    path.write_bytes(data + gap + f"- [ ] {task} {text}".encode("utf-8") + newline)
    git(clone, "add", "--", f"specs/{spec}/tasks.md")
    git(clone, "commit", "--quiet", "-m", f"docs: {spec} 新增修補任務 {task}")
    return task


def command_intervene(work: Work, options) -> dict:
    spec, task = options.spec, None
    if spec not in work.handover["specs"] and not (work.workspace / "specs" / spec).is_dir():
        raise Failure("usage", "there is no such spec")
    work.check(options.problem, *options.option, options.action, options.why, options.repair_task or "")
    count = intervention_counts(work.events).get((spec, options.stage), 0)
    if count >= STEP_LIMIT:
        raise Failure("limit")
    if options.repair_task:
        clone = work.need_workspace()
        refuse_unsettled(clone)
        if current_branch(clone) != spec or not (clone / "specs" / spec / "tasks.md").is_file():
            raise Failure("not-ready", "a repair task needs the branch of the spec and its tasks.md")
        recorded = {e["repair_task"] for e in of_type(work.events, "intervention") if e["spec"] == spec}
        task = append_task(clone, spec, options.repair_task, recorded)
    event = work.add("intervention", spec=spec, stage=options.stage, problem=options.problem, options=options.option,
                     action=options.action, why=options.why, scope=options.scope, repair_task=task)
    return {"event": event, "count": count + 1, "task": task}


# ------------------------------------------------------------------ reports

STATE_NAMES = {"not-started": "未開始", "planned": "已有 plan", "tasked": "已有 tasks", "implementing": "實作中",
               "failed": "上一個步驟沒有通過", "done": "已完成，還沒有合併"}


def unmerged(work: Work, rows: dict[str, dict]) -> list[str]:
    """The handed over specs that are not in main yet."""
    merged = merged_specs(work, rows)
    return [spec for spec in work.handover["specs"] if spec not in merged]


def progress_line(spec: str, rows: dict[str, dict], merged: set[str]) -> str:
    if spec in merged:
        return f"`{spec}`：已合併"
    row = rows.get(spec)
    if row is None:
        return f"`{spec}`：還沒有進入 `main`"
    tasks = f"（任務 {row['tasks_total'] - row['tasks_open']}/{row['tasks_total']}）" if row["tasks_total"] else ""
    return f"`{spec}`：{STATE_NAMES.get(row['state'], row['state'])}{tasks}"


PULL_ENDINGS = {None: "等待合併", "merge": "已合併", "closed": "已關閉"}


def pull_line(clone: Path, delivery: dict, ending: str | None) -> str:
    """ending: merge or closed, None while the pull request is open."""
    try:
        pull = pull_request(clone, delivery["pr"])
    except Failure:
        pull = None
    line = f"#{delivery['pr']} `{delivery['spec'] or '文件'}`：{PULL_ENDINGS[ending]}"
    if pull is None:
        return f"{line}（GitHub 沒有回應）"
    if ending is None:
        line += "；CI " + ("、".join(f"{name} {state}" for name, state in check_results(pull)) or "還沒有檢查")
    return f"{line} {pull['url']}"


def reported_events(events: list[dict]) -> list[dict]:
    """Everything since the last final report. A stop is no limit: it reports nothing."""
    ends = [index for index, e in enumerate(events) if e["type"] == "report" and e["kind"] == "final"]
    return events[ends[-1] + 1:] if ends else events


def report_text(work: Work, kind: str, sdd: dict) -> str:
    """Everything from the records, so that no intervention can be missing."""
    events, rows = reported_events(work.events), {row["spec"]: row for row in sdd.get("specs") or []}
    questions = {e["id"]: e for e in of_type(work.events, "question")}
    specs = {*work.handover["specs"], *(e["spec"] for e in of_type(events, "merge") if e["spec"] in rows)}
    deliveries = {e["pr"]: e for e in of_type(events, "delivery")}
    endings, merged = {e["pr"]: e["type"] for e in of_type(events, "merge", "closed")}, merged_specs(work, rows)
    parts = [
        f"# {work.source.name}：{'結案回報' if kind == 'final' else '總回報'}\n",
        bullets("Spec 進度", [progress_line(spec, rows, merged) for spec in in_number_order(specs)]
                + ([f"sdd-drive 無法判定：{sdd['reason']}"] if "error" in sdd else [])),
        bullets("PR 與 CI", [pull_line(work.workspace, e, endings.get(number))
                            for number, e in deliveries.items()]),
        bullets("介入", [f"`{e['spec']}` {describe_intervention(e)}" for e in of_type(events, "intervention")]),
        bullets("逾時後採用的推薦答案", [describe_adoption(e, questions) for e in of_type(events, "adoption")]),
    ]
    left_out = [f"`{e['spec']}`：`{drive().clean_path(path)}`" for e in of_type(events, "merge") for path in e["unapplied"]]
    if left_out:
        parts.append(bullets("你修改過而沒有實作的文件", left_out)
                     + "\n合併的程式依修改之前的版本實作。這些修改沒有實作，還不在 `main` 的也沒有由我併入；要實作時請提出新的 spec 或重新開啟任務。\n")
    pending = pending_questions(work.events)
    parts.append("## 需要你決定\n\n" + ("\n\n".join(question_text(e, work.events) for e in pending) if pending else "- 無") + "\n")
    return "\n".join(parts)


def command_report(work: Work, options) -> dict:
    """Without --sent only the text; with it the record that the text was sent."""
    work.handover
    if options.sent and options.kind == "hourly":
        return {"event": work.add("report", kind="hourly")}
    clone = work.need_workspace()
    sdd = drive_status(clone)
    left = in_number_order({*unmerged(work, {row["spec"]: row for row in sdd.get("specs") or []}), *in_progress(work)})
    if options.kind == "final":
        pending = pending_questions(work.events)
        if left or pending or open_delivery(work.events):
            raise Failure("not-ready", "there are specs that are not merged or under way, or open questions",
                          unmerged=left, questions=pending)
    if options.sent:
        return {"event": append_events(work.path, work.events, [
            {"type": "report", "kind": "final"}, {"type": "stop", "reason": "結案回報已送出"}])[0]}
    text = report_text(work, options.kind, sdd)
    work.check(text)
    return {"text": text}


# ------------------------------------------------------------------ the command line


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # The message of argparse repeats the arguments, which can hold a secret.
        raise Failure("usage", f"see SKILL.md for {self.prog.split()[-1]}")


def spec_name(text: str) -> str:
    name = text.replace("\\", "/").removeprefix("specs/").rstrip("/")
    if not re.fullmatch(r"(?:\d{8}-\d{6}|\d{3,})-[^/\s]+", name):
        raise ValueError
    return name


def filled(text: str) -> str:
    if not text.strip():
        raise ValueError
    return text.strip()


def one_line(text: str) -> str:
    return " ".join(filled(text).split())


def utc(text: str) -> str:
    return format_time(parse_time(text))


def positive(text: str) -> int:
    if not re.fullmatch(r"[1-9]\d{0,8}", text, re.ASCII):
        raise ValueError
    return int(text)


def make_parser() -> Parser:
    parser = Parser(prog="supervise", add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    def command(name: str):
        sub = commands.add_parser(name, add_help=False, allow_abbrev=False)
        sub.add_argument("--project", required=True, type=filled)
        return sub

    def text(sub, *names: str) -> None:
        for name in names:
            sub.add_argument(name, required=True, type=filled)

    def target(sub) -> None:
        either = sub.add_mutually_exclusive_group(required=True)
        either.add_argument("--spec", type=spec_name)
        either.add_argument("--docs", action="store_true")

    for name in ("handover", "status", "docs", "sync"):
        command(name)
    for name in ("deliver", "gate", "merge"):
        target(command(name))
    sub = command("dispatch")
    sub.add_argument("--step", required=True, type=positive)
    text(sub, "--session", "--model", "--reason")
    sub = command("judge")
    target(sub)
    sub.add_argument("--item", required=True, choices=("platforms", "leftovers", "acceptance", "risk"))
    sub.add_argument("--value", required=True, choices=("pass", "fail", "low", "high"))
    text(sub, "--why")
    sub = command("confirm")
    target(sub)
    sub.add_argument("--condition", required=True,
                     choices=(*CONFIRMABLE, PUSHED))
    sub.add_argument("--question", required=True, type=positive)
    text(sub, "--text")
    for name in ("redo", "drop"):
        sub = command(name)
        sub.add_argument("--spec", required=True, type=spec_name)
        sub.add_argument("--question", required=True, type=positive)
    sub = command("ask")
    sub.add_argument("--kind", required=True, choices=KINDS)
    sub.add_argument("--spec", type=spec_name)
    sub.add_argument("--stage", choices=STAGES)
    text(sub, "--background")
    sub.add_argument("--option", required=True, action="append", type=filled)
    sub.add_argument("--recommended", required=True, type=positive)
    sub.add_argument("--scope", required=True, choices=SCOPES)
    sub = command("answer")
    sub.add_argument("--question", required=True, type=positive)
    text(sub, "--text")
    sub = command("adopt")
    sub.add_argument("--question", required=True, type=positive)
    text(sub, "--why")
    sub = command("intervene")
    sub.add_argument("--spec", required=True, type=spec_name)
    sub.add_argument("--stage", required=True, choices=STAGES)
    text(sub, "--problem")
    sub.add_argument("--option", required=True, action="append", type=filled)
    text(sub, "--action", "--why")
    sub.add_argument("--scope", required=True, choices=SCOPES)
    sub.add_argument("--repair-task", type=one_line)
    sub = command("wait")
    sub.add_argument("--until", required=True, type=utc)
    text(sub, "--reason")
    sub = command("report")
    either = sub.add_mutually_exclusive_group(required=True)
    either.add_argument("--hourly", dest="kind", action="store_const", const="hourly")
    either.add_argument("--final", dest="kind", action="store_const", const="final")
    sub.add_argument("--sent", action="store_true")
    text(command("stop"), "--reason")
    return parser


READ_ONLY = ("status", "gate")  # and report without --sent: these take no lock


def execute(argv: list[str]) -> dict:
    options = make_parser().parse_args(argv)
    if options.command in ("ask", "intervene") and len(options.option) < 2:
        raise Failure("usage", "give at least two options")
    if options.command == "ask" and options.recommended > len(options.option):
        raise Failure("usage", "--recommended is the number of one of the options")
    if options.command == "judge" and (options.item == "risk") != (options.value in ("low", "high")):
        raise Failure("usage", "the value is low or high for risk, pass or fail for the others")
    drive()
    project = Path(options.project).resolve()
    if options.command == "handover":
        return command_handover(project, options)
    source = main_work_tree(project)
    if source is None:
        raise Failure("not-handed-over")
    work = Work(source)
    handler = globals()["command_" + options.command]
    if options.command in READ_ONLY or (options.command == "report" and not options.sent):
        work.load()
        return handler(work, options)
    if not work.path.exists():  # nothing is written for a project nobody handed over
        raise Failure("not-handed-over")
    with Lock(work.path.with_suffix(".lock")):
        work.load()
        return handler(work, options)


def main(argv: list[str] | None = None, stdout=None) -> int:
    code = 0
    try:
        data = execute(sys.argv[1:] if argv is None else argv)
    except Failure as error:
        data = {"error": error.message, "reason": error.reason, **error.fields}
        code = 3 if error.reason in PREREQUISITES else 1
    except OSError as error:
        data = {"error": f"could not read or write a file: {error.strerror}", "reason": "command-failed"}
        code = 1
    out = sys.stdout.buffer if stdout is None else stdout
    out.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "replace"))
    out.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
