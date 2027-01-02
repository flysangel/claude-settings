"""Rules the SDD skills share so that Claude and agy behave the same (specs/020-sdd-skills-agy/contracts/skills.md).

The wording rules cover sdd-grill and sdd-rebuild; the deployment check covers all five SDD skills.

Every test reads the sources under claude/skills/; nothing is deployed and no model is started.
"""

from __future__ import annotations

import re

import pytest

from conftest import REPO_ROOT

SKILLS = ("sdd-init", "sdd-update", "sdd-grill", "sdd-rebuild", "sdd-drive")
# The skills whose wording is checked.
WORDING_CHECKED = ("sdd-grill", "sdd-rebuild")
SECTION = "## Agent differences"

# Allowed only inside the Agent differences section.
TOOL_AND_MODEL_NAMES = re.compile(
    r"AskUserQuestion|ask_question|SendMessage|send_message|invoke_subagent|run_command"
    r"|\b(?:opus|sonnet|haiku|pro|flash|flash_lite|gemini)\b|\b(?:Skill|Agent|Bash) tool\b"
)
SKILL_FOLDERS = (".claude/skills/", ".agents/skills/")

QUESTION_RULE = (
    "Ask one question at a time, with your recommendation. When the question tool does not exist, is denied, fails or "
    "returns an empty answer, ask the same question in plain text, in the same form, and wait. An empty answer is not "
    "an answer: never treat it as consent, confirmation or acceptance of the recommendation."
)


def text_of(skill: str) -> str:
    return (REPO_ROOT / "claude" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")


def split_section(text: str) -> tuple[str, str]:
    """(the Agent differences section, everything else)."""
    start = text.index(f"\n{SECTION}\n")
    following = re.search(r"\n## ", text[start + len(SECTION):])
    end = start + len(SECTION) + following.start() if following else len(text)
    return text[start:end], text[:start] + text[end:]


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_has_one_agent_differences_table(skill):
    text = text_of(skill)

    assert text.count(f"\n{SECTION}\n") == 1
    section, _ = split_section(text)
    assert "| Item | Claude | agy |" in section
    assert "`AskUserQuestion`" in section and "`ask_question`" in section


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_tool_and_model_names_are_only_in_that_section(skill):
    _, rest = split_section(text_of(skill))

    assert TOOL_AND_MODEL_NAMES.findall(rest) == []


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_skill_folders_are_only_in_that_section(skill):
    _, rest = split_section(text_of(skill))

    for paragraph in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.) )", rest):
        if any(folder in paragraph for folder in SKILL_FOLDERS):
            # The one exception: the rule that the Spec Kit files of neither agent may be modified.
            assert all(folder in paragraph for folder in SKILL_FOLDERS), paragraph
            assert re.search(r"\b(never|not|nor)\b", paragraph, re.IGNORECASE), paragraph


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_an_empty_answer_falls_back_to_a_question_in_text(skill):
    assert QUESTION_RULE in flat(text_of(skill))


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_the_only_claude_variable_is_the_skill_folder(skill):
    assert set(re.findall(r"\$\{CLAUDE_[^}]*\}?", text_of(skill))) <= {"${CLAUDE_SKILL_DIR}"}


@pytest.mark.parametrize("skill", WORDING_CHECKED)
def test_arguments_are_explained_where_they_are_used(skill):
    text = text_of(skill)

    if "$ARGUMENTS" in text:
        assert "not an actual argument" in flat(text)
        assert "after the command in the maintainer's message" in flat(text)


# ------------------------------------------------------- only the maintainer starts them (US3)


STARTED_BY_THE_MAINTAINER = ("sdd-rebuild", "sdd-drive")
CONFIRMATION = "## Before you start"


def confirmation_of(skill: str) -> str:
    text = text_of(skill)
    start = text.index(f"\n{CONFIRMATION}\n")
    return text[start:text.index("\n## ", start + len(CONFIRMATION))]


def test_the_confirmation_rule_is_the_same_in_both():
    sections = {confirmation_of(skill) for skill in STARTED_BY_THE_MAINTAINER}

    assert len(sections) == 1
    rule = flat(sections.pop())
    assert "typed `/` followed by the name of this skill" in rule
    assert "run no command and change no file" in rule


@pytest.mark.parametrize("skill", STARTED_BY_THE_MAINTAINER)
def test_the_confirmation_rule_comes_before_the_first_command(skill):
    text = text_of(skill)
    first_command = re.search(r"^(?:```|uv run )", text, re.MULTILINE)

    assert text.count(f"\n{CONFIRMATION}\n") == 1
    assert first_command is None or text.index(CONFIRMATION) < first_command.start()


def test_sdd_grill_has_no_confirmation_rule():
    assert CONFIRMATION not in text_of("sdd-grill")


@pytest.mark.parametrize("skill", STARTED_BY_THE_MAINTAINER)
def test_claude_still_only_lets_the_maintainer_start_it(skill):
    frontmatter = text_of(skill).split("\n---\n")[0]

    assert "\ndisable-model-invocation: true" in frontmatter
    assert f"Started only by the maintainer with /{skill}." in frontmatter


# ------------------------------------------------------- both agents get all five; what comes next


def test_both_agents_get_all_five_skills(deploy, tmp_path):
    shared = deploy.scan_source(REPO_ROOT / "claude")
    for_agy = deploy.agy_source(REPO_ROOT / "claude", shared, tmp_path)

    for skill in SKILLS:
        assert f"skills/{skill}/SKILL.md" in shared
        assert f"plugins/agent-settings/skills/{skill}/SKILL.md" in for_agy


@pytest.mark.parametrize("skill", ["sdd-grill", "sdd-rebuild"])
def test_the_report_lists_both_next_steps_and_starts_neither(skill):
    text = flat(text_of(skill))

    assert "`/sdd-drive`" in text
    assert "Project Supervisor" in text
    assert "bot" in text
