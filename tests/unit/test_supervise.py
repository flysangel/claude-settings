"""Unit tests for orca/project-supervisor/skills/sdd-watch/scripts/supervise.py.

The contract is specs/022-bot-supervision/contracts/cli.md and data-model.md. The fixtures `bot` and `make_bot` are at
the end of conftest.py: git and uv are real, gh, orca and the clock are not.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import START_TIME, SUPERVISE_PY, snapshot, write_tree

# --------------------------------------------------------------------- helpers

UNTIL = "2030-01-01T00:00:00Z"
WHY = ("--model", "sonnet", "--reason", "Work.")  # of dispatch

# Every command except handover, with all its required options, so that none of them is a usage error.
AFTER_HANDOVER = [
    ("status",),
    ("docs",),
    ("sync",),
    ("dispatch", "--step", "1", "--session", "s1", *WHY),
    ("deliver", "--spec", "001-alpha"),
    ("deliver", "--docs"),
    ("judge", "--spec", "001-alpha", "--item", "platforms", "--value", "pass", "--why", "read"),
    ("confirm", "--spec", "001-alpha", "--condition", "secrets", "--question", "1", "--text", "yes"),
    ("redo", "--spec", "001-alpha", "--question", "1"),
    ("drop", "--spec", "001-alpha", "--question", "1"),
    ("gate", "--spec", "001-alpha"),
    ("merge", "--spec", "001-alpha"),
    ("ask", "--kind", "decision", "--spec", "001-alpha", "--background", "which", "--option", "a", "--option", "b",
     "--recommended", "1", "--scope", "technical"),
    ("answer", "--question", "1", "--text", "a"),
    ("adopt", "--question", "1", "--why", "late"),
    ("intervene", "--spec", "001-alpha", "--stage", "implement", "--problem", "p", "--option", "a", "--option", "b",
     "--action", "a", "--why", "w", "--scope", "technical"),
    ("wait", "--until", UNTIL, "--reason", "usage"),
    ("report", "--hourly"),
    ("report", "--final"),
    ("stop", "--reason", "enough"),
]


def project_key(source: Path) -> str:
    folder = source.resolve()
    return f"{folder.name}-{hashlib.sha256(str(folder).encode('utf-8')).hexdigest()[:8]}"


def record_bytes(bot) -> bytes:
    return bot.record_file().read_bytes()


def wait(bot, reason: str, **options) -> dict:
    """Write an event without needing the clone."""
    return bot.ok("wait", "--until", UNTIL, "--reason", reason, **options)["event"]


def check_lines(data: bytes) -> list[dict]:
    """The events of a record that is complete: compact JSON, one per line, ending in "\\n"."""
    assert data.endswith(b"\n") and b"\r" not in data
    events = []
    for line in data.decode("utf-8").split("\n")[:-1]:
        event = json.loads(line)
        compact = {json.dumps(event, ensure_ascii=ascii_only, separators=(",", ":")) for ascii_only in (True, False)}
        assert line in compact
        events.append(event)
    return events


# ---------------------------------------------- output and exit codes (cli.md)

def test_usage_errors_print_one_json_and_exit_1(bot, capsys):
    project = str(bot.source)
    cases = [
        [],
        ["--project", project],
        ["no-such-command", "--project", project],
        ["handover"],
        ["status"],
        ["status", "--project", project, "--no-such-option"],
        ["status", "--project"],
        ["wait", "--project", project, "--until", UNTIL, "--reason"],
        ["dispatch", "--project", project, "--step", "1", "--session", "s1", "--model", "sonnet"],
        ["dispatch", "--project", project, "--step", "1", "--session", "s1", "--reason", "Work."],
    ]
    for args in cases:
        out = io.BytesIO()
        code = bot.module.main(args, stdout=out)
        result = json.loads(out.getvalue().decode("utf-8"))
        assert (code, result["reason"]) == (1, "usage"), args
        assert result["error"], args
    assert capsys.readouterr().out == ""


def test_commands_need_a_handed_over_project(bot):
    def all_refused():
        for command in AFTER_HANDOVER:
            result = bot.run(*command)
            assert (result.code, result.out.get("reason")) == (3, "not-handed-over"), command
            assert result.out["error"], command

    all_refused()
    assert not list(bot.records.glob("*.jsonl"))
    bot.ok("handover")
    bot.ok("stop", "--reason", "enough")
    stopped = record_bytes(bot)
    all_refused()
    assert record_bytes(bot) == stopped


def test_a_missing_or_broken_sdd_drive_is_a_dependency_error(bot):
    script = Path(os.environ["HOME"]) / ".claude" / "skills" / "sdd-drive" / "scripts" / "sdd_drive.py"
    good = script.read_bytes()
    for content in (None, b"raise RuntimeError\n"):
        script.unlink()
        if content is not None:
            script.write_bytes(content)
        result = bot.run("handover")
        assert (result.code, result.out.get("reason")) == (3, "dependency"), content
        assert not list(bot.records.glob("*.jsonl"))
        script.write_bytes(good)
    bot.ok("handover")


# --------------------------------------------- project key (data-model.md §1)

def test_the_record_is_named_after_the_main_work_tree(bot):
    key = project_key(bot.source)
    assert bot.ok("handover")["project"] == key
    assert bot.record_file() == bot.records / f"{key}.jsonl"

    # A linked work tree is the same project.
    linked = bot.tmp / "linked"
    bot.git("worktree", "add", "--quiet", "-b", "other", str(linked), cwd=bot.source)
    wait(bot, "from the linked work tree", project=linked)
    assert bot.record_file() == bot.records / f"{key}.jsonl"
    assert [e["type"] for e in bot.events()] == ["handover", "wait"]


# ---------------------------------------------- writing events (data-model.md §3)

def test_events_are_appended_with_increasing_ids(bot):
    commit = bot.git("rev-parse", "HEAD", cwd=bot.source)
    bot.ok("handover")
    first = record_bytes(bot)
    assert check_lines(first) == [{
        "v": 1, "id": 1, "at": "2020-09-13T12:26:40Z", "type": "handover",
        "source": str(bot.source.resolve()), "workspace": str(bot.workspace.resolve()),
        "commit": commit, "specs": ["001-alpha"],
    }]

    bot.time = START_TIME + 75
    seen = first
    steps = [
        ("wait", lambda: wait(bot, "usage resets")),
        ("question", lambda: bot.ask()),
        ("stop", lambda: bot.ok("stop", "--reason", "finished for today")),
    ]
    for number, (kind, step) in enumerate(steps, start=2):
        step()
        now = record_bytes(bot)
        assert now.startswith(seen) and len(now) > len(seen), kind
        events = check_lines(now)
        assert [e["id"] for e in events] == list(range(1, number + 1))
        assert (events[-1]["v"], events[-1]["type"], events[-1]["at"]) == (1, kind, "2020-09-13T12:27:55Z")
        seen = now

    # Handing over again keeps the earlier events and counts on.
    bot.ok("handover")
    assert record_bytes(bot).startswith(seen)
    assert [(e["id"], e["type"]) for e in check_lines(record_bytes(bot))][-1] == (5, "handover")


# ------------------------------------- damaged records (data-model.md §3)

def test_an_incomplete_last_line_is_ignored_and_cut_off(bot):
    bot.ok("handover")
    complete = record_bytes(bot)
    stop = b'{"v":1,"id":2,"at":"2020-09-13T12:26:40Z","type":"stop","reason":"x"}'
    tails = [
        stop,  # valid JSON, but without its newline it was never written: still supervised
        b'{"v":1,"id":2,"ty',
        b'{"v":1,"reason":"\xe4',  # cut inside a character
    ]
    for tail in tails:
        bot.record_file().write_bytes(complete + tail)
        bot.ok("status")
        assert record_bytes(bot) == complete + tail, tail  # reading changes nothing
        assert wait(bot, "after the crash")["id"] == 2
        data = record_bytes(bot)
        assert data.startswith(complete), tail
        assert [e["type"] for e in check_lines(data)] == ["handover", "wait"], tail


def test_a_damaged_record_stops_every_command_and_stays_as_it_is(bot):
    bot.ok("handover")
    good = record_bytes(bot)
    first = json.loads(good.decode("utf-8"))

    def line(**changes) -> bytes:
        event = {"v": 1, "id": 2, "at": first["at"], "type": "stop", "reason": "x", **changes}
        return json.dumps({k: v for k, v in event.items() if v is not None}).encode("utf-8") + b"\n"

    damaged = {
        "not JSON": good + b"not json\n",
        "not an object": good + b"[1, 2]\n",
        "wrong v": good + line(v=2),
        "unknown type": good + line(type="mystery"),
        "missing id": good + line(id=None),
        "the same id twice": good + line(id=1),
        "ids going down": good + line(id=3, type="wait", until=UNTIL) + line(id=2),
        "not UTF-8": good + line().replace(b'"x"', b'"\xff"'),
        "damage before a good line": b"not json\n" + good,
    }
    commands = [
        ("status",),
        ("gate", "--spec", "001-alpha"),
        ("handover",),
        ("wait", "--until", UNTIL, "--reason", "usage"),
        ("stop", "--reason", "enough"),
    ]
    path = bot.record_file()
    for name, data in damaged.items():
        path.write_bytes(data)
        for command in commands:
            result = bot.run(*command)
            assert (result.code, result.out.get("reason")) == (3, "records-unreadable"), (name, command)
            assert path.read_bytes() == data, (name, command)


# ------------------------------------------- secret and private text (§3)

def test_free_text_with_a_secret_or_private_data_is_refused_whole(bot):
    bot.ok("handover")
    before = record_bytes(bot)
    values = {
        "secret": ["ghp_" + "a" * 30],
        "private": [
            "jane.doe" + "@" + "mail-host.org",
            "/" + "home" + "/someone/x",
            "C:" + "\\" + "Users" + "\\x",
            str(bot.source.resolve()),
        ],
    }
    for reason, found in values.items():
        for value in found:
            text = f"see {value} for this"
            commands = [
                ("wait", "--until", UNTIL, "--reason", text),
                ("stop", "--reason", text),
                ("ask", "--kind", "decision", "--spec", "001-alpha", "--background", text, "--option", "a",
                 "--option", "b", "--recommended", "1", "--scope", "technical"),
                ("ask", "--kind", "decision", "--spec", "001-alpha", "--background", "which", "--option", "a",
                 "--option", text, "--recommended", "1", "--scope", "technical"),
            ]
            for command in commands:
                result = bot.run(*command)
                assert (result.code, result.out.get("reason")) == (1, reason), (value, command[0])
                printed = json.dumps(result.out, ensure_ascii=False)
                assert value not in printed and json.dumps(value)[1:-1] not in printed, (value, command[0])
                assert record_bytes(bot) == before, (value, command[0])


# ------------------------------------------------------------------- the lock

# Holds an OS lock on the first byte of the file until its stdin closes.
LOCK_HOLDER = r"""
import os, sys
handle = open(sys.argv[1], "a+b")
if os.name == "nt":
    import msvcrt
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
print("locked", flush=True)
sys.stdin.readline()
"""


@contextlib.contextmanager
def hold_lock(path: Path):
    holder = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, str(path)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE)
    try:
        assert holder.stdout.readline().strip() == b"locked"
        yield
    finally:
        holder.communicate(timeout=30)


def test_writing_is_busy_while_another_process_holds_the_lock(bot):
    bot.ok("handover")
    before = record_bytes(bot)
    with hold_lock(bot.record_file().with_suffix(".lock")):
        bot.refused("busy", "wait", "--until", UNTIL, "--reason", "usage")
        bot.refused("busy", "stop", "--reason", "enough")
        assert bot.run("ask", "--kind", "decision", "--spec", "001-alpha", "--background", "which", "--option", "a",
                       "--option", "b", "--recommended", "1", "--scope", "technical").out["reason"] == "busy"
        # Reading takes no lock.
        bot.ok("status")
        assert bot.run("gate", "--spec", "001-alpha").out.get("reason") != "busy"
        assert record_bytes(bot) == before
    assert wait(bot, "usage")["id"] == 2


# ------------------------------------------------------------- the script itself

def test_the_script_declares_no_dependencies_and_imports_only_the_standard_library():
    source = SUPERVISE_PY.read_text(encoding="utf-8")
    assert "# dependencies = []" in source.splitlines()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import in line {node.lineno}"
            imported.add(node.module.split(".")[0])
    assert imported - sys.stdlib_module_names - {"__future__"} == set()


# ---------------------------------------------------- helpers of the commands

SPEC_CONDITIONS = ["complete", "tests", "ci", "platforms", "pull-request", "protected", "secrets", "leftovers",
                   "acceptance", "risk", "decisions", "spec-version", "questions"]
DOCS_CONDITIONS = ["ci", "platforms", "pull-request", "secrets", "content", "questions"]
CONFIRMABLE = {"protected", "secrets", "leftovers", "acceptance", "risk", "decisions", "spec-version"}


def unchanged_by(bot) -> tuple:
    """Everything `status` must leave as it is: the maintainer's folder, the clone and the records."""
    return snapshot(bot.source), snapshot(bot.workspace), snapshot(bot.records)


