"""Read-only scan of the old project: files, show, exclusions, secrets and the zero-write guarantee.

Contract: specs/012-rebuild-from-specs/contracts/cli.md and data-model.md. Every fake secret is put together at run
time; none is a real credential.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import (
    OLD_CONSTITUTION,
    OLD_SPEC,
    keep_all_progress,
    make_rebuild_new,
    make_rebuild_old,
    run_rebuild,
    tree_snapshot,
)

pytestmark = pytest.mark.usefixtures("export_env")

SPEC = OLD_SPEC.format(name="alpha")


def fake_secret_line() -> str:
    return "api" + "_key = " + "FAKE" + "value123"


@pytest.fixture
def pair(tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-alpha": SPEC, "002-beta": OLD_SPEC.format(name="beta")})
    new = make_rebuild_new(tmp_path)
    return old, new


def test_files_lists_readable_files_and_excludes_the_rest(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-a": SPEC}, extra={
        "src/app.py": "print(1)\n", "node_modules/x/index.js": "x\n", "dist/out.js": "y\n",
        "logo.png": b"\x89PNG\x00", "package-lock.json": "{}\n", ".env": "A=1\n",
        "specs/001-a/plan.md": "# plan\n", "data.bin": b"\x00\x01",
    })
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    assert result.code == 0
    paths = [f["path"] for f in result.out["files"]]
    assert "src/app.py" in paths and "specs/001-a/spec.md" in paths and ".specify/memory/constitution.md" in paths
    for gone in ("node_modules/x/index.js", "dist/out.js", "logo.png", "package-lock.json", ".env",
                 "specs/001-a/plan.md", "data.bin"):
        assert gone not in paths
    skipped = result.out["skipped"]
    assert skipped["dependency"] == 1 and skipped["build"] == 1 and skipped["secret"] == 1
    assert skipped["planning"] == 1 and skipped["generated"] == 1
    assert result.out["secret_files"] == [".env"]


def test_files_scope_keeps_documents_and_rejects_bad_scopes(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-a": SPEC}, extra={"src/a.py": "a\n", "lib/b.py": "b\n"})
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old), "--scope", "src")
    paths = [f["path"] for f in result.out["files"]]
    assert "src/a.py" in paths and "lib/b.py" not in paths and "specs/001-a/spec.md" in paths
    for bad in ("nope", "../x", "node_modules"):
        bad_result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old), "--scope", bad)
        assert bad_result.code == 1 and bad_result.out["reason"] == "usage"


def test_too_large_lists_only_documents(sdd_rebuild, tmp_path, monkeypatch):
    monkeypatch.setattr(sdd_rebuild, "MAX_FILES", 3)
    old = make_rebuild_old(tmp_path, specs={"001-a": SPEC}, extra={f"src/f{i}.py": "x\n" for i in range(6)})
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    assert result.out["too_large"] is True
    assert sorted(f["path"] for f in result.out["files"]) == [".specify/memory/constitution.md", "specs/001-a/spec.md"]


def test_masked_flag_and_show_withholds_secret_lines(sdd_rebuild, tmp_path):
    line = fake_secret_line()
    old = make_rebuild_old(tmp_path, extra={"src/conf.py": f"a = 1\n{line}\nb = 2\n"})
    new = make_rebuild_new(tmp_path)
    files = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    entry = next(f for f in files.out["files"] if f["path"] == "src/conf.py")
    assert entry["masked"] is True
    shown = run_rebuild(sdd_rebuild, new, "show", "src/conf.py", "--old", str(old))
    assert shown.code == 0 and shown.out["from"] == "old"
    assert shown.out["text"] == "a = 1\n[line 2 withheld: looks like a secret]\nb = 2\n"
    assert "FAKEvalue123" not in shown.raw.decode()
    assert shown.out["withheld"] == [2] and shown.out["lines"] == 4
    part = run_rebuild(sdd_rebuild, new, "show", "src/conf.py", "--old", str(old), "--lines", "1-1")
    assert part.out["text"] == "a = 1" and part.out["range"] == [1, 1] and part.out["withheld"] == []


def test_private_key_is_withheld_whole(sdd_rebuild, tmp_path):
    key = "-----BEGIN " + "RSA PRIVATE KEY-----\nAAAA\nBBBB\n-----END " + "RSA PRIVATE KEY-----\n"
    old = make_rebuild_old(tmp_path, extra={"k.txt": "before\n" + key + "after\n"})
    new = make_rebuild_new(tmp_path)
    shown = run_rebuild(sdd_rebuild, new, "show", "k.txt", "--old", str(old))
    assert "AAAA" not in shown.raw.decode() and "BBBB" not in shown.raw.decode()
    assert shown.out["withheld"] == [2, 3, 4, 5]


def test_show_refuses_unreadable_files_without_opening_secret_files(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, extra={".env": "TOKEN=" + "abc123def456\n", "node_modules/a.js": "a\n"})
    new = make_rebuild_new(tmp_path)
    for path, category in ((".env", "secret"), ("node_modules/a.js", "dependency"), ("nothing.txt", "missing")):
        result = run_rebuild(sdd_rebuild, new, "show", path, "--old", str(old))
        assert result.code == 1 and result.out["reason"] == "not-readable" and result.out["category"] == category


def test_old_failures_use_check_reasons(sdd_rebuild, tmp_path):
    new = make_rebuild_new(tmp_path)
    missing = run_rebuild(sdd_rebuild, new, "files", "--old", str(tmp_path / "nope"))
    assert (missing.code, missing.out["reason"]) == (3, "old-missing")
    none = run_rebuild(sdd_rebuild, new, "files")
    assert (none.code, none.out["reason"]) == (3, "old-required")
    twice = run_rebuild(sdd_rebuild, new, "files", "--old", "a", "--old", "b")
    assert (twice.code, twice.out["reason"]) == (1, "usage")


def test_work_with_git_repository_uses_git_ignore(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, git=True, extra={".gitignore": "secret-notes/\n", "secret-notes/n.txt": "n\n",
                                                      "src/a.py": "a\n"})
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    paths = [f["path"] for f in result.out["files"]]
    assert "src/a.py" in paths and "secret-notes/n.txt" not in paths


@pytest.mark.parametrize("git,ignore", [(False, ""), (True, ""), (True, "specs/\n")])
def test_every_canonical_spec_is_readable_whatever_is_excluded(sdd_rebuild, tmp_path, git, ignore):
    old = make_rebuild_old(tmp_path, git=git, specs={"001-alpha": SPEC, "build": SPEC, "vendor": SPEC},
                           extra={".gitignore": ignore, "specs/build/out.txt": "x\n", "src/a.py": "a\n"})
    new = make_rebuild_new(tmp_path)
    checked = run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    documents = {d["path"] for d in checked.out["old"]["documents"]}
    assert {"specs/001-alpha/spec.md", "specs/build/spec.md", "specs/vendor/spec.md"} <= documents
    for scope in ((), ("--scope", "src")):
        listed = run_rebuild(sdd_rebuild, new, "files", "--old", str(old), *scope)
        paths = {f["path"] for f in listed.out["files"]}
        assert documents <= paths and "specs/build/out.txt" not in paths
    for path in sorted(documents):
        shown = run_rebuild(sdd_rebuild, new, "show", path, "--old", str(old))
        assert shown.code == 0 and shown.out["from"] == "old"


def link(path: Path, target: str) -> None:
    """A relative symbolic link to a file; the test is skipped where the platform does not allow one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(Path(target))
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be created here")


