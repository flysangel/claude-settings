"""Unit tests for home/skills/sdd-rebuild/scripts/sdd_rebuild.py: check, save, preview, claim, verify, focus, clear.

The contract is specs/009-rebuild-from-specs/contracts/cli.md and data-model.md. Old and new projects are fake
projects under tmp_path; HOME points at a temporary folder (the export_env fixture).
"""

from __future__ import annotations

import copy
import json

import pytest

from conftest import (
    OLD_CONSTITUTION,
    OLD_SPEC,
    WRITTEN_CONSTITUTION,
    keep_all_progress,
    make_rebuild_new,
    make_rebuild_old,
    run_rebuild,
    simulate_constitution,
    simulate_specify,
    tree_snapshot,
    write_tree,
)

pytestmark = pytest.mark.usefixtures("export_env")

NOW = "2026-12-15T08:00:00Z"
SPECS = {"001-alpha": OLD_SPEC.format(name="alpha"), "002-beta": OLD_SPEC.format(name="beta"),
         "003-gamma": OLD_SPEC.format(name="gamma")}


@pytest.fixture(autouse=True)
def fixed_time(sdd_rebuild, monkeypatch):
    monkeypatch.setattr(sdd_rebuild, "utc_now", lambda: NOW)


@pytest.fixture
def pair(tmp_path):
    return make_rebuild_old(tmp_path, specs=SPECS), make_rebuild_new(tmp_path)


def save(module, new, progress, *flags):
    return run_rebuild(module, new, "save", *flags, stdin=progress)


def confirmed(progress):
    progress = copy.deepcopy(progress)
    progress["phase"] = "confirmed"
    progress["stage"] = "summary"
    return progress


def start(module, old, new, names=("001-alpha", "002-beta", "003-gamma"), **overrides):
    progress = keep_all_progress(old, list(names), **overrides)
    assert save(module, new, progress).code == 0
    return progress


# ------------------------------------------------------------------- check


def test_check_reports_documents_and_start(sdd_rebuild, pair):
    old, new = pair
    result = run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    assert result.code == 0
    assert result.out["old"]["state"] == "ok" and result.out["next"]["step"] == "start"
    assert [d["path"] for d in result.out["old"]["documents"]] == [
        ".specify/memory/constitution.md", "specs/001-alpha/spec.md", "specs/002-beta/spec.md", "specs/003-gamma/spec.md"]
    assert all(len(d["sha256"]) == 64 for d in result.out["old"]["documents"])
    assert result.out["progress"] == "none"


def test_irregular_documents_are_listed_with_a_reason(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, constitution="# [PROJECT_NAME] Constitution\n[PRINCIPLE_1_NAME]\n",
                           specs={"001-a": "  \n", "002-b": "# [FEATURE NAME]\n", "003-c": OLD_SPEC.format(name="c")})
    (old / "specs" / "004-d").mkdir()
    (old / "specs" / "004-d" / "spec.md").write_bytes(b"\xff\xfe bad")
    new = make_rebuild_new(tmp_path)
    out = run_rebuild(sdd_rebuild, new, "check", "--old", str(old)).out["old"]
    assert {i["path"]: i["why"] for i in out["irregular"]} == {
        ".specify/memory/constitution.md": "template", "specs/001-a/spec.md": "empty",
        "specs/002-b/spec.md": "template", "specs/004-d/spec.md": "encoding"}
    assert [d["path"] for d in out["documents"]] == ["specs/003-c/spec.md"]


def test_sha256_ignores_line_ending(sdd_rebuild, tmp_path):
    lf = make_rebuild_old(tmp_path, name="lf", specs={"001-a": "# a\nline\n"})
    crlf = make_rebuild_old(tmp_path, name="crlf", specs={"001-a": "# a\r\nline\r\n"})
    new = make_rebuild_new(tmp_path)
    one = run_rebuild(sdd_rebuild, new, "check", "--old", str(lf)).out["old"]["documents"][1]["sha256"]
    two = run_rebuild(sdd_rebuild, new, "check", "--old", str(crlf)).out["old"]["documents"][1]["sha256"]
    assert one == two