def read_status(bot, action: str) -> dict:
    before = unchanged_by(bot)
    out = bot.ok("status")
    assert unchanged_by(bot) == before, action
    assert out["action"] == action, out
    return out


def next_step(status: dict) -> tuple:
    return status["sdd_drive"]["next"]["spec"], status["sdd_drive"]["next"]["phase"]


def commit_clone(bot, files: dict[str, str], message: str = "more") -> str:
    """A commit in the clone on its current branch, not delivered."""
    write_tree(bot.workspace, files)
    bot.git("add", "-A")
    bot.git("commit", "--quiet", "-m", message)
    return bot.git("rev-parse", "HEAD")


def push_branch(bot, branch: str) -> None:
    """Move the branch on origin, and so the head of its pull request, to the one of the clone."""
    bot.git("push", "--quiet", "--force", str(bot.origin), f"{branch}:refs/heads/{branch}")


def gate(bot, target: str = "001-alpha") -> dict:
    about = ["--docs"] if target == "docs" else ["--spec", target]
    return bot.ok("gate", *about)


def condition(bot, name: str, target: str = "001-alpha") -> dict:
    (found,) = [c for c in gate(bot, target)["conditions"] if c["name"] == name]
    return found


def assert_not_merged(bot, expected: dict[str, str], target: str = "001-alpha") -> None:
    """The conditions have these results, the gate does not pass and `merge` does not merge."""
    out = gate(bot, target)
    results = {c["name"]: c["result"] for c in out["conditions"]}
    assert {name: results[name] for name in expected} == expected, out
    assert out["passed"] is False
    about = ["--docs"] if target == "docs" else ["--spec", target]
    refused = bot.refused("gate", "merge", *about)
    assert {c["name"]: c["result"] for c in refused["conditions"]} == results
    assert bot.github.merges == 0


def add_event(bot, kind: str, **fields) -> None:
    """Write an event directly, for what the commands of later phases record."""
    path = bot.record_file()
    bot.module.append_events(path, bot.module.read_events(path), [{"type": kind, **fields}])


def fields_of(event: dict) -> dict:
    return {key: value for key, value in event.items() if key not in ("v", "id", "at")}


# ---------------------------------------------------------- status (cli.md)

def test_status_start_sync_not_handed_over_spec_and_docs(bot):
    bot.ok("handover")
    status = read_status(bot, "start")
    assert next_step(status) == ("001-alpha", "implement")
    assert status["sdd_drive"]["open_step"] is None
    (row,) = status["specs"]
    assert (row["spec"], row["handed_over"], row["merged"]) == ("001-alpha", True, False)

    # main moved on origin and the spec has no branch yet. The new spec comes first and was not handed over.
    bot.commit_source({"specs/000-early/spec.md": "# Feature Specification: early\n"}, push=True)
    read_status(bot, "sync")
    bot.ok("sync")
    status = read_status(bot, "not-handed-over-spec")
    assert next_step(status)[0] == "000-early"
    assert {row["spec"]: row["handed_over"] for row in status["specs"]} == {"000-early": False, "001-alpha": True}

    # Documents that are only in the commit of the maintainer come before everything else here.
    bot.commit_source({".specify/memory/constitution.md": "# Constitution\n\nMore rules.\n"})
    bot.ok("handover")
    read_status(bot, "docs")


def test_status_docs_while_main_has_no_spec(make_bot):
    bot = make_bot({})
    bot.commit_source(bot.spec_files("001-alpha", "spec"))
    bot.ok("handover")
    read_status(bot, "docs")  # although sdd-drive itself refuses with no-specs
    # The branch exists now, but nothing of it is in main.
    assert bot.ok("docs")["needed"] is True
    read_status(bot, "docs")


def test_status_test_and_blocked_for_a_finished_spec_that_was_not_handed_over(make_bot):
    bot = make_bot({"001-alpha": "done"})
    assert bot.ok("handover")["specs"] == []
    status = read_status(bot, "test")  # a spec that was finished before is tested first
    assert next_step(status) == ("001-alpha", "test")
    assert [(row["spec"], row["handed_over"]) for row in status["specs"]] == [("001-alpha", False)]

    write_tree(bot.workspace, {".specify/sdd-drive/foreign.txt": "not from sdd-drive\n"})
    status = read_status(bot, "blocked")
    assert status["sdd_drive"]["reason"] == "conflict"


