"""supervise.py and git: the bot's clone of a project (data-model.md §2, research R2, R5, R14)."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from conftest import REPO_ROOT, TEST_COMMAND, Interrupted, git_commit_all, git_run, snapshot, write_tree


def remove_tree(root: Path) -> None:
    """rmtree; Windows refuses to delete the read-only object files of git."""
    for path in root.rglob("*"):
        if path.is_file():
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(root)


def touch(path: Path) -> None:
    """Give a file another mtime, so that a git command that may refresh the index would rewrite it."""
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns - 10_000_000_000))


def push_status(clone: Path) -> int:
    return subprocess.run(["git", "push", "origin", "HEAD"], cwd=clone, capture_output=True).returncode


def config_of(clone: Path, key: str) -> str | None:
    done = subprocess.run(["git", "config", "--local", "--get", key], cwd=clone, capture_output=True)
    return done.stdout.decode("utf-8").strip() if done.returncode == 0 else None


# --------------------------------------------------------- handover: the clone and its settings

def test_first_handover_clones_and_records(bot):
    name, email = "Local Maintainer Xq7", "local.maint.xq7@example.invalid"
    git_run(bot.source, "config", "user.name", name)
    git_run(bot.source, "config", "user.email", email)
    head = bot.git("rev-parse", "HEAD", cwd=bot.source)

    result = bot.run("handover")

    assert result.code == 0, result.out
    out = result.out
    assert (out["created"], out["recorded"]) == (True, True)
    assert out["commit"] == head
    assert out["specs"] == ["001-alpha"]
    assert out["source"] == str(bot.source)
    assert out["workspace"] == str(bot.workspace)
    assert out["project"] == bot.record_file().stem
    (event,) = bot.events()
    assert event["type"] == "handover"
    assert {key: event[key] for key in ("source", "workspace", "commit", "specs")} == {
        key: out[key] for key in ("source", "workspace", "commit", "specs")}

    assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
    assert config_of(bot.workspace, "agentsettings.source") == str(bot.source)
    assert config_of(bot.workspace, "user.name") == name
    assert config_of(bot.workspace, "user.email") == email
    for secret in (name, email):
        assert secret.encode() not in result.raw
        assert secret not in bot.record_file().read_text(encoding="utf-8")
    assert bot.git("rev-parse", "refs/agent-settings/source") == head
    assert push_status(bot.workspace) != 0


def test_identity_that_is_not_set_locally_is_not_written_to_the_clone(bot):
    for key in ("user.name", "user.email"):
        assert config_of(bot.source, key) is None

    bot.ok("handover")

    for key in ("user.name", "user.email"):
        assert config_of(bot.workspace, key) is None


def test_repeated_handover_keeps_one_clone(bot):
    first = bot.ok("handover")
    mark = bot.workspace / ".git" / "test-mark"
    mark.write_bytes(b"same clone")

    again = bot.ok("handover")
    assert (again["created"], again["recorded"]) == (False, False)
    assert again["commit"] == first["commit"]
    assert len(bot.events()) == 1

    commit = bot.commit_source({"app.txt": "more\n"})  # not pushed: the clone only gets it from the maintainer
    newer = bot.ok("handover")
    assert (newer["created"], newer["recorded"]) == (False, True)
    assert newer["commit"] == commit
    assert newer["workspace"] == first["workspace"]
    assert [e["commit"] for e in bot.events("handover")] == [first["commit"], commit]
    assert bot.git("rev-parse", "refs/agent-settings/source") == commit
    assert mark.read_bytes() == b"same clone"

    remove_tree(bot.workspace)
    remade = bot.ok("handover")
    assert remade["created"] is True
    assert config_of(bot.workspace, "agentsettings.source") == str(bot.source)
    assert bot.git("rev-parse", "refs/agent-settings/source") == commit
    assert push_status(bot.workspace) != 0


def test_folder_without_the_mark_is_a_workspace_conflict(bot):
    def plain_folder():
        write_tree(bot.workspace, {"mine.txt": "keep\n"})

    def other_repository():
        plain_folder()
        git_run(bot.workspace, "init", "--quiet", "--initial-branch=main")
        git_commit_all(bot.workspace, "mine")

    def clone_of_another_project():
        other_repository()
        git_run(bot.workspace, "config", "agentsettings.source", str(bot.tmp / "another"))

    for make in (plain_folder, other_repository, clone_of_another_project):
        make()
        before = snapshot(bot.workspace, with_mtime=True)

        result = bot.run("handover")

        assert (result.code, result.out.get("reason")) == (3, "workspace-conflict"), (make.__name__, result.out)
        assert snapshot(bot.workspace, with_mtime=True) == before, make.__name__
        assert not list(bot.records.glob("*.jsonl")), make.__name__
        remove_tree(bot.workspace)


def test_worktree_of_the_project_uses_the_same_clone(bot):
    side = bot.tmp / "side tree"
    git_run(bot.source, "worktree", "add", "--quiet", "-b", "side", str(side))
    write_tree(side, {"side.txt": "side\n"})
    git_commit_all(side, "on the side")
    side_head = bot.git("rev-parse", "HEAD", cwd=side)
    main_head = bot.git("rev-parse", "HEAD", cwd=bot.source)

    from_side = bot.ok("handover", project=side)
    assert from_side["created"] is True
    assert from_side["commit"] == side_head
    assert from_side["source"] == str(bot.source)
    assert from_side["workspace"] == str(bot.workspace)
    assert config_of(bot.workspace, "agentsettings.source") == str(bot.source)
    assert bot.git("rev-parse", "refs/agent-settings/source") == side_head
    assert not (bot.tmp / "side tree-bot").exists()

    from_main = bot.ok("handover")
    assert (from_main["created"], from_main["recorded"]) == (False, True)
    assert from_main["commit"] == main_head
    assert (from_main["project"], from_main["workspace"]) == (from_side["project"], from_side["workspace"])
    assert [e["commit"] for e in bot.events("handover")] == [side_head, main_head]  # one record for both

    bot.ok("stop", "--reason", "done", project=side)
    bot.refused("not-handed-over", "stop", "--reason", "done")


# --------------------------------------------------------- handover: preconditions

def test_project_without_origin_is_refused(bot):
    plain = bot.tmp / "plain"
    write_tree(plain, {"app.txt": "app\n"})
    result = bot.run("handover", project=plain)
    assert (result.code, result.out.get("reason")) == (3, "no-origin"), result.out
    assert not (bot.tmp / "plain-bot").exists()

    git_run(bot.source, "remote", "remove", "origin")
    result = bot.run("handover")
    assert (result.code, result.out.get("reason")) == (3, "no-origin"), result.out
    assert not bot.workspace.exists()
    assert not list(bot.records.glob("*.jsonl"))


def test_default_branch_other_than_main_is_refused(bot):
    git_run(bot.origin, "branch", "trunk", "main")
    git_run(bot.origin, "symbolic-ref", "HEAD", "refs/heads/trunk")

    result = bot.run("handover")

    assert (result.code, result.out.get("reason")) == (3, "default-branch"), result.out
    assert not bot.workspace.exists()
    assert not list(bot.records.glob("*.jsonl"))


# --------------------------------------------------------- the maintainer's folder

def test_maintainer_folder_is_not_changed(bot):
    write_tree(bot.source, {"app.txt": "uncommitted\n"})

    def unchanged(*args, reason: str | None = None):
        touch(bot.source / ".gitignore")  # tracked and unchanged, but stale in the index
        before = snapshot(bot.source, with_mtime=True)
        if reason:
            bot.refused(reason, *args)
        else:
            bot.ok(*args)
        assert snapshot(bot.source, with_mtime=True) == before, args

    unchanged("handover")
    unchanged("handover")
    unchanged("stop", "--reason", "done")
    unchanged("stop", "--reason", "done", reason="not-handed-over")
    unchanged("handover")


def test_uncommitted_document_to_bring_in_is_source_dirty(bot):
    documents = (
        ".specify/memory/constitution.md",  # changed
        "specs/001-alpha/spec.md",  # changed, unfinished spec
        "specs/002-new/spec.md",  # new and untracked
        "specs/001-alpha/plan-input.md",
        "specs/001-alpha/checklists/requirements.md",
    )
    for document in documents:
        path = bot.source / document
        original = path.read_bytes() if path.exists() else None
        write_tree(bot.source, {document: "uncommitted\n"})
        before = snapshot(bot.source, with_mtime=True)

        result = bot.run("handover")

        assert (result.code, result.out.get("reason")) == (1, "source-dirty"), (document, result.out)
        assert result.out["paths"] == [document]
        assert snapshot(bot.source, with_mtime=True) == before, document
        assert not list(bot.records.glob("*.jsonl")), document
        if original is None:
            path.unlink()
        else:
            path.write_bytes(original)

    bot.ok("handover")


def test_uncommitted_change_of_a_finished_spec_does_not_stop_handover(make_bot):
    bot = make_bot({"001-alpha": "done", "002-beta": "tasks"})
    write_tree(bot.source, {"specs/001-alpha/spec.md": "uncommitted\n"})
    before = snapshot(bot.source, with_mtime=True)

    out = bot.ok("handover")

    assert out["specs"] == ["002-beta"]
    assert snapshot(bot.source, with_mtime=True) == before


# --------------------------------------------------------- handover: the specs

def test_specs_are_the_unfinished_ones_of_the_maintainer_and_origin(make_bot):
    bot = make_bot({"001-alpha": "done", "002-beta": "tasks", "004-delta": "tasks", "005-epsilon": "spec"})
    other = bot.tmp / "other"
    git_run(bot.tmp, "clone", "--quiet", str(bot.origin), str(other))
    # origin only: a new spec, and 004 finished there
    write_tree(other, {**bot.spec_files("003-gamma", "tasks"), **bot.spec_files("004-delta", "done")})
    git_commit_all(other, "on origin")
    git_run(other, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    # the maintainer only: a new spec, and 002 finished there
    bot.commit_source({**bot.spec_files("006-zeta", "spec"), **bot.spec_files("002-beta", "done")})

    out = bot.ok("handover")

    assert out["specs"] == ["003-gamma", "005-epsilon", "006-zeta"]
    assert bot.events("handover")[0]["specs"] == out["specs"]


# --------------------------------------------------------- stop

def test_stop_ends_supervision_until_the_next_handover(bot):
    result = bot.run("stop", "--reason", "nothing yet")
    assert (result.code, result.out.get("reason")) == (3, "not-handed-over"), result.out

    bot.ok("handover")
    stopped = bot.ok("stop", "--reason", "enough")
    assert stopped["open_pr"] is None
    assert (stopped["event"]["type"], stopped["event"]["reason"]) == ("stop", "enough")
    assert bot.events()[-1] == stopped["event"]

    for args in (("stop", "--reason", "again"), ("wait", "--until", "2020-09-13T13:00:00Z", "--reason", "CI")):
        result = bot.run(*args)
        assert (result.code, result.out.get("reason")) == (3, "not-handed-over"), (args, result.out)
    assert [e["type"] for e in bot.events()] == ["handover", "stop"]

    again = bot.ok("handover")
    assert (again["created"], again["recorded"]) == (False, True)
    events = bot.events()
    assert [e["type"] for e in events] == ["handover", "stop", "handover"]
    assert [e["id"] for e in events] == sorted({e["id"] for e in events})
    bot.ok("stop", "--reason", "supervised again")


# --------------------------------------------------------- helpers for docs, sync, deliver and merge

CONSTITUTION = ".specify/memory/constitution.md"


def push_other(bot, files: dict[str, str | bytes], branch: str = "main") -> str:
    """Somebody else pushes a commit with these files to a branch of origin (made from main when it is new)."""
    other = bot.tmp / "other"
    if not other.exists():
        git_run(bot.tmp, "clone", "--quiet", str(bot.origin), str(other))
    git_run(other, "fetch", "--quiet", "--prune", "origin")
    start = f"origin/{branch}" if bot.github.tip(branch) else "origin/main"
    git_run(other, "switch", "--quiet", "--detach", start)
    write_tree(other, files)
    git_commit_all(other, "somebody else")
    git_run(other, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
    return bot.git("rev-parse", "HEAD", cwd=other)


def documents(bot) -> dict[str, str | bytes]:
    """Documents of a maintainer who wrote a second spec; one has CRLF and one is not UTF-8."""
    template = (bot.source / ".specify" / "templates" / "spec-template.md").read_bytes()
    return {
        ".claude/skills/speckit-plan/SKILL.md": "---\nname: speckit-plan\n---\nchanged\n",
        CONSTITUTION: "# Constitution\n\nChanged by the maintainer.\n",
        ".specify/templates/spec-template.md": template + b"\nchanged\n",
        "specs/002-new/checklists/requirements.md": b"- [x] not UTF-8: \xff\xfe\n",
        "specs/002-new/plan-input.md": b"# Plan input\r\n\r\n- one\r\n",
        "specs/002-new/spec.md": "# Feature Specification: 002-new 功能\n\n- **FR-001**: requirement\n",
    }


def tree_of(bot, revision: str, paths) -> str:
    return bot.git("ls-tree", "-r", revision, "--", *sorted(paths))


def local_branch(bot, name: str) -> str:
    return bot.git("for-each-ref", "--format=%(objectname)", f"refs/heads/{name}")


def fields(event: dict, *names: str) -> dict:
    return {name: event[name] for name in names}


def assert_cleaned_up(bot, spec: str) -> None:
    """The state after a merge: the branch is gone on both sides and the clone is clean on the newest main."""
    assert bot.github.tip(spec) is None
    assert local_branch(bot, spec) == ""
    assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
    assert bot.git("rev-parse", "HEAD") == bot.github.tip("main") == bot.git("rev-parse", "refs/remotes/origin/main")
    assert bot.git("status", "--porcelain") == ""
    assert (bot.workspace / "src" / f"{spec}.txt").is_file()


# --------------------------------------------------------- docs

def test_docs_branch_holds_exactly_the_documents(make_bot):
    bot = make_bot({"001-alpha": "done"})
    wanted = documents(bot)
    commit = bot.commit_source({  # not pushed
        **wanted,
        "src/new.txt": "code\n",
        "specs/002-new/plan.md": "# Implementation Plan: 002-new\n",
        "specs/001-alpha/spec.md": "# Feature Specification: finished, changed\n",
    })
    bot.ok("handover")
    main = bot.github.tip("main")

    out = bot.ok("docs")

    branch = f"docs/sdd-{commit[:8]}"
    assert (out["needed"], out["branch"], out["files"]) == (True, branch, sorted(wanted))
    assert bot.git("symbolic-ref", "--short", "HEAD") == branch
    assert bot.git("status", "--porcelain", "--untracked-files=all") == ""
    assert bot.git("rev-parse", "HEAD^") == main
    assert sorted(bot.git("diff", "--name-only", "--no-renames", main, "HEAD").split("\n")) == sorted(wanted)
    assert tree_of(bot, "HEAD", wanted) == tree_of(bot, commit, wanted)
    tip = bot.git("rev-parse", "HEAD")

    again = bot.ok("docs")

    assert (again["needed"], again["branch"], again["files"]) == (True, branch, sorted(wanted))
    assert bot.git("rev-parse", "HEAD") == tip
    assert bot.git("status", "--porcelain", "--untracked-files=all") == ""


def test_docs_nothing_to_bring_in_and_conflicts(bot):
    def nothing_needed():
        out = bot.ok("docs")
        assert (out["needed"], out["branch"], out["files"]) == (False, None, [])
        assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
        assert bot.git("for-each-ref", "refs/heads/docs/") == ""

    def conflict():
        bot.refused("docs-conflict", "docs")
        assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
        assert bot.git("for-each-ref", "refs/heads/docs/") == ""
        assert bot.git("status", "--porcelain") == ""

    bot.ok("handover")
    nothing_needed()
    bot.commit_source({"app.txt": "only code\n"})
    bot.ok("handover")
    nothing_needed()
    bot.commit_source({"specs/002-new/spec.md": "# Feature Specification: pushed\n"}, push=True)
    bot.ok("handover")
    nothing_needed()

    mine = "# Constitution\n\nThe maintainer's version.\n"
    bot.commit_source({CONSTITUTION: mine})
    push_other(bot, {CONSTITUTION: "# Constitution\n\nAnother version.\n"})
    bot.ok("handover")
    conflict()

    push_other(bot, {CONSTITUTION: mine})  # main now holds the same content
    nothing_needed()

    git_run(bot.source, "rm", "--quiet", ".claude/skills/speckit-tasks/SKILL.md")
    git_commit_all(bot.source, "remove a document")
    bot.ok("handover")
    conflict()


def test_docs_pull_request_brings_the_documents_to_main(bot):
    wanted = documents(bot)
    commit = bot.commit_source(wanted)
    bot.ok("handover")
    branch = bot.ok("docs")["branch"]
    head = bot.git("rev-parse", "HEAD")

    out = bot.ok("deliver", "--docs")

    assert (out["created"], out["branch"], out["head"]) == (True, branch, head)
    pr = bot.github.prs[out["pr"]]
    assert (pr["baseRefName"], pr["headRefName"]) == ("main", branch)
    for path in wanted:
        assert path in pr["body"], path
    (event,) = bot.events("delivery")
    assert fields(event, "branch", "spec", "pr", "head") == {"branch": branch, "spec": None, "pr": out["pr"],
                                                           "head": head}
    assert set(bot.conditions("docs")) == {"ci", "platforms", "pull-request", "secrets", "content", "questions"}

    bot.github.check(out["pr"])
    bot.judge_all("docs")
    assert set(bot.conditions("docs").values()) == {"pass"}
    merged = bot.ok("merge", "--docs")

    assert (merged["merged"], merged["pr"], merged["head"]) == (True, out["pr"], head)
    assert merged["main"] == bot.github.tip("main") == bot.git("rev-parse", "HEAD")
    assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
    assert bot.github.tip(branch) is None and local_branch(bot, branch) == ""
    assert tree_of(bot, "HEAD", wanted) == tree_of(bot, commit, wanted)
    assert bot.ok("docs")["needed"] is False


def deliver_docs(bot) -> int:
    """Bring the documents into a pull request that may be merged; its number."""
    bot.ok("docs")
    number = bot.ok("deliver", "--docs")["pr"]
    bot.github.check(number)
    bot.judge_all("docs")
    return number


def entries(bot, commit: str, paths) -> dict[str, list[str]]:
    """{path: [mode, object]} of these files at a commit."""
    return {path: bot.git("ls-tree", commit, "--", path).split()[0:3:2] for path in paths}


@pytest.mark.parametrize("method", ["MERGE", "SQUASH", "REBASE"])
def test_the_records_tell_what_the_documents_brought_and_where_main_got_it(bot, method):
    bot.github.method = method
    wanted = documents(bot)
    commit = bot.commit_source(wanted)
    bot.ok("handover")
    bot.ok("docs")
    bot.interrupt("create", after=True)
    with pytest.raises(Interrupted):
        bot.run("deliver", "--docs")
    number = deliver_docs(bot)
    (event,) = bot.events("delivery")
    assert event["files"] == entries(bot, commit, wanted)
    bot.interrupt("--force-with-lease", after=True)
    with pytest.raises(Interrupted):
        bot.run("merge", "--docs")
    bot.ok("merge", "--docs")

    spec = bot.deliver_ready()
    assert bot.events("delivery")[-1]["files"] is None
    bot.interrupt("switch")
    with pytest.raises(Interrupted):
        bot.run("merge", "--spec", "001-alpha")
    bot.ok("merge", "--spec", "001-alpha")
    assert [e["unapplied"] for e in bot.events("merge")] == [[], []]
    assert [e["commit"] for e in bot.events("merge")] == [
        bot.github.prs[n]["mergeCommit"]["oid"] for n in (number, spec)]


def register_every_step(bot) -> None:
    """From now on every step that starts is also registered with dispatch, as the supervisor does."""
    start = bot.start

    def registered(spec: str, phase: str = "implement") -> int:
        step = start(spec, phase)
        bot.ok("dispatch", "--step", str(step), "--session", f"s{step}", "--model", "sonnet", "--reason", "Work.")
        return step

    bot.start = registered


@pytest.mark.parametrize("on_main", [False, True], ids=["new", "changed"])
def test_documents_handed_over_during_a_spec_come_in_after_it(make_bot, on_main):
    bot = make_bot({"001-alpha": "tasks", **({"002-new": "tasks"} if on_main else {})})
    register_every_step(bot)
    bot.ok("handover")
    bot.drive("abandon", "--id", str(bot.start("001-alpha")))
    path = "specs/002-new/spec.md"
    commit = bot.commit_source({path: "# Feature Specification: 002-new 功能\n\n- **FR-001**: the newest\n"})
    assert bot.ok("handover")["recorded"] is True
    assert bot.ok("status")["action"] == "start"  # first the spec that is under way

    bot.complete("001-alpha")
    bot.github.check(bot.ok("deliver", "--spec", "001-alpha")["pr"])
    bot.judge_all("001-alpha")
    bot.ok("merge", "--spec", "001-alpha")

    assert bot.ok("status")["action"] == "docs"
    out = bot.ok("docs")
    assert (out["needed"], out["files"]) == (True, [path])
    bot.github.check(bot.ok("deliver", "--docs")["pr"])
    bot.judge_all("docs")
    bot.ok("merge", "--docs")
    assert tree_of(bot, "HEAD", [path]) == tree_of(bot, commit, [path])
    status = bot.ok("status")
    assert (status["action"], status["sdd_drive"]["next"]["spec"]) == ("start", "002-new")


def test_documents_that_are_settled_are_no_conflict_later(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    register_every_step(bot)
    first, second = "specs/001-alpha/spec.md", "specs/002-beta/spec.md"

    def nothing_needed():
        assert bot.ok("docs") == {"needed": False, "branch": None, "files": []}

    bot.commit_source({second: "# Feature Specification: handed over\n"})
    bot.ok("handover")
    bot.ok("docs")
    bot.github.check(bot.ok("deliver", "--docs")["pr"])
    bot.judge_all("docs")
    bot.ok("merge", "--docs")
    push_other(bot, {second: "# Feature Specification: changed after the merge\n"})
    nothing_needed()

    # Handed over again, with a change of the spec that is under way: main has had the other one already.
    bot.ok("sync")
    bot.drive("abandon", "--id", str(bot.start("001-alpha")))
    bot.commit_source({first: "# Feature Specification: changed during the work\n"})
    bot.ok("handover")
    bot.complete("001-alpha")
    push_other(bot, {first: "# Feature Specification: changed on main\n"})
    nothing_needed()


def hand_over_documents(bot, files: dict[str, str | bytes]) -> str:
    """The maintainer commits these documents and hands over; the commit."""
    commit = bot.commit_source(files)
    assert bot.ok("handover")["recorded"] is True
    return commit


def bring_in(bot, commit: str, paths: list[str]) -> None:
    """status asks for exactly these documents; afterwards main has them as the maintainer committed them."""
    if bot.ok("status")["action"] == "sync":
        bot.ok("sync")
    assert bot.ok("status")["action"] == "docs"
    assert bot.ok("docs")["files"] == sorted(paths)
    deliver_docs(bot)
    bot.ok("merge", "--docs")
    assert tree_of(bot, "origin/main", paths) == tree_of(bot, commit, paths)
    assert bot.ok("docs")["needed"] is False


ALPHA, NEW = "specs/001-alpha/spec.md", "specs/002-new/spec.md"


@pytest.mark.parametrize("files", [
    {NEW: "# Feature Specification: 002-new\n"}, {ALPHA: "# Feature Specification: the newest\n"},
], ids=["new", "changed"])
def test_a_merge_of_documents_covers_only_what_it_brought(bot, files):
    """Handed over again after GitHub merged the pull request and before the bot recorded it."""
    hand_over_documents(bot, {ALPHA: "# Feature Specification: first\n"})
    bot.github.merge(deliver_docs(bot), "squash")
    commit = hand_over_documents(bot, files)
    bot.ok("merge", "--docs")
    assert bot.events("merge")[-1]["id"] > bot.events("handover")[-1]["id"]
    bring_in(bot, commit, list(files))


def test_documents_can_change_again_after_they_were_merged(bot):
    original = (bot.source / ALPHA).read_bytes()
    for content in ("# Feature Specification: one\n", "# Feature Specification: two\r\n", original):
        bring_in(bot, hand_over_documents(bot, {ALPHA: content}), [ALPHA])

    push_other(bot, {ALPHA: "# Feature Specification: changed on main\n"})
    bot.ok("sync")
    assert bot.ok("docs")["needed"] is False  # only main changed it
    hand_over_documents(bot, {"app.txt": "no document\n"})
    assert bot.ok("docs")["needed"] is False

    hand_over_documents(bot, {ALPHA: "# Feature Specification: and by the maintainer\n"})
    assert bot.ok("status")["action"] == "docs"
    assert bot.refused("docs-conflict", "docs")["paths"] == [ALPHA]


def test_documents_can_change_after_the_maintainer_took_over_main(bot):
    bring_in(bot, hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"}), [ALPHA])
    push_other(bot, {ALPHA: "# Feature Specification: changed on main\n"})
    git_run(bot.source, "fetch", "--quiet", "origin")
    git_run(bot.source, "merge", "--quiet", "--no-edit", "-X", "theirs", "origin/main")
    assert (bot.source / ALPHA).read_bytes() == b"# Feature Specification: changed on main\n"
    bring_in(bot, hand_over_documents(bot, {ALPHA: "# Feature Specification: two\n"}), [ALPHA])


def reopen(bot, spec: str = "001-alpha") -> None:
    """Somebody adds an open task to a finished spec on main."""
    tasks = bot.git("show", f"origin/main:specs/{spec}/tasks.md")
    push_other(bot, {f"specs/{spec}/tasks.md": f"{tasks}\n- [ ] T009 Once more\n"})


def test_documents_of_a_merged_spec_that_was_reopened_come_in(bot):
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    commit = hand_over_documents(bot, {ALPHA: "# Feature Specification: the next version\n"})
    assert bot.ok("docs")["needed"] is False  # finished: nobody would implement it
    reopen(bot)
    assert bot.ok("handover")["specs"] == ["001-alpha"]
    bring_in(bot, commit, [ALPHA])


def test_a_spec_that_was_withdrawn_is_not_implemented(bot):
    folder = "specs/002-new"
    bring_in(bot, hand_over_documents(bot, {NEW: "# Feature Specification: 002-new\n"}), [NEW])
    bot.complete("001-alpha")
    bot.github.check(bot.ok("deliver", "--spec", "001-alpha")["pr"])
    bot.judge_all("001-alpha")
    bot.ok("merge", "--spec", "001-alpha")

    git_run(bot.source, "rm", "-r", "--quiet", folder)
    git_commit_all(bot.source, "withdraw it")
    assert bot.ok("handover")["specs"] == ["002-new"]  # main still has it
    assert bot.ok("status")["action"] == "docs"
    assert bot.refused("docs-conflict", "docs")["paths"] == [NEW]
    assert local_branch(bot, "002-new") == ""
    written = len(bot.events())
    assert bot.ok("handover")["recorded"] is False and len(bot.events()) == written

    push_other(bot, {"other.txt": "other\n"})
    git_run(bot.tmp / "other", "rm", "-r", "--quiet", folder)
    git_commit_all(bot.tmp / "other", "withdraw it on main")
    git_run(bot.tmp / "other", "push", "--quiet", "origin", "HEAD:refs/heads/main")
    again = bot.ok("handover")
    assert (again["recorded"], again["specs"]) == (True, [])
    assert bot.ok("handover")["recorded"] is False
    bot.ok("sync")
    assert bot.ok("status")["action"] == "final-report"
    bot.ok("report", "--final", "--sent")


def test_the_same_commit_keeps_the_finished_specs_in_the_handover(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    push_other(bot, bot.spec_files("003-gamma", "tasks"))
    again = bot.ok("handover")
    assert (again["recorded"], again["specs"]) == (True, ["001-alpha", "002-beta", "003-gamma"])
    assert bot.ok("handover")["recorded"] is False


def test_a_repeated_merge_of_the_documents_sees_the_new_ones(bot):
    commit = hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"})
    bring_in(bot, commit, [ALPHA])
    earlier = bot.ok("merge", "--docs")
    assert earlier["pr"] == 1
    hand_over_documents(bot, {ALPHA: "# Feature Specification: two\n"})
    bot.refused("not-ready", "merge", "--docs")
    push_other(bot, {ALPHA: "# Feature Specification: three\n"})
    bot.ok("sync")
    bot.refused("not-ready", "merge", "--docs")  # also when they are in conflict


def test_documents_with_a_secret_are_delivered_from_a_new_branch_after_they_were_corrected(bot):
    token = "ghp_" + "Zq8FakeSame" * 2
    hand_over_documents(bot, {ALPHA: f"# Feature Specification: one\n\n{token}\n"})
    left = bot.ok("docs")["branch"]
    bot.refused("secret", "deliver", "--docs")
    tip = bot.git("rev-parse", "HEAD")

    commit = hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"})
    assert bot.ok("status")["action"] == "docs"
    branch = bot.ok("docs")["branch"]
    assert branch != left and local_branch(bot, left) == tip  # nothing is thrown away
    bot.ok("deliver", "--docs")
    assert bot.github.tip(left) is None
    assert token not in git_run(bot.origin, "log", "-p", branch)
    assert tree_of(bot, branch, [ALPHA]) == tree_of(bot, commit, [ALPHA])


def test_documents_that_were_withdrawn_before_the_delivery_hold_up_nothing(bot):
    original = (bot.source / ALPHA).read_bytes()
    hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"})
    bot.ok("docs")
    hand_over_documents(bot, {ALPHA: original})
    assert bot.ok("docs")["needed"] is False
    assert bot.ok("status")["action"] == "sync"
    assert bot.ok("sync")["branch"] == "main"
    assert bot.ok("status")["action"] == "start"


@pytest.mark.parametrize("merged", ["# Feature Specification: both\n", "# Feature Specification: one\n"],
                         ids=["both", "mine"])
def test_documents_the_maintainer_merged_with_main_continue_in_the_same_pull_request(bot, merged):
    hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"})
    number = deliver_docs(bot)
    delivered = bot.git("rev-parse", "HEAD")
    token = "ghp_" + "Zq8FakeSame" * 2  # on main, so the delivery does not add it
    push_other(bot, {ALPHA: "# Feature Specification: theirs\n", "theirs.txt": f"{token}\n"})
    git_run(bot.source, "fetch", "--quiet", "origin")
    git_run(bot.source, "merge", "--quiet", "--no-edit", "-X", "ours", "origin/main")
    hand_over_documents(bot, {ALPHA: merged, "app.txt": "the maintainer's\n"})
    bot.git("fetch", "--quiet", "origin")
    assert bot.ok("status")["action"] == "docs"
    bot.ok("docs")

    main = bot.github.tip("main")
    assert bot.git("rev-list", "--parents", "-1", "HEAD").split()[1:] == [delivered, main]
    assert bot.git("diff", "--name-only", main, "HEAD") == ALPHA
    tip = bot.git("rev-parse", "HEAD")
    bot.ok("docs")
    assert bot.git("rev-parse", "HEAD") == tip
    out = bot.ok("deliver", "--docs")
    assert (out["pr"], out["created"], out["head"]) == (number, False, tip)
    assert not [args for args, _ in bot.calls if args[:2] == ["git", "push"] and any("force" in a or a[0] == "+" for a in args)]
    bot.judge_all("docs")
    assert bot.conditions("docs")["secrets"] == "pass"
    bot.ok("merge", "--docs")
    assert bot.git("show", f"main:{ALPHA}") == merged.strip()


def test_a_branch_of_a_spec_with_commits_is_not_left(bot):
    bot.ok("handover")
    bot.drive("abandon", "--id", str(bot.start("001-alpha")))
    write_tree(bot.workspace, {"src/half.txt": "half\n"})
    git_commit_all(bot.workspace, "half done")
    hand_over_documents(bot, {CONSTITUTION: "# Constitution\n\nNew.\n"})
    for command in ("docs", "sync"):
        bot.refused("busy", command)
    assert bot.git("symbolic-ref", "--short", "HEAD") == "001-alpha"


ONE, TWO = "# Feature Specification: one\n", "# Feature Specification: two\n"


def put_aside_refs(bot) -> dict[str, str]:
    """{ref: commit} of the work that was given up."""
    lines = bot.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/agent-settings/put-aside/").splitlines()
    return dict(line.split(" ") for line in lines)


def rejected_documents(bot) -> tuple[str, str]:
    """A pull request of the documents that the maintainer closed; its branch and commit."""
    hand_over_documents(bot, {ALPHA: ONE})
    deliver_docs(bot)
    bot.github.prs[1]["state"] = "CLOSED"
    return bot.git("branch", "--show-current"), bot.git("rev-parse", "HEAD")


def test_documents_that_were_all_withdrawn_hold_up_nothing_after_their_pull_request_was_closed(bot):
    original = (bot.source / ALPHA).read_bytes()
    hand_over_documents(bot, {ALPHA: ONE})
    deliver_docs(bot)
    branch, head = bot.git("branch", "--show-current"), bot.git("rev-parse", "HEAD")
    hand_over_documents(bot, {ALPHA: original})
    assert bot.ok("status")["action"] == "pr" and bot.conditions("docs")["content"] == "fail"
    assert bot.ok("docs")["needed"] is False and bot.github.prs[1]["state"] == "OPEN"  # the bot does not close it

    bot.github.prs[1]["state"] = "CLOSED"
    assert bot.ok("status")["action"] == "docs"
    assert bot.ok("docs") == {"needed": False, "branch": None, "files": []}
    (event,) = bot.events("closed")
    assert fields(event, "pr", "branch", "spec", "head") == {"pr": 1, "branch": branch, "spec": None, "head": head}
    assert put_aside_refs(bot) == {f"refs/agent-settings/put-aside/{branch}/{head[:8]}": head}
    assert bot.github.tip(branch) is None and local_branch(bot, branch) == ""
    assert bot.ok("status")["action"] == "start"
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    assert bot.ok("status")["action"] == "final-report"
    text = bot.ok("report", "--final")["text"]
    assert "#1 `文件`：已關閉" in text and "#2 `001-alpha`：已合併" in text


def test_other_documents_get_a_new_pull_request_after_the_first_was_closed(bot):
    rejected_documents(bot)
    for _ in range(2):  # the same again is what the maintainer did not want
        assert bot.ok("status")["action"] == "pr"
        bot.refused("pr-closed", "docs")
        bot.refused("pr-closed", "deliver", "--docs")
        hand_over_documents(bot, {"app.txt": "only code\n"})
    assert not bot.events("closed")

    commit = hand_over_documents(bot, {ALPHA: TWO})
    bring_in(bot, commit, [ALPHA])
    assert [pr["state"] for pr in bot.github.prs.values()] == ["CLOSED", "MERGED"]


def test_a_closed_pull_request_does_not_count_for_a_new_branch_of_the_same_name(bot):
    """Main took one of the two documents, so that the same commit needs another pull request."""
    hand_over_documents(bot, {ALPHA: ONE, CONSTITUTION: "# Constitution\n\nNew.\n"})
    branch = bot.ok("docs")["branch"]
    bot.ok("deliver", "--docs")
    bot.github.prs[1]["state"] = "CLOSED"
    push_other(bot, {ALPHA: ONE})
    out = bot.ok("docs")
    assert (out["branch"], out["files"]) == (branch, [CONSTITUTION])
    assert bot.ok("deliver", "--docs")["pr"] == 2


def test_a_branch_with_commits_of_somebody_else_is_kept_when_documents_are_given_up(bot):
    branch, head = rejected_documents(bot)
    moved = push_other(bot, {"theirs.txt": "theirs\n"}, branch=branch)
    hand_over_documents(bot, {ALPHA: TWO})
    bot.refused("remote-changed", "docs")
    assert bot.github.tip(branch) == moved and local_branch(bot, branch) == head and not bot.events("closed")


# As for the merge: no word of an interruption in the names, because the temporary folder is named after them.
@pytest.mark.parametrize("words", [("--force-with-lease",), ("git", "switch", "main"), ("--stdin",)], ids=["a", "b", "c"])
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("again", [False, True], ids=["repeated", "handed-over"])
def test_interrupted_giving_up_of_documents_is_taken_up_again(bot, words, after, again):
    branch, head = rejected_documents(bot)
    commit = hand_over_documents(bot, {ALPHA: TWO})
    bot._interrupt = (lambda args: args[:1] == ["git"] and all(word in " ".join(args) for word in words)
                      and "update-index" not in args, after)
    with pytest.raises(Interrupted):
        bot.run("docs")
    if again:
        commit = hand_over_documents(bot, {ALPHA: "# Feature Specification: three\n"})
    bring_in(bot, commit, [ALPHA])
    (event,) = bot.events("closed")
    assert fields(event, "pr", "branch", "spec", "head") == {"pr": 1, "branch": branch, "spec": None, "head": head}
    assert list(put_aside_refs(bot).values()) == [head]


LINES = [f"line {number}\n" for number in range(1, 21)]


def finish_on_main(bot, spec: str = "001-alpha") -> None:
    push_other(bot, bot.spec_files(spec, "done"))


def take_back_on_main(bot) -> None:
    """Main gets the same documents, and then gives them up again."""
    original = bot.git("show", f"origin/main:{ALPHA}")
    push_other(bot, {ALPHA: "".join(["first\n", *LINES])})
    push_other(bot, {ALPHA: original + "\n"})


@pytest.mark.parametrize("change_of_main", [
    lambda bot: push_other(bot, {ALPHA: "".join([*LINES, "last\n"])}),  # git itself could merge this
    finish_on_main, take_back_on_main,
], ids=["another-line", "finished", "taken-back"])
def test_documents_that_main_no_longer_needs_are_not_merged(bot, change_of_main):
    bot.commit_source({ALPHA: "".join(LINES)}, push=True)
    hand_over_documents(bot, {ALPHA: "".join(["first\n", *LINES])})
    deliver_docs(bot)
    assert bot.conditions("docs")["content"] == "pass"
    change_of_main(bot)
    refused = bot.refused("gate", "merge", "--docs")
    (content,) = [c for c in refused["conditions"] if c["name"] == "content"]
    assert content["result"] == "fail" and ALPHA in content["detail"]
    assert bot.github.merges == 0 and bot.ok("status")["action"] == "pr"


@pytest.mark.parametrize("files", [
    {ALPHA: "# Feature Specification: one\n"}, {"app.txt": "only code\n"},
], ids=["the-same", "another-file"])
def test_documents_are_merged_although_main_moved(bot, files):
    hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n", CONSTITUTION: "# Constitution\n\nNew.\n"})
    deliver_docs(bot)
    push_other(bot, files)
    bot.ok("merge", "--docs")
    assert bot.ok("docs")["needed"] is False


def test_a_change_of_main_that_the_maintainer_gave_up_is_not_merged_back(bot):
    """GitHub would merge both changes of the file, although the maintainer left the one of main out."""
    bot.commit_source({ALPHA: "".join(LINES)}, push=True)
    hand_over_documents(bot, {ALPHA: "".join(["first\n", *LINES])})
    number = deliver_docs(bot)
    push_other(bot, {ALPHA: "".join([*LINES, "last\n"])})
    git_run(bot.source, "fetch", "--quiet", "origin")
    git_run(bot.source, "merge", "--quiet", "--no-commit", "--no-ff", "origin/main")
    commit = hand_over_documents(bot, {ALPHA: "".join(["first\n", *LINES])})
    assert bot.ok("status")["action"] == "docs"

    assert bot.conditions("docs")["content"] == "fail"
    refused = bot.refused("gate", "merge", "--docs")
    (content,) = [c for c in refused["conditions"] if c["name"] == "content"]
    assert content["result"] == "fail" and ALPHA in content["detail"]
    assert bot.github.merges == 0

    assert bot.ok("status")["action"] == "docs"
    bot.ok("docs")
    assert bot.ok("deliver", "--docs")["pr"] == number
    bot.github.check(number)
    bot.judge_all("docs")
    bot.ok("merge", "--docs")
    assert tree_of(bot, "origin/main", [ALPHA]) == tree_of(bot, commit, [ALPHA])


# --------------------------------------------------------- sync

def test_sync_follows_origin_only_when_nothing_would_be_lost(bot):
    bot.ok("handover")

    def synced():
        tip = bot.github.tip("main")
        out = bot.ok("sync")
        assert (out["branch"], out["head"]) == ("main", tip)
        assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
        assert bot.git("rev-parse", "HEAD") == tip

    def refused(reason: str):
        before = (bot.git("symbolic-ref", "--short", "HEAD"), bot.git("rev-parse", "HEAD"))
        bot.refused(reason, "sync")
        assert (bot.git("symbolic-ref", "--short", "HEAD"), bot.git("rev-parse", "HEAD")) == before

    push_other(bot, {"moved.txt": "one\n"})
    synced()

    write_tree(bot.workspace, {"app.txt": "uncommitted\n"})
    refused("busy")
    assert (bot.workspace / "app.txt").read_bytes() == b"uncommitted\n"
    write_tree(bot.workspace, {"app.txt": "app\n"})

    step = bot.start("001-alpha")
    refused("busy")
    bot.drive("abandon", "--id", str(step))

    write_tree(bot.workspace, {"src/half.txt": "half\n"})
    git_commit_all(bot.workspace, "half done")
    push_other(bot, {"moved.txt": "two\n"})
    refused("busy")
    bot.git("switch", "--quiet", "main")
    synced()

    write_tree(bot.workspace, {"own.txt": "own\n"})
    git_commit_all(bot.workspace, "own commit on main")
    refused("diverged")
    bot.git("reset", "--quiet", "--hard", "origin/main")

    bot.commit_source({CONSTITUTION: "# Constitution\n\nNew.\n"})
    bot.ok("handover")
    bot.ok("docs")
    bot.ok("deliver", "--docs")
    refused("pr-open")


# --------------------------------------------------------- deliver

def test_deliver_is_the_only_way_to_origin(bot):
    bot.ok("handover")
    bot.refused("not-ready", "deliver", "--spec", "001-alpha")  # not done
    head = bot.complete("001-alpha")

    bot.git("switch", "--quiet", "main")
    bot.refused("not-ready", "deliver", "--spec", "001-alpha")  # another branch is checked out
    bot.git("switch", "--quiet", "001-alpha")
    write_tree(bot.workspace, {"app.txt": "uncommitted\n"})
    bot.refused("busy", "deliver", "--spec", "001-alpha")
    write_tree(bot.workspace, {"app.txt": "app\n"})

    assert push_status(bot.workspace) != 0
    assert bot.github.tip("001-alpha") is None
    assert not bot.github.prs

    out = bot.ok("deliver", "--spec", "001-alpha")

    pr = bot.github.prs[out["pr"]]
    assert (out["created"], out["branch"], out["head"], out["url"]) == (True, "001-alpha", head, pr["url"])
    assert bot.github.tip("001-alpha") == head
    assert bot.git("rev-parse", "refs/remotes/origin/001-alpha") == head
    assert (pr["baseRefName"], pr["headRefName"]) == ("main", "001-alpha")
    (event,) = bot.events("delivery")
    assert fields(event, "branch", "spec", "pr", "head") == {"branch": "001-alpha", "spec": "001-alpha",
                                                           "pr": out["pr"], "head": head}

    assert pr["title"] == "001-alpha 功能"  # the heading of spec.md without "Feature Specification: "
    assert "specs/001-alpha/spec.md" in pr["body"]
    assert TEST_COMMAND in pr["body"]
    assert any(word in pr["body"] for word in ("通過", "pass"))  # the result of the test
    for folder in (bot.tmp, Path.home()):  # the project, the clone and HOME are all under these
        for form in (str(folder), folder.as_posix()):
            assert form not in pr["title"] + pr["body"]

    again = bot.ok("deliver", "--spec", "001-alpha")

    assert (again["created"], again["pr"], again["head"]) == (False, out["pr"], head)
    assert len(bot.github.prs) == 1
    assert len(bot.events("delivery")) == 1


def test_deliver_refuses_what_it_did_not_deliver(bot):
    bot.ok("handover")
    bot.complete("001-alpha")

    def refused(reason: str):
        remote = bot.github.tip("001-alpha")
        prs, events = len(bot.github.prs), len(bot.events("delivery"))
        bot.refused(reason, "deliver", "--spec", "001-alpha")
        assert bot.github.tip("001-alpha") == remote
        assert (len(bot.github.prs), len(bot.events("delivery"))) == (prs, events)

    push_other(bot, {"theirs.txt": "theirs\n"}, branch="001-alpha")  # before the first delivery
    refused("remote-changed")
    git_run(bot.origin, "update-ref", "-d", "refs/heads/001-alpha")
    delivered = bot.ok("deliver", "--spec", "001-alpha")

    push_other(bot, {"theirs.txt": "theirs\n"}, branch="001-alpha")  # after it
    refused("remote-changed")
    git_run(bot.origin, "update-ref", "refs/heads/001-alpha", delivered["head"])

    bot.git("commit", "--quiet", "--amend", "-m", "rewritten")
    refused("diverged")
    bot.git("reset", "--quiet", "--hard", delivered["head"])

    bot.github.prs[delivered["pr"]]["state"] = "CLOSED"
    write_tree(bot.workspace, {"src/later.txt": "later\n"})
    git_commit_all(bot.workspace, "later")
    refused("pr-closed")


def test_deliver_waits_for_the_other_pull_request(bot):
    bot.commit_source({CONSTITUTION: "# Constitution\n\nNew.\n"})
    bot.ok("handover")
    bot.ok("docs")
    bot.ok("deliver", "--docs")
    bot.git("switch", "--quiet", "main")
    bot.complete("001-alpha")

    bot.refused("pr-open", "deliver", "--spec", "001-alpha")

    assert bot.github.tip("001-alpha") is None
    assert len(bot.github.prs) == 1
    assert len(bot.events("delivery")) == 1


# The names of the interrupted tests and their parameters must not hold a word that Bot.interrupt looks for: the
# temporary folder is named after them and is an argument of some commands.
@pytest.mark.parametrize("word", ["push", "create"])
def test_interrupted_delivery_is_taken_up_again(bot, word):
    bot.ok("handover")
    head = bot.complete("001-alpha")
    bot.interrupt(word, after=True)
    with pytest.raises(Interrupted):
        bot.run("deliver", "--spec", "001-alpha")

    out = bot.ok("deliver", "--spec", "001-alpha")

    assert out["head"] == head == bot.github.tip("001-alpha")
    assert list(bot.github.prs) == [out["pr"]]
    (event,) = bot.events("delivery")
    assert (event["pr"], event["head"]) == (out["pr"], head)
    (push,) = bot.events("push")
    assert fields(push, "branch", "head") == {"branch": "001-alpha", "head": head} and push["id"] < event["id"]


@pytest.mark.parametrize("delivered", [False, True], ids=["first", "later"])
def test_a_delivery_can_be_interrupted_again_and_again_with_new_commits(bot, delivered):
    bot.ok("handover")
    bot.complete("001-alpha")
    if delivered:
        bot.ok("deliver", "--spec", "001-alpha")
    for number, after in enumerate((False, True, False, True)):
        repair_and_complete(bot, number)
        bot._interrupt = (lambda args: args[:2] == ["git", "push"], after)
        with pytest.raises(Interrupted):
            bot.run("deliver", "--spec", "001-alpha")
    repair_and_complete(bot, 9)
    assert bot.ok("deliver", "--spec", "001-alpha")["head"] == bot.github.tip("001-alpha")
    assert len(bot.github.prs) == 1


def repair_and_complete(bot, number: int) -> None:
    """More work on the spec, as after a repair task."""
    tasks = bot.workspace / "specs" / "001-alpha" / "tasks.md"
    tasks.write_bytes(tasks.read_bytes() + f"- [ ] T{100 + number} Repair\n".encode())
    git_commit_all(bot.workspace, "one more task")
    bot.complete("001-alpha", {f"src/fix{number}.txt": "fixed\n"})


def push_as_an_executor(bot, branch: str = "001-alpha") -> None:
    bot.git("push", "--quiet", str(bot.origin), f"HEAD:refs/heads/{branch}")


@pytest.mark.parametrize("repaired", [False, True], ids=["first", "repaired"])
@pytest.mark.parametrize("with_pull", [False, True], ids=["alone", "with-pr"])
def test_a_commit_that_an_executor_sent_needs_the_maintainer(bot, repaired, with_pull):
    bot.ok("handover")
    bot.complete("001-alpha")
    if repaired:
        bot.ok("deliver", "--spec", "001-alpha")
        repair(bot, "修正換行")
        bot.complete("001-alpha", {"fix.txt": "fixed\n"})
    push_as_an_executor(bot)
    if with_pull and not repaired:
        bot.github.open_pr("001-alpha", title="theirs")
    written, pulls = bot.record_file().read_bytes(), json.dumps(bot.github.prs)

    bot.refused("remote-changed", "deliver", "--spec", "001-alpha")

    bot.github.handle(["pr", "list"], None)
    assert bot.record_file().read_bytes() == written and bot.github.updates == 0
    assert [pr["title"] for pr in bot.github.prs.values()] == [pr["title"] for pr in json.loads(pulls).values()]
    bot.confirm("pushed", text="內容正確")
    out = bot.ok("deliver", "--spec", "001-alpha")
    assert out["head"] == bot.git("rev-parse", "HEAD")
    assert "pushed：內容正確" in bot.github.prs[out["pr"]]["body"]
    assert "pushed" not in bot.conditions()
    bot.ok("deliver", "--spec", "001-alpha")


def test_the_consent_to_a_commit_that_was_sent_holds_for_that_commit(bot):
    bot.ok("handover")
    bot.complete("001-alpha")
    push_as_an_executor(bot)
    bot.confirm("pushed")
    repair(bot, "修正換行")
    bot.complete("001-alpha", {"fix.txt": "fixed\n"})
    bot.refused("remote-changed", "deliver", "--spec", "001-alpha")
    push_as_an_executor(bot)
    bot.refused("remote-changed", "deliver", "--spec", "001-alpha")
    bot.confirm("pushed")
    bot.ok("deliver", "--spec", "001-alpha")


def test_documents_that_an_executor_sent_need_the_maintainer(bot):
    hand_over_documents(bot, {ALPHA: "# Feature Specification: one\n"})
    branch = bot.ok("docs")["branch"]
    push_as_an_executor(bot, branch)
    bot.refused("remote-changed", "deliver", "--docs")
    bot.confirm("pushed", "docs")
    bot.ok("deliver", "--docs")


def test_deliver_checks_for_secrets_before_anything_leaves(bot):
    token = "ghp_" + "Zq8FakeSame" * 2  # made up, and not written as one in this file
    bot.ok("handover")
    head = bot.complete("001-alpha", {"src/keys.txt": f"first line\n{token}\n"})

    result = bot.run("deliver", "--spec", "001-alpha")

    assert (result.code, result.out.get("reason")) == (1, "secret"), result.out
    assert result.out["findings"] == [{"path": "src/keys.txt", "line": 2}]
    assert token.encode() not in result.raw
    assert token not in bot.record_file().read_text(encoding="utf-8")
    assert bot.github.tip("001-alpha") is None
    assert not bot.github.prs

    bot.confirm("secrets", text="這是測試用的假值")
    out = bot.ok("deliver", "--spec", "001-alpha")

    assert bot.github.tip("001-alpha") == head
    assert token not in bot.github.prs[out["pr"]]["body"]


def test_a_secret_that_a_later_commit_removes_is_still_found(bot):
    token = "ghp_" + "Zq8FakeSame" * 2
    bot.ok("handover")
    bot.complete("001-alpha", {"src/keys.txt": f"first line\n{token}\n"})
    (bot.workspace / "src" / "keys.txt").write_bytes(b"first line\n")
    bot.git("commit", "--quiet", "-am", "remove it")
    head = bot.git("rev-parse", "HEAD")
    assert token not in bot.git("diff", "origin/main", "HEAD")

    result = bot.run("deliver", "--spec", "001-alpha")

    assert (result.code, result.out.get("reason")) == (1, "secret"), result.out
    assert result.out["findings"] == [{"path": "src/keys.txt", "line": 2}]
    assert token.encode() not in result.raw
    assert bot.github.tip("001-alpha") is None and not bot.github.prs

    # The gate looks at the same commits, also when they reached the pull request in another way.
    bot.git("push", "--quiet", str(bot.github.origin), "HEAD:refs/heads/001-alpha")
    number = bot.github.open_pr("001-alpha")["number"]
    bot.module.append_events(bot.record_file(), bot.events(), [
        {"type": "delivery", "branch": "001-alpha", "spec": "001-alpha", "pr": number, "head": head,
         "files": None}])
    gate = bot.run("gate", "--spec", "001-alpha")
    (secrets,) = [c for c in gate.out["conditions"] if c["name"] == "secrets"]
    assert (secrets["result"], secrets["detail"]) == ("fail", "src/keys.txt:2")
    assert token.encode() not in gate.raw

    bot.confirm("secrets", text="這是測試用的假值")
    assert bot.conditions()["secrets"] == "pass"
    bot.ok("deliver", "--spec", "001-alpha")


def test_a_merge_of_main_counts_only_for_what_it_adds_itself(bot):
    token = "ghp_" + "Zq8FakeSame" * 2
    bot.ok("handover")
    bot.git("switch", "--quiet", "--create", "001-alpha", "origin/main")
    (bot.workspace / "mine.txt").write_bytes(b"mine\n")
    bot.git("add", "mine.txt")
    bot.git("commit", "--quiet", "-m", "mine")
    push_other(bot, {"theirs.txt": f"{token}\n"})  # already on origin, so not delivered by this branch
    bot.git("fetch", "--quiet", "origin")
    bot.git("merge", "--quiet", "--no-edit", "origin/main")
    assert bot.module.delivered_secrets(bot.workspace, bot.git("rev-parse", "HEAD")) == []

    (bot.workspace / "mine.txt").write_bytes(f"mine\n{token}\n".encode())
    bot.git("commit", "--quiet", "--amend", "--no-edit", "-a")  # now the merge itself adds the line
    (bot.workspace / "mine.txt").write_bytes(b"mine\n")
    bot.git("commit", "--quiet", "-am", "remove it")
    assert bot.module.delivered_secrets(bot.workspace, bot.git("rev-parse", "HEAD")) == [
        {"path": "mine.txt", "line": 2}]


# --------------------------------------------------------- merge

@pytest.mark.parametrize("method", ["MERGE", "SQUASH", "REBASE"])
def test_merge_by_the_method_of_the_project(bot, method):
    number = bot.deliver_ready()
    head = bot.git("rev-parse", "HEAD")
    bot.github.method = method
    touch(bot.source / ".gitignore")
    before = snapshot(bot.source, with_mtime=True)

    out = bot.ok("merge", "--spec", "001-alpha")

    assert (out["merged"], out["pr"], out["head"]) == (True, number, head)
    assert out["main"] == bot.github.tip("main")
    assert bot.github.prs[number]["state"] == "MERGED"
    assert_cleaned_up(bot, "001-alpha")
    (event,) = bot.events("merge")
    assert fields(event, "pr", "spec", "head") == {"pr": number, "spec": "001-alpha", "head": head}
    assert snapshot(bot.source, with_mtime=True) == before
    (command,) = [args for args, _ in bot.calls if args[:3] == ["gh", "pr", "merge"]]
    assert f"--{method.lower()}" in command
    assert command[command.index("--match-head-commit") + 1] == head

    again = bot.ok("merge", "--spec", "001-alpha")

    assert fields(again, "merged", "pr", "head", "main") == fields(out, "merged", "pr", "head", "main")
    assert bot.github.merges == 1
    assert len(bot.events("merge")) == 1


@pytest.mark.parametrize("after", [False, True])
def test_interrupted_end_is_the_same(make_bot, after):
    specs = ["001-alpha", "002-beta", "003-gamma", "004-delta"]
    points = [  # one spec for each, so that the order of the steps does not matter
        None,  # gh pr merge; other gh commands also hold both words, in the fields they ask for
        "--force-with-lease",  # the deletion of the remote branch
        "switch",
        "update-ref",  # the deletion of the local branch
    ]
    bot = make_bot({spec: "tasks" for spec in specs})
    bot.github.method = "SQUASH"
    bot.ok("handover")

    for done, (spec, word) in enumerate(zip(specs, points), start=1):
        if done > 1:
            bot.ok("sync")
        head = bot.complete(spec)
        number = bot.ok("deliver", "--spec", spec)["pr"]
        bot.github.check(number)
        bot.judge_all(spec)
        if word is None:
            bot._interrupt = (lambda args: args[:3] == ["gh", "pr", "merge"], after)
        else:
            bot.interrupt(word, after=after)
        with pytest.raises(Interrupted):
            bot.run("merge", "--spec", spec)

        out = bot.ok("merge", "--spec", spec)

        assert (out["merged"], out["pr"], out["head"]) == (True, number, head), word
        assert out["main"] == bot.github.tip("main"), word
        assert_cleaned_up(bot, spec)
        assert bot.github.merges == done, word
        events = bot.events("merge")
        assert len(events) == done, word
        assert fields(events[-1], "pr", "spec", "head") == {"pr": number, "spec": spec, "head": head}


def test_merge_keeps_what_it_may_not_remove(bot):
    number = bot.deliver_ready()
    head = bot.git("rev-parse", "HEAD")
    bot.github.prs[number]["statusCheckRollup"] = []
    bot.github.check(number, "FAILURE")

    out = bot.refused("gate", "merge", "--spec", "001-alpha")

    assert {c["name"]: c["result"] for c in out["conditions"]}["ci"] == "fail"
    assert bot.github.merges == 0
    assert bot.github.tip("001-alpha") == head == local_branch(bot, "001-alpha")
    assert not bot.events("merge")

    bot.github.prs[number]["statusCheckRollup"] = []
    bot.github.check(number)
    bot._interrupt = (lambda args: args[:3] == ["gh", "pr", "merge"], True)
    with pytest.raises(Interrupted):
        bot.run("merge", "--spec", "001-alpha")
    moved = push_other(bot, {"theirs.txt": "theirs\n"}, branch="001-alpha")  # after the merge

    bot.refused("remote-changed", "merge", "--spec", "001-alpha")

    assert bot.github.tip("001-alpha") == moved
    assert not bot.events("merge")

    git_run(bot.origin, "update-ref", "-d", "refs/heads/001-alpha")  # as GitHub does when it is set to
    out = bot.ok("merge", "--spec", "001-alpha")

    assert out["merged"] is True
    assert bot.github.merges == 1
    assert_cleaned_up(bot, "001-alpha")
    assert len(bot.events("merge")) == 1


def test_two_specs_one_after_the_other(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.deliver_ready("001-alpha")
    first = bot.ok("merge", "--spec", "001-alpha")
    assert bot.ok("sync")["head"] == first["main"]

    head = bot.complete("002-beta")

    assert bot.git("merge-base", "HEAD", "origin/main") == first["main"]
    number = bot.ok("deliver", "--spec", "002-beta")["pr"]
    assert bot.github.prs[number]["baseRefName"] == "main"
    assert "src/001-alpha.txt" in bot.git("ls-tree", "-r", "--name-only", "002-beta").split("\n")

    bot.github.merge(number, "squash")  # the maintainer merges it by hand, with nothing judged
    out = bot.ok("merge", "--spec", "002-beta")

    assert (out["merged"], out["pr"], out["head"]) == (True, number, head)
    assert bot.github.merges == 2
    assert_cleaned_up(bot, "002-beta")
    assert [e["spec"] for e in bot.events("merge")] == ["001-alpha", "002-beta"]


# ------------------------------------------------------------ US3: a repair goes through sdd-drive again


def repair(bot, text: str, run: str | None = None):
    command = ("intervene", "--spec", "001-alpha", "--stage", "ci", "--problem", "CI 失敗", "--option", "修正", "--option", "停止",
               "--action", "附加任務", "--why", "原因明確", "--scope", "technical", "--repair-task", text)
    return bot.refused(run, *command) if run else bot.ok(*command)


def test_a_repair_task_is_appended_and_done_again_by_sdd_drive(bot):
    bot.ok("handover")
    repair(bot, "修正換行", run="not-ready")  # there is no branch of the spec yet
    bot.complete("001-alpha")
    bot.ok("deliver", "--spec", "001-alpha")
    tasks = bot.workspace / "specs" / "001-alpha" / "tasks.md"
    before, tip = tasks.read_bytes(), bot.git("rev-parse", "HEAD")

    result = repair(bot, "修正 Windows 的\n換行")
    assert (result["task"], result["event"]["repair_task"], result["count"]) == ("T003", "T003", 1)
    assert tasks.read_bytes() == before + "- [ ] T003 修正 Windows 的 換行\n".encode("utf-8")
    assert bot.git("rev-parse", "HEAD~1") == tip and bot.git("status", "--porcelain") == ""
    assert bot.git("diff", "--name-only", "HEAD~1") == "specs/001-alpha/tasks.md"
    status = bot.ok("status")
    assert (status["action"], status["sdd_drive"]["next"]["phase"]) == ("start", "implement")

    bot.complete("001-alpha", {"fix.txt": "fixed\n"})
    assert bot.ok("status")["action"] == "deliver"
    assert not bot.ok("deliver", "--spec", "001-alpha")["created"]
    assert "修正換行" not in bot.github.prs[1]["body"] and "CI 失敗" in bot.github.prs[1]["body"]


def test_a_repair_that_was_interrupted_is_not_added_twice(bot):
    bot.ok("handover")
    bot.complete("001-alpha")
    (bot.workspace / "left.txt").write_bytes(b"left\n")
    repair(bot, "修正換行", run="busy")
    (bot.workspace / "left.txt").unlink()
    bot.interrupt("commit", after=True)
    with pytest.raises(Interrupted):
        repair(bot, "修正換行")
    assert bot.events("intervention") == []
    assert repair(bot, "修正換行")["task"] == "T003"
    assert len(bot.events("intervention")) == 1
    assert (bot.workspace / "specs" / "001-alpha" / "tasks.md").read_text(encoding="utf-8").count("修正換行") == 1
    assert repair(bot, "修正換行")["task"] == "T004"  # the same problem again is a new task


# ------------------------------------------------------------ the whole way


def test_the_actions_lead_through_a_new_handover_and_a_changed_spec(make_bot):
    """As below, but the maintainer hands over again twice: new documents and, during its work, another spec.md."""
    bot = make_bot({"001-alpha": "tasks"})
    bot.ok("handover")
    edits = {  # after the first time of this action
        "deliver": {NEW: "# Feature Specification: 002-new\n\n- **FR-001**: one\n"},
        "pr": {NEW: "# Feature Specification: 002-new\n\n- **FR-001**: two\n", ALPHA: "# Feature Specification: again\n"},
    }
    actions = []
    for _ in range(40):
        status = bot.ok("status")
        action, following = status["action"], status["sdd_drive"]["next"] or {}
        spec = following.get("spec")
        actions.append(action)
        if action == "docs":
            bot.ok("docs")
            bot.ok("deliver", "--docs")
        elif action == "sync":
            bot.ok("sync")
        elif action == "start" and following["phase"] == "plan":
            plan_again(bot, spec)
        elif action == "start":
            bot.complete(spec)
        elif action == "deliver":
            bot.ok("deliver", "--spec", bot.git("branch", "--show-current"))
        elif action == "spec-changed":
            assert status["answer"] is None and status["changed_documents"] == [ALPHA]
            bot.ok("redo", "--spec", "001-alpha", "--question", bot.answered("spec-change", text="重做"))
        elif action == "pr" and "pr" not in edits:
            target = status["pr"]["spec"] or "docs"
            bot.github.check(status["pr"]["number"])
            bot.judge_all(target)
            bot.ok("merge", *(["--docs"] if target == "docs" else ["--spec", target]))
        elif action != "pr":
            break
        if action in edits:
            hand_over_documents(bot, edits.pop(action))
    assert actions == ["start", "deliver", "pr", "spec-changed", "start", "start", "deliver", "pr",
                       "docs", "pr", "start", "start", "deliver", "pr", "final-report"]
    assert [pr["state"] for pr in bot.github.prs.values()] == ["MERGED"] * 3
    assert bot.git("show", f"main:{ALPHA}") == "# Feature Specification: again"
    assert "two" in bot.git("show", f"main:{NEW}")
    assert all(event["unapplied"] == [] for event in bot.events("merge"))
    assert "- 無" in bot.ok("report", "--final")["text"]
    bot.ok("report", "--final", "--sent")


def test_the_actions_lead_from_the_handover_to_the_final_report(make_bot):
    """Following only the action of status, without any input of the maintainer."""
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    bot.commit_source({".specify/memory/constitution.md": "# Constitution\n\nNew rule.\n"})
    (bot.source / "app.txt").write_bytes(b"the maintainer is working here\n")
    before = snapshot(bot.source, with_mtime=True)
    bot.ok("handover")

    actions = []
    for _ in range(20):
        status = bot.ok("status")
        action, spec = status["action"], (status["sdd_drive"]["next"] or {}).get("spec")
        actions.append(action)
        if action == "docs":
            bot.ok("docs")
            bot.ok("deliver", "--docs")
        elif action == "start":
            # Never the next spec before the previous one is merged.
            assert all(row["merged"] for row in status["specs"] if row["spec"] < spec)
            bot.complete(spec)
        elif action == "deliver":
            bot.ok("deliver", "--spec", bot.git("branch", "--show-current"))
        elif action == "pr":
            target = status["pr"]["spec"] or "docs"
            about = ["--docs"] if target == "docs" else ["--spec", target]
            bot.refused("pr-open", "sync")
            bot.refused("gate", "merge", *about)
            bot.github.check(status["pr"]["number"])
            bot.judge_all(target)
            bot.ok("merge", *about)
        else:
            break
    assert actions == ["docs", "pr", "start", "deliver", "pr", "start", "deliver", "pr", "final-report"]
    assert [(pr["baseRefName"], pr["state"]) for pr in bot.github.prs.values()] == [("main", "MERGED")] * 3
    assert bot.git("rev-parse", "main") == bot.github.tip("main")
    assert bot.git("branch", "--format=%(refname:short)") == "main"
    assert snapshot(bot.source, with_mtime=True) == before
    bot.ok("report", "--final")
    bot.ok("report", "--final", "--sent")


# ------------------------------------------------------------ the description of a merged pull request


def after_the_delivery(bot) -> None:
    """What the bot did and the maintainer confirmed without a new delivery."""
    bot.ok("intervene", "--spec", "001-alpha", "--stage", "ci", "--problem", "CI 的機器沒有回應", "--option", "重跑",
           "--option", "停止", "--action", "重跑 CI", "--why", "與專案無關", "--scope", "technical")
    question = bot.ask(background="要支援空白嗎？", scope="requirement")
    bot.time += 180
    bot.ok("adopt", "--question", question, "--why", "沒有回覆")
    bot.confirm("decisions", text="同意這項決定")


def assert_described(bot, number: int) -> None:
    pull = bot.github.prs[number]
    assert pull["title"] == "001-alpha 功能"
    for words in ("CI 的機器沒有回應", "要支援空白嗎？", "decisions：同意這項決定", f"`{TEST_COMMAND}`", "結果：通過"):
        assert pull["body"].count(words) == 1, words


def test_the_merge_brings_the_description_up_to_date(bot):
    number = bot.deliver_ready()
    after_the_delivery(bot)
    assert "CI 的機器" not in bot.github.prs[number]["body"]
    bot.github.refuse_updates = True
    bot.refused("command-failed", "merge", "--spec", "001-alpha")
    assert bot.github.merges == 0 and not bot.events("merge")

    bot.github.refuse_updates = False
    bot.ok("merge", "--spec", "001-alpha")
    assert_described(bot, number)
    assert bot.github.updates == 1


def test_the_merge_leaves_a_description_that_is_up_to_date(bot):
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")
    assert bot.github.updates == 0


@pytest.mark.parametrize("point", [None, "--force-with-lease", "switch", "update-ref"], ids=["a", "b", "c", "d"])
def test_the_description_is_right_after_a_merge_by_hand_and_an_interruption(bot, point):
    number = bot.deliver_ready()
    after_the_delivery(bot)
    bot.github.merge(number, "squash")
    bot.github.refuse_updates = True
    bot.refused("command-failed", "merge", "--spec", "001-alpha")
    assert bot.github.tip("001-alpha") and not bot.events("merge")
    bot.github.refuse_updates = False
    if point:
        bot.interrupt(point, after=True)
        with pytest.raises(Interrupted):
            bot.run("merge", "--spec", "001-alpha")
    bot.ok("merge", "--spec", "001-alpha")
    assert_described(bot, number)
    assert_cleaned_up(bot, "001-alpha")


# ------------------------------------------------------------ the maintainer changes a spec that is under way

CHECKLIST, PLAN_INPUT = "specs/001-alpha/checklists/a.md", "specs/001-alpha/plan-input.md"


def under_way(bot, delivered: bool) -> None:
    """The spec 001-alpha has a checklist and a branch, and a pull request that may be merged when delivered."""
    bot.commit_source({CHECKLIST: "# A\n\n- [x] CHK001 Clear\n"}, push=True)
    if delivered:
        bot.deliver_ready()
    else:
        bot.ok("handover")
        bot.drive("abandon", "--id", str(bot.start("001-alpha")))
        assert bot.ok("status")["action"] == "start"


def change(path: str, text: str):
    def by_the_maintainer(bot) -> str:
        hand_over_documents(bot, {path: text})
        return path
    return by_the_maintainer


def delete_the_checklist(bot) -> str:
    git_run(bot.source, "rm", "--quiet", CHECKLIST)
    git_commit_all(bot.source, "not needed")
    bot.ok("handover")
    return CHECKLIST


def change_only_main(bot) -> str:
    push_other(bot, {ALPHA: "# Feature Specification: changed on main\n"})
    return ALPHA


def assert_left_out(bot, paths: list[str]) -> None:
    """The last merge did not implement these newest versions: the reports tell, and the bot does not merge them."""
    assert bot.events("merge")[-1]["unapplied"] == paths
    assert bot.ok("docs")["needed"] is False
    for kind in ("--hourly", "--final"):
        text = bot.ok("report", kind)["text"]
        assert ("沒有實作" in text) is bool(paths)
        for path in paths:
            assert f"`001-alpha`：`{path}`" in text


change_the_spec = change(ALPHA, "# Feature Specification: the second version\n")


@pytest.mark.parametrize("edit", [
    change_the_spec, change(CHECKLIST, "# A\n\n- [x] CHK001 Clearer\n"), change(PLAN_INPUT, "# Plan input\n"),
    delete_the_checklist, change_only_main,
], ids=["spec", "checklist", "plan-input", "deleted", "only-main"])
@pytest.mark.parametrize("delivered", [False, True], ids=["before", "after"])
def test_a_spec_that_was_changed_during_the_work_is_not_merged(bot, edit, delivered):
    under_way(bot, delivered)
    assert bot.ok("status")["changed_documents"] == []
    path = edit(bot)
    if delivered:
        refused = bot.refused("gate", "merge", "--spec", "001-alpha")  # this fetches, so it also sees only main
        (found,) = [c for c in refused["conditions"] if c["name"] == "spec-version"]
        assert (found["result"], found["detail"], found["confirmable"]) == ("fail", path, True)
    else:
        bot.git("fetch", "--quiet", "origin")
    status = bot.ok("status")
    assert (status["action"], status["changed_documents"]) == ("spec-changed", [path])
    assert bot.github.merges == 0


def test_a_change_of_something_else_does_not_stop_the_spec(make_bot):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    under_way(bot, True)
    hand_over_documents(bot, {CONSTITUTION: "# Constitution\n\nNew.\n", "specs/002-beta/spec.md": "# Changed\n"})
    status = bot.ok("status")
    assert (status["action"], status["changed_documents"]) == ("pr", [])
    bot.ok("merge", "--spec", "001-alpha")
    assert bot.ok("docs")["files"] == [CONSTITUTION, "specs/002-beta/spec.md"]


def test_a_changed_spec_does_not_interrupt_a_step(bot):
    under_way(bot, False)
    step = bot.start("001-alpha")
    change_the_spec(bot)
    status = bot.ok("status")
    assert (status["action"], status["changed_documents"]) == ("worker-unknown", [ALPHA])
    bot.drive("abandon", "--id", str(step))
    assert bot.ok("status")["action"] == "spec-changed"


@pytest.mark.parametrize("delivered", [False, True], ids=["before", "after"])
def test_the_maintainer_can_keep_the_version_that_was_implemented(bot, delivered):
    under_way(bot, delivered)
    change_the_spec(bot)
    out = bot.ok("ask", "--kind", "spec-change", "--spec", "001-alpha", "--background", "要用哪一版？", "--option", "重做",
                 "--option", "以舊版合併", "--recommended", "1", "--scope", "requirement")
    question = out["event"]["id"]
    assert list(out["event"]["covers"]["files"]) == [ALPHA] and f"`{ALPHA}`" in out["text"]
    bot.time += 86400
    assert bot.ok("status")["action"] == "waiting"
    bot.refused("red-line", "adopt", "--question", question, "--why", "沒有回覆")
    answer = bot.ok("answer", "--question", question, "--text", "以舊版合併")["event"]
    status = bot.ok("status")
    assert (status["action"], status["answer"]) == ("spec-changed", answer)

    bot.ok(*bot.confirm_args("spec-version", question, text="以舊版合併"))
    status = bot.ok("status")
    assert (status["action"], status["changed_documents"]) == ("pr" if delivered else "start", [ALPHA])
    if not delivered:
        bot.complete("001-alpha")
        bot.github.check(bot.ok("deliver", "--spec", "001-alpha")["pr"])
        bot.judge_all("001-alpha")
    assert bot.conditions()["spec-version"] == "pass"

    hand_over_documents(bot, {ALPHA: "# Feature Specification: the third version\n"})
    status = bot.ok("status")
    assert (status["action"], status["answer"]) == ("spec-changed", None)  # the answer was about the second
    bot.refused("gate", "merge", "--spec", "001-alpha")
    bot.confirm("spec-version", text="還是舊版")
    bot.ok("merge", "--spec", "001-alpha")
    assert bot.github.prs[1]["body"].count("spec-version：還是舊版") == 1
    assert "spec-version：以舊版合併" not in bot.github.prs[1]["body"]
    assert_left_out(bot, [ALPHA])
    assert bot.git("show", f"main:{ALPHA}") == "# Feature Specification: 001-alpha 功能\n\n- **FR-001**: requirement"


def test_a_changed_spec_that_github_has_merged_is_only_cleaned_up(bot):
    under_way(bot, True)
    change_the_spec(bot)
    bot.github.merge(1, "merge")
    assert bot.ok("status")["action"] == "pr"
    bot.interrupt("update-ref", after=True)  # the branch is gone when the merge is taken up again
    with pytest.raises(Interrupted):
        bot.run("merge", "--spec", "001-alpha")
    bot.ok("merge", "--spec", "001-alpha")
    assert_cleaned_up(bot, "001-alpha")
    assert_left_out(bot, [ALPHA])


def plan_again(bot, spec: str = "001-alpha") -> None:
    """Take a spec without plan.md and tasks.md through the steps plan and tasks."""
    files = bot.spec_files(spec, "tasks")
    for phase in ("plan", "tasks"):
        step = bot.start(spec, phase)
        name = f"specs/{spec}/{phase}.md"
        write_tree(bot.workspace, {name: files[name] + "\nAgain.\n"})
        git_commit_all(bot.workspace, phase)
        assert bot.finish(step)["outcome"] == "succeeded"


def test_a_changed_spec_is_done_again_in_the_same_pull_request(bot):
    under_way(bot, True)
    git_run(bot.source, "rm", "--quiet", CHECKLIST)
    added = "specs/001-alpha/checklists/b.md"
    commit = hand_over_documents(bot, {ALPHA: "# Feature Specification: the second version\r\n",
                                       added: b"- [x] CHK001 a\r\n- [x] CHK002 no newline"})
    question, before = bot.answered("spec-change", text="重做"), bot.git("rev-parse", "HEAD")

    out = bot.ok("redo", "--spec", "001-alpha", "--question", question)

    assert (out["files"], out["changed"]) == (sorted([ALPHA, CHECKLIST, added]), True)
    assert out["head"] == bot.git("rev-parse", "001-alpha") == bot.git("rev-parse", "HEAD")
    assert bot.git("rev-parse", "HEAD^") == before and bot.git("status", "--porcelain") == ""
    folder = ["specs/001-alpha"]
    assert bot.git("diff", "--name-only", "--no-renames", before, "HEAD").split("\n") == sorted(
        [ALPHA, CHECKLIST, added, "specs/001-alpha/plan.md", "specs/001-alpha/tasks.md"])
    assert tree_of(bot, "HEAD", folder) == tree_of(bot, commit, [ALPHA, added])
    assert (bot.workspace / "src" / "001-alpha.txt").is_file()  # what was implemented stays
    status = bot.ok("status")
    assert (status["action"], status["sdd_drive"]["next"]["phase"], status["changed_documents"]) == ("start", "plan", [])
    assert bot.github.prs[1]["state"] == "OPEN"

    again = bot.ok("redo", "--spec", "001-alpha", "--question", question)
    assert again == {**out, "changed": False}

    plan_again(bot)
    bot.complete("001-alpha", {"src/second.txt": "second\n"})
    assert bot.ok("redo", "--spec", "001-alpha", "--question", question)["changed"] is False  # the new plan stays
    assert bot.ok("status")["action"] == "deliver"
    delivered = bot.ok("deliver", "--spec", "001-alpha")
    assert (delivered["pr"], delivered["created"], len(bot.github.prs)) == (1, False, 1)
    bot.judge_all("001-alpha")
    assert set(bot.conditions().values()) == {"pass"}
    bot.ok("merge", "--spec", "001-alpha")
    assert_left_out(bot, [])
    assert tree_of(bot, "main", [ALPHA, added]) == tree_of(bot, commit, [ALPHA, added])


def test_a_document_that_is_gone_on_both_sides_is_taken_away(bot):
    under_way(bot, True)
    git_run(bot.source, "rm", "--quiet", CHECKLIST)
    git_commit_all(bot.source, "not needed")
    git_run(bot.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    bot.ok("handover")
    assert bot.ok("status")["changed_documents"] == [CHECKLIST]
    bot.ok("redo", "--spec", "001-alpha", "--question", bot.answered("spec-change"))
    assert not (bot.workspace / CHECKLIST).exists()
    results = bot.conditions()
    assert (results["protected"], results["spec-version"]) == ("pass", "pass")


def test_an_executor_may_still_not_change_the_spec(bot):
    under_way(bot, True)
    change_the_spec(bot)
    bot.ok("redo", "--spec", "001-alpha", "--question", bot.answered("spec-change"))
    assert bot.conditions()["protected"] == "pass"
    write_tree(bot.workspace, {ALPHA: "# Feature Specification: by the executor\n"})
    git_commit_all(bot.workspace, "not allowed")
    assert bot.conditions()["protected"] == "fail"


def test_redo_refuses_what_the_maintainer_did_not_choose(bot):
    under_way(bot, False)
    nothing = bot.answered("spec-change")  # asked before anything was changed
    change_the_spec(bot)
    head = bot.git("rev-parse", "HEAD")

    def refused(reason: str, question: int) -> None:
        written = bot.record_file().read_bytes()
        bot.refused(reason, "redo", "--spec", "001-alpha", "--question", question)
        assert bot.git("rev-parse", "001-alpha") == head and bot.record_file().read_bytes() == written

    refused("not-ready", nothing)
    refused("usage", bot.answered("merge-confirmation"))
    waiting = bot.ask("spec-change", background="還沒有回覆？")
    refused("not-ready", waiting)
    bot.ok("answer", "--question", waiting, "--text", "重做")

    write_tree(bot.workspace, {"left.txt": "left\n"})
    refused("busy", waiting)
    assert (bot.workspace / "left.txt").is_file()
    (bot.workspace / "left.txt").unlink()
    step = bot.start("001-alpha")
    refused("busy", waiting)
    bot.drive("abandon", "--id", str(step))
    bot.git("switch", "--quiet", "main")
    refused("not-ready", waiting)
    bot.git("switch", "--quiet", "001-alpha")

    hand_over_documents(bot, {ALPHA: "# Feature Specification: the third version\n"})
    refused("not-ready", waiting)
    git_run(bot.source, "rm", "--quiet", ALPHA)
    git_commit_all(bot.source, "withdraw it")
    bot.ok("handover")
    refused("not-ready", bot.answered("spec-change"))
    assert bot.git("status", "--porcelain") == ""


@pytest.mark.parametrize("command", ["commit-tree", "merge"], ids=["a", "b"])
@pytest.mark.parametrize("after", [False, True])
def test_an_interrupted_redo_makes_one_commit(bot, command, after):
    under_way(bot, False)
    change_the_spec(bot)
    bot.git("rm", "--quiet", "specs/001-alpha/tasks.md")  # as if there were only a plan yet
    bot.git("commit", "--quiet", "-m", "only a plan")
    question, before = bot.answered("spec-change"), bot.git("rev-parse", "HEAD")
    bot._interrupt = (lambda args: args[:2] == ["git", command], after)
    with pytest.raises(Interrupted):
        bot.run("redo", "--spec", "001-alpha", "--question", question)
    assert bot.git("status", "--porcelain") == ""
    bot.ok("redo", "--spec", "001-alpha", "--question", question)
    assert bot.git("rev-parse", "HEAD^") == before
    assert bot.ok("status")["sdd_drive"]["next"]["phase"] == "plan"


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
@pytest.mark.parametrize("edit", [change_the_spec, delete_the_checklist, change_only_main], ids=["a", "b", "c"])
def test_every_way_to_merge_by_hand_records_what_was_left_out(bot, method, edit):
    under_way(bot, True)
    path = edit(bot)
    bot.github.merge(1, method)
    bot._interrupt = (lambda args: "--force-with-lease" in "".join(args), True)
    with pytest.raises(Interrupted):
        bot.run("merge", "--spec", "001-alpha")
    bot.ok("merge", "--spec", "001-alpha")
    assert_left_out(bot, [path])


def test_a_spec_that_is_withdrawn_during_its_work_is_not_merged(bot):
    under_way(bot, True)
    folder = "specs/001-alpha"
    git_run(bot.source, "rm", "-r", "--quiet", folder)
    git_commit_all(bot.source, "withdraw it")
    git_run(bot.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    assert bot.ok("handover")["specs"] == []
    status = bot.ok("status")
    assert (status["action"], status["changed_documents"]) == ("spec-changed", [CHECKLIST, ALPHA])
    bot.refused("gate", "merge", "--spec", "001-alpha")
    bot.refused("not-ready", "redo", "--spec", "001-alpha", "--question", bot.answered("spec-change"))


# ------------------------------------------------------------ a spec under way is not wanted any more

FOLDER = "specs/001-alpha"


def started(bot) -> None:
    bot.ok("handover")
    bot.drive("abandon", "--id", str(bot.start("001-alpha")))


def half_done(bot) -> None:
    started(bot)
    write_tree(bot.workspace, {"src/half.txt": "half\n"})
    git_commit_all(bot.workspace, "half done")


def finished(bot) -> None:
    bot.ok("handover")
    bot.complete("001-alpha")


def delivered(bot) -> None:
    bot.deliver_ready()


def repairing(bot) -> None:
    bot.deliver_ready()
    repair(bot, "修正換行")


STATES = [started, half_done, finished, delivered, repairing]


def push_source(bot) -> None:
    """The maintainer takes over main and pushes their branch to it."""
    git_run(bot.source, "fetch", "--quiet", "origin")
    git_run(bot.source, "merge", "--quiet", "--no-edit", "origin/main")
    git_run(bot.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")


def withdraw(bot) -> None:
    git_run(bot.source, "rm", "-r", "--quiet", FOLDER)
    git_commit_all(bot.source, "withdraw it")
    push_source(bot)


def rename(bot) -> None:
    git_run(bot.source, "mv", FOLDER, "specs/005-renamed")
    git_commit_all(bot.source, "rename it")
    push_source(bot)


def finish_alone(bot) -> None:
    """The maintainer implements the spec in their own branch."""
    bot.commit_source(bot.spec_files("001-alpha", "done"))


def finish_and_push(bot) -> None:
    finish_alone(bot)
    push_source(bot)


NOT_WANTED = [withdraw, rename, finish_alone, finish_and_push]


def ask_about_the_change(bot, spec: str = "001-alpha") -> dict:
    return bot.ok("ask", "--kind", "spec-change", "--spec", spec, "--background", "這份 spec 要怎麼處理？", "--option", "繼續",
                  "--option", "放下", "--recommended", "2", "--scope", "requirement")


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("edit", NOT_WANTED)
def test_a_spec_that_is_not_wanted_any_more_stops_the_work(bot, state, edit):
    state(bot)
    edit(bot)
    bot.ok("handover")
    status = bot.ok("status")
    if (state, edit) == (started, finish_and_push):
        # Its branch has nothing of its own, so there is nothing to decide. sdd-drive judges what main has now.
        assert (status["action"], status["unwanted"]) == ("sync", [])
        bot.ok("sync")
        assert local_branch(bot, "001-alpha") == ""
        status = bot.ok("status")
        assert status["action"] in ("start", "test") and status["sdd_drive"]["next"]["spec"] == "001-alpha"
        return
    assert (status["action"], status["unwanted"]) == ("spec-changed", ["001-alpha"])
    assert bot.refused("not-ready", "report", "--final")["unmerged"][0] == "001-alpha"
    out = ask_about_the_change(bot)
    assert out["event"]["covers"]["wanted"] is False and "已不在交付範圍" in out["text"]
    bot.time += 86400
    assert bot.ok("status")["action"] == "waiting"
    bot.ok("answer", "--question", out["event"]["id"], "--text", "繼續")
    status = bot.ok("status")
    assert (status["action"], status["answer"]["text"]) == ("spec-changed", "繼續")
    if bot.github.prs:
        found = {c["name"]: c for c in bot.refused("gate", "merge", "--spec", "001-alpha")["conditions"]}
        assert found["spec-version"]["result"] == "fail" and "range" in found["spec-version"]["detail"]


@pytest.mark.parametrize("state, action", list(zip(STATES, ["start", "start", "deliver", "pr", "start"])))
def test_the_maintainer_can_go_on_with_a_spec_outside_the_range(bot, state, action):
    state(bot)
    finish_alone(bot)  # main still has it unfinished, so that it can be merged
    assert bot.ok("handover")["specs"] == []
    bot.refused("usage", "ask", "--kind", "decision", "--spec", "001-alpha", "--background", "b", "--option", "a",
                "--option", "b", "--recommended", "1", "--scope", "technical")
    if state is finished:
        bot.refused("not-ready", "deliver", "--spec", "001-alpha")
    bot.confirm("spec-version", text="繼續")
    assert bot.ok("status")["action"] == action
    bot.ask()  # a decision about it is possible again
    bot.time += 180
    bot.ok("adopt", "--question", bot.events("question")[-1]["id"], "--why", "沒有回覆")
    if state is not delivered:
        if action == "start":
            bot.complete("001-alpha")
        number = bot.ok("deliver", "--spec", "001-alpha")["pr"]
        bot.github.check(number)
        bot.judge_all("001-alpha")
    bot.ok("merge", "--spec", "001-alpha")
    assert_cleaned_up(bot, "001-alpha")
    assert bot.ok("status")["action"] == "final-report"


@pytest.mark.parametrize("edit", [rename, finish_alone, finish_and_push])
def test_a_spec_that_is_not_wanted_but_was_merged_is_only_cleaned_up(bot, edit):
    bot.deliver_ready()
    bot.github.merge(1, "squash")
    edit(bot)
    bot.ok("handover")
    assert bot.ok("status")["action"] == "pr"
    bot.ok("merge", "--spec", "001-alpha")
    assert local_branch(bot, "001-alpha") == "" and bot.ok("status")["action"] != "spec-changed"


def drop(bot, question: int, run: str | None = None) -> dict:
    command = ("drop", "--spec", "001-alpha", "--question", question)
    return bot.refused(run, *command) if run else bot.ok(*command)


def asked_to_drop(bot, state, edit=withdraw) -> int:
    """A spec that is not wanted any more, and the maintainer chose to give it up; the question."""
    state(bot)
    edit(bot)
    bot.ok("handover")
    question = ask_about_the_change(bot)["event"]["id"]
    bot.ok("answer", "--question", question, "--text", "放下")
    return question


def assert_given_up(bot, head: str, number: int | None) -> None:
    (event,) = bot.events("closed")
    assert fields(event, "pr", "branch", "spec", "head") == {"pr": number, "branch": "001-alpha", "spec": "001-alpha",
                                                             "head": head}
    assert put_aside_refs(bot) == {f"refs/agent-settings/put-aside/001-alpha/{head[:8]}": head}
    assert bot.github.tip("001-alpha") is None and local_branch(bot, "001-alpha") == ""
    assert bot.git("symbolic-ref", "--short", "HEAD") == "main"
    assert bot.git("rev-parse", "HEAD") == bot.github.tip("main") and bot.git("status", "--porcelain") == ""


@pytest.mark.parametrize("state", STATES)
def test_a_spec_is_given_up_without_losing_its_commits(make_bot, state):
    bot = make_bot({"001-alpha": "tasks", "002-beta": "tasks"})
    question = asked_to_drop(bot, state)
    head, number = bot.git("rev-parse", "HEAD"), 1 if bot.github.prs else None
    if number:
        written, remote = bot.record_file().read_bytes(), bot.github.tip("001-alpha")
        assert "#1" not in drop(bot, question, "pr-open")["error"]
        assert bot.record_file().read_bytes() == written and bot.github.tip("001-alpha") == remote
        assert local_branch(bot, "001-alpha") == head and put_aside_refs(bot) == {}
        bot.github.prs[1]["state"] = "CLOSED"
        assert bot.ok("status")["action"] == "spec-changed"
    out = drop(bot, question)
    assert out == {"branch": "001-alpha", "head": head, "kept": f"refs/agent-settings/put-aside/001-alpha/{head[:8]}"}
    assert_given_up(bot, head, number)
    assert drop(bot, question) == out and len(bot.events("closed")) == 1
    status = bot.ok("status")
    assert (status["action"], status["sdd_drive"]["next"]["spec"], status["pr"]) == ("start", "002-beta", None)
    bot.start("002-beta")
    assert bot.git("rev-parse", "002-beta") == bot.github.tip("main")


def test_drop_refuses_what_the_maintainer_did_not_choose(bot):
    question = asked_to_drop(bot, half_done)
    head = bot.git("rev-parse", "HEAD")

    def refused(reason: str, number: int = question) -> None:
        written = bot.record_file().read_bytes()
        drop(bot, number, reason)
        assert bot.record_file().read_bytes() == written and local_branch(bot, "001-alpha") == head
        assert put_aside_refs(bot) == {} and bot.git("branch", "--show-current") == "001-alpha"

    refused("usage", 999)
    refused("usage", bot.answered("merge-confirmation"))
    waiting = bot.ask("spec-change", background="還沒有回覆？")
    refused("not-ready", waiting)
    bot.refused("not-ready", "redo", "--spec", "001-alpha", "--question", question)
    write_tree(bot.workspace, {"left.txt": "left\n"})
    refused("busy")
    (bot.workspace / "left.txt").unlink()
    step = bot.start("001-alpha")
    refused("busy")
    bot.drive("abandon", "--id", str(step))
    push_other(bot, {"theirs.txt": "theirs\n"}, branch="001-alpha")  # the bot pushed nothing
    refused("remote-changed")
    git_run(bot.origin, "update-ref", "-d", "refs/heads/001-alpha")
    push_other(bot, {ALPHA: "# Feature Specification: back again\n"})  # not what the question was about
    refused("not-ready")


def test_redo_sees_that_main_has_finished_the_spec_meanwhile(bot):
    half_done(bot)
    change(ALPHA, "# Feature Specification: the second version\n")(bot)
    question, head = bot.answered("spec-change"), bot.git("rev-parse", "HEAD")
    finish_on_main(bot)
    bot.refused("not-ready", "redo", "--spec", "001-alpha", "--question", question)
    assert bot.git("rev-parse", "HEAD") == head


def test_a_spec_that_is_wanted_is_not_dropped(bot):
    half_done(bot)
    change(ALPHA, "# Feature Specification: the second version\n")(bot)
    drop(bot, bot.answered("spec-change"), "not-ready")


@pytest.mark.parametrize("words", [("--force-with-lease",), ("git", "switch", "main"), ("--stdin", "update-ref")],
                         ids=["a", "b", "c"])
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("state", [half_done, delivered])
def test_interrupted_giving_up_of_a_spec_is_taken_up_again(bot, words, after, state):
    if state is half_done and words == ("--force-with-lease",):
        return  # there is nothing on origin to delete
    question = asked_to_drop(bot, state)
    head = bot.git("rev-parse", "HEAD")
    if state is delivered:
        bot.github.prs[1]["state"] = "CLOSED"
    bot._interrupt = (lambda args: all(any(a.startswith(word) for a in args) for word in words), after)
    with pytest.raises(Interrupted):
        drop(bot, question)
    if state is delivered:  # the pull request is still recorded as open, so status leads back here
        status = bot.ok("status")
        assert (status["action"], status["answer"]["question"]) == ("spec-changed", question)
    drop(bot, question)
    assert_given_up(bot, head, 1 if state is delivered else None)
    assert bot.ok("status")["action"] == "final-report"


def test_a_spec_whose_delivery_was_interrupted_can_be_given_up(bot):
    finished(bot)
    bot.interrupt("create", after=True)
    with pytest.raises(Interrupted):
        bot.run("deliver", "--spec", "001-alpha")
    withdraw(bot)
    bot.ok("handover")
    question = bot.answered("spec-change", text="放下")
    drop(bot, question, "pr-open")
    bot.github.prs[1]["state"] = "CLOSED"
    head = bot.git("rev-parse", "HEAD")
    drop(bot, question)
    assert_given_up(bot, head, 1)


def test_a_handover_completes_what_an_interruption_left(bot):
    question = asked_to_drop(bot, half_done)
    head = bot.git("rev-parse", "HEAD")
    bot.interrupt("--stdin", "update-ref", after=True)
    with pytest.raises(Interrupted):
        drop(bot, question)
    bot.ok("handover")
    assert_given_up(bot, head, None)


def test_a_spec_that_was_given_up_can_begin_again(bot):
    question = asked_to_drop(bot, delivered)
    bot.github.prs[1]["state"] = "CLOSED"
    drop(bot, question)
    files = bot.spec_files("001-alpha", "tasks")
    files[f"{FOLDER}/tasks.md"] += "- [ ] T003 Do three\n"  # with the same tasks sdd-drive would know the old result
    push_other(bot, files)
    git_run(bot.source, "pull", "--quiet", "origin", "main")
    assert bot.ok("handover")["specs"] == ["001-alpha"]
    bot.ok("sync")
    assert bot.ok("status")["action"] == "start"
    assert bot.deliver_ready() == 2
    bot.ok("merge", "--spec", "001-alpha")
    assert bot.ok("status")["action"] == "final-report"


def test_the_maintainer_can_finish_a_spec_that_was_given_up(bot):
    drop(bot, asked_to_drop(bot, half_done, finish_alone))
    status = bot.ok("status")
    assert (status["action"], status["sdd_drive"]["next"]["spec"]) == ("not-handed-over-spec", "001-alpha")
    push_source(bot)
    bot.ok("handover")
    bot.ok("sync")
    for _ in range(8):
        status = bot.ok("status")
        following = status["sdd_drive"]["next"] or {}
        if status["action"] == "test":
            bot.drive("test", "--spec", "001-alpha", "--agent", "claude")
        elif status["action"] == "start":
            bot.finish(bot.start("001-alpha", following["phase"]),
                       *(["--convergence", "converged"] if following["phase"] == "check" else []))
        elif status["action"] == "sync":
            bot.ok("sync")
        else:
            break
    assert status["action"] == "final-report"
    bot.ok("report", "--final", "--sent")


def test_the_choice_for_an_implementation_does_not_count_for_the_next_one(bot):
    """The maintainer kept the old version; the spec is reopened and then changed to the very same new version again."""
    under_way(bot, True)
    original = (bot.source / ALPHA).read_bytes()
    change_the_spec(bot)
    bot.confirm("spec-version", text="以舊版合併")
    question = bot.events("question")[-1]["id"]
    bot.ok("merge", "--spec", "001-alpha")

    hand_over_documents(bot, {ALPHA: original})
    reopen(bot)
    bot.ok("handover")
    bot.ok("sync")
    bot.drive("abandon", "--id", str(bot.start("001-alpha")))
    assert bot.ok("status")["action"] == "start"
    push_other(bot, {ALPHA: "# Feature Specification: the second version\n"})
    bot.git("fetch", "--quiet", "origin")
    status = bot.ok("status")
    assert (status["action"], status["answer"]) == ("spec-changed", None)
    assert bot.module.facts_of(loaded(bot), "spec-change", "001-alpha") == bot.events("question")[-1]["covers"]
    bot.refused("not-ready", "redo", "--spec", "001-alpha", "--question", question)
    bot.refused("not-ready", *bot.confirm_args("spec-version", question))
    bot.confirm("spec-version", text="還是舊版")
    assert bot.ok("status")["action"] == "start"


def merge_and_reopen(bot, files: dict[str, str]) -> None:
    number = bot.deliver_ready()
    assert bot.ok("merge", "--spec", "001-alpha")["pr"] == number
    reopen(bot)


def drop_and_hand_over_again(bot, files: dict[str, str]) -> None:
    drop(bot, asked_to_drop(bot, half_done))
    push_other(bot, {**bot.spec_files("001-alpha", "tasks"), **files})
    git_run(bot.source, "pull", "--quiet", "origin", "main")


@pytest.mark.parametrize("end", [merge_and_reopen, drop_and_hand_over_again])
def test_an_answer_about_open_items_does_not_count_for_the_next_implementation(bot, monkeypatch, end):
    """The file is the same as before, but the maintainer has to be asked again."""
    action, kind = "checklists", "checklist"
    drive = bot.drive
    monkeypatch.setattr(bot, "drive", lambda *args: drive(*args, *(["--ignore-checklists"] if args[0] == "start" else [])))
    files = {f"{FOLDER}/checklists/a.md": "# A\n\n- [ ] CHK001 Is it clear?\n"}
    bot.commit_source(files, push=True)
    bot.ok("handover")
    bot.answered(kind, text="照做")
    covers = bot.events("question")[-1]["covers"]
    assert bot.ok("status")["answer"]["text"] == "照做"
    end(bot, files)
    bot.ok("handover")
    bot.ok("sync")
    status = bot.ok("status")
    assert (status["action"], status["answer"]) == (action, None)
    assert bot.module.facts_of(loaded(bot), kind, "001-alpha") == covers

    question = bot.answered(kind, text="這次也照做")
    status = bot.ok("status")
    assert (status["action"], status["answer"]["question"]) == (action, question)


def loaded(bot):
    """The Work of the project, for what no command prints."""
    work = bot.module.Work(bot.source)
    work.load()
    return work


# ------------------------------------------------------------ every state and every new handover has a way on

TEMPLATE = ".specify/templates/spec-template.md"
AGAIN = "# Feature Specification: again\n"


def merged_documents(bot) -> None:
    docs_open(bot)
    assert bot.github.merge(1, "squash")


def docs_waiting(bot) -> None:
    hand_over_documents(bot, {ALPHA: ONE, CONSTITUTION: "# Constitution\n\nNew.\n"})
    bot.ok("docs")


def docs_open(bot) -> None:
    docs_waiting(bot)
    bot.ok("deliver", "--docs")


def merged_spec(bot) -> None:
    bot.deliver_ready()
    assert bot.github.merge(1, "squash")


def all_done(bot) -> None:
    bot.deliver_ready()
    bot.ok("merge", "--spec", "001-alpha")


def on_main(bot) -> None:
    bot.ok("handover")


DOCS_STATES = [docs_waiting, docs_open, merged_documents]
WALK_STATES = [on_main, *DOCS_STATES, *STATES, merged_spec, all_done]


def take_main(bot) -> None:
    git_run(bot.source, "fetch", "--quiet", "origin")
    git_run(bot.source, "merge", "--quiet", "--no-edit", "-X", "ours", "origin/main")


def on_both_sides(edit):
    """The maintainer takes over main, makes the change and pushes it."""
    def both(bot) -> None:
        take_main(bot)
        edit(bot)
        git_run(bot.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    both.__name__ = f"{edit.__name__}_and_push"
    return both


def writes(name: str, files: dict[str, str]):
    def by_the_maintainer(bot) -> None:
        bot.commit_source(files)
    by_the_maintainer.__name__ = name
    return by_the_maintainer


def give_up_alone(bot) -> None:
    git_run(bot.source, "rm", "-r", "--quiet", FOLDER)
    git_commit_all(bot.source, "withdraw it")


def rename_alone(bot) -> None:
    git_run(bot.source, "mv", FOLDER, "specs/005-renamed")
    git_commit_all(bot.source, "rename it")


def against_main(bot) -> None:
    bot.commit_source({ALPHA: AGAIN})
    push_other(bot, {ALPHA: "# Feature Specification: theirs\n"})


def stop_first(bot) -> None:
    bot.ok("stop", "--reason", "pause")


def nothing(bot) -> None:
    pass


only_code = writes("only_code", {"app.txt": "only code\n"})
later_spec = writes("later_spec", {"specs/002-new/spec.md": "# Feature Specification: new\n"})
earlier_spec = writes("earlier_spec", {"specs/000-early/spec.md": "# Feature Specification: early\n"})
a_document = writes("a_document", {TEMPLATE: "# Another template\n"})
constitution = writes("constitution", {CONSTITUTION: "# Constitution\n\nNewer.\n"})
this_spec = writes("this_spec", {ALPHA: AGAIN})
OTHER_CHANGES = [nothing, only_code, later_spec, earlier_spec, a_document, constitution, stop_first]
SPEC_CHANGES = [this_spec, on_both_sides(this_spec), against_main, give_up_alone, on_both_sides(give_up_alone),
                on_both_sides(rename_alone), finish_alone, on_both_sides(finish_alone)]
# The choices of the maintainer matter only for a change of the spec that is under way.
WALKS = [(state, edit, True) for state in WALK_STATES for edit in [*OTHER_CHANGES, *SPEC_CHANGES]]
WALKS += [(state, edit, False) for state in STATES for edit in SPEC_CHANGES]


class Walk:
    """Does what status says, as the bot, until the final report or until only the maintainer can go on. An action that
    is refused, or that changes nothing, is a dead end and fails. other_way: the maintainer chooses the new version, or
    to give the spec up; otherwise they go on with what there is."""

    def __init__(self, bot, other_way: bool):
        self.bot, self.other_way, self.actions = bot, other_way, []

    def everything(self) -> str:
        bot = self.bot
        refs = [bot.git("for-each-ref", "--format=%(HEAD) %(refname) %(objectname)", cwd=folder)
                for folder in (bot.workspace, bot.origin)]
        state = bot.workspace / ".specify" / "sdd-drive" / "state.json"
        return repr([refs, bot.events(), bot.github.prs, state.read_bytes() if state.exists() else None])

    def go(self) -> str:
        """final-report, or the red line that stopped it."""
        before = self.everything()
        for _ in range(40):
            status = self.bot.ok("status")
            action = status["action"]
            self.actions.append(action)
            stopped = self.act(action.replace("-", "_"), status)
            if stopped:
                return stopped
            after = self.everything()
            assert after != before, f"nothing changed: {self.actions}"
            before = after
        raise AssertionError(f"no end: {self.actions}")

    def ok(self, *args) -> dict:
        result = self.bot.run(*args)
        assert result.code == 0, (self.actions, args[:3], result.out)
        return result.out

    def act(self, action: str, status: dict) -> str | None:
        handler = getattr(self, action, None)
        assert handler is not None, (self.actions, status["sdd_drive"])
        return handler(status)

    def final_report(self, status: dict) -> str:
        return "final-report"

    def not_handed_over_spec(self, status: dict) -> str:
        return "not-handed-over-spec"

    def sync(self, status: dict) -> None:
        self.ok("sync")

    def docs(self, status: dict) -> str | None:
        result = self.bot.run("docs")
        if result.out.get("reason") == "docs-conflict":
            return "docs-conflict"
        assert result.code == 0, (self.actions, result.out)
        if result.out["needed"]:
            self.ok("deliver", "--docs")
        else:
            assert self.bot.ok("status")["action"] != "docs", self.actions
        return None

    def start(self, status: dict) -> None:
        bot, following = self.bot, status["sdd_drive"]["next"]
        spec, phase = following["spec"], following["phase"]
        step = bot.start(spec, phase)
        if phase in ("plan", "tasks"):
            name = f"specs/{spec}/{phase}.md"
            write_tree(bot.workspace, {name: bot.spec_files(spec, "tasks")[name] + f"\nMade in step {step}.\n"})
        elif phase == "implement":
            tasks = bot.workspace / "specs" / spec / "tasks.md"
            if b"- [ ]" in tasks.read_bytes():
                tasks.write_bytes(tasks.read_bytes().replace(b"- [ ]", b"- [x]"))
                write_tree(bot.workspace, {f"src/{spec}-{step}.txt": "code\n"})
        if bot.git("status", "--porcelain"):
            git_commit_all(bot.workspace, phase)
        result = bot.finish(step, *(["--convergence", "converged"] if phase == "check" else []))
        assert result["outcome"] == "succeeded", (self.actions, result)

    def test(self, status: dict) -> None:
        assert self.bot.drive("test", "--spec", status["sdd_drive"]["next"]["spec"], "--agent", "claude")["passed"]

    def deliver(self, status: dict) -> None:
        self.ok("deliver", "--spec", self.bot.git("branch", "--show-current"))

    def pr(self, status: dict) -> str | None:
        bot, number, target = self.bot, status["pr"]["number"], status["pr"]["spec"] or "docs"
        about = ["--docs"] if target == "docs" else ["--spec", target]
        if status["pr"]["state"] == "OPEN":
            pr = bot.github.prs[number]
            if not pr["statusCheckRollup"]:
                bot.github.check(number)
            bot.judge_all(target)
            failed = {name for name, result in bot.conditions(target).items() if result != "pass"}
            if failed == {"content"}:
                left = bot.run("docs").out
                if left.get("reason") == "docs-conflict":
                    return "docs-conflict"
                assert left["needed"] is False, self.actions
                pr["state"] = "CLOSED"  # the maintainer, because nothing is left to merge
                return None
            if failed:
                assert failed == {"pull-request"} and pr["mergeable"] == "CONFLICTING", (self.actions, failed)
                return "conflict"
        result = bot.run("merge", *about)
        assert result.code == 0 or bot.github.prs[number]["mergeable"] == "CONFLICTING", (self.actions, result.out)
        return None

    def spec_changed(self, status: dict) -> None:
        bot = self.bot
        spec = ([*status["unwanted"], bot.git("branch", "--show-current")])[0]
        question = bot.answered("spec-change", spec)
        about = ["--spec", spec, "--question", question]
        if status["unwanted"] and self.other_way:
            if status["pr"] and status["pr"]["state"] == "OPEN":
                bot.refused("pr-open", "drop", *about)
                bot.github.prs[status["pr"]["number"]]["state"] = "CLOSED"  # the maintainer
            self.ok("drop", *about)
        elif self.other_way and bot.run("redo", *about).code == 0:
            pass
        else:  # also when the maintainer deleted spec.md, because then there is nothing to do again
            self.ok(*bot.confirm_args("spec-version", question, spec))


# Where the maintainer has to act in their own project, and what they do there before they hand over again.
def withdraw_everywhere(bot) -> None:
    push_other(bot, {"moved.txt": "moved\n"})
    other = bot.tmp / "other"
    git_run(other, "rm", "-r", "--quiet", "--ignore-unmatch", FOLDER)
    git_commit_all(other, "withdraw it")
    git_run(other, "push", "--quiet", "origin", "HEAD:refs/heads/main")


def give_it_up(bot) -> None:
    """The pull request cannot be merged, and the maintainer changes their mind about going on."""
    question = bot.answered("spec-change", text="放下")
    bot.github.prs[bot.ok("status")["pr"]["number"]]["state"] = "CLOSED"
    bot.ok("drop", "--spec", "001-alpha", "--question", question)


def take_their_own_version(bot) -> None:
    """Main gets the version that was implemented."""
    take_main(bot)
    git_run(bot.source, "push", "--quiet", "origin", "HEAD:refs/heads/main")


RED_LINES = {  # (the change, the red line): what the maintainer does
    ("give_up_alone", "docs-conflict"): withdraw_everywhere,
    ("against_main", "docs-conflict"): take_main,
    ("against_main", "conflict"): take_their_own_version,
    ("finish_alone", "not-handed-over-spec"): push_source,
    ("give_up_alone_and_push", "conflict"): give_it_up,
    ("rename_alone_and_push", "conflict"): give_it_up,
    ("finish_alone_and_push", "conflict"): give_it_up,
}


@pytest.mark.parametrize("state, edit, other_way", [
    pytest.param(*walk, id=f"{walk[0].__name__}-{walk[1].__name__}-{'other' if walk[2] else 'same'}") for walk in WALKS])
def test_every_state_and_change_has_a_way_to_the_end(bot, state, edit, other_way):
    bot.quick = True
    state(bot)
    edit(bot)
    bot.ok("handover")
    walk = Walk(bot, other_way)
    stopped = walk.go()
    if stopped != "final-report":
        assert (edit.__name__, stopped) in RED_LINES, walk.actions
        RED_LINES[edit.__name__, stopped](bot)
        bot.ok("handover")
        assert walk.go() == "final-report", walk.actions
    assert not [pr for pr in bot.github.prs.values() if pr["state"] == "OPEN"]
    assert bot.git("branch", "--show-current") == "main" and bot.git("status", "--porcelain") == ""
    bot.ok("report", "--final")
    bot.ok("report", "--final", "--sent")


def test_every_action_of_the_contract_is_reached_by_a_test():
    contract = (REPO_ROOT / "specs" / "022-bot-supervision" / "contracts" / "cli.md").read_text(encoding="utf-8")
    table = contract.split("## status 的 `action`", 1)[1].split("## PR", 1)[0]
    actions = {name for line in table.splitlines() if line.startswith("| `") and not line.startswith("| `action`")
               for name in re.findall(r"`([a-z-]+)`", line.split("|")[1])}
    actions.remove("plan-input")  # removed by specs/028-sdd-drive-trim
    assert len(actions) > 15
    tests = "".join((REPO_ROOT / "tests" / "unit" / name).read_text(encoding="utf-8")
                    for name in ("test_supervise.py", "test_supervise_git.py"))
    reached = set(re.findall(r'read_status\(bot, "([a-z-]+)"\)|\["action"\] == "([a-z-]+)"', tests))
    assert actions <= {name for pair in reached for name in pair}