@pytest.mark.parametrize("setup,reason,code", [
    ("nospeckit", "speckit-missing", 3),
    ("noold", "old-required", 3),
    ("missing", "old-missing", 3),
    ("file", "old-not-folder", 3),
    ("empty", "old-empty", 3),
    ("same", "same-project", 3),
    ("inside", "old-inside-new", 3),
    ("outside", "new-inside-old", 3),
])
def test_check_reasons(sdd_rebuild, tmp_path, setup, reason, code):
    new = make_rebuild_new(tmp_path) if setup != "nospeckit" else tmp_path / "plain"
    if setup == "nospeckit":
        new.mkdir()
    args = ["--old", str(make_rebuild_old(tmp_path))]
    if setup == "noold":
        args = []
    elif setup == "missing":
        args = ["--old", str(tmp_path / "nowhere")]
    elif setup == "file":
        (tmp_path / "f.txt").write_text("x")
        args = ["--old", str(tmp_path / "f.txt")]
    elif setup == "empty":
        (tmp_path / "void").mkdir()
        args = ["--old", str(tmp_path / "void")]
    elif setup == "same":
        args = ["--old", str(new)]
    elif setup == "inside":
        (new / "old-inside").mkdir()
        write_tree(new / "old-inside", {"a.txt": "a\n"})
        args = ["--old", str(new / "old-inside")]
    elif setup == "outside":
        args = ["--old", str(tmp_path)]
    result = run_rebuild(sdd_rebuild, new, "check", *args)
    assert (result.code, result.out["reason"]) == (code, reason)


def test_leftovers_are_only_named(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, extra={".sdd-export/nutrients.json": "{not json", ".sdd-rebuild/lineage.json": "x"})
    new = make_rebuild_new(tmp_path)
    before = tree_snapshot(old)
    out = run_rebuild(sdd_rebuild, new, "check", "--old", str(old)).out["old"]
    assert out["leftovers"] == [".sdd-export", ".sdd-rebuild/lineage.json"]
    assert tree_snapshot(old) == before
    files = run_rebuild(sdd_rebuild, new, "files", "--old", str(old)).out["files"]
    assert not any(f["path"].startswith((".sdd-export", ".sdd-rebuild")) for f in files)


def test_schema_1_progress_is_outdated(sdd_rebuild, pair):
    old, new = pair
    write_tree(new, {".specify/sdd-rebuild/progress.json": json.dumps({"schema": 1}),
                     ".specify/sdd-rebuild/.gitignore": "# Created by sdd-rebuild. Local rebuild progress; never committed.\n*\n"})
    result = run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    assert (result.code, result.out["reason"]) == (3, "progress-outdated")


def test_unreadable_progress_and_mismatch(sdd_rebuild, tmp_path, pair):
    old, new = pair
    start(sdd_rebuild, old, new)
    other = make_rebuild_old(tmp_path, name="other")
    mismatch = run_rebuild(sdd_rebuild, new, "check", "--old", str(other))
    assert (mismatch.code, mismatch.out["reason"]) == (1, "old-mismatch")
    (new / ".specify/sdd-rebuild/progress.json").write_text("{broken")
    broken = run_rebuild(sdd_rebuild, new, "check")
    assert (broken.code, broken.out["reason"]) == (3, "progress-unreadable")


def test_check_continues_when_the_old_project_is_gone(sdd_rebuild, tmp_path, pair):
    old, new = pair
    start(sdd_rebuild, old, new)
    import shutil
    shutil.rmtree(old)
    result = run_rebuild(sdd_rebuild, new, "check")
    assert result.code == 0 and result.out["old"]["state"] == "missing" and result.out["next"]["step"] == "decide"


def test_source_changed_names_changed_documents(sdd_rebuild, pair):
    old, new = pair
    start(sdd_rebuild, old, new)
    (old / "specs/001-alpha/spec.md").write_text("# changed\n")
    (old / "specs/003-gamma/spec.md").unlink()
    out = run_rebuild(sdd_rebuild, new, "check").out
    assert out["source_changed"] == [{"path": "specs/001-alpha/spec.md", "why": "changed"},
                                     {"path": "specs/003-gamma/spec.md", "why": "missing"}]


def test_dependency_missing(sdd_rebuild, pair, monkeypatch):
    old, new = pair
    monkeypatch.setattr(sdd_rebuild, "neighbours", lambda: ["sdd-grill"])
    result = run_rebuild(sdd_rebuild, new, "check", "--old", str(old))
    assert (result.code, result.out["reason"]) == (3, "dependency")


def test_usage_errors(sdd_rebuild, pair):
    _, new = pair
    for argv in (["bogus"], ["check", "--old"], ["check", "--bogus"], ["claim"], ["show"], ["save", "extra"],
                 ["files", "--lines", "1-2"]):
        result = run_rebuild(sdd_rebuild, new, *argv)
        assert (result.code, result.out["reason"]) == (1, "usage"), argv


# -------------------------------------------------------------------- save