def test_dispatch_and_status_of_an_open_step_leftovers_dirty_and_testing(bot):
    bot.ok("handover")
    before = record_bytes(bot)
    bot.refused("not-ready", "dispatch", "--step", "1", "--session", "s1", *WHY)  # no open step
    assert record_bytes(bot) == before

    step = bot.start("001-alpha")
    status = read_status(bot, "worker-unknown")  # nobody is recorded for the step
    bot.refused("not-ready", "dispatch", "--step", str(step + 1), "--session", "s1", *WHY)
    assert record_bytes(bot) == before

    event = bot.ok("dispatch", "--step", str(step), "--session", "s1", *WHY)["event"]
    assert fields_of(event) == {"type": "dispatch", "spec": "001-alpha", "phase": "implement", "step": step,
                                "agent": "claude", "model": "sonnet", "session": "s1", "reason": "Work.",
                                "started_at": status["sdd_drive"]["open_step"]["started_at"]}
    assert bot.events("dispatch") == [event]
    written = record_bytes(bot)
    assert bot.ok("dispatch", "--step", str(step), "--session", "s1", *WHY)["event"] == event
    assert record_bytes(bot) == written

    # An uncommitted change of a running step is not `dirty`.
    write_tree(bot.workspace, {"src/half.txt": "half\n"})
    states = [("working", "worker-running"), ("blocked", "worker-ended"), ("waiting", "worker-ended"),
              ("done", "worker-ended"), ("something-new", "worker-unknown")]
    for state, action in states:
        bot.agents = {"other": "working", "s1": state}
        status = read_status(bot, action)
        if action != "worker-unknown":
            assert status["worker"] == {"session": "s1", "state": state}, state
    bot.agents = {"other": "working"}  # the session is not listed any more
    read_status(bot, "worker-ended")
    bot.agents = None  # `orca agent list` does not exist
    read_status(bot, "worker-unknown")

    # The form `orca agent launch` prints names the same session.
    bot.ok("dispatch", "--step", str(step), "--session", "s9", *WHY)
    bot.ok("dispatch", "--step", str(step), "--session", "orca_session_id:s1", *WHY)
    bot.agents = {"s1": "working"}
    read_status(bot, "worker-running")

    # What the abandoned step left is continued; any other uncommitted change is not.
    bot.drive("abandon", "--id", str(step))
    bot.refused("not-ready", "dispatch", "--step", str(step), "--session", "s1", *WHY)
    assert next_step(read_status(bot, "start")) == ("001-alpha", "implement")
    write_tree(bot.workspace, {"src/other.txt": "somebody else\n"})
    read_status(bot, "dirty")
    (bot.workspace / "src" / "other.txt").unlink()
    read_status(bot, "start")

    # sdd-drive is running the tests.
    bot.drive_module.ensure_own_dir(bot.workspace)
    own = bot.workspace / ".specify" / "sdd-drive"
    running = {"agent": "claude", "spec": "001-alpha", "started_at": "2020-09-13T12:26:40Z"}
    (own / "test-run.json").write_text(json.dumps(running), encoding="utf-8")
    before = unchanged_by(bot)
    with hold_lock(own / "lock"):  # the snapshots are outside: Windows cannot read a locked file
        status = bot.ok("status")
    assert status["action"] == "testing", status
    assert unchanged_by(bot) == before


def test_status_test_deliver_and_pr(bot):
    bot.ok("handover")
    step = bot.start("001-alpha")
    tasks = bot.workspace / "specs" / "001-alpha" / "tasks.md"
    tasks.write_bytes(tasks.read_bytes().replace(b"- [ ]", b"- [x]"))
    commit_clone(bot, {"src/001-alpha.txt": "alpha\n"}, "implement")
    bot.finish(step)
    assert next_step(read_status(bot, "test")) == ("001-alpha", "test")
    assert bot.drive("test", "--spec", "001-alpha", "--agent", "claude")["passed"]
    bot.finish(bot.start("001-alpha", "check"), "--convergence", "converged")
    read_status(bot, "deliver")

    delivered = bot.ok("deliver", "--spec", "001-alpha")
    status = read_status(bot, "pr")
    pr = status["pr"]
    assert (pr["number"], pr["branch"], pr["spec"], pr["head"], pr["state"], pr["url"]) == (
        delivered["pr"], "001-alpha", "001-alpha", delivered["head"], "OPEN", delivered["url"])
    assert status["gate"]["passed"] is False
    assert sorted(c["name"] for c in status["gate"]["conditions"]) == sorted(SPEC_CONDITIONS)
    bot.github.check(delivered["pr"])
    bot.judge_all("001-alpha")
    assert read_status(bot, "pr")["gate"]["passed"] is True
    bot.github.offline = True
    assert read_status(bot, "pr")["gate"]["passed"] is False
    bot.github.offline = False

    # A commit that was not delivered has to be delivered first.
    commit_clone(bot, {"src/extra.txt": "extra\n"})
    read_status(bot, "deliver")

    # A repair task is appended while the pull request is open.
    commit_clone(bot, {"specs/001-alpha/tasks.md": tasks.read_text(encoding="utf-8") + "- [ ] T003 Repair\n"})
    assert next_step(read_status(bot, "start")) == ("001-alpha", "implement")
    bot.complete("001-alpha", {"src/repair.txt": "repair\n"})
    read_status(bot, "deliver")


# ------------------------------------------------- judge, confirm (cli.md)

def test_judge_and_confirm_record_events_bound_to_the_commit(bot):
    about = ["--spec", "001-alpha"]
    judge = ["judge", *about, "--item", "platforms", "--value", "pass", "--why", "read"]
    bot.ok("handover")
    head = bot.complete("001-alpha")
    question = bot.answered("merge-confirmation")
    before = record_bytes(bot)
    bot.refused("not-ready", *judge)
    bot.refused("not-ready", *bot.confirm_args("leftovers", question))
    assert record_bytes(bot) == before
    # A false alarm of the secret check has to be confirmed before anything is pushed.
    early = bot.confirm("secrets", text="a sample")
    assert fields_of(early) == {"type": "confirmation", "spec": "001-alpha", "condition": "secrets",
                                "question": bot.events("question")[-1]["id"], "text": "a sample", "head": head}

    bot.ok("deliver", *about)
    before = record_bytes(bot)
    for item, value in [("risk", "pass"), ("risk", "fail"), ("platforms", "low"), ("leftovers", "high"),
                        ("acceptance", "low"), ("complete", "pass")]:
        bot.refused("usage", "judge", *about, "--item", item, "--value", value, "--why", "read")
    for name in ("ci", "tests", "complete", "platforms", "pull-request", "content"):
        bot.refused("usage", *bot.confirm_args(name, question))
    assert record_bytes(bot) == before

    bot.refused("not-ready", *judge)  # no check yet
    bot.github.check(1)
    for item in ("platforms", "leftovers", "acceptance", "risk"):
        value = "low" if item == "risk" else "pass"
        command = ["judge", *about, "--item", item, "--value", value, "--why", "看過差異"]
        event = bot.ok(*command)["event"]
        assert fields_of(event) == {"type": "judgement", "spec": "001-alpha", "item": item, "value": value,
                                    "why": "看過差異", "head": head,
                                    "checks": [["test (ubuntu-latest)", "SUCCESS"]] if item == "platforms" else None}
        written = record_bytes(bot)
        assert bot.ok(*command)["event"] == event
        assert record_bytes(bot) == written
    for name in sorted(CONFIRMABLE):
        event = bot.confirm(name)
        assert fields_of(event) == {"type": "confirmation", "spec": "001-alpha", "condition": name, "text": "可以",
                                    "question": bot.events("question")[-1]["id"], "head": head}
        assert bot.events("confirmation")[-1] == event


# ------------------------------------------------ the merge gate (merge-gate.md)

