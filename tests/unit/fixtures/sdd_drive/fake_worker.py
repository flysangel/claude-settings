"""A stand-in for `agy` and `copilot` used by the sdd-drive tests; never calls a real model.

Started as `python fake_worker.py <agy|copilot> <args...>` (see write_wrapper). Standard library only.
It answers `agy models`, `copilot help config`, `agy usage --json` and model runs. Anything else, and a model run
without exactly the arguments sdd-drive must give, prints a message to stderr, logs nothing and exits 64.

Environment:
    FAKE_WORKER_LOG    file that receives one JSON line per event:
        {"event": "list", "tool"}
        {"event": "usage", "tool": "agy"}
        {"event": "start", "tool", "model", "name", "time", "argv", "cwd", "brief", "env", "git": []}
        {"event": "end", "tool", "model", "name", "time", "git": [{"args", "code"}]}; missing when it was killed
        "name" is the task ID or "files", "brief" the text of brief.md, and "env" holds SDD_DRIVE_SCRIPT and
        GIT_CONFIG_COUNT when they are set.
    FAKE_WORKER_CHILD  file the child of "hang" creates after 4 seconds
    FAKE_WORKER        JSON object, every key optional:
        "list"        {tool: "ok" (default) | "fail" | "garbage" | "hang"}
        "models"      {tool: [ids]}; see MODELS for the defaults
        "usage"       array; element n answers the n-th usage call (the last one is reused; calls are counted in
                      the log, so without a log it is always the first). Default [1]. An element is
                      a number: the remaining_fraction of both 5-hour buckets;
                      {bucket id: fraction}: only those buckets, with any JSON value; or
                      {"raw": text, "exit": code, "sleep": seconds}, every key optional
        "file_lists"  {task ID: [files]} for the default report of the "files" run
        "runs"        {model or "*": {name or "*": scenario or [scenarios]}}. The first match of [model][name],
                      [model]["*"], ["*"][name], ["*"]["*"] is used. From a list, the k-th run of the same model
                      and name uses element k (the last one is reused; runs are counted in the log)

A scenario is an object; every key is optional and they act in this order:
    "sleep_first"  seconds to wait before creating `started`
    "started"      false: do not create it
    "output"       text printed to stdout
    "sleep"        seconds to wait
    "files"        {path: text} to write; default for a task: {"src/<id lower>.txt": "work of <model> for <id>\\n"},
                   for "files": {}
    "append"       {path: text} appended to files that exist
    "delete"       [paths]
    "check"        true (its own task) or [ids]: check them off in the tasks.md of the spec named in brief.md
    "commit"       true: git add -A and git commit; exits 1 when git fails
    "git"          [[arguments], ...]: run git with each; the exit codes are in the end event, the output is dropped
    "hang"         true: start a child process (see FAKE_WORKER_CHILD), then sleep 60 seconds
    "report"       object for report.json; null: no report; a string: raw text. Default for a task:
                   {"result": "done", "summary": "did <id>", "reason": null}; for "files": from "file_lists"
    "bom"          true: start the report with a UTF-8 BOM
    "exit"         exit code, default 0
Paths are relative to the working folder or absolute.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PROMPT = re.compile(r"Read \.specify/sdd-drive/worker/([A-Za-z0-9]+)/brief\.md and do exactly what it says\.")
SPEC_FOLDER = re.compile(r"specs/[^/\s`]+")
AGY_FLAGS = ["--dangerously-skip-permissions"]
COPILOT_FLAGS = ["--allow-all-tools", "--no-ask-user", "--no-custom-instructions", "--disable-builtin-mcps",
                 "--no-auto-update", "--no-color", "--silent", "--deny-tool=shell(git push)"]
MODELS = {"agy": ["gemini-a", "gemini-b", "claude-c"], "copilot": ["cop-a", "cop-b"]}
COPILOT_HELP = """\
  `logLevel`: log verbosity.
    - "none"
    - "error"

  `model`: AI model to use for Copilot CLI; can be changed with /model command or --model flag option.
{models}
  `theme`: color theme.
    - "auto"
    - "dark"

  `banner`: show the banner at startup.