def test_first_save_takes_a_snapshot_with_masked_text(sdd_rebuild, tmp_path):
    secret = "pass" + "word = " + "hunter2" + "x"
    old = make_rebuild_old(tmp_path, specs={"001-a": OLD_SPEC.format(name="a") + secret + "\n"})
    new = make_rebuild_new(tmp_path)
    result = save(sdd_rebuild, new, keep_all_progress(old, ["001-a"]))
    assert result.code == 0 and result.out["snapshot"] == "created" and result.out["baseline"] is False
    stored = json.loads((new / ".specify/sdd-rebuild/progress.json").read_text())
    texts = {d["path"]: d["text"] for d in stored["source"]["documents"]}
    assert "hunter2" not in json.dumps(stored)
    assert "withheld: looks like a secret" in texts["specs/001-a/spec.md"]
    assert stored["saved_at"] == NOW and "lineage_written" not in stored
    assert (new / ".specify/sdd-rebuild/.gitignore").is_file()
    again = save(sdd_rebuild, new, keep_all_progress(old, ["001-a"]))
    assert again.out["snapshot"] == "kept"


def test_save_rejects_secrets_unknown_fields_and_code_blocks(sdd_rebuild, pair):
    old, new = pair
    progress = keep_all_progress(old, ["001-alpha"])
    leaked = copy.deepcopy(progress)
    leaked["items"][1]["title"] = "tok" + "en = " + "abc123xyz"
    result = save(sdd_rebuild, new, leaked)
    assert (result.code, result.out["reason"]) == (1, "secret") and result.out["path"] == "items[1].title"
    assert "abc123xyz" not in result.raw.decode() + result.err
    unknown = copy.deepcopy(progress)
    unknown["lineage"] = {}
    assert save(sdd_rebuild, new, unknown).out["reason"] == "invalid"
    fenced = copy.deepcopy(progress)
    fenced["items"][1]["title"] = "```\ncode\n```"
    assert save(sdd_rebuild, new, fenced).out["reason"] == "invalid"
    assert save(sdd_rebuild, new, "not json").out["reason"] == "invalid"
    assert not (new / ".specify/sdd-rebuild").exists()


def test_script_fields_in_the_input_are_ignored_or_refused(sdd_rebuild, pair):
    old, new = pair
    progress = keep_all_progress(old, ["001-alpha"])
    progress["source"] = {"documents": []}
    assert save(sdd_rebuild, new, progress).out["reason"] == "invalid"


def test_save_validates_ids_kinds_and_references(sdd_rebuild, pair):
    old, new = pair
    base = keep_all_progress(old, ["001-alpha", "002-beta"])
    broken = []
    one = copy.deepcopy(base); one["items"][2]["id"] = "001-alpha"; broken.append(one)
    two = copy.deepcopy(base); two["target"]["features"][0]["from"] = ["principles"]; broken.append(two)
    three = copy.deepcopy(base); three["target"]["features"][0]["from"] = ["nope"]; broken.append(three)
    four = copy.deepcopy(base); four["target"]["features"][0]["depends_on"] = ["002-beta"]; broken.append(four)
    five = copy.deepcopy(base); five["items"][1]["document"] = "specs/009-x/spec.md"; broken.append(five)
    six = copy.deepcopy(base); six["items"][1]["id"] = "Bad_Id"; broken.append(six)
    for progress in broken:
        assert save(sdd_rebuild, new, progress).out["reason"] == "invalid"


def test_old_project_gone_before_first_save_is_source(sdd_rebuild, tmp_path):
    new = make_rebuild_new(tmp_path)
    result = save(sdd_rebuild, new, keep_all_progress(tmp_path / "nowhere", ["001-x"]))
    assert (result.code, result.out["reason"]) == (1, "source")