def test_the_gate_refuses_every_condition_on_its_own(bot):
    bot.ok("handover")
    head = bot.complete("001-alpha")
    number = bot.ok("deliver", "--spec", "001-alpha")["pr"]
    pr = bot.github.prs[number]
    bot.github.check(number)

    judged = ("platforms", "leftovers", "acceptance", "risk")
    assert_not_merged(bot, dict.fromkeys(judged, "needed"))
    bot.judge_all("001-alpha")
    out = gate(bot)
    assert (out["passed"], out["pr"], out["head"]) == (True, number, head), out
    assert sorted(c["name"] for c in out["conditions"]) == sorted(SPEC_CONDITIONS)
    for found in out["conditions"]:
        assert found["result"] == "pass" and "detail" in found, found
        assert found["confirmable"] is (found["name"] in CONFIRMABLE), found

    # complete and tests come from the records of sdd-drive.
    state_file = bot.workspace / ".specify" / "sdd-drive" / "state.json"
    good = state_file.read_bytes()

    def with_records(change, expected: dict[str, str]) -> None:
        state = json.loads(good.decode("utf-8"))
        change(state)
        state_file.write_text(json.dumps(state), encoding="utf-8")
        assert_not_merged(bot, expected)
        state_file.write_bytes(good)

    with_records(lambda state: state["attempts"].pop(), {"complete": "fail"})  # the convergence check
    with_records(lambda state: state["tests"][-1].update(exit_code=1), {"tests": "fail"})
    with_records(lambda state: state["tests"][-1].update(head="0" * 40), {"tests": "fail"})
    with_records(lambda state: state["tests"].clear(), {"tests": "fail"})

    # ci
    passing = list(pr["statusCheckRollup"])
    pr["statusCheckRollup"] = []
    for seconds, result in ((599, "pending"), (601, "fail")):
        bot.time = START_TIME + seconds
        assert_not_merged(bot, {"ci": result})
    bot.time = START_TIME
    cases = [([None], "pending"), (["SUCCESS", None], "pending"), (["FAILURE"], "fail"), (["CANCELLED"], "fail"),
             (["FAILURE", None], "fail"), (["CANCELLED", None], "fail"), (["SKIPPED"], "fail")]
    for conclusions, result in cases:
        pr["statusCheckRollup"] = []
        for index, conclusion in enumerate(conclusions):
            bot.github.check(number, conclusion, f"job {index}")
        assert_not_merged(bot, {"ci": result})
    pr["statusCheckRollup"] = []
    bot.github.check(number, "SUCCESS")
    bot.github.check(number, "SKIPPED", "optional")
    assert condition(bot, "ci")["result"] == "pass"
    pr["statusCheckRollup"] = passing

    # pull-request
    changes = [({"isDraft": True}, "fail"), ({"baseRefName": "other"}, "fail"), ({"mergeable": "CONFLICTING"}, "fail"),
               ({"reviewDecision": "CHANGES_REQUESTED"}, "fail"), ({"reviewDecision": "REVIEW_REQUIRED"}, "fail"),
               ({"state": "CLOSED"}, "fail"), ({"mergeable": "UNKNOWN"}, "pending")]
    for change, result in changes:
        original = {key: pr[key] for key in change}
        pr.update(change)
        assert_not_merged(bot, {"pull-request": result})
        pr.update(original)

    # What cannot be looked up does not pass.
    bot.github.offline = True
    results = bot.conditions()
    assert "pass" not in (results["ci"], results["pull-request"]), results
    assert_not_merged(bot, {})
    bot.github.offline = False
    assert gate(bot)["passed"] is True

    # the judgements; the maintainer can confirm all of them but platforms
    for item in judged:
        judge = ["judge", "--spec", "001-alpha", "--item", item, "--why", "看過差異", "--value"]
        bot.ok(*judge, "high" if item == "risk" else "fail")
        assert_not_merged(bot, {item: "fail"})
        if item == "platforms":
            bot.refused("usage", *bot.confirm_args(item, bot.answered("merge-confirmation")))
            bot.ok(*judge, "pass")
        else:
            bot.confirm(item)
        assert condition(bot, item)["result"] == "pass", item

    # decisions: only the choices about requirements wait for the maintainer.
    intervention = {"spec": "001-alpha", "stage": "implement", "problem": "p", "options": ["a", "b"], "action": "a",
                    "why": "w", "repair_task": None}
    add_event(bot, "intervention", scope="technical", **intervention)
    assert condition(bot, "decisions")["result"] == "pass"
    add_event(bot, "intervention", scope="requirement", **intervention)
    assert_not_merged(bot, {"decisions": "fail"})
    bot.confirm("decisions")
    assert gate(bot)["passed"] is True

    # A new commit: what was tested, judged and confirmed before is not what would be merged.
    commit_clone(bot, {"src/later.txt": "later\n"})
    results = bot.conditions()
    assert results["complete"] == "pass", results
    for name in ("tests", "pull-request", *judged, "decisions"):
        assert results[name] != "pass", (name, results)
    assert_not_merged(bot, {"complete": "pass"})


@pytest.mark.parametrize("target", ["001-alpha", "docs"])
def test_the_platforms_are_judged_only_after_ci_has_passed(bot, target):
    if target == "docs":
        bot.commit_source({"specs/001-alpha/spec.md": "# 改過的規格\n"})
        bot.ok("handover")
        bot.ok("docs")
    else:
        bot.ok("handover")
        bot.complete(target)
    about = ["--docs"] if target == "docs" else ["--spec", target]
    number = bot.ok("deliver", *about)["pr"]
    pr = bot.github.prs[number]
    judge = ["judge", *about, "--item", "platforms", "--value", "pass", "--why", "看過檢查"]

    def not_yet(result: str) -> None:
        before = record_bytes(bot)
        bot.refused("not-ready", *judge)
        assert record_bytes(bot) == before
        found = bot.conditions(target)
        assert (found["ci"], found["platforms"]) == (result, "pending")

    not_yet("pending")  # nothing has appeared
    for conclusion, result in ((None, "pending"), ("FAILURE", "fail"), ("SKIPPED", "fail")):
        pr["statusCheckRollup"] = []
        bot.github.check(number, conclusion)
        not_yet(result)
    pr["statusCheckRollup"] = []
    bot.github.check(number, name="test (windows-latest)")
    bot.github.check(number)
    assert bot.conditions(target)["platforms"] == "needed"
    bot.judge_all(target)
    assert bot.events("judgement")[0]["checks"] == [["test (ubuntu-latest)", "SUCCESS"], ["test (windows-latest)", "SUCCESS"]]
    pr["statusCheckRollup"].reverse()  # CI ran again with the same results
    assert gate(bot, target)["passed"] is True

    bot.github.check(number, "SKIPPED", "test (macos-latest)")
    assert_not_merged(bot, {"ci": "pass", "platforms": "needed"}, target)
    bot.github.offline = True
    assert bot.conditions(target)["platforms"] == "pending"
    bot.refused("not-ready", *judge)
    bot.github.offline = False
    bot.judge_all(target)
    bot.ok("merge", *about)


def test_the_platforms_are_not_judged_while_github_shows_another_commit(bot):
    bot.ok("handover")
    bot.complete("001-alpha")
    number = bot.ok("deliver", "--spec", "001-alpha")["pr"]
    bot.github.check(number)
    commit_clone(bot, {"src/later.txt": "later\n"})
    bot.refused("not-ready", "judge", "--spec", "001-alpha", "--item", "platforms", "--value", "pass", "--why", "看過")
    found = bot.conditions()
    assert (found["ci"], found["platforms"]) == ("pass", "pending")


def test_the_gate_protects_the_documents_and_the_files_of_spec_kit(bot):
    bot.deliver_ready()
    delivered = bot.git("rev-parse", "HEAD")

    def change(path: str) -> dict:
        bot.git("reset", "--quiet", "--hard", delivered)
        commit_clone(bot, {path: f"changed: {path}\n"}, path)
        push_branch(bot, "001-alpha")
        return condition(bot, "protected")

    protected = [
        ".specify/memory/constitution.md",
        "specs/001-alpha/spec.md",
        "specs/002-beta/notes.md",
        "specs/001-alpha/checklists/x.md",
        "specs/001-alpha/plan-input.md",
        ".specify/templates/x",
        ".claude/skills/speckit-plan/SKILL.md",
        ".agents/skills/speckit-tasks/SKILL.md",
    ]
    for path in protected:
        found = change(path)
        assert found["result"] == "fail" and path in json.dumps(found["detail"]), (path, found)
        assert bot.run("merge", "--spec", "001-alpha").code != 0 and bot.github.merges == 0, path
        bot.confirm("protected")
        assert condition(bot, "protected")["result"] == "pass", path
    for path in ("specs/001-alpha/plan.md", "specs/001-alpha/research.md", "src/more.py"):
        assert change(path)["result"] == "pass", path


def test_the_gate_finds_added_secrets_without_showing_them(bot):
    value = "ghp_" + "a" * 30
    bot.commit_source({"old.txt": f"one\n{value}\n"}, push=True)
    bot.ok("handover")
    bot.complete("001-alpha", {"old.txt": "one\n"})  # taking such a line away is fine
    bot.ok("deliver", "--spec", "001-alpha")
    assert condition(bot, "secrets")["result"] == "pass"

    commit_clone(bot, {"src/config.txt": "line\n" * 6 + value + "\n"})
    push_branch(bot, "001-alpha")
    out = gate(bot)
    assert value not in json.dumps(out)
    found = condition(bot, "secrets")
    assert found["result"] == "fail", found
    assert re.search(r"src/config\.txt\D{0,20}7(?!\d)", json.dumps(found["detail"])), found
    result = bot.run("merge", "--spec", "001-alpha")
    assert result.code != 0 and value.encode() not in result.raw and bot.github.merges == 0
    bot.confirm("secrets", text="a sample")
    assert condition(bot, "secrets")["result"] == "pass"


def test_the_gate_of_the_documents(bot):
    constitution = ".specify/memory/constitution.md"
    bot.commit_source({constitution: "# Constitution\n\nMore rules.\n",
                       **bot.spec_files("002-beta", "spec")})
    bot.ok("handover")
    branch = bot.ok("docs")["branch"]
    number = bot.ok("deliver", "--docs")["pr"]
    delivered = bot.git("rev-parse", branch)
    bot.github.check(number)
    assert_not_merged(bot, {"platforms": "needed", "content": "pass"}, "docs")
    event = bot.ok("judge", "--docs", "--item", "platforms", "--value", "pass", "--why", "看過差異")["event"]
    assert (event["spec"], event["head"]) == (None, delivered)
    out = gate(bot, "docs")
    assert out["passed"] is True, out
    assert sorted(c["name"] for c in out["conditions"]) == sorted(DOCS_CONDITIONS)
    assert not any(c["confirmable"] for c in out["conditions"] if c["name"] != "secrets")

    for files in ({"app.txt": "another file\n"}, {constitution: "# Constitution\n\nOther rules.\n"}):
        bot.git("switch", "--quiet", branch)
        commit_clone(bot, files)
        push_branch(bot, branch)
        assert_not_merged(bot, {"content": "fail"}, "docs")
        bot.refused("usage", *bot.confirm_args("content", bot.answered("merge-confirmation", None), "docs"))
        assert_not_merged(bot, {"content": "fail"}, "docs")
        bot.git("reset", "--quiet", "--hard", delivered)
        push_branch(bot, branch)
        assert condition(bot, "content", "docs")["result"] == "pass"


# ---------------------------------- ask, answer, adopt (cli.md, data-model.md §3 and §4, research.md R9)

