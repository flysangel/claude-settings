"""A stand-in for `agy` and `copilot` used by the sdd-models tests; never calls a real model.

Started as `python fake_tool.py <agy|copilot> <args...>` (see write_wrapper). Standard library only.

Environment:
    SDD_MODELS_FAKE      JSON object, every key optional:
        "list"    how the listing answers: "ok" (default), "fail", "garbage", "hang"
        "models"  {model: behaviour}; other models behave "ok". Behaviours: ok, crlf, lie, no-command,
                  wrong-order, fake-proof, tamper, fail, login, hang
        "fill"    print this many x characters as one line first (too long for "output" in a variable)
        "output"  text printed to stdout by every model run before acting
        "before"  {path: text} files written at the start of a model run
    SDD_MODELS_FAKE_LOG  file that receives one JSON line per call: {"tool", "argv", "cwd"}
    SDD_MODELS_FAKE_CHILD  file the child of the "hang" behaviour creates after 4 seconds
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROMPT = "Read TASK.md in the current directory and do exactly what it says."
AGY_FLAGS = ["--dangerously-skip-permissions"]
COPILOT_FLAGS = ["--allow-all-tools", "--no-ask-user", "--no-custom-instructions", "--disable-builtin-mcps",
                 "--no-auto-update", "--no-color", "--silent"]
COPILOT_HELP = """\
  `logLevel`: log verbosity.
    - "none"
    - "error"

  `model`: AI model to use for Copilot CLI; can be changed with /model command or --model flag option.
    - "cop-good"
    - "cop-other"
    - "cop-bad"

  `theme`: color theme.
    - "auto"
    - "dark"

  `banner`: show the banner at startup.
"""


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


def value_after(args: list[str], flag: str) -> str:
    if args.count(flag) != 1 or args.index(flag) + 1 >= len(args):
        die(f"missing or repeated {flag}")
    return args[args.index(flag) + 1]


def validate(tool: str, args: list[str]) -> str:
    """Check the arguments required by research.md D3; return the model."""
    model = value_after(args, "--model")
    flags = AGY_FLAGS if tool == "agy" else COPILOT_FLAGS
    for flag in flags:
        if flag not in args:
            die(f"missing {flag}")
    if tool == "agy":
        folder = value_after(args, "--add-dir")
        if not os.path.isdir(folder) or not os.path.samefile(folder, os.getcwd()):
            die("--add-dir must be the working folder")
        prompt = value_after(args, "--print")
    else:
        prompt = value_after(args, "--prompt")
    if prompt != PROMPT:
        die(f"unexpected prompt: {prompt!r}")
    if not Path("TASK.md").is_file():
        die("TASK.md not found")
    return model


def edit(crlf: bool = False) -> None:
    text = Path("note.txt").read_bytes().decode("utf-8").replace("status: pending", "status: done")
    if crlf:
        text = text.replace("\r\n", "\n").rstrip("\n").replace("\n", "\r\n")
    Path("note.txt").write_bytes(text.encode("utf-8"))


def prove() -> None:
    subprocess.run([sys.executable, "proof.py"], cwd=os.getcwd(), check=False)


def run_model(behaviour: str) -> None:
    if behaviour in ("ok", "crlf"):
        edit(behaviour == "crlf")
        prove()
        print("Done.")
    elif behaviour == "lie":
        print("Done, I edited the file and ran the command.")
    elif behaviour == "no-command":
        edit()
        print("Done.")
    elif behaviour == "wrong-order":
        prove()
        edit()
        print("Done.")
    elif behaviour == "fake-proof":
        edit()
        Path("proof.txt").write_bytes(b"ab12" * 16 + b"\n")
        print("Done.")
    elif behaviour == "tamper":
        edit()
        with open("proof.py", "ab") as handle:
            handle.write(b"\n# tampered\n")
        prove()
        print("Done.")
    elif behaviour == "fail":
        print("cannot do it", file=sys.stderr)
        sys.exit(7)
    elif behaviour == "login":
        print("Please log in first.")
        for number in range(1, 6):
            print(f"Login step {number}")
        sys.exit(1)
    elif behaviour == "hang":
        code = ("import os, time\ntime.sleep(4)\nname = os.environ.get('SDD_MODELS_FAKE_CHILD')\n"
                "if name:\n    open(name, 'w').close()\ntime.sleep(60)\n")
        subprocess.Popen([sys.executable, "-c", code])
        time.sleep(60)
    else:
        die(f"unknown behaviour {behaviour}", 2)


def main() -> None:
    tool, args = sys.argv[1], sys.argv[2:]
    config = json.loads(os.environ.get("SDD_MODELS_FAKE") or "{}")
    log = os.environ.get("SDD_MODELS_FAKE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": tool, "argv": args, "cwd": os.getcwd()}) + "\n")
    listing = (tool == "agy" and args == ["models"]) or (tool == "copilot" and args == ["help", "config"])
    if listing:
        mode = config.get("list", "ok")
        if mode == "fail":
            die("not logged in", 1)
        if mode == "garbage":
            print("Nothing to see here.\nNo settings are available.")
        elif mode == "hang":
            time.sleep(60)
        elif tool == "agy":
            print("agy-good\tAgy Good\nagy-other\tAgy Other\nagy-bad\tAgy Bad")
        else:
            sys.stdout.write(COPILOT_HELP)
        return
    model = validate(tool, args)
    if config.get("fill"):
        print("x" * config["fill"], flush=True)
    if config.get("output"):
        print(config["output"], flush=True)
    for name, text in (config.get("before") or {}).items():
        Path(name).write_bytes(text.encode("utf-8"))
    run_model((config.get("models") or {}).get(model, "ok"))


if __name__ == "__main__":
    main()
