"""Unit tests for the work brief of claude/skills/sdd-drive/scripts/sdd_drive.py (specs 019 and 028).

The contract is specs/019-sdd-drive-slim/contracts/cli.md, the section on brief.md (items 1-5, 7 and 8), with the
protected files and the report of data-model.md, sections 2 and 3. The fake projects and the isolation of HOME and git
come from test_sdd_drive.py.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import write_tree
from test_sdd_drive import (  # noqa: F401  (drive_env and drive_module are fixtures)
    AGENTS, FAILED, SKILL_DIRS, add_spec, attempt, blank_state, commit_all, drive_env, drive_module, finish_step,
    good_work, hash_of, head_of, make_project, read_state, run_phase, start_step, state_file, status, test_record,
    write_state,
)

SPEC = "001-alpha"
SPEC_PATH = f"specs/{SPEC}"
COMMAND = "uv run --with pytest pytest"  # PASS_CMD of test_sdd_drive holds an absolute path
PHASES = ("plan", "tasks", "implement", "check")
SKILLS = {"plan": "speckit-plan", "tasks": "speckit-tasks", "implement": "speckit-implement",
          "check": "speckit-converge"}
PLAN_INPUT = "- [constraint] Use the standard library only.\n"
RESUME = ("First check the current state of the files", "continue from the part that is not finished",
          "do not redo what is already done")


@pytest.fixture
def m(drive_module):  # noqa: F811
    return drive_module


@pytest.fixture
def root(tmp_path):
    project = make_project(tmp_path, git=False)
    add_spec(project, SPEC, plan=True, tasks=(3, 0), command=COMMAND)
    return project


def brief(m, root: Path, phase: str, agent: str = "claude", git: bool = True, continues: bool = False) -> str:
    return m.brief_text(root, attempt(7, SPEC, phase, None, agent=agent), git, continues)


def flat(text: str) -> str:
    """The text without its line wrapping."""
    return " ".join(text.split())


def has(text: str, *phrases: str) -> None:
    whole = flat(text)
    for phrase in phrases:
        assert phrase in whole, phrase


def report_fields(block: str) -> list[str]:
    """The field names of the report block that starts right after an SDD-REPORT line."""
    return [line.split(":", 1)[0] for line in block.lstrip("\n").split("\n\n", 1)[0].splitlines()]


# ======================================================== first line and items 1 and 2


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("agent", AGENTS)
def test_first_line_names_the_step(m, root, agent, phase):
    assert brief(m, root, phase, agent).split("\n")[0] == f"Step 7: {phase} of {SPEC_PATH}"


@pytest.mark.parametrize("phase", PHASES)
def test_the_executor_begins_at_once_and_decides(m, root, phase):
    has(brief(m, root, phase),
        "The maintainer of this project started this work", "Begin right away",
        "nobody will answer questions or approve anything", "Do not ask questions and do not wait for approval",
        "from the constitution (.specify/memory/constitution.md), the spec and the existing design",
        "write down the reason for each decision",
        "If the requirements contradict each other", "report status failed with kind requirements",
        f"Do only the {phase} phase of the spec in {SPEC_PATH}")


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("agent", AGENTS)
def test_the_speckit_skill_is_the_only_way(m, root, agent, phase):
    skill = SKILLS[phase]
    skill_file = f"{SKILL_DIRS[agent]}/{skill}/SKILL.md"
    text = brief(m, root, phase, agent)
    has(text,
        f"The only way to do this phase is the Spec Kit skill `{skill}`, in {skill_file}.",
        f"When you have a tool that runs skills, run `{skill}` with it",
        f"Otherwise read {skill_file} and follow all of it",
        f"You MUST NOT write or edit the artifacts of `{skill}` by hand")
    assert set(re.findall(r"\S+/SKILL\.md", text)) == {skill_file}


# ======================================================== item 3: what must not change


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("agent", AGENTS)
def test_protected_files_of_both_agents_are_named(m, root, agent, phase):
    section = brief(m, root, phase, agent).split("## Files you must not change")[1].split("\n## ")[0]
    has(section,
        "spec.md of any spec", ".specify/memory/constitution.md", ".specify/templates/", ".specify/scripts/",
        ".specify/integrations/", ".specify/workflows/", ".specify/integration.json", ".specify/init-options.json",
        "every `speckit-*` skill under .claude/skills/ and .agents/skills/",
        "the folders of other specs under specs/", "anything in .specify/sdd-drive/",
        "the checklists/ folder of any spec, or check off its items")


@pytest.mark.parametrize("phase", PHASES)
def test_an_existing_plan_input_is_protected(m, root, phase):
    write_tree(root, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    section = brief(m, root, phase).split("## Files you must not change")[1].split("\n## ")[0]
    has(section, "You MUST NOT create, modify or delete plan-input.md of any spec, including "
                 f"{SPEC_PATH}/plan-input.md")


# ======================================================== item 4: git


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("agent", AGENTS)
def test_git_rules(m, root, agent, phase):
    text = brief(m, root, phase, agent)
    has(text,
        f"The current branch is {SPEC}",
        "Leave no uncommitted changes when you finish.",
        "You MUST NOT push, switch or create branches, amend, rebase, reset, merge, stash or clean.",
        "These rules take precedence over every CLAUDE.md and AGENTS.md")
    assert f"\nBranch: {SPEC}\n" in text
    assert "do not commit" not in text
    if phase == "check":
        has(text, f"commit {SPEC_PATH}/tasks.md in one commit that holds only that file",
            "When nothing was found, you MUST NOT create any commit or change any file")
        assert "Commit to the current branch each time" not in flat(text)
    else:
        has(text, "Commit to the current branch each time")
        assert "one commit that holds only that file" not in flat(text)


@pytest.mark.parametrize("phase", PHASES)
def test_without_git_nothing_is_committed(m, root, phase):
    text = brief(m, root, phase, git=False)
    has(text, "This project is not a git repository: do not commit.")
    assert "\nBranch: (not a git repository)\n" in text
    for absent in ("The current branch is", "Commit to the current branch", "one commit that holds only that file"):
        assert absent not in flat(text), absent


# ======================================================== item 5: the rules of each phase


def test_plan_writes_the_test_command_line(m, root):
    has(brief(m, root, "plan"),
        "Write the test command of this spec on the **Testing**: line of plan.md",
        "inside the first backtick span of that line", "the same way on Windows and Linux")


def test_tasks_format_and_parallel_marks(m, root):
    has(brief(m, root, "tasks"),
        "`- [ ] T001 Description with the file path`",
        "go in the Notes section of tasks.md, never as task lines",
        "`- [ ] T001 [P] Description with the file path`", "change different files and do not depend on each other",
        "Every task names the files it changes", "Tasks that change the same file MUST NOT all be marked [P]",
        "You MUST NOT modify plan.md")


def test_implement_checks_off_and_handles_blocked_tasks_and_checklists(m, root):
    has(brief(m, root, "implement"),
        f"Do only the unchecked tasks in {SPEC_PATH}/tasks.md", "Check a task off as soon as it is done.",
        "You MUST NOT delete, rewrite or merge tasks.",
        "leave it unchecked and report status failed with kind blocked-task, listing the task IDs in tasks",
        f"run the test command and make it pass: `{COMMAND}`",
        f"unchecked items in {SPEC_PATH}/checklists/, the maintainer has already decided to continue",
        "Do not stop for it and do not report it as a failure.")


def test_implement_without_a_test_command(m, tmp_path):
    project = make_project(tmp_path, git=False)
    add_spec(project, SPEC, plan=True, tasks=(1, 0), command=None)
    has(brief(m, project, "implement"), "plan.md has no test command; report failed, kind tooling")


def test_check_only_appends(m, root):
    has(brief(m, root, "check"),
        f"The only write allowed is the Convergence section that `speckit-converge` appends at the end of "
        f"{SPEC_PATH}/tasks.md",
        "You MUST NOT modify code, tests, plan.md, spec.md or any other file.",
        "You MUST NOT check, rewrite, delete or renumber existing tasks.",
        "only report them through the appended tasks")


@pytest.mark.parametrize("git", [True, False])
def test_plan_input_is_handled_item_by_item(m, root, git):
    write_tree(root, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    text = brief(m, root, "plan", git=git)
    has(text,
        f"First read {SPEC_PATH}/plan-input.md", "pass all of its items, with their labels",
        "A [constraint] item MUST be followed", "[not-a-constraint]",
        "compare every item, one by one, with the constitution and the spec",
        "Report status failed with kind requirements",
        f"In {SPEC_PATH}/research.md you MUST write down, item by item")
    assert ("with a new commit" in flat(text)) is git
    assert ("there is nothing to commit" in flat(text)) is not git
    assert "read the file again" not in flat(text)
    assert "read the file again" in flat(brief(m, root, "plan", git=git, continues=True))
    for phase in ("tasks", "implement", "check"):
        assert "## Input for the plan" not in brief(m, root, phase, git=git)


@pytest.mark.parametrize("text", ["", "# Plan input\n", "a line without a label\n", "\ufeff- [constraint] x"])
def test_the_form_of_the_plan_input_does_not_matter(m, root, text):
    write_tree(root, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    usual = brief(m, root, "plan")
    write_tree(root, {f"{SPEC_PATH}/plan-input.md": text})
    assert brief(m, root, "plan") == usual and "## Input for the plan" in usual


def test_only_a_regular_plan_input_of_this_spec_counts(m, root):
    before = brief(m, root, "plan")
    assert "## Input for the plan" not in before
    write_tree(root, {"specs/002-beta/plan-input.md": PLAN_INPUT, f"{SPEC_PATH}/plan-input.md/a.txt": "a folder"})
    assert brief(m, root, "plan") == before


OTHER_INPUT = "specs/002-beta/plan-input.md"


@pytest.mark.parametrize("phase,change", [("plan", "change"), ("tasks", "add"), ("tasks", "delete"),
                                          ("implement", "change"), ("check", "change")])
def test_changing_any_plan_input_is_protected_changed(m, tmp_path, phase, change):
    options = {"plan": {}, "tasks": {"plan": True}, "implement": {"plan": True, "tasks": (1, 0)},
               "check": {"plan": True, "tasks": (1, 1)}}[phase]
    project = make_project(tmp_path, specs={SPEC: options, "002-beta": {}})
    if change != "add":
        write_tree(project, {OTHER_INPUT: PLAN_INPUT})
        commit_all(project)
    if phase == "check":
        write_state(project, blank_state(attempts=[attempt(1, phase="implement")],
                                         tests=[test_record(SPEC, hash_of(m, project, SPEC), head=head_of(project))]))

    def work(root: Path, spec: str, phase: str) -> None:
        good_work(root, spec, phase)
        if change == "delete":
            (root / OTHER_INPUT).unlink()
        else:
            write_tree(root, {OTHER_INPUT: "- [constraint] Other\n"})

    view = run_phase(m, project, SPEC, phase, work=work)
    assert view["outcome"] == "verify-failed"
    assert {"code": "protected-changed", "paths": [OTHER_INPUT]} in view["problems"]


@pytest.mark.parametrize("text", ["no label\n", "- [constraint] Changed after the plan\n"])
def test_a_plan_input_that_is_malformed_or_changed_after_the_plan_stops_nothing(m, tmp_path, text):
    project = make_project(tmp_path, specs={SPEC: {}})
    write_tree(project, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    commit_all(project)
    assert run_phase(m, project, SPEC, "plan")["outcome"] == "succeeded"
    write_tree(project, {f"{SPEC_PATH}/plan-input.md": text})
    commit_all(project)
    data = status(m, project)
    assert (data["next"]["action"], data["next"]["phase"]) == ("start", "tasks") and "plan_inputs" not in data
    assert run_phase(m, project, SPEC, "tasks")["outcome"] == "succeeded"


def test_the_record_of_applied_items_is_removed_by_the_first_write(m, tmp_path):
    project = make_project(tmp_path, specs={SPEC: {}})
    write_state(project, blank_state())
    old = state_file(project).with_name("plan-inputs.json")
    old.write_bytes(b"{whatever it holds")
    assert status(m, project)["own_dir"] == "ours" and old.exists()  # status writes nothing
    assert start_step(m, project, SPEC, "plan").code == 0
    assert not old.exists()


# ======================================================== item 7: continuing


@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", PHASES)
def test_continuing_checks_the_current_state_first(m, root, phase, git):
    fresh, again = brief(m, root, phase, git=git), brief(m, root, phase, git=git, continues=True)
    has(again, "## Continuing", *RESUME)
    for phrase in ("## Continuing", *RESUME):
        assert phrase not in flat(fresh), phrase


# ======================================================== item 8: secrets and the report


@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", PHASES)
def test_secrets_and_the_report(m, root, phase, git):
    text = brief(m, root, phase, git=git)
    has(text, "Never write secret values (keys, tokens, passwords)", "write nothing after it",
        "Every field is one line")
    blocks = text.split("\nSDD-REPORT\n")
    assert len(blocks) == 3
    convergence = ["convergence"] if phase == "check" else []
    assert report_fields(blocks[1]) == ["status", *convergence, "summary"]
    assert report_fields(blocks[2]) == ["status", "kind", "step", "reason", "tasks", "summary"]
    assert blocks[1].startswith("status: completed\n") and blocks[2].startswith("status: failed\n")
    has(blocks[2], "requirements, blocked-task, tests, tooling or other")
    assert ("convergence:" in text) is (phase == "check")
    if phase == "check":
        has(blocks[1], "converged when nothing was found, or tasks-appended when tasks were appended")


# ======================================================== the same for both agents, and nothing else


@pytest.mark.parametrize("plan_input", [False, True])
@pytest.mark.parametrize("continues", [False, True])
@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", PHASES)
def test_only_the_skill_path_depends_on_the_agent(m, root, phase, git, continues, plan_input):
    if plan_input:
        write_tree(root, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    claude, agy = (brief(m, root, phase, agent, git, continues).split("\n") for agent in ("claude", "agy"))
    assert claude != agy and len(claude) == len(agy)
    # Only a whole skill file path is replaced, so the lines naming both skills folders must be equal as they are.
    paths = [f"{SKILL_DIRS[agent]}/{SKILLS[phase]}/SKILL.md" for agent in ("claude", "agy")]
    for one, other in zip(claude, agy):
        assert one.replace(paths[0], paths[1]) == other


@pytest.mark.parametrize("plan_input", [False, True])
@pytest.mark.parametrize("continues", [False, True])
@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("agent", AGENTS)
def test_plain_english_without_paths_or_agent_specifics(m, root, agent, phase, git, continues, plan_input):
    if plan_input:
        write_tree(root, {f"{SPEC_PATH}/plan-input.md": PLAN_INPUT})
    text = brief(m, root, phase, agent, git, continues)
    assert str(root) not in text and str(Path.home()) not in text
    assert not re.search(r"(?:^|[\s`'\"(=])(?:~?/|[A-Za-z]:[\\/])\w", text)
    for word in ("child session", "structured output", "claude -p", "agy -p", "batch-start", "batch-end", "sdd-task",
                 "agent tool", "task tool", "skill tool", "invoke_subagent", "spawn_agent", "sendmessage",
                 "askuserquestion", "ask_question"):
        assert word not in flat(text).lower(), word
    assert not re.search(r"\b(opus|sonnet|haiku|fable|gemini|gpt)\b", text, re.IGNORECASE)
    assert "{" not in text and "}" not in text
    assert "\r" not in text and text.endswith("\n")
    if phase == "implement":
        text = text.replace(decisions_section(text), "")  # its format has fixed Chinese words
    assert not re.search("[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]", text)


# ======================================================== decisions of the executor (spec 028)


DECISIONS = "## Decisions of your own"


def decisions_section(text: str) -> str:
    return text.split(DECISIONS + "\n")[1].split("\n## Parallel tasks")[0]


@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("phase", PHASES)
def test_only_implement_asks_for_the_record_of_decisions(m, root, phase, git):
    text = brief(m, root, phase, git=git)
    assert (DECISIONS + "\n" in text) is (phase == "implement")
    assert ("decisions.md" in text) is (phase == "implement")


@pytest.mark.parametrize("git", [True, False])
def test_the_record_names_its_file_its_categories_and_its_format(m, root, git):
    section = decisions_section(brief(m, root, "implement", git=git))
    assert f"{SPEC_PATH}/decisions.md" in section
    assert re.findall(r"^   - ([A-Z]):", section, re.MULTILINE) == list("ABCDEFG")
    for fixed in ("# 自行決定的事項", "## D001 [B] ", "- 決定：", "- 檔案：", "- 文件的空白：", "- 比較過的做法：", "- 理由：",
                  "沒有比較過其他做法", "沒有自行決定的事項。"):
        assert fixed in section, fixed
    assert ("ommit" in section) is git
    assert max(len(line) for line in section.split("\n")) <= 120


@pytest.mark.parametrize("git", [True, False])
def test_a_subagent_reports_its_decisions_and_the_executor_records_them(m, root, git):
    section = parallel_section(brief(m, root, "implement", git=git))
    has(section, f"Do not write {SPEC_PATH}/decisions.md", "in your report instead. When you are done, report the files you changed",
        f"write the decisions it reported into {SPEC_PATH}/decisions.md yourself")
    assert ("in the same commit as the task" in flat(section)) is git


# ======================================================== start writes this text


@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("agent", AGENTS)
def test_start_writes_the_brief_and_continues_after_a_failure(m, tmp_path, agent, git):
    project = make_project(tmp_path, git=git, specs={SPEC: {"command": COMMAND}})  # committed: start needs a clean tree
    if git:
        run_phase(m, project, SPEC, "plan", agent, work=lambda root, spec, phase: add_spec(root, spec, plan=True,
                                                                                           command=COMMAND))
        phase = "tasks"
    else:
        phase = "plan"
    path = project / ".specify" / "sdd-drive" / "brief.md"
    for continues in (False, True):
        started = start_step(m, project, SPEC, phase, agent)
        assert started.code == 0, started.describe()
        assert started.json["continues"] is continues
        record = read_state(project)["attempts"][-1]
        written = path.read_bytes().decode("utf-8")
        assert written == m.brief_text(project, record, git, continues)
        assert ("## Continuing" in written) is continues
        assert written.startswith(f"Step {record['id']}: {phase} of {SPEC_PATH}\n")
        assert finish_step(m, project, *FAILED, status="failed").code == 0


# ======================================================== item 6, parallel tasks


PARALLEL = "## Parallel tasks"


def parallel_section(text: str) -> str:
    return text.split(PARALLEL)[1].split("\n## ")[0]


@pytest.mark.parametrize("git", [True, False])
def test_only_implement_explains_parallel_tasks(m, root, git):
    for phase in PHASES:
        assert (PARALLEL in brief(m, root, phase, git=git)) is (phase == "implement"), phase


@pytest.mark.parametrize("git", [True, False])
def test_the_parallel_rules(m, root, git):
    section = parallel_section(brief(m, root, "implement", git=git))
    has(section, "[P] comes right after its ID", "first check the current state of its files",
        "without [P]: one after the other", "the tasks they depend on are done", "at most 5 tasks may be running",
        "change the same file, test files included, MUST NOT run at the same time",
        "no tool that starts subagents, or starting one fails", "one after the other. That is not a failure",
        "exactly one task", "MUST NOT be stronger than yours", "the full text of the task", "the files it may change",
        "only the tests of its own files", "change only the files listed", "Do not check off tasks",
        "Do not start subagents", "Only you check tasks off", "let the tasks that are running end",
        "start no other task", "report status failed with the failed task IDs in tasks")


def test_the_parallel_rules_mention_commits_only_in_a_git_project(m, root):
    section = parallel_section(brief(m, root, "implement"))
    has(section, "Do not commit, and run no git command that changes the state", "Only you check tasks off and commit",
        "a separate commit whose message says it is unfinished and names the task IDs")
    plain = parallel_section(brief(m, root, "implement", git=False))
    assert "commit" not in plain and "git" not in plain


def test_the_parallel_rules_are_the_same_for_both_agents(m, root):
    sections = {parallel_section(brief(m, root, "implement", agent)) for agent in AGENTS}
    assert len(sections) == 1


@pytest.mark.parametrize("git", [True, False])
def test_the_parallel_rules_fit_the_line_length(m, root, git):
    assert max(len(line) for line in parallel_section(brief(m, root, "implement", git=git)).split("\n")) <= 120