RED_LINE_KINDS = ["maintainer-changes", "protected-or-diverged", "spec-change", "checklist",
                  "usage-or-repeated-failure", "merge-confirmation"]


def ask_args(kind: str = "decision", spec: str | None = "001-alpha", background: str = "快取要怎麼處理？",
             options: tuple = ("保留快取", "每次重讀"), recommended: str = "2", scope: str = "technical") -> list[str]:
    args = ["ask", "--kind", kind, "--background", background, "--recommended", recommended, "--scope", scope]
    for option in options:
        args += ["--option", option]
    return args + (["--spec", spec] if spec else [])


def listed(status: dict) -> list[tuple[int, bool]]:
    """(event ID, due) of the pending questions status lists."""
    return [(q["id"], q["due"]) for q in status["questions"]]


def test_a_red_line_is_never_adopted(bot):
    bot.ok("handover")
    ids = [bot.ask(kind, background=f"紅線 {kind}") for kind in RED_LINE_KINDS]
    bot.time += 86400
    before = record_bytes(bot)
    for kind, number in zip(RED_LINE_KINDS, ids):
        result = bot.run("adopt", "--question", number, "--why", "沒有回覆")
        assert (result.code, result.out.get("reason")) == (1, "red-line"), kind
    assert record_bytes(bot) == before and not bot.events("adoption")

    status = read_status(bot, "waiting")
    assert status["questions"] == [{**event, "due": False} for event in bot.events("question")]
    assert listed(status) == [(number, False) for number in ids]


def test_ask_validates_its_arguments_and_writes_the_text_for_the_maintainer(bot):
    bot.ok("handover")
    before = record_bytes(bot)
    wrong = {
        "one option": ask_args(options=("保留快取",), recommended="1"),
        "recommended past the end": ask_args(recommended="3"),
        "recommended 0": ask_args(recommended="0"),
        "unknown scope": ask_args(scope="other"),
        "unknown kind": ask_args(kind="other"),
    }
    for name, args in wrong.items():
        result = bot.run(*args)
        assert (result.code, result.out.get("reason")) == (1, "usage"), name
        assert record_bytes(bot) == before, name

    cases = [
        ("decision", "001-alpha", "快取要怎麼處理？", "technical"),
        ("spec-change", None, "規格要不要調整？", "requirement"),
    ]
    for kind, spec, background, scope in cases:
        out = bot.ok(*ask_args(kind, spec, background, scope=scope))
        event, text = out["event"], out["text"]
        assert fields_of(event) == {"type": "question", "kind": kind, "spec": spec, "background": background,
                                    "options": ["保留快取", "每次重讀"], "recommended": 2, "scope": scope,
                                    "stage": None, "covers": None}
        assert bot.events("question")[-1] == event
        assert background in text
        (other,) = [line for line in text.splitlines() if "保留快取" in line]
        (recommended,) = [line for line in text.splitlines() if "每次重讀" in line]
        assert "建議" in recommended and "建議" not in other, text
        assert ("3 分鐘" in text) is (kind == "decision"), text


def test_asking_again_while_pending_returns_the_same_question(bot):
    bot.ok("handover")
    first = bot.ok(*ask_args())
    written = record_bytes(bot)
    bot.time += 60
    assert bot.ok(*ask_args())["event"] == first["event"]
    assert record_bytes(bot) == written

    others = [ask_args(background="另一個問題？"), ask_args(kind="spec-change"),
              ask_args(kind="spec-change", spec=None)]
    ids = [bot.ok(*args)["event"]["id"] for args in others]
    assert len({first["event"]["id"], *ids}) == 4

    bot.ok("answer", "--question", first["event"]["id"], "--text", "保留快取")
    again = bot.ok(*ask_args())["event"]
    assert again["id"] > max(ids)
    assert len(bot.events("question")) == 5


def test_answer_records_the_reply_of_the_maintainer(bot):
    bot.ok("handover")
    question = bot.ask()
    before = record_bytes(bot)
    for number in (question + 100, 1):  # 1 is the handover, not a question
        bot.refused("usage", "answer", "--question", number, "--text", "甲")
        bot.refused("usage", "adopt", "--question", number, "--why", "沒有回覆")
    assert record_bytes(bot) == before

    event = bot.ok("answer", "--question", question, "--text", "甲")["event"]
    assert fields_of(event) == {"type": "answer", "question": question, "text": "甲"}
    assert bot.events("answer") == [event]
    written = record_bytes(bot)
    assert bot.ok("answer", "--question", question, "--text", "甲")["event"] == event
    assert record_bytes(bot) == written

    bot.time += 200
    assert read_status(bot, "start")["questions"] == []
    bot.refused("usage", "adopt", "--question", question, "--why", "沒有回覆")
    assert record_bytes(bot) == written

    # The maintainer disagrees after the recommendation was adopted.
    adopted = bot.ask(background="另一個問題？")
    bot.time += 200
    bot.ok("adopt", "--question", adopted, "--why", "沒有回覆")
    late = bot.ok("answer", "--question", adopted, "--text", "改用甲")["event"]
    assert fields_of(late) == {"type": "answer", "question": adopted, "text": "改用甲"}
    assert bot.events("answer")[-1] == late


def test_status_question_due_waiting_and_an_open_step(bot):
    bot.ok("handover")
    red = bot.ask("spec-change", background="規格要不要調整？")
    assert listed(read_status(bot, "waiting")) == [(red, False)]
    decision = bot.ask()
    bot.time += 179
    assert listed(read_status(bot, "waiting")) == [(red, False), (decision, False)]
    bot.time += 1
    assert listed(read_status(bot, "question-due")) == [(red, False), (decision, True)]

    # A due question comes before an open step, any other pending question after it.
    bot.start("001-alpha")
    read_status(bot, "question-due")
    bot.ok("answer", "--question", decision, "--text", "甲")
    assert listed(read_status(bot, "worker-unknown")) == [(red, False)]


def test_a_recorded_question_about_plan_input_is_still_read(bot):
    """Earlier versions asked about plan-input.md; this kind is not asked any more."""
    bot.ok("handover")
    bot.refused("usage", *ask_args(kind="plan-input"))
    number = bot.ask("checklist")
    path = bot.record_file()
    path.write_bytes(path.read_bytes().replace(b'"checklist"', b'"plan-input"'))
    assert [q["kind"] for q in read_status(bot, "waiting")["questions"]] == ["plan-input"]
    bot.refused("red-line", "adopt", "--question", number, "--why", "沒有回覆")
    bot.ok("answer", "--question", number, "--text", "保留")
    assert read_status(bot, "start")["questions"] == []


def answer_of_a_stop(bot, kind: str) -> None:
    """The maintainer is asked about what stopped sdd-drive; the answer shows in status, the action stays."""
    question = bot.ask(kind, background="要怎麼處理？")
    assert read_status(bot, "waiting")["answer"] is None
    event = bot.ok("answer", "--question", question, "--text", "我來處理")["event"]
    assert read_status(bot, "checklists")["answer"] == event


def test_status_checklists(bot):
    path = "specs/001-alpha/checklists/requirements.md"
    bot.commit_source({path: "# Requirements\n\n- [ ] CHK001 Is it clear?\n"}, push=True)
    bot.ok("handover")
    status = read_status(bot, "checklists")
    assert [item["path"] for item in status["sdd_drive"]["next"]["checklists"]] == [path]
    assert status["sdd_drive"]["open_step"] is None and status["answer"] is None
    answer_of_a_stop(bot, "checklist")


# ------------------------------------------------------------ US3: adopting, interventions, waiting


def intervene(bot, stage: str = "test", *more: str, run: str = "ok", spec: str = "001-alpha", scope: str = "technical"):
    command = ("intervene", "--spec", spec, "--stage", stage, "--problem", "測試失敗", "--option", "修正", "--option", "略過",
               "--action", "修正", "--why", "原因明確", "--scope", scope, *more)
    return bot.ok(*command) if run == "ok" else bot.refused(run, *command)


def test_a_decision_is_adopted_after_three_minutes_and_not_before(bot):
    bot.ok("handover")
    question = bot.ask()
    written = record_bytes(bot)
    bot.time += 179
    bot.refused("too-early", "adopt", "--question", question, "--why", "沒有回覆")
    assert record_bytes(bot) == written
    bot.time += 1
    event = bot.ok("adopt", "--question", question, "--why", "沒有回覆")["event"]
    assert fields_of(event) == {"type": "adoption", "question": question, "option": 2, "why": "沒有回覆"}
    written = record_bytes(bot)
    assert bot.ok("adopt", "--question", question, "--why", "沒有回覆")["event"] == event
    assert record_bytes(bot) == written
    assert read_status(bot, "start")["questions"] == []


