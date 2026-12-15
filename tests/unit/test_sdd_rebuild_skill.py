"""Structure and content tests for home/skills/sdd-rebuild/ (SKILL.md, README.md and the script's static shape).

The contract is specs/012-rebuild-from-specs/contracts/skill.md. The checks look for the meaning of each required
instruction (key words, and the order of sections); they prove the instructions are present, not that Claude
follows them, and they do not pin down wording.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SKILL_DIR = REPO_ROOT / "home" / "skills" / "sdd-rebuild"
SKILL_MD = SKILL_DIR / "SKILL.md"
README_MD = SKILL_DIR / "README.md"
SCRIPT = SKILL_DIR / "scripts" / "sdd_rebuild.py"
CLI_MD = REPO_ROOT / "specs" / "012-rebuild-from-specs" / "contracts" / "cli.md"

CJK = re.compile(r"[⺀-鿿가-힯豈-﫿＀-￯]")
ABSOLUTE_PATH = re.compile(r"(?<![\w$}\"'.-])(/home/|/Users/|/root/|/tmp/|/usr/|/etc/|~/|[A-Za-z]:\\)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def section(body: str, start: str, end: str | None = None) -> str:
    body = " ".join(body.split())
    a = body.index(start)
    b = body.index(end, a + len(start)) if end else len(body)
    return body[a:b]


# ------------------------------------------------------------ the script


def test_script_has_uv_inline_metadata_and_only_the_standard_library():
    lines = text(SCRIPT).split("\n")
    assert lines[0] == "# /// script"
    end = lines.index("# ///", 1)
    metadata = tomllib.loads("\n".join(row[2:] for row in lines[1:end]))
    assert metadata["requires-python"] == ">=3.11" and metadata["dependencies"] == []
    modules = set()
    for node in ast.walk(ast.parse(text(SCRIPT))):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add((node.module or "").split(".")[0])
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}


def test_script_runs_only_read_only_git_and_never_the_old_project_files():
    body = text(SCRIPT)
    assert body.count("subprocess.run(") == 1
    assert '"--no-optional-locks"' in body and "core.fsmonitor=false" in body
    for write_word in ("commit", "checkout", "reset", "add ", "stash"):
        assert f'"{write_word}"' not in body
    assert "sdd_export" not in body
    assert body.count("sdd-export") == 2  # only as a folder name: a tooling folder and a leftover


def test_script_deletes_only_in_clear_and_has_no_lineage_or_nutrients():
    body = text(SCRIPT)
    assert len(re.findall(r"\.unlink\(|\.rmdir\(|shutil\.rmtree|os\.remove", body)) == 2
    for word in ("lineage_written", "nutrients", "DEFAULT_DISCARD_REASON", "generation_of"):
        assert word not in body
    assert "SECRET_PATTERNS" not in body  # the list of sdd-grill is the only copy


def test_script_is_english_without_paths_or_emails():
    body = text(SCRIPT)
    assert not CJK.search(body) and not ABSOLUTE_PATH.search(body) and not EMAIL.search(body)


def test_every_reason_of_the_script_is_in_the_cli_contract():
    body = text(SCRIPT)
    used = set(re.findall(r'"reason": "([a-z-]+)"|fail\([^\n]*?"([a-z-]+)"[,)]', body))
    reasons = {a or b for a, b in used}
    contract = text(CLI_MD)
    for reason in ("usage", "invalid", "secret", "frozen", "source", "conflict", "not-readable", "no-progress",
                   "not-next", "none", "ambiguous", "mismatch", "mismatch-documents", "dependency"):
        assert f"`{reason}`" in contract, reason
    assert "lineage" not in " ".join(sorted(reasons))


# --------------------------------------------------------------- SKILL.md


def test_frontmatter():
    body = text(SKILL_MD)
    assert body.startswith("---\n")
    front = body.split("---\n")[1]
    assert re.search(r"^name: sdd-rebuild$", front, re.M)
    assert re.search(r'^argument-hint: "<old project path>"$', front, re.M)
    assert re.search(r"^disable-model-invocation: true$", front, re.M)
    description = re.search(r"^description: (.+)$", front, re.M).group(1)
    for words in ("new project", "constitution", "specs", "only read"):
        assert words in description


def test_skill_is_english_without_paths_or_emails():
    body = text(SKILL_MD)
    assert not CJK.search(body) and not ABSOLUTE_PATH.search(body) and not EMAIL.search(body)


def test_stages_are_in_order():
    body = text(SKILL_MD)
    headings = re.findall(r"^## Stage (\d) ", body, re.M)
    assert headings == [str(n) for n in range(1, 10)]


RULES = {
    1: ("Never create, modify or delete", "git"),
    2: ("one path at a time", "masked", "Grep or Glob"),
    3: (".sdd-export/", "lineage.json", "Never read or delete"),
    4: ("do not call any `speckit-*` skill", "`claim`", "`focus`"),
    5: ("only by Spec Kit", "no basis"),
    6: ("AskUserQuestion", "recommended option first"),
    7: ("secret",),
    8: ("`save`", "by hand"),
    9: ("/sdd-grill", "brand-new"),
    10: ("commit or push",),
    11: ("does not list",),
}


@pytest.mark.parametrize("number", sorted(RULES))
def test_general_rules(number):
    body = text(SKILL_MD)
    rules = body[body.index("## Rules for the whole run"):body.index("## Stage 1")]
    item = " ".join(re.search(rf"^{number}\. (.+?)(?=^\d+\. |\Z)", rules, re.M | re.S).group(1).split())
    for words in RULES[number]:
        assert words in item, (number, words)


def test_stage_1_asks_for_a_path_never_searches_and_handles_every_check_reason():
    stage = section(text(SKILL_MD), "## Stage 1", "## Stage 2")
    assert "do not search" in stage and "only one is accepted" in stage and "leftovers" in stage
    for reason in ("speckit-missing", "speckit-incomplete", "old-required", "old-missing", "old-not-folder", "old-empty",
                   "same-project", "old-inside-new", "new-inside-old", "progress-unreadable", "progress-outdated",
                   "old-mismatch", "dependency", "source_changed"):
        assert reason in stage, reason
    assert "next.step" in stage


def test_stage_2_and_3_sources_and_snapshot():
    body = text(SKILL_MD)
    two = section(body, "## Stage 2", "## Stage 3")
    assert "old.documents" in two and "old.irregular" in two and "too_large" in two
    three = section(body, "## Stage 3", "## Stage 4")
    assert "snapshot" in three and "`show`" in three and "evidence" in three and "current behaviour" in three
    assert "doubt" in three and "stop" in three


def test_stage_4_compares_with_what_exists_and_never_changes_existing_specs():
    four = section(text(SKILL_MD), "## Stage 4", "## Stage 5")
    assert "existing_spec" in four and "never changed" in four


def test_stage_5_decisions():
    five = section(text(SKILL_MD), "## Stage 5", "## Stage 6")
    for words in ("keep everything", "one by one", "`keep`", "`modify`", "`merge`", "`drop`", "both sides",
                  "dependencies come first", "/sdd-grill"):
        assert words in five, words


def test_stage_6_confirmation_comes_before_any_generation():
    body = text(SKILL_MD)
    six = section(body, "## Stage 6", "## Stage 7")
    for words in ("`preview`", "dropped", "doubt", "order of the specs", "confirmed"):
        assert words in six, words
    assert body.index("## Stage 6") < body.index("speckit-constitution` only") if "speckit-constitution` only" in body \
        else body.index("## Stage 6") < body.index("## Stage 7")


def test_stage_7_constitution_and_stage_8_specs():
    body = text(SKILL_MD)
    seven = section(body, "## Stage 7", "## Stage 8")
    assert "speckit-constitution" in seven and "both ways" in seven and "from: []" in seven
    eight = section(body, "## Stage 8", "## Stage 9")
    for words in ("speckit-specify", "`claim", "no number is", "replaced by the new spec", "No file path or code",
                  "running `/sdd-rebuild` again continues"):
        assert words in eight, words
    assert eight.index("`show`") < eight.index("speckit-specify") < eight.index("`claim")


def test_stage_9_finishing_order():
    nine = section(text(SKILL_MD), "## Stage 9")
    assert nine.index("`focus`") < nine.index("`clear`") < nine.index("/sdd-drive")
    assert "do not start" in nine and "/sdd-grill" in nine


def test_skill_does_not_use_the_old_flow():
    body = text(SKILL_MD)
    for word in ("nutrients", "lessons", "/sdd-export", "lineage.json` file", "lineage` command"):
        assert word not in body.replace("`.sdd-rebuild/lineage.json`", "").replace(".sdd-rebuild/lineage.json", ""), word
    # the old files are named only to say they are not read or deleted
    assert body.count(".sdd-export/") == 2


def test_the_skill_runs_the_script_one_way():
    body = text(SKILL_MD)
    assert "uv run" in body and "python " not in body.replace("Python", "")


def test_every_command_of_the_script_is_named():
    body = text(SKILL_MD)
    for command in ("check", "files", "show", "save", "preview", "claim", "verify", "focus", "clear"):
        assert f"`{command}`" in body, command


# ------------------------------------------------------------------ README


def test_readme_is_traditional_chinese_and_covers_everything():
    body = text(README_MD)
    assert CJK.search(body) and not EMAIL.search(body)
    for words in ("/sdd-rebuild <舊專案路徑>", "/sdd-init", "uv", "sdd-grill", "不會被寫入", "導出", ".specify/sdd-rebuild/",
                  "接續", "/sdd-drive", "/sdd-grill", "機密"):
        assert words in body, words
    for word in ("世代", "教訓", "養分", "lineage"):
        assert word not in body.replace(".sdd-rebuild/lineage.json", ""), word
    assert "sdd-export" not in body.replace("`.sdd-export/` 與 `.sdd-rebuild/lineage.json`", "")


def test_the_folder_holds_three_files():
    found = sorted(p.relative_to(SKILL_DIR).as_posix() for p in SKILL_DIR.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts)
    assert found == ["README.md", "SKILL.md", "scripts/sdd_rebuild.py"]


# ------------------------------------------------- SKILL.md agrees with the script


def test_using_the_script_lists_every_field_and_allowed_value(sdd_rebuild):
    body = text(SKILL_MD)
    using = section(body, "## Using the script", "## Stage 1")
    for command in sdd_rebuild.COMMANDS:
        assert f"`{command}" in using, command
    for field in sdd_rebuild.PROGRESS_FIELDS:
        assert f"`{field}`" in using, field
    for field in ("document", "derived", "reason", "origin", "text", "evidence", "status", "result", "target",
                  "from", "changes", "depends_on", "existing_spec", "spec_dir", "reviewed", "generation"):
        assert f"`{field}`" in using, field
    allowed = (sdd_rebuild.PHASES + sdd_rebuild.STAGES + sdd_rebuild.ACTIONS + sdd_rebuild.KINDS + sdd_rebuild.ORIGINS
               + sdd_rebuild.DECISIONS + sdd_rebuild.DERIVED_STATUSES + sdd_rebuild.DOUBT_KINDS
               + sdd_rebuild.DOUBT_DECISIONS + sdd_rebuild.GENERATION_STATES)
    for value in allowed:
        assert f"`{value}`" in using, value
    assert "stdin" in using and "not-needed" in using and "`keep` or `none`" in using
    for script_field in sdd_rebuild.SCRIPT_FIELDS:
        assert script_field in using
    for reason in ("invalid", "secret", "frozen", "source", "conflict", "none", "ambiguous", "mismatch",
                   "not-next", "not-readable"):
        assert f"`{reason}`" in using, reason


def test_stage_3_prefers_the_canonical_spec_and_lists_contradictions():
    three = section(text(SKILL_MD), "## Stage 3", "## Stage 4")
    for words in ("canonical spec", "derive only", "contradict", "both sides", "`origin`"):
        assert words in three, words


def test_stages_7_and_8_hand_over_every_source_of_the_confirmed_content():
    body = text(SKILL_MD)
    seven = section(body, "## Stage 7", "## Stage 8")
    eight = section(body, "## Stage 8", "## Stage 9")
    for stage in (seven, eight):
        for words in ("all of", "`from`", "`show`", "`derived`", "not `dropped`", "`changes`", "`result`", "doubt"):
            assert words in stage, words
    assert "no document to show" in eight
    assert eight.index("`result`") < eight.index("call `speckit-specify`")


def test_a_narrowed_scope_must_be_saved_before_show_uses_it():
    body = text(SKILL_MD)
    saved_scope = "`scope: {derive: true, paths: [...]}`"
    using = section(body, "## Using the script", "## Stage 1")
    too_large = using[using.index("`too-large`"):]
    three = section(body, "## Stage 3", "## Stage 4")
    assert saved_scope in section(body, "## Stage 2", "## Stage 3")
    for part in (too_large, three):
        assert saved_scope in part and "only the saved `scope`" in part and "`evidence` check" in part


def test_stage_3_lists_every_unconfirmed_item_of_a_document_as_a_doubt():
    three = section(text(SKILL_MD), "## Stage 3", "## Stage 4")
    for words in ("NEEDS CLARIFICATION", "`unconfirmed` doubt", "even when everything is kept"):
        assert words in three, words


def test_readme_distinguishes_secret_files_by_name_from_files_with_secret_lines():
    body = " ".join(text(README_MD).split())
    assert "含疑似機密的檔案不會被開啟" not in body
    assert "依檔名判定為機密的檔案" in body and "仍可讀" in body and "遮蔽" in body


def test_existing_constitution_is_compared_and_never_pruned():
    body = text(SKILL_MD)
    four = section(body, "## Stage 4", "## Stage 5")
    seven = section(body, "## Stage 7", "## Stage 8")
    for words in ("`keep`", "`amend`", "constitution"):
        assert words in four, words
    for words in ("`amend`", "already in the new project's constitution", "MUST NOT be removed", "report it"):
        assert words in (four + seven), words


def test_refresh_source_purpose_and_timing_are_explained():
    using = section(text(SKILL_MD), "## Using the script", "## Stage 1")
    for words in ("`source_changed`", "`deciding`", "`null`", "after confirmation", "`frozen`"):
        assert words in using.replace("cannot be used after confirmation", "after confirmation"), words


def test_constitution_language_is_decided_before_confirmation():
    body = text(SKILL_MD)
    six = section(body, "## Stage 6", "## Stage 7")
    seven = section(body, "## Stage 7", "## Stage 8")
    assert "`language`" in six and "before" in six
    assert "decided language" in seven and "Traditional Chinese" in seven