LINK_TARGETS = [
    (".env", "secret"),
    (".ssh/notes.txt", "secret"),
    ("specs/001-alpha/plan.md", "planning"),
    ("node_modules/x/index.js", "dependency"),
    ("dist/out.js", "build"),
    (".claude/settings.txt", "tooling"),
    ("package-lock.json", "generated"),
]


@pytest.mark.parametrize("git", [False, True])
@pytest.mark.parametrize("target,category", LINK_TARGETS)
def test_a_link_is_judged_by_its_target_before_it_is_opened(sdd_rebuild, tmp_path, monkeypatch, git, target, category):
    value = "plain" + "Value987"
    old = make_rebuild_old(tmp_path, git=git, specs={"001-alpha": SPEC}, extra={target: f"{value}\n"})
    link(old / "settings.txt", target)
    link(old / "chained.txt", "settings.txt")
    new = make_rebuild_new(tmp_path)
    opened = []
    real_open = open

    def spy(file, *args, **kwargs):
        opened.append(Path(file).name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(sdd_rebuild, "open", spy, raising=False)
    listed = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    paths = [f["path"] for f in listed.out["files"]]
    assert "README.md" in paths and "settings.txt" not in paths and "chained.txt" not in paths
    for path in ("settings.txt", "chained.txt"):
        shown = run_rebuild(sdd_rebuild, new, "show", path, "--old", str(old))
        assert shown.code == 1 and shown.out["reason"] == "not-readable" and shown.out["category"] == category
        assert value not in shown.raw.decode()
    assert "README.md" in opened and not {"settings.txt", "chained.txt"} & set(opened)


@pytest.mark.parametrize("git", [False, True])
def test_a_link_to_a_readable_file_stays_readable_and_one_to_outside_does_not(sdd_rebuild, tmp_path, git):
    old = make_rebuild_old(tmp_path, git=git, extra={"src/a.py": "a\n"})
    (tmp_path / "outside.txt").write_text("o\n")
    link(old / "good.txt", "src/a.py")
    link(old / "rules.txt", ".specify/memory/constitution.md")
    link(old / "bad.txt", "../outside.txt")
    new = make_rebuild_new(tmp_path)
    paths = [f["path"] for f in run_rebuild(sdd_rebuild, new, "files", "--old", str(old)).out["files"]]
    assert "good.txt" in paths and "rules.txt" in paths and "bad.txt" not in paths
    assert run_rebuild(sdd_rebuild, new, "show", "good.txt", "--old", str(old)).out["text"] == "a\n"


def test_a_link_to_a_file_git_ignores_is_ignored(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, git=True, extra={".gitignore": "private/\n", "private/n.txt": "n\n"})
    link(old / "note.txt", "private/n.txt")
    new = make_rebuild_new(tmp_path)
    shown = run_rebuild(sdd_rebuild, new, "show", "note.txt", "--old", str(old))
    assert shown.out["reason"] == "not-readable" and shown.out["category"] == "ignored"


@pytest.mark.parametrize("git", [False, True])
def test_no_command_writes_to_the_old_project(sdd_rebuild, tmp_path, git):
    old = make_rebuild_old(tmp_path, git=git, specs={"001-alpha": SPEC},
                           extra={"src/a.py": "a\n", ".sdd-export/nutrients.json": "{}\n"})
    new = make_rebuild_new(tmp_path)
    before = tree_snapshot(old, ())
    mtimes = {p: p.stat().st_mtime_ns for p in old.rglob("*")}
    progress = keep_all_progress(old, ["001-alpha"])
    run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    run_rebuild(sdd_rebuild, new, "show", "src/a.py", "--old", str(old))
    assert run_rebuild(sdd_rebuild, new, "save", stdin=progress).code == 0
    run_rebuild(sdd_rebuild, new, "preview")
    run_rebuild(sdd_rebuild, new, "save", "--refresh-source", stdin=progress)
    run_rebuild(sdd_rebuild, new, "clear")
    assert tree_snapshot(old, ()) == before
    assert {p: p.stat().st_mtime_ns for p in old.rglob("*")} == mtimes
    assert not (old / ".sdd-rebuild").exists()


def test_same_project_is_decided_without_case_on_windows(sdd_rebuild, tmp_path, monkeypatch):
    new = make_rebuild_new(tmp_path)
    monkeypatch.setattr(sdd_rebuild, "fold_case", lambda: True)
    swapped = Path(str(new).swapcase()) if str(new).swapcase() != str(new) else new
    assert sdd_rebuild.relation(new, swapped) == "same"
    assert sdd_rebuild.relation(new, new / "inner") == "old-inside-new"
    assert sdd_rebuild.relation(new / "inner", new) == "new-inside-old"


def test_output_uses_slashes_and_lf(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-a": SPEC}, extra={"src/deep/a.py": "a\n"})
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    assert b"\r" not in result.raw and b"\\\\" not in result.raw
    assert "src/deep/a.py" in [f["path"] for f in result.out["files"]]


@pytest.mark.parametrize("git", [False, True])
def test_a_name_that_is_not_utf8_is_excluded_and_output_stays_json(sdd_rebuild, tmp_path, git):
    old = make_rebuild_old(tmp_path, git=git, extra={"src/a.py": "a\n"})
    try:
        with open(os.path.join(os.fsencode(old), b"bad-\xff.txt"), "wb") as handle:
            handle.write(b"x\n")
        os.mkdir(os.path.join(os.fsencode(old), b"dir-\xfe"))
        with open(os.path.join(os.fsencode(old), b"dir-\xfe", b"in.txt"), "wb") as handle:
            handle.write(b"y\n")
    except (OSError, UnicodeError):  # Windows refuses the bytes with UnicodeDecodeError
        pytest.skip("the platform cannot create a file name that is not UTF-8")
    new = make_rebuild_new(tmp_path)
    for args in (("check",), ("files",)):
        result = run_rebuild(sdd_rebuild, new, *args, "--old", str(old))
        assert result.code == 0
    files = run_rebuild(sdd_rebuild, new, "files", "--old", str(old)).out
    paths = [f["path"] for f in files["files"]]
    assert "src/a.py" in paths and not any("\udcff" in p or "bad-" in p or "dir-" in p for p in paths)
    assert files["skipped"]["ignored"] >= 1


def test_a_fifo_is_ignored_and_never_opened(sdd_rebuild, tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("os.mkfifo is not available")
    old = make_rebuild_old(tmp_path, extra={"src/a.py": "a\n"})
    os.mkfifo(old / "pipe")
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    assert result.code == 0
    assert "pipe" not in [f["path"] for f in result.out["files"]]
    assert result.out["skipped"]["ignored"] >= 1


def add_spec_not_utf8(project: Path) -> None:
    """specs/002-<byte 0xff>/spec.md; skips the test where the platform cannot create such a name."""
    folder = os.path.join(os.fsencode(project), b"specs", b"002-\xff")
    try:
        os.makedirs(folder)
        with open(os.path.join(folder, b"spec.md"), "wb") as handle:
            handle.write(SPEC.encode("utf-8"))
    except (OSError, UnicodeError):
        pytest.skip("the platform cannot create a file name that is not UTF-8")


def assert_encodable(result) -> None:
    """Every string of the output, once loaded, can be written as UTF-8 again."""
    json.dumps(result.out, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("git", [False, True])
def test_a_spec_folder_that_is_not_utf8_is_irregular(sdd_rebuild, tmp_path, git):
    old = make_rebuild_old(tmp_path, git=git, specs={"001-alpha": SPEC})
    add_spec_not_utf8(old)
    new = make_rebuild_new(tmp_path)

    check = run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    assert check.code == 0
    assert_encodable(check)
    assert check.out["old"]["irregular"] == [{"path": "specs/002-\\udcff/spec.md", "why": "encoding"}]
    assert [d["path"] for d in check.out["old"]["documents"]] == [
        ".specify/memory/constitution.md", "specs/001-alpha/spec.md"]

    files = run_rebuild(sdd_rebuild, new, "files", "--old", str(old))
    assert files.code == 0
    assert_encodable(files)
    assert not any("002-" in f["path"] for f in files.out["files"])

    saved = run_rebuild(sdd_rebuild, new, "save", stdin=keep_all_progress(old, ["001-alpha"]))
    assert saved.code == 0


@pytest.mark.parametrize("git", [False, True])
def test_arguments_that_are_not_utf8_are_refused_with_a_reason(sdd_rebuild, tmp_path, git):
    old = make_rebuild_old(tmp_path, git=git, specs={"001-alpha": SPEC})
    add_spec_not_utf8(old)
    new = make_rebuild_new(tmp_path)
    for args, reason, category in (
        (("show", "specs/002-\udcff/spec.md", "--old", str(old)), "not-readable", "ignored"),
        (("show", "gone-\udcff.txt", "--old", str(old)), "not-readable", "missing"),
        (("files", "--scope", "specs/002-\udcff", "--old", str(old)), "usage", None),
        (("check", "--old", str(tmp_path / "old-\udcff")), "usage", None),
        (("files", "--old", str(tmp_path / "old-\udcff")), "usage", None),
        (("show", "README.md", "--old", str(tmp_path / "old-\udcff")), "usage", None),
    ):
        result = run_rebuild(sdd_rebuild, new, *args)
        assert (result.code, result.out["reason"], result.out.get("category")) == (1, reason, category), args
        assert_encodable(result)


def test_an_old_project_that_resolves_to_a_path_that_is_not_utf8_is_shown(sdd_rebuild, tmp_path):
    holder = os.path.join(os.fsencode(tmp_path), b"holder-\xff")
    try:
        os.mkdir(holder)
        (tmp_path / "link").symlink_to(os.fsdecode(holder), target_is_directory=True)
    except (OSError, UnicodeError):
        pytest.skip("the platform cannot create such a folder or link")
    make_rebuild_old(Path(os.fsdecode(holder)), name="old", specs={"001-alpha": SPEC})
    new = make_rebuild_new(tmp_path)
    result = run_rebuild(sdd_rebuild, new, "check", "--old", str(tmp_path / "link" / "old"))
    assert result.code == 0
    assert_encodable(result)
    assert result.out["old"]["path"].endswith("holder-\\udcff/old")


def test_a_new_project_with_a_spec_folder_that_is_not_utf8_still_gets_json(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-alpha": SPEC})
    new = make_rebuild_new(tmp_path)
    add_spec_not_utf8(new)
    progress = keep_all_progress(old, ["001-alpha"])
    assert run_rebuild(sdd_rebuild, new, "save", stdin=progress).code == 0
    check = run_rebuild(sdd_rebuild, new, "check")
    assert check.code == 0 and check.out["changed"] == []
    assert_encodable(check)
    claim = run_rebuild(sdd_rebuild, new, "claim", "bad-\udcff")
    assert claim.code == 1 and claim.out["reason"] == "no-progress"


def test_progress_text_that_cannot_be_utf8_is_invalid(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-alpha": SPEC})
    new = make_rebuild_new(tmp_path)
    progress = {**keep_all_progress(old, ["001-alpha"]), "old_project": "old-\ud800"}
    result = run_rebuild(sdd_rebuild, new, "save", stdin=json.dumps(progress))
    assert result.code == 1 and result.out["reason"] == "invalid"
    assert not (new / ".specify" / "sdd-rebuild").exists()