def test_the_third_intervention_is_refused_until_the_maintainer_answers(bot):
    bot.ok("handover")
    first = intervene(bot)
    assert fields_of(first["event"]) == {
        "type": "intervention", "spec": "001-alpha", "stage": "test", "problem": "測試失敗", "options": ["修正", "略過"],
        "action": "修正", "why": "原因明確", "scope": "technical", "repair_task": None}
    assert (first["count"], first["task"]) == (1, None)
    assert intervene(bot)["count"] == 2
    written = record_bytes(bot)
    intervene(bot, run="limit")
    intervene(bot, "test", "--repair-task", "再修一次", run="limit")
    assert record_bytes(bot) == written
    assert intervene(bot, "ci")["count"] == 1  # every stage counts on its own
    assert read_status(bot, "start")["interventions"] == [
        {"spec": "001-alpha", "stage": "test", "count": 2}, {"spec": "001-alpha", "stage": "ci", "count": 1}]

    intervene(bot, "ci")
    written = record_bytes(bot)
    bot.refused("usage", *ask_args("usage-or-repeated-failure", spec=None), "--stage", "test")
    assert record_bytes(bot) == written
    about_it = bot.ask("usage-or-repeated-failure", stage="test")
    bot.time += 86400
    intervene(bot, run="limit")  # neither time nor the question alone helps
    bot.ok("answer", "--question", about_it, "--text", "再試")
    assert intervene(bot)["count"] == 1
    intervene(bot, "ci", run="limit")  # the other stage was not asked about


@pytest.mark.parametrize("kind, stage", [
    ("decision", None), ("checklist", None), ("merge-confirmation", None), ("usage-or-repeated-failure", None),
    ("usage-or-repeated-failure", "ci"),
])
def test_an_answer_about_something_else_allows_no_more_interventions(bot, kind, stage):
    bot.ok("handover")
    intervene(bot)
    intervene(bot)
    bot.ok("answer", "--question", bot.ask(kind, stage=stage), "--text", "知道了")
    intervene(bot, run="limit")


def test_only_a_question_about_a_repeated_failure_names_a_stage(bot):
    bot.ok("handover")
    written = record_bytes(bot)
    for kind in ("decision", *RED_LINE_KINDS):
        if kind != "usage-or-repeated-failure":
            bot.refused("usage", *ask_args(kind), "--stage", "test")
    failure = ask_args("usage-or-repeated-failure")
    bot.refused("usage", *failure, "--stage", "deploy")
    assert record_bytes(bot) == written
    quota, test, ci = (bot.ok(*failure, *more)["event"] for more in ((), ("--stage", "test"), ("--stage", "ci")))
    assert [e["stage"] for e in (quota, test, ci)] == [None, "test", "ci"]
    assert len({e["id"] for e in (quota, test, ci)}) == 3  # one question for each
    assert bot.ok(*failure, "--stage", "test")["event"] == test


def test_an_intervention_has_a_known_stage_scope_and_spec(bot):
    bot.ok("handover")
    written = record_bytes(bot)
    for stage, options in (("deploy", {}), ("test", {"scope": "other"}), ("test", {"spec": "009-none"})):
        intervene(bot, stage, run="usage", **options)
    bot.refused("usage", "intervene", "--spec", "001-alpha", "--stage", "test", "--problem", "a", "--option", "only",
                "--action", "a", "--why", "a", "--scope", "technical")
    assert record_bytes(bot) == written
    for stage in ("plan", "tasks", "implement", "test", "check", "ci", "merge"):
        assert intervene(bot, stage)["event"]["stage"] == stage


def test_wait_holds_the_work_until_its_time(bot):
    bot.ok("handover")
    until = bot.module.format_time(bot.time + 600)
    event = bot.ok("wait", "--until", until, "--reason", "等待用量")["event"]
    assert fields_of(event) == {"type": "wait", "until": until, "reason": "等待用量"}
    read_status(bot, "waiting")
    bot.time += 599
    read_status(bot, "waiting")
    bot.time += 1
    read_status(bot, "start")
    bot.refused("usage", "wait", "--until", "tomorrow", "--reason", "x")


def test_a_requirement_the_bot_decided_needs_the_maintainer_before_the_merge(bot):
    number = bot.deliver_ready()
    assert bot.conditions()["decisions"] == "pass"
    for question in (bot.ask(), bot.ask(background="要不要支援空白？", scope="requirement")):
        bot.time += 180
        bot.ok("adopt", "--question", question, "--why", "沒有回覆")
        technical = question == bot.events("question")[0]["id"]
        assert bot.conditions()["decisions"] == ("pass" if technical else "fail")
    bot.refused("gate", "merge", "--spec", "001-alpha")
    bot.confirm("decisions", text="同意")
    assert bot.conditions()["decisions"] == "pass"
    assert bot.ok("merge", "--spec", "001-alpha")["pr"] == number


def merge_documents(bot) -> None:
    bot.ok("docs")
    number = bot.ok("deliver", "--docs")["pr"]
    bot.github.check(number)
    bot.judge_all("docs")
    bot.ok("merge", "--docs")


def test_a_decision_counts_for_its_spec_from_before_the_documents_were_merged(make_bot):
    """The merge of the documents does not settle it, and it does not belong to another spec."""
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.commit_source({"specs/001-alpha/spec.md": "# 改過的規格\n"})
    bot.ok("handover")
    adopt(bot, "要不要支援空白？", scope="requirement")
    merge_documents(bot)
    bot.ok("sync")
    bot.deliver_ready()
    assert bot.conditions()["decisions"] == "fail"
    bot.refused("gate", "merge", "--spec", "001-alpha")
    bot.confirm("decisions", text="同意")
    bot.ok("merge", "--spec", "001-alpha")

    number = bot.deliver_ready("002-beta")
    assert bot.conditions("002-beta")["decisions"] == "pass"
    assert "要不要支援空白？" in bot.github.prs[number - 1]["body"]
    assert "要不要支援空白？" not in bot.github.prs[number]["body"]
    assert bot.ok("report", "--hourly")["text"].count("要不要支援空白？") == 1


def test_every_decision_names_a_spec_that_was_handed_over(bot):
    bot.ok("handover")
    before = record_bytes(bot)
    for spec in (None, "009-none"):
        bot.refused("usage", *ask_args(spec=spec))
    assert record_bytes(bot) == before
    bot.ok(*ask_args("merge-confirmation", spec=None))  # the maintainer can be asked about the whole project


@pytest.mark.parametrize("decide", [
    lambda bot: adopt(bot, "要不要支援換行？", scope="requirement"),
    lambda bot: intervene(bot, scope="requirement"),
], ids=["adoption", "intervention"])
def test_a_confirmation_of_the_decisions_covers_only_earlier_ones(bot, decide):
    bot.deliver_ready()
    adopt(bot, "要不要支援空白？", scope="requirement")
    first = bot.confirm("decisions", text="同意")
    again = bot.confirm_args("decisions", first["question"], text="同意")
    intervene(bot, "ci")  # a technical one changes nothing
    assert bot.conditions()["decisions"] == "pass"
    written = record_bytes(bot)
    assert bot.ok(*again)["event"] == first and record_bytes(bot) == written

    decide(bot)
    assert bot.ok(*again)["event"] == first  # what was asked before does not cover it
    assert_not_merged(bot, {"decisions": "fail"})
    bot.ok("deliver", "--spec", "001-alpha")
    assert "decisions：同意" not in bot.github.prs[1]["body"]
    second = bot.confirm("decisions", text="同意")
    assert second["id"] > first["id"] and second["question"] > first["question"]
    assert bot.conditions()["decisions"] == "pass"
    bot.ok("deliver", "--spec", "001-alpha")
    assert bot.github.prs[1]["body"].count("decisions：同意") == 1
    bot.ok("merge", "--spec", "001-alpha")


def test_a_confirmation_covers_what_the_maintainer_was_told(bot):
    """A decision made while the question was waiting is not part of it, whenever the answer comes."""
    bot.deliver_ready()
    adopt(bot, "要不要支援空白？", scope="requirement")
    adopt(bot, "要用哪個函式庫？")  # a technical one is not asked about
    out = bot.ok(*ask_args("merge-confirmation"))
    question, first = out["event"], bot.events("adoption")[0]
    assert question["covers"] == {"head": bot.git("rev-parse", "HEAD"), "decisions": [first["id"]]}
    assert "要不要支援空白？" in out["text"] and "要用哪個函式庫？" not in out["text"]
    adopt(bot, "要不要支援換行？", scope="requirement")
    intervene(bot, "ci", scope="requirement")
    assert "要不要支援換行？" not in bot.ok(*ask_args("merge-confirmation"))["text"]  # the same, still waiting
    bot.ok("answer", "--question", question["id"], "--text", "同意")
    bot.ok(*bot.confirm_args("decisions", question["id"]))
    assert bot.conditions()["decisions"] == "fail"
    bot.refused("gate", "merge", "--spec", "001-alpha")

    out = bot.ok(*ask_args("merge-confirmation"))
    for words in ("要不要支援空白？", "採用：乙", "要不要支援換行？", "測試失敗"):
        assert words in out["text"], words
    assert out["text"] in bot.ok("report", "--hourly")["text"]
    bot.ok("answer", "--question", out["event"]["id"], "--text", "同意")
    bot.ok(*bot.confirm_args("decisions", out["event"]["id"]))
    bot.ok("merge", "--spec", "001-alpha")