def test_refresh_source_retakes_the_snapshot_before_confirming(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    (old / "specs/001-alpha/spec.md").write_text("# new text\n")
    kept = save(sdd_rebuild, new, progress)
    assert kept.out["snapshot"] == "kept"
    refreshed = save(sdd_rebuild, new, progress, "--refresh-source")
    assert refreshed.out["snapshot"] == "refreshed"
    stored = json.loads((new / ".specify/sdd-rebuild/progress.json").read_text())
    assert next(d for d in stored["source"]["documents"] if d["path"].endswith("001-alpha/spec.md"))["text"] == "# new text\n"
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    frozen = save(sdd_rebuild, new, confirmed(progress), "--refresh-source")
    assert frozen.out["reason"] == "frozen"


def test_new_evidence_must_be_readable_and_old_evidence_is_not_rechecked(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, constitution=None, specs={}, extra={"src/a.py": "a\n", ".env": "A=1\n"})
    new = make_rebuild_new(tmp_path)
    progress = derived_progress(old, ["src/a.py"])
    assert save(sdd_rebuild, new, progress).code == 0
    bad = derived_progress(old, [".env"])
    assert save(sdd_rebuild, new, bad).out["reason"] == "invalid"
    import shutil
    shutil.rmtree(old)
    assert save(sdd_rebuild, new, progress).code == 0
    added = copy.deepcopy(progress)
    added["items"][0]["derived"][0]["evidence"].append("src/b.py")
    assert save(sdd_rebuild, new, added).out["reason"] == "source"


def test_too_large_scope_accepts_only_documents_as_new_evidence(sdd_rebuild, tmp_path, monkeypatch):
    monkeypatch.setattr(sdd_rebuild, "MAX_FILES", 3)
    old = make_rebuild_old(tmp_path, constitution=None, specs={}, extra={f"src/f{i}.py": "x\n" for i in range(6)})
    new = make_rebuild_new(tmp_path)
    shown = run_rebuild(sdd_rebuild, new, "show", "src/f1.py", "--old", str(old))
    assert shown.out["reason"] == "not-readable" and shown.out["category"] == "too-large"
    assert save(sdd_rebuild, new, derived_progress(old, ["src/f1.py"])).out["reason"] == "invalid"
    narrowed = derived_progress(old, ["src/f1.py"])
    narrowed["scope"] = {"derive": True, "paths": ["src/f1.py"]}
    assert save(sdd_rebuild, new, narrowed).code == 0


def derived_progress(old, evidence, status="evidenced", doubts=None):
    return {
        "schema": 2, "tool": "sdd-rebuild", "old_project": str(old), "language": "zh-TW", "phase": "deciding",
        "stage": "items", "scope": {"derive": True, "paths": []},
        "items": [{"id": "greet", "kind": "feature", "title": "Greeting", "origin": "code", "document": None,
                   "derived": [{"text": "It prints a greeting.", "evidence": evidence, "status": status}],
                   "decision": "keep"}],
        "doubts": doubts or [],
        "constitution": {"action": "none"},
        "target": {"principles": [], "governance": [], "features": [
            {"id": "greet", "title": "Greeting", "from": ["greet"], "changes": [], "depends_on": [],
             "existing_spec": None, "spec_dir": None, "reviewed": False}]},
        "generation": {"constitution": "not-needed"},
    }


def test_conflict_in_own_folder(sdd_rebuild, pair):
    old, new = pair
    write_tree(new, {".specify/sdd-rebuild/stranger.txt": "x"})
    result = save(sdd_rebuild, new, keep_all_progress(old, ["001-alpha"]))
    assert (result.code, result.out["reason"]) == (1, "conflict")
    assert run_rebuild(sdd_rebuild, new, "clear").out["reason"] == "conflict"
    assert (new / ".specify/sdd-rebuild/stranger.txt").is_file()


# --------------------------------------------------------------- confirming


def confirm_errors(module, new, progress):
    result = save(module, new, confirmed(progress))
    return result, {e["check"] for e in (result.out.get("errors") or [])}


def test_confirm_succeeds_and_records_baseline(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    before = tree_snapshot(new, (".specify/sdd-rebuild", ".specify/sdd-rebuild/progress.json", ".specify/sdd-rebuild/.gitignore"))
    result = save(sdd_rebuild, new, confirmed(progress))
    assert result.code == 0 and result.out["baseline"] is True
    stored = json.loads((new / ".specify/sdd-rebuild/progress.json").read_text())
    assert stored["baseline"]["constitution"] is None and stored["baseline"]["specs"] == {}
    after = tree_snapshot(new, (".specify/sdd-rebuild", ".specify/sdd-rebuild/progress.json", ".specify/sdd-rebuild/.gitignore"))
    assert before == after
    again = save(sdd_rebuild, new, confirmed(progress))
    assert again.out["baseline"] is False


def test_nothing_in_the_new_project_changes_before_confirming(sdd_rebuild, pair):
    old, new = pair
    before = tree_snapshot(new)
    progress = keep_all_progress(old, ["001-alpha"])
    save(sdd_rebuild, new, progress)
    run_rebuild(sdd_rebuild, new, "preview")
    changes = {k: [p for p in v if not p.startswith(".specify/sdd-rebuild")]
               for k, v in __import__("conftest").tree_changes(before, tree_snapshot(new)).items()}
    assert changes == {"added": [], "removed": [], "changed": []}


def test_undecided_items_and_doubts_block_confirming(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs={"001-alpha": SPECS["001-alpha"]})
    new = make_rebuild_new(tmp_path)
    progress = keep_all_progress(old, ["001-alpha"])
    progress["items"][1]["decision"] = None
    progress["doubts"] = [{"id": "d1", "kind": "unconfirmed", "text": "Is this still true?", "evidence": ["README.md"],
                           "item": None, "decision": None, "result": None, "target": None}]
    result, checks = confirm_errors(sdd_rebuild, new, progress)
    assert result.out["reason"] == "invalid" and checks == {"undecided"}
    assert len(result.out["errors"]) == 2


def test_pending_and_evidence_checks(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, constitution=None, specs={}, extra={"src/a.py": "a\n"})
    new = make_rebuild_new(tmp_path)
    pending = derived_progress(old, ["src/a.py"], status="pending")
    assert confirm_errors(sdd_rebuild, new, pending)[1] == {"pending"}
    bare = derived_progress(old, [], status="evidenced")
    assert confirm_errors(sdd_rebuild, new, bare)[1] == {"evidence"}
    sure = derived_progress(old, [], status="confirmed")
    assert save(sdd_rebuild, new, confirmed(sure)).code == 0


def test_uncovered_documents(sdd_rebuild, pair):
    old, new = pair
    progress = keep_all_progress(old, ["001-alpha", "002-beta"])
    result, checks = confirm_errors(sdd_rebuild, new, progress)
    assert checks == {"uncovered-document"}
    no_principle = keep_all_progress(old, ["001-alpha", "002-beta", "003-gamma"], constitution=False)
    assert confirm_errors(sdd_rebuild, new, no_principle)[1] == {"uncovered-document"}


def test_disposition_rules(sdd_rebuild, pair):
    old, new = pair

    def check(mutate):
        progress = keep_all_progress(old, ["001-alpha", "002-beta", "003-gamma"])
        mutate(progress)
        return confirm_errors(sdd_rebuild, new, progress)[1]

    def keep_with_change(p):
        p["target"]["features"][0]["changes"] = ["Add a thing"]

    def modify_without_change(p):
        p["items"][1]["decision"] = "modify"

    def merge_single(p):
        p["items"][1]["decision"] = "merge"

    def drop_but_used(p):
        p["items"][1]["decision"] = "drop"

    def keep_with_included_doubt(p):
        p["doubts"] = [{"id": "d1", "kind": "bug", "text": "A bug", "evidence": ["README.md"], "item": "001-alpha",
                        "decision": "include", "result": "Fix it", "target": "001-alpha"}]

    for mutate in (keep_with_change, modify_without_change, merge_single, drop_but_used, keep_with_included_doubt):
        assert check(mutate) == {"disposition"}, mutate.__name__
    assert check(lambda p: None) == set()


def test_four_features_drop_one_merge_two_modify_one(sdd_rebuild, tmp_path):
    specs = {f"00{i}-f{i}": OLD_SPEC.format(name=f"f{i}") for i in range(1, 5)}
    old = make_rebuild_old(tmp_path, specs=specs)
    new = make_rebuild_new(tmp_path)
    progress = keep_all_progress(old, list(specs))
    by = {i["id"]: i for i in progress["items"]}
    by["001-f1"]["decision"] = "drop"
    by["001-f1"]["reason"] = "not needed"
    by["002-f2"]["decision"] = "merge"
    by["003-f3"]["decision"] = "merge"
    by["004-f4"]["decision"] = "modify"
    progress["target"]["features"] = [
        {"id": "merged", "title": "Merged", "from": ["002-f2", "003-f3"], "changes": [], "depends_on": [],
         "existing_spec": None, "spec_dir": None, "reviewed": False},
        {"id": "f4", "title": "F4", "from": ["004-f4"], "changes": ["Use new wording"], "depends_on": ["merged"],
         "existing_spec": None, "spec_dir": None, "reviewed": False},
    ]
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    preview = run_rebuild(sdd_rebuild, new, "preview")
    assert preview.out["ok"] is True
    summary = preview.out["summary"]
    assert [x["id"] for x in summary["dropped"]] == ["001-f1"] and len(summary["order"]) == 2
    assert [x["id"] for x in summary["merged"]] == ["002-f2", "003-f3"]


def test_doubt_rules(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, constitution=None, specs={"001-alpha": SPECS["001-alpha"]})
    new = make_rebuild_new(tmp_path)
    base = keep_all_progress(old, ["001-alpha"], constitution=False)
    base["items"][0]["decision"] = "modify"
    base["target"]["features"][0]["changes"] = ["x"]
    doubt = {"id": "d1", "kind": "contradiction", "text": "A says X, B says Y", "evidence": ["README.md"],
             "item": "001-alpha", "decision": "include", "result": "Use X", "target": "nope"}
    base["doubts"] = [doubt]
    assert confirm_errors(sdd_rebuild, new, base)[1] == {"doubt-target"}
    doubt["target"] = "001-alpha"
    assert save(sdd_rebuild, new, confirmed(base)).code == 0
    discarded = copy.deepcopy(base)
    discarded["doubts"][0].update({"decision": "discard", "result": "text", "target": None})
    assert save(sdd_rebuild, new, discarded).code == 0
    assert save(sdd_rebuild, new, confirmed(discarded)).out["errors"][0]["check"] == "doubt-target"
    changed_after = copy.deepcopy(base)
    assert save(sdd_rebuild, new, confirmed(changed_after)).code == 0
    changed_after["doubts"][0]["result"] = "Something else"
    assert save(sdd_rebuild, new, confirmed(changed_after)).out["reason"] == "frozen"


def test_order_language_empty_and_constitution_checks(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path, constitution=WRITTEN_CONSTITUTION, specs={"010-existing": "# e\n"})
    progress = keep_all_progress(old, ["001-alpha"])
    progress["language"] = None
    progress["target"]["features"] = []
    progress["items"][1]["decision"] = "drop"
    progress["items"][0]["decision"] = "keep"
    assert {"language", "empty", "constitution"} <= confirm_errors(sdd_rebuild, new, progress)[1]
    ok = keep_all_progress(old, ["001-alpha", "002-beta", "003-gamma"], constitution=True)
    ok["constitution"]["action"] = "amend"
    ok["target"]["features"][0]["existing_spec"] = "specs/010-existing"
    ok["target"]["features"][1]["existing_spec"] = "specs/010-existing"
    assert "existing-spec" in confirm_errors(sdd_rebuild, new, ok)[1]
    ok["target"]["features"][1]["existing_spec"] = None
    ok["target"]["features"][0], ok["target"]["features"][2] = ok["target"]["features"][2], ok["target"]["features"][0]
    ok["target"]["features"][2]["existing_spec"] = "specs/010-existing"
    assert "order" in confirm_errors(sdd_rebuild, new, ok)[1]


def test_existing_constitution_and_spec_are_kept(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path, constitution=WRITTEN_CONSTITUTION, specs={"010-existing": "# e\n"})
    progress = keep_all_progress(old, ["001-alpha", "002-beta", "003-gamma"])
    progress["constitution"]["action"] = "create"
    assert "constitution" in confirm_errors(sdd_rebuild, new, progress)[1]
    progress["constitution"]["action"] = "keep"
    progress["generation"]["constitution"] = "not-needed"
    progress["target"]["features"][0]["existing_spec"] = "specs/010-existing"
    progress["target"]["features"][0]["depends_on"] = []
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    stored = json.loads((new / ".specify/sdd-rebuild/progress.json").read_text())
    assert stored["target"]["features"][0]["spec_dir"] == "specs/010-existing"
    assert stored["target"]["features"][0]["reviewed"] is True
    # the existing files are checked by their hashes when verifying
    write_tree(new, {"specs/010-existing/spec.md": "# overwritten\n"})
    state = run_rebuild(sdd_rebuild, new, "verify")
    assert state.out["reason"] == "mismatch-documents"
    assert any(f["check"] == "existing-spec-changed" for f in state.out["failures"])


def test_confirmed_summary_is_frozen_but_can_go_back_before_generation(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    save(sdd_rebuild, new, confirmed(progress))
    changed = confirmed(progress)
    changed["items"][1]["title"] = "Renamed"
    assert save(sdd_rebuild, new, changed).out["reason"] == "frozen"
    changed = confirmed(progress)
    changed["language"] = "en"
    assert save(sdd_rebuild, new, changed).out["reason"] == "frozen"
    back = save(sdd_rebuild, new, progress)
    assert back.code == 0 and back.out["phase"] == "deciding"
    save(sdd_rebuild, new, confirmed(progress))
    simulate_constitution(new)
    advanced = confirmed(progress)
    advanced["generation"]["constitution"] = "written"
    assert save(sdd_rebuild, new, advanced).code == 0
    assert save(sdd_rebuild, new, confirmed(progress)).out["reason"] == "frozen"


@pytest.mark.parametrize("document", ["constitution", "spec"])
def test_cannot_go_back_once_a_document_exists_even_if_not_recorded(sdd_rebuild, pair, document):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    if document == "constitution":
        simulate_constitution(new)
    else:
        folder = simulate_specify(new, "alpha")
    before = tree_snapshot(new, ())
    for flags in ((), ("--refresh-source",)):
        back = save(sdd_rebuild, new, progress, *flags)
        assert back.code == 1 and back.out["reason"] == "frozen"
    assert tree_snapshot(new, ()) == before
    if document == "spec":
        claimed = run_rebuild(sdd_rebuild, new, "claim", "001-alpha")
        assert claimed.code == 0 and claimed.out["spec_dir"] == folder


def test_documents_and_folders_from_before_confirming_do_not_block_going_back(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path, constitution=WRITTEN_CONSTITUTION, specs={"010-existing": "# e\n"})
    write_tree(new, {"specs/011-notes/notes.md": "# n\n"})
    progress = keep_all_progress(old, ["001-alpha", "002-beta", "003-gamma"])
    progress["constitution"]["action"] = "amend"
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    back = save(sdd_rebuild, new, progress)
    assert back.code == 0 and back.out["phase"] == "deciding"


def test_late_governance_rules_may_be_appended_with_no_source(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    save(sdd_rebuild, new, confirmed(progress))
    late = confirmed(progress)
    late["target"]["governance"].append({"id": "extra", "title": "Extra", "from": [], "changes": []})
    assert save(sdd_rebuild, new, late).code == 0
    sourced = confirmed(progress)
    sourced["target"]["governance"].append({"id": "extra2", "title": "Extra", "from": ["principles"], "changes": []})
    assert save(sdd_rebuild, new, sourced).out["reason"] in ("frozen", "invalid")


def test_target_items_without_a_source_are_rejected_before_confirming(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    for section in ("principles", "features", "governance"):
        bad = copy.deepcopy(progress)
        entry = {"id": "fresh", "title": "Fresh", "from": [], "changes": []}
        if section == "features":
            entry.update({"depends_on": [], "existing_spec": None, "spec_dir": None, "reviewed": False})
        bad["target"][section].append(entry)
        result = save(sdd_rebuild, new, bad)
        assert result.out["reason"] == "invalid"
        assert result.out["path"].endswith(".from")


@pytest.mark.parametrize("saved_before", [True, False])
def test_governance_without_a_source_is_rejected_in_the_confirming_save(sdd_rebuild, pair, saved_before):
    old, new = pair
    names = ["001-alpha", "002-beta", "003-gamma"]
    progress = start(sdd_rebuild, old, new) if saved_before else keep_all_progress(old, names)
    sneaked = confirmed(progress)
    sneaked["target"]["governance"].append({"id": "extra", "title": "Extra", "from": [], "changes": []})
    before = tree_snapshot(new, ())
    result = save(sdd_rebuild, new, sneaked)
    assert result.code == 1 and result.out["reason"] == "invalid"
    assert result.out["path"] == "target.governance[0].from"
    assert tree_snapshot(new, ()) == before
    assert save(sdd_rebuild, new, confirmed(progress)).code == 0
    assert save(sdd_rebuild, new, sneaked).code == 0


# ------------------------------------------------------ claim and the rest


def run_through(module, old, new, names=("001-alpha", "002-beta", "003-gamma")):
    progress = start(module, old, new, names)
    assert save(module, new, confirmed(progress)).code == 0
    return progress


def test_claim_rules(sdd_rebuild, pair):
    old, new = pair
    assert run_rebuild(sdd_rebuild, new, "claim", "001-alpha").out["reason"] == "no-progress"
    progress = start(sdd_rebuild, old, new)
    assert run_rebuild(sdd_rebuild, new, "claim", "001-alpha").out["reason"] == "no-progress"
    save(sdd_rebuild, new, confirmed(progress))
    assert run_rebuild(sdd_rebuild, new, "claim", "002-beta").out["reason"] == "not-next"
    assert run_rebuild(sdd_rebuild, new, "claim", "001-alpha").out["reason"] == "none"
    first = simulate_specify(new, "alpha")
    write_tree(new, {"specs/050-stray/spec.md": "# s\n"})
    assert run_rebuild(sdd_rebuild, new, "claim", "001-alpha").out["reason"] == "ambiguous"
    mismatch_before = run_rebuild(sdd_rebuild, new, "claim", "001-alpha", "--dir", "specs/zzz")
    assert mismatch_before.out["reason"] == "usage"
    ok = run_rebuild(sdd_rebuild, new, "claim", "001-alpha", "--dir", first)
    assert ok.code == 0 and ok.out["spec_dir"] == first


def test_claim_mismatch_and_secret_name(sdd_rebuild, pair):
    old, new = pair
    progress = start(sdd_rebuild, old, new)
    save(sdd_rebuild, new, confirmed(progress))
    write_tree(new, {"specs/001-other/spec.md": "# o\n", ".specify/feature.json": json.dumps({"feature_directory": "specs/zzz"})})
    assert run_rebuild(sdd_rebuild, new, "claim", "001-alpha").out["reason"] == "mismatch"
    secret_name = "sk-" + "a" * 24
    write_tree(new, {f"specs/{secret_name}/spec.md": "# s\n"})
    (new / "specs/001-other/spec.md").unlink()
    (new / "specs/001-other").rmdir()
    result = run_rebuild(sdd_rebuild, new, "claim", "001-alpha", "--dir", f"specs/{secret_name}")
    assert result.out["reason"] == "secret"


def full_run(module, old, new):
    """Confirm, generate everything the way Spec Kit would, claim and review: returns the final progress."""
    progress = confirmed(start(module, old, new))
    assert save(module, new, progress).code == 0
    simulate_constitution(new)
    progress["generation"]["constitution"] = "reviewed"
    assert save(module, new, progress).code == 0
    dirs = {}
    for feature in progress["target"]["features"]:
        dirs[feature["id"]] = simulate_specify(new, feature["id"].split("-", 1)[1])
        assert run_rebuild(module, new, "claim", feature["id"]).code == 0
        feature["spec_dir"] = dirs[feature["id"]]
        feature["reviewed"] = True
        assert save(module, new, progress).code == 0
    return progress, dirs


def test_full_flow_next_steps(sdd_rebuild, pair):
    old, new = pair

    def step():
        return run_rebuild(sdd_rebuild, new, "check").out["next"]["step"]

    progress = confirmed(start(sdd_rebuild, old, new))
    assert step() == "decide"
    save(sdd_rebuild, new, progress)
    assert step() == "constitution"
    simulate_constitution(new)
    progress["generation"]["constitution"] = "written"
    save(sdd_rebuild, new, progress)
    assert step() == "review-constitution"
    progress["generation"]["constitution"] = "reviewed"
    save(sdd_rebuild, new, progress)
    assert step() == "specify"
    assert simulate_specify(new, "alpha") == "specs/001-alpha"
    assert step() == "claim"
    run_rebuild(sdd_rebuild, new, "claim", "001-alpha")
    assert step() == "review"


def test_verify_focus_clear_after_a_complete_run(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path)
    # a fresh progress for this test
    progress, dirs = full_run(sdd_rebuild, old, new)
    verified = run_rebuild(sdd_rebuild, new, "verify")
    assert verified.code == 0 and verified.out["ok"] is True
    assert [s["dir"] for s in verified.out["specs"]] == list(dirs.values())
    assert run_rebuild(sdd_rebuild, new, "check").out["next"]["step"] == "focus"
    focus = run_rebuild(sdd_rebuild, new, "focus")
    assert focus.out["changed"] is True or focus.out["feature_directory"] == "specs/001-alpha"
    # focus points at the first generated spec, and again gives the same result
    (new / ".specify/feature.json").write_text(json.dumps({"feature_directory": "specs/003-gamma"}))
    first = run_rebuild(sdd_rebuild, new, "focus")
    second = run_rebuild(sdd_rebuild, new, "focus")
    assert first.out["feature_directory"] == second.out["feature_directory"] == "specs/001-alpha"
    assert (first.out["changed"], second.out["changed"]) == (True, False)
    assert json.loads((new / ".specify/feature.json").read_text()) == {"feature_directory": "specs/001-alpha"}
    assert run_rebuild(sdd_rebuild, new, "check").out["next"]["step"] == "clear"
    cleared = run_rebuild(sdd_rebuild, new, "clear")
    assert cleared.out["cleared"] is True and not (new / ".specify/sdd-rebuild").exists()
    assert run_rebuild(sdd_rebuild, new, "clear").out["cleared"] is False
    assert not (new / ".sdd-rebuild").exists()
    assert not any(p.name == "lineage.json" for p in new.rglob("*"))


def test_verify_detects_changed_documents_and_unreviewed(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path)
    progress = confirmed(start(sdd_rebuild, old, new))
    save(sdd_rebuild, new, progress)
    result = run_rebuild(sdd_rebuild, new, "verify")
    checks = {f["check"] for f in result.out["failures"]}
    assert result.out["reason"] == "mismatch-documents" and {"constitution-not-written", "spec-missing", "not-reviewed"} <= checks
    feature_json = new / ".specify/feature.json"
    assert run_rebuild(sdd_rebuild, new, "focus").out["reason"] == "mismatch-documents"
    assert not feature_json.exists()


def test_focus_refuses_irregular_feature_json(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path)
    full_run(sdd_rebuild, old, new)
    (new / ".specify/feature.json").unlink(missing_ok=True)
    (new / ".specify/feature.json").mkdir()
    assert run_rebuild(sdd_rebuild, new, "focus").out["reason"] == "not-regular"


def test_interrupted_run_continues_with_claim_not_a_second_specify(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path)
    progress = confirmed(start(sdd_rebuild, old, new))
    save(sdd_rebuild, new, progress)
    simulate_constitution(new)
    progress["generation"]["constitution"] = "reviewed"
    save(sdd_rebuild, new, progress)
    simulate_specify(new, "alpha")
    out = run_rebuild(sdd_rebuild, new, "check").out
    assert out["next"]["step"] == "claim" and out["next"]["candidates"] == ["specs/001-alpha"]
    assert out["changed"] == ["specs"]


def test_no_lineage_is_written_anywhere(sdd_rebuild, tmp_path):
    old = make_rebuild_old(tmp_path, specs=SPECS)
    new = make_rebuild_new(tmp_path)
    full_run(sdd_rebuild, old, new)
    run_rebuild(sdd_rebuild, new, "focus")
    run_rebuild(sdd_rebuild, new, "clear")
    assert not (new / ".sdd-rebuild").exists() and not (new / ".sdd-export").exists()


def test_progress_dump_is_utf8_with_lf(sdd_rebuild, pair):
    old, new = pair
    progress = keep_all_progress(old, ["001-alpha"])
    progress["items"][1]["title"] = "功能：甲"
    save(sdd_rebuild, new, progress)
    raw = (new / ".specify/sdd-rebuild/progress.json").read_bytes()
    assert b"\r" not in raw and "功能：甲".encode() in raw