"""
LOGGED_VARIABLES = ("SDD_DRIVE_SCRIPT", "GIT_CONFIG_COUNT")
LOCK_OFFSET = 2 ** 30


def write_wrapper(folder: Path, tool: str) -> Path:
    """Create an executable `tool` in folder that runs this file as that tool; return its path."""
    if os.name == "nt":
        path = folder / f"{tool}.cmd"
        path.write_bytes(f'@"{sys.executable}" "{Path(__file__).resolve()}" {tool} %*\r\n'.encode())
    else:
        path = folder / tool
        path.write_bytes(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" {tool} "$@"\n'.encode())
        path.chmod(0o755)
    return path


def die(message: str, code: int = 64) -> None:
    print(message, file=sys.stderr)
    sys.exit(code)


# ------------------------------------------------------------------------ log


def append_line(descriptor: int, data: bytes) -> None:
    """One append write. Windows appends by seeking first, so there a lock keeps parallel workers apart."""
    if os.name != "nt":
        os.write(descriptor, data)
        return
    import msvcrt

    while True:
        os.lseek(descriptor, LOCK_OFFSET, os.SEEK_SET)  # a byte far past the end: readers are not blocked
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.01)
    try:
        os.write(descriptor, data)
    finally:
        os.lseek(descriptor, LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)


def log_event(event: str, tool: str, **fields) -> None:
    log = os.environ.get("FAKE_WORKER_LOG")
    if log:
        data = (json.dumps({"event": event, "tool": tool, **fields}) + "\n").encode("utf-8")
        with open(log, "ab", buffering=0) as handle:
            append_line(handle.fileno(), data)


def count_events(**fields) -> int:
    """How many events in the log have all these values."""
    log = os.environ.get("FAKE_WORKER_LOG")
    if not log or not Path(log).is_file():
        return 0
    count = 0
    for line in Path(log).read_bytes().split(b"\n"):
        try:
            event = json.loads(line.decode("utf-8"))
        except ValueError:  # the empty end, or a line another worker is writing
            continue
        count += all(event.get(key) == value for key, value in fields.items())
    return count


def pick(items: list, number: int):
    return items[min(number, len(items) - 1)]


# -------------------------------------------------------------- list and usage


def answer_list(tool: str, config: dict) -> None:
    log_event("list", tool)
    mode = (config.get("list") or {}).get(tool, "ok")
    models = (config.get("models") or {}).get(tool, MODELS[tool])
    if mode == "fail":
        die("not logged in", 1)
    elif mode == "garbage":
        print("Nothing to see here.\nNo settings are available.")
    elif mode == "hang":
        time.sleep(60)
    elif mode != "ok":
        die(f"unknown list mode {mode}", 2)
    elif tool == "agy":
        for model in models:
            print(f"{model}\t{model.replace('-', ' ').title()}")
    else:
        sys.stdout.write(COPILOT_HELP.format(models="".join(f'    - "{model}"\n' for model in models)))


def answer_usage(config: dict) -> None:
    answer = pick(config.get("usage") or [1], count_events(event="usage"))
    log_event("usage", "agy")
    if isinstance(answer, dict) and {"raw", "exit", "sleep"} & set(answer):
        time.sleep(answer.get("sleep", 0))
        sys.stdout.write(answer.get("raw", ""))
        sys.exit(answer.get("exit", 0))
    if not isinstance(answer, dict):
        answer = {"gemini-weekly": 0.01, "gemini-5h": answer, "3p-weekly": 0.01, "3p-5h": answer}
    groups = [{"name": "Gemini models", "buckets": []}, {"name": "Claude and GPT models", "buckets": []}]
    for name, fraction in answer.items():
        bucket = {"id": name, "window": "5h" if name.endswith("5h") else "weekly", "remaining_fraction": fraction}
        groups[0 if name.startswith("gemini") else 1]["buckets"].append(bucket)
    print(json.dumps({"command": {"data": {"groups": groups}}}))


# ------------------------------------------------------------------ model run


def take(args: list[str], flag: str) -> str:
    """Remove flag and its value from args; return the value."""
    if args.count(flag) != 1 or args.index(flag) + 1 >= len(args):
        die(f"missing or repeated {flag}")
    position = args.index(flag)
    value = args[position + 1]
    del args[position:position + 2]
    return value


def validate(tool: str, args: list[str]) -> tuple[str, str]:
    """Check the arguments required by research.md D5 and D11; return the model and the name of the worker folder."""
    if not Path(".specify").is_dir():
        die("the working folder must be the project root")
    rest = list(args)
    model = take(rest, "--model")
    prompt = take(rest, "--print" if tool == "agy" else "--prompt")
    if tool == "agy":
        folder = take(rest, "--add-dir")
        if not os.path.isdir(folder) or not os.path.samefile(folder, os.getcwd()):
            die("--add-dir must be the working folder")
    for flag in AGY_FLAGS if tool == "agy" else COPILOT_FLAGS:
        if flag not in rest:
            die(f"missing {flag}")
        rest.remove(flag)
    if rest:
        die(f"unexpected arguments: {rest!r}")
    match = PROMPT.fullmatch(prompt)
    if not match:
        die(f"unexpected prompt: {prompt!r}")
    name = match.group(1)
    if not (worker_folder(name) / "brief.md").is_file():
        die("brief.md not found")
    return model, name


def worker_folder(name: str) -> Path:
    return Path(".specify", "sdd-drive", "worker", name)


def find_scenario(config: dict, model: str, name: str) -> dict:
    runs = config.get("runs") or {}
    for model_key, name_key in ((model, name), (model, "*"), ("*", name), ("*", "*")):
        found = (runs.get(model_key) or {}).get(name_key)
        if found is not None:
            if isinstance(found, list):
                return pick(found, count_events(event="start", model=model, name=name)) if found else {}
            return found
    return {}


def check_off(brief: str, ids: list[str]) -> None:
    match = SPEC_FOLDER.search(brief)
    if not match:
        die("brief.md names no spec folder", 2)
    path = Path(match.group(0), "tasks.md")
    data = path.read_bytes()
    for task in ids:
        pattern = rb"(?m)^([ \t]*[-*][ \t]+)\[ \](?=[ \t]+" + re.escape(task).encode("utf-8") + rb"\b)"
        data = re.sub(pattern, rb"\1[x]", data)
    path.write_bytes(data)


def git(args: list[str]) -> int:
    return subprocess.run(["git", *args], env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode


def commit() -> None:
    identity = ["-c", "user.name=Fake Worker", "-c", "user.email=worker@example.invalid",
                "-c", "commit.gpgsign=false"]
    if git(["add", "-A"]) != 0 or git([*identity, "commit", "-m", "commit made by the worker"]) != 0:
        die("the worker could not commit", 1)


def hang() -> None:
    code = ("import os, time\ntime.sleep(4)\nname = os.environ.get('FAKE_WORKER_CHILD')\n"
            "if name:\n    open(name, 'w').close()\ntime.sleep(60)\n")
    subprocess.Popen([sys.executable, "-c", code])
    time.sleep(60)


def change_files(scenario: dict, default: dict) -> None:
    for name, text in scenario.get("files", default).items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    for name, text in scenario.get("append", {}).items():
        with open(name, "r+b") as handle:  # fails when the file does not exist
            handle.seek(0, os.SEEK_END)
            handle.write(text.encode("utf-8"))
    for name in scenario.get("delete", []):
        Path(name).unlink()


def write_report(path: Path, report, bom: bool) -> None:
    if report is None:
        return
    text = report if isinstance(report, str) else json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))


def run_model(tool: str, args: list[str], config: dict) -> int:
    model, name = validate(tool, args)
    folder = worker_folder(name)
    brief = (folder / "brief.md").read_bytes().decode("utf-8")
    scenario = find_scenario(config, model, name)
    log_event("start", tool, model=model, name=name, time=time.time(), argv=args, cwd=os.getcwd(), brief=brief,
              env={key: os.environ[key] for key in LOGGED_VARIABLES if key in os.environ}, git=[])
    if name == "files":
        files = {}
        listed = config.get("file_lists") or {}
        report = {"tasks": [{"id": task, "files": paths} for task, paths in listed.items()]}
    else:
        files = {f"src/{name.lower()}.txt": f"work of {model} for {name}\n"}
        report = {"result": "done", "summary": f"did {name}", "reason": None}

    time.sleep(scenario.get("sleep_first", 0))
    if scenario.get("started", True):
        (folder / "started").write_bytes(b"")
    if scenario.get("output"):
        print(scenario["output"], flush=True)
    time.sleep(scenario.get("sleep", 0))
    change_files(scenario, files)
    if scenario.get("check"):
        check_off(brief, [name] if scenario["check"] is True else scenario["check"])
    if scenario.get("commit"):
        commit()
    results = [{"args": command, "code": git(command)} for command in scenario.get("git", [])]
    if scenario.get("hang"):
        hang()
    write_report(folder / "report.json", scenario.get("report", report), bool(scenario.get("bom")))
    log_event("end", tool, model=model, name=name, time=time.time(), git=results)
    return scenario.get("exit", 0)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    if len(sys.argv) < 2 or sys.argv[1] not in MODELS:
        die("usage: fake_worker.py <agy|copilot> <args...>")
    tool, args = sys.argv[1], sys.argv[2:]
    config = json.loads(os.environ.get("FAKE_WORKER") or "{}")
    if args == (["models"] if tool == "agy" else ["help", "config"]):
        answer_list(tool, config)
    elif tool == "agy" and args == ["usage", "--json"]:
        answer_usage(config)
    else:
        sys.exit(run_model(tool, args, config))


if __name__ == "__main__":
    main()