def test_a_confirmation_needs_an_answered_question_about_it(bot):
    bot.deliver_ready()
    good = bot.answered("merge-confirmation")
    unanswered = bot.ask("merge-confirmation", background="還沒有回覆？")
    wrong = {
        "no such question": ("usage", "risk", 999),
        "not a question": ("usage", "risk", 1),
        "another kind": ("usage", "risk", bot.answered("protected-or-diverged")),
        "the kind of the others": ("usage", "protected", good),
        "no spec": ("usage", "risk", bot.answered("merge-confirmation", None)),
        "not answered": ("not-ready", "risk", unanswered),
    }
    before = record_bytes(bot)
    for name, (reason, condition_name, question) in wrong.items():
        result = bot.run(*bot.confirm_args(condition_name, question))
        assert result.out.get("reason") == reason, (name, result.out)
    bot.refused("usage", "confirm", "--spec", "001-alpha", "--condition", "risk", "--text", "可以")
    assert record_bytes(bot) == before
    bot.ok(*bot.confirm_args("risk", good))


def test_the_consent_to_a_commit_does_not_confirm_a_later_one(bot):
    bot.deliver_ready()
    questions = {"risk": bot.answered("merge-confirmation"), "protected": bot.answered("protected-or-diverged")}
    for name, question in questions.items():
        assert bot.events("question")[-2 if name == "risk" else -1]["covers"]["head"] == bot.git("rev-parse", "HEAD")
        bot.ok(*bot.confirm_args(name, question))
    commit_clone(bot, {"src/later.txt": "later\n"})
    before = record_bytes(bot)
    for name, question in questions.items():
        bot.refused("not-ready", *bot.confirm_args(name, question))
    assert record_bytes(bot) == before
    for name in questions:
        bot.confirm(name)


def test_the_consent_to_a_commit_of_the_documents_does_not_confirm_a_later_one(bot):
    bot.commit_source({"specs/001-alpha/spec.md": "# 改過的規格\n"})
    bot.ok("handover")
    bot.ok("docs")
    question = bot.answered("protected-or-diverged", None)
    other = bot.answered("merge-confirmation", None)
    head = bot.git("rev-parse", "HEAD")
    assert [e["covers"] for e in bot.events("question")] == [{"head": head}, {"head": head, "decisions": []}]
    bot.ok(*bot.confirm_args("secrets", question, "docs"))
    commit_clone(bot, {"app.txt": "later\n"})
    bot.refused("not-ready", *bot.confirm_args("secrets", question, "docs"))
    assert other > question


def test_the_pull_request_lists_the_adoptions_about_its_spec(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.ok("handover")
    adopt(bot, "要不要支援空白？", scope="requirement")
    adopt(bot, "要先做哪一項？")
    adopt(bot, "另一份的格式？", spec="002-beta")
    first = bot.deliver_ready()
    body = bot.github.prs[first]["body"]
    assert body.count("要不要支援空白？") == body.count("要先做哪一項？") == 1 and "另一份的格式？" not in body
    bot.confirm("decisions", text="同意")
    bot.ok("merge", "--spec", "001-alpha")

    body = bot.github.prs[bot.deliver_ready("002-beta")]["body"]
    assert "要不要支援空白？" not in body and "要先做哪一項？" not in body and body.count("另一份的格式？") == 1


# ------------------------------------------------------------ US4: reports


def test_the_reports_hold_everything_the_maintainer_needs(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    number = bot.deliver_ready()
    intervene(bot)
    adopted = bot.ask(background="要用哪一種格式？")
    bot.time += 180
    bot.ok("adopt", "--question", adopted, "--why", "沒有回覆")
    bot.ask("spec-change", background="規格互相矛盾，要改哪一份？")
    written = record_bytes(bot)

    text = bot.ok("report", "--hourly")["text"]
    assert record_bytes(bot) == written  # only --sent records
    for words in ("001-alpha", "002-beta", f"#{number}", bot.github.prs[number]["url"], "test (ubuntu-latest)",
                  "測試失敗", "修正", "略過", "原因明確", "要用哪一種格式？", "採用：乙", "其他選項：甲",
                  "規格互相矛盾，要改哪一份？", "1. 甲", "2. 乙（建議）"):
        assert words in text, words
    for folder in (bot.source, bot.workspace, bot.tmp):
        assert str(folder) not in text and folder.as_posix() not in text

    refusal = bot.refused("not-ready", "report", "--final")
    assert refusal["unmerged"] == ["001-alpha", "002-beta"] and len(refusal["questions"]) == 1
    bot.refused("not-ready", "report", "--final", "--sent")
    event = bot.ok("report", "--hourly", "--sent")["event"]
    assert fields_of(event) == {"type": "report", "kind": "hourly"}

    bot.github.offline = True  # a report is possible anyway
    assert "001-alpha" in bot.ok("report", "--hourly")["text"]


def test_the_reports_tell_a_closed_pull_request_from_a_merged_one(bot):
    bot.ok("handover")
    for number, (kind, more) in enumerate([("merge", {"commit": "0" * 40, "unapplied": []}), ("closed", {"branch": "b"}),
                                           (None, {})], start=1):
        bot.github.prs[number] = {"number": number, "state": "CLOSED", "url": f"https://github.example/{number}", "statusCheckRollup": []}
        add_event(bot, "delivery", branch="b", spec=None, pr=number, head="0" * 40, files={})
        if kind:
            add_event(bot, kind, pr=number, spec=None, head="0" * 40, **more)
    text = bot.ok("report", "--hourly")["text"]
    assert "#1 `文件`：已合併 " in text and "#2 `文件`：已關閉 " in text and "#3 `文件`：等待合併；" in text


def test_the_final_report_ends_the_tracking(bot):
    bot.deliver_ready()
    intervene(bot)
    bot.ok("merge", "--spec", "001-alpha")
    question = bot.ask("merge-confirmation")
    bot.refused("not-ready", "report", "--final")
    bot.ok("answer", "--question", question, "--text", "甲")
    status = read_status(bot, "final-report")
    assert status["specs"][0]["merged"]

    text = bot.ok("report", "--final")["text"]
    for words in ("結案", "#1", "已合併", "測試失敗", "略過"):
        assert words in text, words
    read_status(bot, "final-report")  # not sent yet
    event = bot.ok("report", "--final", "--sent")["event"]
    assert fields_of(event) == {"type": "report", "kind": "final"}
    assert [e["type"] for e in bot.events()][-2:] == ["report", "stop"]
    bot.refused("not-handed-over", "report", "--hourly")


def test_the_supervision_ends_when_the_only_spec_was_withdrawn(bot):
    bot.ok("handover")
    bot.git("rm", "-r", "--quiet", "specs/001-alpha", cwd=bot.source)
    bot.git("commit", "--quiet", "-m", "withdraw it", cwd=bot.source)
    bot.git("push", "--quiet", "origin", "main", cwd=bot.source)
    assert bot.ok("handover")["specs"] == []
    read_status(bot, "sync")
    bot.ok("sync")
    status = read_status(bot, "final-report")
    assert status["sdd_drive"]["reason"] == "no-specs"
    bot.ok("report", "--final")
    bot.ok("report", "--final", "--sent")


def adopt(bot, background: str, spec: str | None = "001-alpha", scope: str = "technical") -> None:
    question = bot.ask(spec=spec, background=background, scope=scope)
    bot.time += 180
    bot.ok("adopt", "--question", question, "--why", "沒有回覆")


def test_the_reports_include_what_happened_before_a_stop(bot):
    number = bot.deliver_ready()
    url = bot.github.prs[number]["url"]
    intervene(bot)
    adopt(bot, "要用哪一種格式？")
    adopt(bot, "要先做哪一項？")
    assert bot.ok("stop", "--reason", "暫停")["open_pr"] == number
    bot.ok("handover")

    def assert_complete(text: str) -> None:
        for words in (f"#{number}", url, "測試失敗", "要用哪一種格式？", "要先做哪一項？"):
            assert text.count(words) == 1, (words, text)

    assert_complete(bot.ok("report", "--hourly")["text"])
    bot.ok("merge", "--spec", "001-alpha")
    text = bot.ok("report", "--final")["text"]
    assert_complete(text)
    assert "已合併" in text and "等待合併" not in text


def test_the_reports_include_the_open_pull_request_of_the_documents_from_before_a_stop(bot):
    bot.commit_source({"specs/001-alpha/spec.md": "# 改過的規格\n"})
    bot.ok("handover")
    bot.ok("docs")
    number = bot.ok("deliver", "--docs")["pr"]
    bot.ok("stop", "--reason", "暫停")
    bot.ok("handover")
    assert f"#{number} `文件`：等待合併" in bot.ok("report", "--hourly")["text"]
    bot.github.check(number)
    bot.judge_all("docs")
    bot.ok("merge", "--docs")
    assert f"#{number} `文件`：已合併" in bot.ok("report", "--hourly")["text"]


def test_the_reports_include_a_decision_from_before_the_documents_were_merged_and_a_stop(bot):
    bot.commit_source({"specs/001-alpha/spec.md": "# 改過的規格\n"})
    bot.ok("handover")
    adopt(bot, "要先做哪一項？")
    merge_documents(bot)
    bot.ok("stop", "--reason", "暫停")
    bot.ok("handover")
    assert bot.ok("report", "--hourly")["text"].count("要先做哪一項？") == 1


def test_the_reports_leave_out_only_what_a_final_report_has_told(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    number = bot.deliver_ready()
    intervene(bot)
    adopt(bot, "要用哪一種格式？")
    bot.ok("merge", "--spec", "001-alpha")
    intervene(bot, "plan", spec="002-beta")
    bot.ok("stop", "--reason", "暫停")
    assert bot.ok("handover")["specs"] == ["002-beta"]

    def assert_told(text: str) -> None:
        for words in ("- `001-alpha`：已合併", f"#{number} ", "要用哪一種格式？", "[test]", "[plan]"):
            assert text.count(words) == 1, (words, text)

    assert_told(bot.ok("report", "--hourly")["text"])  # merged, but no final report has told about it
    bot.ok("report", "--hourly", "--sent")  # an hourly one does not settle anything
    bot.ok("sync")
    second = bot.deliver_ready("002-beta")
    bot.ok("merge", "--spec", "002-beta")
    text = bot.ok("report", "--final")["text"]
    assert_told(text)
    assert f"#{second} " in text
    bot.ok("report", "--final", "--sent")

    change_main(bot, bot.spec_files("003-gamma", "tasks"))
    assert bot.ok("handover")["specs"] == ["003-gamma"]
    bot.ok("sync")
    intervene(bot, "tasks", spec="003-gamma")
    text = bot.ok("report", "--hourly")["text"]
    assert "003-gamma" in text and "[tasks]" in text
    for words in ("001-alpha", "002-beta", f"#{number} ", f"#{second} ", "要用哪一種格式？", "[test]", "[plan]"):
        assert words not in text, words


def test_the_reports_include_what_was_given_up_before_a_stop(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.ok("handover")
    intervene(bot, "plan", spec="002-beta")
    bot.ok("stop", "--reason", "暫停")
    bot.git("rm", "-r", "--quiet", "specs/002-beta", cwd=bot.source)
    bot.commit_source({}, push=True)
    assert bot.ok("handover")["specs"] == ["001-alpha"]
    bot.ok("sync")
    assert "`002-beta` [plan]" in bot.ok("report", "--hourly")["text"]
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    assert "`002-beta` [plan]" in bot.ok("report", "--final")["text"]


@pytest.mark.parametrize("make", [lambda bot: "ghp_" + "a" * 30, lambda bot: "someone" + "@example.invalid",
                                  lambda bot: str(bot.source)], ids=["secret", "private-mail", "private-path"])
def test_a_report_with_something_private_is_refused(bot, make):
    """Such a text cannot be recorded; the report checks again in case it came in another way."""
    bot.ok("handover")
    value = make(bot)
    bot.module.append_events(bot.record_file(), bot.events(), [{
        "type": "intervention", "spec": "001-alpha", "stage": "test", "problem": f"see {value}", "options": ["a", "b"],
        "action": "a", "why": "b", "scope": "technical", "repair_task": None}])
    result = bot.run("report", "--hourly")
    assert result.out["reason"] == ("secret" if value.startswith("ghp_") else "private")
    assert value not in result.raw.decode("utf-8") and "text" not in result.out


def change_main(bot, files: dict[str, str]) -> None:
    """The maintainer takes over what was merged and pushes a change to main."""
    bot.git("pull", "--quiet", "--no-rebase", "origin", "main", cwd=bot.source)
    bot.commit_source(files, push=True)


def test_a_merged_spec_that_was_reopened_is_not_merged(bot):
    first = bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    assert read_status(bot, "final-report")["specs"][0]["merged"] is True
    tasks = "# Tasks\n\n- [x] T001 Do one\n- [x] T002 Do two\n- [ ] T003 Do three\n"
    change_main(bot, {"specs/001-alpha/tasks.md": tasks})
    assert bot.ok("handover")["specs"] == ["001-alpha"]

    assert read_status(bot, "sync")["specs"][0]["merged"] is False  # before the clone shows the new main
    assert bot.refused("not-ready", "report", "--final")["unmerged"] == ["001-alpha"]
    bot.ok("sync")
    assert read_status(bot, "start")["specs"][0]["merged"] is False
    text = bot.ok("report", "--hourly")["text"]
    assert "（任務 2/3）" in text and "- `001-alpha`：已合併" not in text
    assert bot.refused("not-ready", "report", "--final")["unmerged"] == ["001-alpha"]
    bot.refused("not-ready", "merge", "--spec", "001-alpha")  # not the result of the first time

    second = bot.deliver_ready()
    assert second != first
    assert bot.ok("merge", "--spec", "001-alpha")["pr"] == second
    assert read_status(bot, "final-report")["specs"][0]["merged"] is True
    assert "`001-alpha`：已合併" in bot.ok("report", "--final")["text"]


def test_a_spec_the_maintainer_merged_counts_as_merged(bot):
    bot.ok("handover")
    bot.commit_source(bot.spec_files("001-alpha", "done"), push=True)
    bot.ok("sync")
    assert read_status(bot, "test")["specs"][0]["merged"] is False  # sdd-drive decides, and has not tested and checked it yet
    assert bot.drive("test", "--spec", "001-alpha", "--agent", "claude")["passed"]
    assert next_step(read_status(bot, "start")) == ("001-alpha", "check")
    assert bot.finish(bot.start("001-alpha", "check"), "--convergence", "converged")["outcome"] == "succeeded"
    read_status(bot, "sync")  # the check left main for the branch of the spec
    bot.ok("sync")
    status = read_status(bot, "final-report")
    assert status["specs"][0]["merged"] is True and not bot.events("merge")
    assert "`001-alpha`：已合併" in bot.ok("report", "--final")["text"]


def test_a_step_of_a_new_clone_has_no_executor_of_the_old_one(bot, monkeypatch):
    """sdd-drive counts from 1 again in a new clone, so the number alone does not tell which step it is."""
    bot.ok("handover")
    step = bot.start("001-alpha")
    bot.ok("dispatch", "--step", str(step), "--session", "old", *WHY)
    bot.agents = {}
    read_status(bot, "worker-ended")
    bot.workspace.rename(bot.tmp / "away")
    bot.ok("handover")
    later = bot.drive_module.now_ts() + 60
    monkeypatch.setattr(bot.drive_module, "now_ts", lambda: later)
    assert bot.start("001-alpha") == step
    read_status(bot, "worker-unknown")

    bot.agents = {"old": "working"}
    read_status(bot, "worker-unknown")
    event = bot.ok("dispatch", "--step", str(step), "--session", "old", *WHY)["event"]  # the same words, another step
    first, second = bot.events("dispatch")
    assert second == event and first["started_at"] != second["started_at"]
    read_status(bot, "worker-running")


def test_nothing_is_merged_while_a_question_waits(bot):
    bot.deliver_ready()
    assert gate(bot)["passed"] is True
    for kind in ("decision", *RED_LINE_KINDS):
        question = bot.ask(kind, background=f"{kind}？")
        assert_not_merged(bot, {"questions": "pending"})
        found = condition(bot, "questions")
        assert str(question) in found["detail"] and found["confirmable"] is False
        bot.ok("answer", "--question", question, "--text", "知道了")
        assert gate(bot)["passed"] is True, kind
    question = bot.ask("merge-confirmation", None, background="和任何 spec 無關？")
    assert_not_merged(bot, {"questions": "pending"})
    bot.ok("answer", "--question", question, "--text", "知道了")

    question = bot.ask(background="要用哪一種格式？")
    bot.time += 180
    assert_not_merged(bot, {"questions": "pending"})
    bot.ok("adopt", "--question", question, "--why", "沒有回覆")
    bot.ok("merge", "--spec", "001-alpha")


def test_a_question_does_not_stop_the_end_of_a_merge_that_happened(bot):
    number = bot.deliver_ready()
    bot.ask("spec-change")
    bot.github.merge(number, "squash")
    assert bot.ok("merge", "--spec", "001-alpha")["pr"] == number
    assert bot.git("branch", "--format=%(refname:short)") == "main"


def test_status_shows_only_the_answer_about_what_stopped_the_work(bot):
    action, mine, other = "checklists", "checklist", "merge-confirmation"
    bot.commit_source({"specs/001-alpha/checklists/a.md": "# A\n\n- [ ] CHK001 Is it clear?\n"}, push=True)
    bot.ok("handover")
    bot.answered(other, text="可以")
    assert read_status(bot, action)["answer"] is None
    question = bot.answered(mine, text="照做")
    answer = read_status(bot, action)["answer"]
    assert (answer["question"], answer["text"]) == (question, "照做")
    bot.answered(other, text="不行")
    assert read_status(bot, action)["answer"] == answer


def test_an_answer_holds_only_for_the_files_it_was_about(bot):
    action, kind, path = "checklists", "checklist", "checklists/a.md"
    first = "# A\n\n- [ ] CHK001 One?\n"
    second = first + "- [ ] CHK002 Two?\n"
    bot.commit_source({f"specs/001-alpha/{path}": first}, push=True)
    bot.ok("handover")
    question = bot.answered(kind, text="照做")
    assert list(bot.events("question")[-1]["covers"]["files"]) == [f"specs/001-alpha/{path}"]
    assert read_status(bot, action)["answer"]["question"] == question
    bot.commit_source({"app.txt": "only code\n"}, push=True)
    bot.ok("sync")
    assert read_status(bot, action)["answer"]["question"] == question  # the same content on another commit

    bot.commit_source({f"specs/001-alpha/{path}": second}, push=True)
    bot.ok("handover")
    bot.ok("sync")
    assert read_status(bot, action)["answer"] is None
