# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Rebuild a new project from an old project's constitution and specs: check, files, show, save, preview, claim,
verify, focus, clear.

Usage:
    uv run sdd_rebuild.py check   [--old <dir>]                      new and old project, saved progress, next step
    uv run sdd_rebuild.py files   [--old <dir>] [--scope <path>]...  the old project's readable files
    uv run sdd_rebuild.py show    <path> [--old <dir>] [--lines a-b] one old file, secret lines withheld
    uv run sdd_rebuild.py save    [--refresh-source]                 validate the full progress read from stdin, save it
    uv run sdd_rebuild.py preview                                    check the saved progress by the rules of confirming
    uv run sdd_rebuild.py claim   <feature-id> [--dir <specs/name>]  record the spec folder just generated for a feature
    uv run sdd_rebuild.py verify                                     check the generated constitution and specs
    uv run sdd_rebuild.py focus                                      point .specify/feature.json at the first new spec
    uv run sdd_rebuild.py clear                                      remove the saved progress

Run it from the root of the new project. Output is one JSON object on stdout. The old project is only read: this
script never writes there. The neighbouring sdd-grill script is loaded when a command first needs it; nothing is
loaded or run when this file is imported.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import stat as stat_module
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
# 2 is not used.
EXIT_STATE = 3

SCHEMA = 2
TOOL = "sdd-rebuild"

COMMANDS = ("check", "files", "show", "save", "preview", "claim", "verify", "focus", "clear")
USAGE = (
    "usage: sdd_rebuild.py check [--old <dir>] | files [--old <dir>] [--scope <path>]... | "
    "show <path> [--old <dir>] [--lines a-b] | save [--refresh-source] | preview | claim <feature-id> [--dir <specs/name>] "
    "| verify | focus | clear"
)

OWN_DIR = ".specify/sdd-rebuild"
PROGRESS_NAME = "progress.json"
GITIGNORE_NAME = ".gitignore"
OWN_FILES = (GITIGNORE_NAME, PROGRESS_NAME)
OWN_GITIGNORE = "# Created by sdd-rebuild. Local rebuild progress; never committed.\n*\n"

CONSTITUTION_PATH = ".specify/memory/constitution.md"
FEATURE_JSON_PATH = ".specify/feature.json"
SPECS_DIR = "specs"
LEFTOVER_PATHS = (".sdd-export", ".sdd-rebuild/lineage.json")


def utc_now() -> str:
    """The time in UTC to the second; the only source of saved_at (tests replace it)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -------------------------------------------------------------- neighbour

_cache: dict[str, object] = {}


def neighbour_cache() -> dict:
    """The neighbour modules loaded so far (empty until a command needs them)."""
    return dict(_cache)


def neighbour_path(skill: str, module: str) -> Path:
    """<this file>/../../../<skill>/scripts/<module>.py, in the repository and once installed."""
    return Path(os.path.abspath(__file__)).parents[2] / skill / "scripts" / f"{module}.py"


def load_neighbour(skill: str, module: str):
    """The neighbouring skill's script as a module, or None when it is missing or fails to load."""
    if skill in _cache:
        return _cache[skill]
    path = neighbour_path(skill, module)
    if not path.is_file():
        return None
    loaded = sys.modules.get(module)
    loaded_file = getattr(loaded, "__file__", None)
    if loaded_file:
        try:
            if os.path.samefile(loaded_file, path):
                _cache[skill] = loaded
                return loaded
        except OSError:
            pass
    # A copy somewhere else must not replace a module of that name that is already loaded.
    name = module if module not in sys.modules else f"_sdd_rebuild_{module}_{id(path)}"
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    try:
        spec.loader.exec_module(result)
    except BaseException:
        sys.modules.pop(name, None)
        return None
    _cache[skill] = result
    return result


def neighbours() -> list[str]:
    """Load sdd-grill; the names of the missing skills (empty when it is there)."""
    return [] if load_neighbour("sdd-grill", "sdd_grill") is not None else ["sdd-grill"]


def G():
    """sdd-grill's script; only called after neighbours() found it."""
    return _cache["sdd-grill"]


# --------------------------------------------------------------- helpers

DRIVE = re.compile(r"^[A-Za-z]:")
ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ID_MAX = 64
CODE_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})", re.MULTILINE)
WITHHELD = re.compile(r"^\[line (\d+) withheld: looks like a secret\]$")
PRIVATE_KEY_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
PRIVATE_KEY_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")
TEMPLATE_MARKERS = {"constitution": ("[PROJECT_NAME]", "[PRINCIPLE_1_NAME]"), "spec": ("[FEATURE NAME]",)}


def dumps(data) -> bytes:
    """JSON in UTF-8; a byte of a file name that is not valid UTF-8 becomes a JSON escape that loads back unchanged."""
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8", errors="backslashreplace")


def normalize_newlines(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(normalize_newlines(data)).hexdigest()


def path_problem(path) -> str | None:
    """Why path is not a relative, slash-separated project path, or None when it is one."""
    if not isinstance(path, str) or not path:
        return "is not a non-empty string"
    if "\\" in path:
        return "uses a backslash; separate with /"
    if path.startswith("/") or DRIVE.match(path):
        return "is absolute; use a path relative to the project root"
    parts = path.split("/")
    if any(part == "" for part in parts):
        return "has an empty segment"
    if any(part in (".", "..") for part in parts):
        return "contains . or .."
    return None


def secret_lines(text: str) -> list[int]:
    """Line numbers (from 1) of the lines that look like secrets; a private key is withheld from BEGIN to END."""
    found: list[int] = []
    in_key = False
    for number, line in enumerate(text.split("\n"), start=1):
        if in_key:
            found.append(number)
            if PRIVATE_KEY_END.search(line):
                in_key = False
        elif PRIVATE_KEY_BEGIN.search(line):
            found.append(number)
            in_key = not PRIVATE_KEY_END.search(line)
        elif G().looks_like_secret(line):
            found.append(number)
    return found


def mask_text(text: str) -> tuple[str, list[int]]:
    """The text with each secret line replaced by a placeholder (line numbers unchanged), and those line numbers."""
    hits = set(secret_lines(text))
    lines = text.split("\n")
    return "\n".join(f"[line {n} withheld: looks like a secret]" if n in hits else line
                     for n, line in enumerate(lines, start=1)), sorted(hits)


# ------------------------------------------------------------------ git


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    """Run a read-only git subcommand in root; no optional locks, no fsmonitor. None when git cannot be started."""
    try:
        return subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args], cwd=root,
                              capture_output=True)
    except OSError:
        return None


def is_git_repository(root: Path) -> bool:
    done = run_git(root, "rev-parse", "--is-inside-work-tree")
    return done is not None and done.returncode == 0 and done.stdout.strip() == b"true"


def encodable(path: str) -> bool:
    """False when the path holds bytes that are not valid UTF-8 (they come back as surrogates)."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def printable(path: str) -> str:
    """The path with any invalid byte written as an escape, so that it can be output as UTF-8."""
    return path.encode("utf-8", errors="backslashreplace").decode("utf-8")


def printable_data(value):
    """The data of an output with every string printable, names that came from the file system included."""
    if isinstance(value, str):
        return printable(value)
    if isinstance(value, dict):
        return {printable_data(key): printable_data(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [printable_data(entry) for entry in value]
    return value


def git_list(root: Path, *args: str) -> list[str] | None:
    done = run_git(root, "ls-files", "-z", *args)
    if done is None or done.returncode != 0:
        return None
    return [entry.decode("utf-8", errors="surrogateescape") for entry in done.stdout.split(b"\0") if entry]


# ----------------------------------------------------------- secret files

SECRET_DIRS = (".ssh", ".aws", ".gnupg")
SECRET_NAMES = (".env", ".netrc", "_netrc", ".npmrc", ".pypirc", "credentials")
SECRET_PREFIXES = (".env.", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials.", "secrets.", "service-account")
SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".tfvars", ".tfstate")
SECRET_JSON_YAML = (".json", ".yaml", ".yml")


def is_secret_name(name: str) -> bool:
    name = name.lower()
    if name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES):
        return True
    if name.startswith(SECRET_PREFIXES):
        return not name.startswith("service-account") or name.endswith(".json")
    if ".tfstate." in name:
        return True
    return "secret" in name and name.endswith(SECRET_JSON_YAML)


def is_secret_path(path: str) -> bool:
    """True for a file that is never opened; decided from the path alone, case-insensitively."""
    parts = path.lower().split("/")
    if any(part in SECRET_DIRS for part in parts[:-1]):
        return True
    return is_secret_name(parts[-1])


# -------------------------------------------------------------- read scope

DEPENDENCY_DIRS = frozenset({
    "node_modules", "bower_components", "jspm_packages", "vendor", ".venv", "venv", "pods", "carthage", ".terraform",
    ".bundle",
})
BUILD_DIRS = frozenset({
    "dist", "build", "target", "bin", "obj", "out", ".next", ".nuxt", ".svelte-kit", ".output", "coverage", "htmlcov",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox", ".gradle", ".cache", ".parcel-cache",
    ".turbo", ".eggs",
})
BUILD_SUFFIX = ".egg-info"
TOOLING_DIRS = frozenset({".git", ".idea", ".vscode", ".claude", ".sdd-export", ".sdd-rebuild", ".specify"})
GENERATED_NAMES = frozenset({
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "npm-shrinkwrap.json", "uv.lock", "poetry.lock",
    "pipfile.lock", "cargo.lock", "go.sum", "composer.lock", "gemfile.lock", "packages.lock.json",
})
GENERATED_SUFFIXES = (".min.js", ".min.css", ".map")
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".icns", ".webp", ".tif", ".tiff", ".psd", ".heic", ".avif",
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a", ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".wmv",
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".whl", ".nupkg",
    ".exe", ".dll", ".so", ".dylib", ".a", ".lib", ".o", ".obj", ".class", ".pyc", ".pyo", ".wasm", ".bin", ".msi",
    ".dmg", ".iso", ".apk", ".ipa",
    ".db", ".sqlite", ".sqlite3", ".mdb", ".accdb",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
)
LARGE_FILE = 1024 * 1024
MAX_FILES = 1500
MAX_BYTES = 10 * 1024 * 1024
SNIFF_BYTES = 8 * 1024
MANIFEST_NAMES = frozenset({
    "package.json", "pyproject.toml", "setup.py", "go.mod", "cargo.toml", "pom.xml", "build.gradle",
    "build.gradle.kts", "composer.json", "gemfile", "mix.exs", "pubspec.yaml",
})
MANIFEST_SUFFIXES = (".csproj", ".sln")
SKIPPED_KEYS = ("ignored", "dependency", "build", "tooling", "generated", "secret", "binary", "large", "planning")
ROOT_AREA = "."


def folder_category(name: str, top: bool) -> str | None:
    name = name.lower()
    if top and name in TOOLING_DIRS:
        return "tooling"
    if name in DEPENDENCY_DIRS:
        return "dependency"
    if name in BUILD_DIRS or name.endswith(BUILD_SUFFIX):
        return "build"
    return None


def excluded_folder(path: str, is_dir: bool = False) -> tuple[str, str] | None:
    """(category, folder) for the first folder of path that is excluded; the constitution stays readable."""
    if path == CONSTITUTION_PATH:
        return None
    parts = path.split("/")
    folders = parts if is_dir else parts[:-1]
    for index, name in enumerate(folders):
        category = folder_category(name, index == 0)
        if category:
            return category, "/".join(parts[: index + 1])
    return None


def name_category(name: str) -> str | None:
    lowered = name.lower()
    if is_secret_name(lowered):
        return "secret"
    if lowered in GENERATED_NAMES or lowered.endswith(GENERATED_SUFFIXES):
        return "generated"
    if lowered.endswith(BINARY_SUFFIXES):
        return "binary"
    return None


def excluded_category(path: str, is_dir: bool = False) -> str | None:
    folder = excluded_folder(path, is_dir)
    if folder:
        return folder[0]
    if is_secret_path(path):
        return "secret"
    return None if is_dir else name_category(path.rsplit("/", 1)[-1])


def inside(root: Path, target: str) -> bool:
    try:
        Path(target).relative_to(os.path.realpath(root))
    except ValueError:
        return False
    return True


def is_planning(root: Path, path: str) -> bool:
    """A file under specs/<name>/ (a folder that holds a spec.md) other than the spec.md itself."""
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != SPECS_DIR or (len(parts) == 3 and parts[2] == "spec.md"):
        return False
    return (root / SPECS_DIR / parts[1] / "spec.md").is_file()


def link_category(root: Path, path: str, listed: set[str] | None) -> str | None:
    """Why a symbolic link to a file is not readable, judged by where it really leads; nothing is opened.

    listed holds the files git does not ignore, or is None without git.
    """
    real = os.path.realpath(root / path)
    if not inside(root, real) or os.path.isdir(real):
        return "ignored"
    target = Path(real).relative_to(os.path.realpath(root)).as_posix()
    category = excluded_category(target)
    if category:
        return category
    if is_planning(root, target):
        return "planning"
    if listed is not None and target not in listed and target != CONSTITUTION_PATH:
        return "ignored"
    return None


def file_category(root: Path, path: str, listed: set[str] | None = None) -> tuple[str | None, int]:
    """(category or None when readable, size) of one file; secret files are judged by name and never opened.

    A symbolic link is judged both by its own path and by the path it leads to.
    """
    full = root / path
    if is_secret_path(path):
        return "secret", 0
    category = name_category(path.rsplit("/", 1)[-1])
    if category:
        return category, 0
    if is_planning(root, path):
        return "planning", 0
    if full.is_symlink():
        category = link_category(root, path, listed)
        if category:
            return category, 0
    try:
        info = full.stat()
    except OSError:
        return "ignored", 0
    if not stat_module.S_ISREG(info.st_mode):
        return "ignored", 0
    size = info.st_size
    if size > LARGE_FILE:
        return "large", size
    try:
        with open(full, "rb") as handle:
            if b"\0" in handle.read(SNIFF_BYTES):
                return "binary", size
    except OSError:
        return "ignored", 0
    return None, size


def always_read(path: str) -> bool:
    """The constitution and every specs/<name>/spec.md, read whatever the scope."""
    parts = path.split("/")
    return path == CONSTITUTION_PATH or (len(parts) == 3 and parts[0] == SPECS_DIR and parts[2] == "spec.md")


class Scan:
    """Every readable file of a project with its size, and every excluded file or folder with its category."""

    def __init__(self, root: Path, documents: list[str]):
        """documents are the canonical documents of R2: readable whatever git ignores or a folder is called."""
        self.root = root
        self.readable: dict[str, int] = {}
        self.skipped: list[tuple[str, str]] = []
        listed = git_list(root, "--cached", "--others", "--exclude-standard") if is_git_repository(root) else None
        self.ignore_source = "none" if listed is None else "git"
        self.listed = None if listed is None else set(listed)
        if listed is None:
            self._walk()
        else:
            self._from_git(listed)
        constitution = root / CONSTITUTION_PATH
        if CONSTITUTION_PATH not in self.readable and constitution.is_file() and not constitution.is_symlink():
            category, size = file_category(root, CONSTITUTION_PATH)
            if category is None:
                self.readable[CONSTITUTION_PATH] = size
        for path in documents:
            if path not in self.readable:
                self.readable[path] = (root / path).stat().st_size
        self.skipped = [(category, path) for category, path in self.skipped if path not in self.readable]

    def _add_file(self, path: str) -> None:
        if not encodable(path):
            self.skipped.append(("ignored", printable(path)))
            return
        category, size = file_category(self.root, path, self.listed)
        if category is None:
            self.readable[path] = size
        else:
            self.skipped.append((category, path))

    def _walk(self) -> None:
        for current, dirs, names in os.walk(self.root, followlinks=False):
            base = Path(current).relative_to(self.root).as_posix()
            prefix = "" if base == "." else base + "/"
            descend = []
            for name in sorted(dirs):
                rel = prefix + name
                category = folder_category(name, top=not prefix)
                if not encodable(rel):
                    self.skipped.append(("ignored", printable(rel)))
                elif (Path(current) / name).is_symlink():
                    self.skipped.append(("ignored", rel))
                elif category:
                    self.skipped.append((category, rel))
                else:
                    descend.append(name)
            dirs[:] = descend
            for name in sorted(names):
                self._add_file(prefix + name)

    def _from_git(self, listed: list[str]) -> None:
        folders: set[tuple[str, str]] = set()
        for path in sorted(set(listed)):
            full = self.root / path
            if not full.is_file() and not full.is_symlink():
                continue
            if not encodable(path):
                self.skipped.append(("ignored", printable(path)))
                continue
            folder = excluded_folder(path)
            if folder:
                folders.add(folder)
                continue
            if full.is_symlink() and os.path.isdir(full):
                self.skipped.append(("ignored", path))
                continue
            self._add_file(path)
        self.skipped.extend(folders)
        ignored = git_list(self.root, "--others", "--ignored", "--exclude-standard", "--directory") or []
        self.skipped.extend(("ignored", printable(entry.rstrip("/"))) for entry in ignored)

    def within(self, scopes: list[str]) -> tuple[dict[str, int], list[tuple[str, str]]]:
        """The readable files and the exclusions under the scopes; no scopes means the whole project."""
        if not scopes:
            return dict(self.readable), list(self.skipped)

        def covered(path: str) -> bool:
            return any(path == scope or path.startswith(scope + "/") for scope in scopes)

        readable = {path: size for path, size in self.readable.items() if covered(path) or always_read(path)}
        return readable, [(category, path) for category, path in self.skipped if covered(path)]


def summary_of(readable: dict[str, int], skipped: list[tuple[str, str]]) -> dict:
    """files, bytes, too_large, areas, skipped and secret_files of a set of readable files and exclusions."""
    areas: dict[str, dict] = {}
    for path, size in readable.items():
        head, _, rest = path.partition("/")
        name = head if rest else ROOT_AREA
        area = areas.setdefault(name, {"path": name, "files": 0, "bytes": 0, "manifests": []})
        area["files"] += 1
        area["bytes"] += size
        leaf = rest if rest else head
        if "/" not in leaf and (leaf.lower() in MANIFEST_NAMES or leaf.lower().endswith(MANIFEST_SUFFIXES)):
            area["manifests"].append(leaf)
    ordered = sorted((a for a in areas.values() if a["path"] != ROOT_AREA), key=lambda a: a["path"])
    if ROOT_AREA in areas:
        ordered.append(areas[ROOT_AREA])
    for area in ordered:
        area["manifests"].sort()
    count, total = len(readable), sum(readable.values())
    with_manifests = sum(1 for area in ordered if area["manifests"])
    counts = {key: 0 for key in SKIPPED_KEYS}
    for category, _ in skipped:
        counts[category] += 1
    return {
        "files": count,
        "bytes": total,
        "too_large": count > MAX_FILES or total > MAX_BYTES or with_manifests >= 2,
        "areas": ordered,
        "skipped": counts,
        "secret_files": sorted(path for category, path in skipped if category == "secret"),
    }


def scope_problem(root: Path, scan: Scan, scope: str) -> str | None:
    """Why a --scope path cannot be used, or None."""
    if not encodable(scope):
        return f"the scope {scope!r} is not valid UTF-8"
    problem = path_problem(scope)
    if problem:
        return f"the scope {scope!r} {problem}"
    target = root / scope
    if not target.exists() and not target.is_symlink():
        return f"the scope {scope!r} does not exist in the project"
    if not inside(root, os.path.realpath(target)):
        return f"the scope {scope!r} is outside the project"
    is_dir = target.is_dir()
    category = excluded_category(scope, is_dir)
    if category is None and not is_dir and scope not in scan.readable:
        category = next((c for c, path in scan.skipped if path == scope), "excluded")
    if category is None and any(c == "ignored" and (scope == p or scope.startswith(p + "/")) for c, p in scan.skipped):
        category = "ignored"
    if category:
        return f"the scope {scope!r} is excluded from reading ({category})"
    return None


def normalized_scope(scope: str) -> str:
    scope = scope.replace("\\", "/") if os.sep == "\\" else scope
    while scope.endswith("/") and len(scope) > 1:
        scope = scope[:-1]
    return scope


def inventory_of(scan: Scan) -> dict:
    summary = summary_of(*scan.within([]))
    return {**summary, "ignore_source": scan.ignore_source}


# ------------------------------------------------------ canonical documents


def read_documents(old: Path) -> tuple[list[dict], list[dict]]:
    """(documents with their text, irregular files) of the old project; the single judgement of R2.

    A canonical document is a regular UTF-8 file at the Spec Kit location that is not blank and not a template.
    """
    candidates = [("constitution", CONSTITUTION_PATH)]
    specs = old / SPECS_DIR
    if specs.is_dir() and not specs.is_symlink():
        for entry in sorted(specs.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not entry.is_symlink() and os.path.lexists(entry / "spec.md"):
                candidates.append(("spec", f"{SPECS_DIR}/{entry.name}/spec.md"))
    documents, irregular = [], []
    for kind, rel in candidates:
        if not encodable(rel):
            irregular.append({"path": printable(rel), "why": "encoding"})
            continue
        full = old / rel
        try:
            info = full.lstat()
        except OSError:
            continue
        if not stat_module.S_ISREG(info.st_mode):
            irregular.append({"path": rel, "why": "not-regular"})
            continue
        try:
            data = normalize_newlines(full.read_bytes())
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            irregular.append({"path": rel, "why": "encoding"})
            continue
        if not text.strip():
            irregular.append({"path": rel, "why": "empty"})
        elif any(marker in text for marker in TEMPLATE_MARKERS[kind]):
            irregular.append({"path": rel, "why": "template"})
        else:
            masked, hits = mask_text(text)
            documents.append({"path": rel, "kind": kind, "sha256": hashlib.sha256(data).hexdigest(),
                              "masked": bool(hits), "text": masked})
    return documents, irregular


def leftovers_of(old: Path) -> list[str]:
    """The old-flow leftovers that exist; only lstat, nothing is opened."""
    found = []
    for rel in LEFTOVER_PATHS:
        try:
            (old / rel).lstat()
        except OSError:
            continue
        found.append(rel)
    return found


# ------------------------------------------------------------ old project


def fold_case() -> bool:
    return os.name == "nt"


def path_key(path) -> str:
    real = os.path.realpath(path)
    return os.path.normcase(real).lower() if fold_case() else real


def relation(new: Path, old: Path) -> str:
    """"ok", "same", "old-inside-new" or "new-inside-old", comparing real paths."""
    a, b = path_key(new), path_key(old)
    if a == b:
        return "same"
    if b.startswith(a.rstrip("/\\") + os.sep) or b.startswith(a.rstrip("/\\") + "/"):
        return "old-inside-new"
    if a.startswith(b.rstrip("/\\") + os.sep) or a.startswith(b.rstrip("/\\") + "/"):
        return "new-inside-old"
    return "ok"


def old_state(root: Path, old: str) -> tuple[str, str]:
    """(real path, state) with states missing, not-folder, same, old-inside-new, new-inside-old or ok."""
    real = os.path.realpath(root / old)
    if not os.path.exists(real):
        return real, "missing"
    if not os.path.isdir(real):
        return real, "not-folder"
    found = relation(root, Path(real))
    return real, ("ok" if found == "ok" else found)


class OldProject:
    """The old project as `check` shows it: state, documents, irregular files, leftovers and the scan (read only)."""

    def __init__(self, root: Path, old: str):
        self.path, self.state = old_state(root, old)
        self.documents: list[dict] = []
        self.irregular: list[dict] = []
        self.leftovers: list[str] = []
        self.scan: Scan | None = None
        if self.state != "ok":
            return
        old_path = Path(self.path)
        self.leftovers = leftovers_of(old_path)
        self.documents, self.irregular = read_documents(old_path)
        self.scan = Scan(old_path, [d["path"] for d in self.documents])
        if not self.scan.readable and not self.documents:
            self.state = "empty"

    def public(self) -> dict:
        usable = self.scan is not None
        return {
            "path": self.path,
            "state": self.state,
            "documents": [{k: v for k, v in d.items() if k != "text"} for d in self.documents],
            "irregular": self.irregular,
            "leftovers": self.leftovers,
            "inventory": inventory_of(self.scan) if usable else None,
        }


# --------------------------------------------------------------- progress


class Invalid(Exception):
    def __init__(self, path: str, message: str, secret: bool = False):
        super().__init__(f"{path} {message}")
        self.path = path
        self.secret = secret


class Usage(Exception):
    pass


def _join(path: str, key) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def _object(value, path: str, fields: tuple, optional: tuple = ()) -> dict:
    if not isinstance(value, dict):
        raise Invalid(path or "(top level)", "must be an object")
    for key in value:
        if key not in fields and key not in optional:
            if G().looks_like_secret(str(key)):
                raise Invalid(path or "(top level)", "holds a field name that looks like a secret", True)
            raise Invalid(_join(path, key), "is not a field of the progress")
    for key in fields:
        if key not in value:
            raise Invalid(_join(path, key), "is missing")
    return value


def _text(value, path: str, nullable: bool = False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip():
        raise Invalid(path, "must be a non-empty string" + (" or null" if nullable else ""))
    if CODE_FENCE.search(value):
        raise Invalid(path, "holds a code block; describe the behaviour instead")
    return value


def _choice(value, path: str, choices: tuple, nullable: bool = False):
    if value is None and nullable:
        return None
    if value not in choices:
        raise Invalid(path, "must be one of " + ", ".join(choices))
    return value


def _array(value, path: str) -> list:
    if not isinstance(value, list):
        raise Invalid(path, "must be an array")
    return value


def _bool(value, path: str) -> bool:
    if not isinstance(value, bool):
        raise Invalid(path, "must be true or false")
    return value


def _id(value, path: str) -> str:
    if not isinstance(value, str) or len(value) > ID_MAX or not ID_PATTERN.match(value):
        raise Invalid(path, "must be lowercase letters and digits joined by single hyphens")
    return value


def _paths(value, path: str, minimum: int = 0) -> list[str]:
    result = _array(value, path)
    if len(result) < minimum:
        raise Invalid(path, f"needs at least {minimum} path")
    for index, entry in enumerate(result):
        problem = path_problem(entry)
        if problem:
            raise Invalid(_join(path, index), problem)
    return result


def is_spec_dir_form(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"specs/[^/\\]+", value) is not None and value not in ("specs/.", "specs/..")


PHASES = ("deciding", "confirmed")
STAGES = ("reading", "items", "summary")
ACTIONS = ("create", "amend", "keep", "none")
KINDS = ("principle", "governance", "feature")
ORIGINS = ("document", "code", "mixed")
DECISIONS = ("keep", "modify", "merge", "drop")
DERIVED_STATUSES = ("evidenced", "pending", "confirmed", "dropped")
DOUBT_KINDS = ("bug", "contradiction", "improvement", "unconfirmed")
DOUBT_DECISIONS = ("include", "modify", "discard")
GENERATION_STATES = ("pending", "written", "reviewed", "not-needed")
GENERATION_ORDER = {"pending": 0, "written": 1, "reviewed": 2, "not-needed": 0}
SECTION_OF_KIND = {"principle": "principles", "governance": "governance", "feature": "features"}
PROGRESS_FIELDS = ("schema", "tool", "old_project", "language", "phase", "stage", "scope", "items", "doubts",
                   "constitution", "target", "generation")
SCRIPT_FIELDS = ("source", "baseline", "saved_at", "fingerprint")
STORED_ORDER = PROGRESS_FIELDS + SCRIPT_FIELDS


def _derived(value, path: str) -> dict:
    value = _object(value, path, ("text", "evidence", "status"))
    _text(value["text"], _join(path, "text"))
    _paths(value["evidence"], _join(path, "evidence"))
    _choice(value["status"], _join(path, "status"), DERIVED_STATUSES)
    return value


def _item(value, path: str) -> dict:
    value = _object(value, path, ("id", "kind", "title", "origin", "decision"), ("document", "derived", "reason"))
    _id(value["id"], _join(path, "id"))
    _choice(value["kind"], _join(path, "kind"), KINDS)
    _text(value["title"], _join(path, "title"))
    _choice(value["origin"], _join(path, "origin"), ORIGINS)
    document = value.get("document")
    if document is not None:
        problem = path_problem(document)
        if problem:
            raise Invalid(_join(path, "document"), problem)
    value["document"] = document
    value["derived"] = [_derived(d, _join(_join(path, "derived"), i))
                        for i, d in enumerate(_array(value.get("derived", []), _join(path, "derived")))]
    _choice(value["decision"], _join(path, "decision"), DECISIONS, nullable=True)
    value["reason"] = _text(value.get("reason"), _join(path, "reason"), nullable=True)
    if value["origin"] == "document" and value["derived"]:
        raise Invalid(_join(path, "derived"), "must be empty when the content comes from a document")
    if value["origin"] != "document" and not value["derived"]:
        raise Invalid(_join(path, "derived"), "needs at least one requirement when the content is derived")
    if value["origin"] != "code" and value["document"] is None:
        raise Invalid(_join(path, "document"), "is required when the content comes from a document")
    if value["origin"] == "code" and value["document"] is not None:
        raise Invalid(_join(path, "document"), "must be null when the content is derived from code")
    return value


def _doubt(value, path: str) -> dict:
    value = _object(value, path, ("id", "kind", "text", "evidence", "item", "decision", "result", "target"))
    _id(value["id"], _join(path, "id"))
    _choice(value["kind"], _join(path, "kind"), DOUBT_KINDS)
    _text(value["text"], _join(path, "text"))
    _paths(value["evidence"], _join(path, "evidence"), 1)
    if value["item"] is not None:
        _id(value["item"], _join(path, "item"))
    _choice(value["decision"], _join(path, "decision"), DOUBT_DECISIONS, nullable=True)
    _text(value["result"], _join(path, "result"), nullable=True)
    if value["target"] is not None:
        _id(value["target"], _join(path, "target"))
    return value


def _target_entry(value, path: str, feature: bool) -> dict:
    fields = ("id", "title", "from", "changes")
    value = _object(value, path, fields, ("depends_on", "existing_spec", "spec_dir", "reviewed") if feature else ())
    _id(value["id"], _join(path, "id"))
    _text(value["title"], _join(path, "title"))
    value["from"] = [_id(v, _join(_join(path, "from"), i)) for i, v in enumerate(_array(value["from"], _join(path, "from")))]
    value["changes"] = [_text(v, _join(_join(path, "changes"), i))
                        for i, v in enumerate(_array(value["changes"], _join(path, "changes")))]
    if feature:
        value["depends_on"] = [_id(v, _join(_join(path, "depends_on"), i))
                               for i, v in enumerate(_array(value.get("depends_on", []), _join(path, "depends_on")))]
        existing = value.get("existing_spec")
        if existing is not None and not is_spec_dir_form(existing):
            raise Invalid(_join(path, "existing_spec"), "must be null or specs/<name>")
        value["existing_spec"] = existing
        spec_dir = value.get("spec_dir")
        if spec_dir is not None and not is_spec_dir_form(spec_dir):
            raise Invalid(_join(path, "spec_dir"), "must be null or specs/<name>")
        value["spec_dir"] = spec_dir
        value["reviewed"] = _bool(value.get("reviewed", False), _join(path, "reviewed"))
    return value


def validate_progress(data) -> dict:
    """The progress Claude sends, checked for shape; defaults are filled in. Raises Invalid."""
    data = _object(data, "", PROGRESS_FIELDS)
    if data["schema"] != SCHEMA:
        raise Invalid("schema", f"must be {SCHEMA}")
    if data["tool"] != TOOL:
        raise Invalid("tool", f'must be "{TOOL}"')
    _text(data["old_project"], "old_project")
    _text(data["language"], "language", nullable=True)
    _choice(data["phase"], "phase", PHASES)
    _choice(data["stage"], "stage", STAGES)
    scope = _object(data["scope"], "scope", ("derive", "paths"))
    _bool(scope["derive"], "scope.derive")
    _paths(scope["paths"], "scope.paths")
    data["items"] = [_item(v, f"items[{i}]") for i, v in enumerate(_array(data["items"], "items"))]
    data["doubts"] = [_doubt(v, f"doubts[{i}]") for i, v in enumerate(_array(data["doubts"], "doubts"))]
    constitution = _object(data["constitution"], "constitution", ("action",))
    _choice(constitution["action"], "constitution.action", ACTIONS)
    target = _object(data["target"], "target", ("principles", "governance", "features"))
    for section in ("principles", "governance", "features"):
        target[section] = [_target_entry(v, f"target.{section}[{i}]", section == "features")
                           for i, v in enumerate(_array(target[section], f"target.{section}"))]
    generation = _object(data["generation"], "generation", ("constitution",))
    _choice(generation["constitution"], "generation.constitution", GENERATION_STATES)
    ids = [i["id"] for i in data["items"]]
    for number, name in enumerate(ids):
        if name in ids[:number]:
            raise Invalid(f"items[{number}].id", f'"{name}" is used twice')
    doubt_ids = [d["id"] for d in data["doubts"]]
    for number, name in enumerate(doubt_ids):
        if name in doubt_ids[:number]:
            raise Invalid(f"doubts[{number}].id", f'"{name}" is used twice')
    kinds = {i["id"]: i["kind"] for i in data["items"]}
    seen: list[str] = []
    for section in ("principles", "governance", "features"):
        for number, entry in enumerate(target[section]):
            where = f"target.{section}[{number}]"
            if entry["id"] in seen:
                raise Invalid(f"{where}.id", f'"{entry["id"]}" is used twice in the target')
            seen.append(entry["id"])
            if not entry["from"] and (section != "governance" or data["phase"] != "confirmed"):
                raise Invalid(f"{where}.from", "needs at least one item"
                              if section != "governance" else "may be empty only for a governance rule added after confirmed")
            for index, source in enumerate(entry["from"]):
                if source not in kinds:
                    raise Invalid(f"{where}.from[{index}]", f'"{source}" is not an item')
                if SECTION_OF_KIND[kinds[source]] != section:
                    raise Invalid(f"{where}.from[{index}]", f'"{source}" is a {kinds[source]}, not a {section[:-1] if section != "governance" else section}')
    feature_ids = [f["id"] for f in target["features"]]
    for number, feature in enumerate(target["features"]):
        for index, dep in enumerate(feature["depends_on"]):
            if dep not in feature_ids[:number]:
                raise Invalid(f"target.features[{number}].depends_on[{index}]",
                              f'"{dep}" must be a feature listed before this one')
    for number, doubt in enumerate(data["doubts"]):
        if doubt["item"] is not None and doubt["item"] not in kinds:
            raise Invalid(f"doubts[{number}].item", f'"{doubt["item"]}" is not an item')
    return data


def stored(progress: dict, script: dict) -> dict:
    merged = {**progress, **script}
    return {key: merged[key] for key in STORED_ORDER}


HASH = re.compile(r"[0-9a-f]{64}")


def source_shape_ok(source) -> bool:
    if not isinstance(source, dict) or set(source) != {"documents"} or not isinstance(source["documents"], list):
        return False
    for doc in source["documents"]:
        if not isinstance(doc, dict) or set(doc) != {"path", "kind", "sha256", "text"}:
            return False
        if doc["kind"] not in ("constitution", "spec") or path_problem(doc["path"]) \
                or not isinstance(doc["sha256"], str) or not HASH.fullmatch(doc["sha256"]) \
                or not isinstance(doc["text"], str):
            return False
    return True


def own_folder_state(folder: Path) -> str:
    """"absent", "ok", or "conflict" when .specify/sdd-rebuild/ holds anything sdd-rebuild did not create."""
    if not folder.exists() and not folder.is_symlink():
        return "absent"
    if folder.is_symlink() or not folder.is_dir():
        return "conflict"
    for entry in folder.iterdir():
        if entry.name not in OWN_FILES or entry.is_symlink() or not entry.is_file():
            return "conflict"
    gitignore = folder / GITIGNORE_NAME
    if gitignore.exists() and normalize_newlines(gitignore.read_bytes()) != OWN_GITIGNORE.encode("utf-8"):
        return "conflict"
    return "ok"


def write_file(path: Path, data: bytes) -> None:
    G().atomic_write(path, data)


def ensure_own_folder(root: Path) -> Path:
    folder = root / OWN_DIR
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / GITIGNORE_NAME).exists():
        write_file(folder / GITIGNORE_NAME, OWN_GITIGNORE.encode("utf-8"))
    return folder


def remove_own_files(folder: Path) -> bool:
    had_progress = (folder / PROGRESS_NAME).is_file()
    for name in OWN_FILES:
        path = folder / name
        if path.is_file():
            path.unlink()
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
    return had_progress


def load_progress(root: Path) -> tuple[str, dict | None]:
    """("none" | "present" | "unreadable" | "conflict" | "outdated", the stored progress when present)."""
    folder = root / OWN_DIR
    if own_folder_state(folder) == "conflict":
        return "conflict", None
    path = folder / PROGRESS_NAME
    if not path.is_file():
        return "none", None
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return "unreadable", None
    if isinstance(data, dict) and data.get("schema") == 1:
        return "outdated", None
    try:
        if not isinstance(data, dict) or set(data) != set(STORED_ORDER):
            return "unreadable", None
        validate_progress({key: data[key] for key in PROGRESS_FIELDS})
    except Invalid:
        return "unreadable", None
    if not source_shape_ok(data["source"]) or not isinstance(data["saved_at"], str) \
            or not isinstance(data["fingerprint"], dict):
        return "unreadable", None
    return "present", data


def resave(root: Path, data: dict) -> None:
    data = {**data, "saved_at": utc_now(), "fingerprint": G().fingerprint(root)}
    write_file(root / OWN_DIR / PROGRESS_NAME, dumps({key: data[key] for key in STORED_ORDER}))


# ----------------------------------------------------- confirming (rules)


def target_entries(progress: dict):
    for section in ("principles", "governance", "features"):
        for index, entry in enumerate(progress["target"][section]):
            yield section, index, entry


def confirm_problems(progress: dict, snapshot: dict, root: Path | None) -> list[dict]:
    """The rules of the data model for phase confirmed; empty when the progress can be confirmed."""
    errors: list[dict] = []

    def err(check: str, path: str, detail: str) -> None:
        errors.append({"check": check, "path": path, "detail": detail})

    items, doubts, target = progress["items"], progress["doubts"], progress["target"]
    for i, item in enumerate(items):
        if item["decision"] is None:
            err("undecided", f"items[{i}].decision", f'item "{item["id"]}" has no decision')
        for j, derived in enumerate(item["derived"]):
            where = f"items[{i}].derived[{j}].status"
            if derived["status"] == "pending":
                err("pending", where, f'a requirement of item "{item["id"]}" is still to be confirmed')
            if derived["status"] == "evidenced" and not derived["evidence"]:
                err("evidence", f"items[{i}].derived[{j}].evidence", f'a requirement of item "{item["id"]}" has no evidence')
    target_ids = {entry["id"] for _, _, entry in target_entries(progress)}
    included: set[str] = set()
    for i, doubt in enumerate(doubts):
        if doubt["decision"] is None:
            err("undecided", f"doubts[{i}].decision", f'doubt "{doubt["id"]}" has no decision')
        elif doubt["decision"] in ("include", "modify"):
            if doubt["result"] is None or doubt["target"] not in target_ids:
                err("doubt-target", f"doubts[{i}]", f'doubt "{doubt["id"]}" needs a result and an existing target item')
            else:
                included.add(doubt["target"])
        elif doubt["result"] is not None or doubt["target"] is not None:
            err("doubt-target", f"doubts[{i}]", f'doubt "{doubt["id"]}" is discarded and has no result or target')

    documents = snapshot["documents"]
    feature_docs: dict[str, list[str]] = {}
    for item in items:
        if item["kind"] == "feature" and item["document"]:
            feature_docs.setdefault(item["document"], []).append(item["id"])
    for doc in documents:
        if doc["kind"] == "spec" and len(feature_docs.get(doc["path"], [])) != 1:
            err("uncovered-document", "items", f'{doc["path"]} must belong to exactly one feature item')
    if any(d["kind"] == "constitution" for d in documents) and not any(i["kind"] in ("principle", "governance") for i in items):
        err("uncovered-document", "items", "the constitution has no principle or governance item")

    used: dict[str, list[dict]] = {}
    for _, _, entry in target_entries(progress):
        for source in entry["from"]:
            used.setdefault(source, []).append(entry)
    for i, item in enumerate(items):
        entries = used.get(item["id"], [])
        where = f"items[{i}].decision"
        has_included = any(e["id"] in included for e in entries)
        dropped_req = any(d["status"] == "dropped" for d in item["derived"])
        if item["decision"] == "keep":
            ok = len(entries) == 1 and entries[0]["from"] == [item["id"]] and not entries[0]["changes"]
            if not ok or has_included or dropped_req:
                err("disposition", where, f'item "{item["id"]}" is kept but is not used unchanged by exactly one target item')
        elif item["decision"] == "modify":
            changed = any(e["changes"] for e in entries) or dropped_req or has_included
            if not entries or not changed:
                err("disposition", where, f'item "{item["id"]}" is modified but no target item records a change')
        elif item["decision"] == "merge":
            if len(entries) != 1 or len(entries[0]["from"]) < 2:
                err("disposition", where, f'item "{item["id"]}" is merged but is not in one target item with two or more sources')
        elif item["decision"] == "drop":
            if entries:
                err("disposition", where, f'item "{item["id"]}" is dropped but a target item still uses it')

    features = target["features"]
    seen_generated = False
    for i, feature in enumerate(features):
        if feature["existing_spec"] is None:
            seen_generated = True
        elif seen_generated:
            err("order", f"target.features[{i}]", "a feature that matches an existing spec must come first")
    existing_seen: list[str] = []
    for i, feature in enumerate(features):
        existing = feature["existing_spec"]
        if existing is None:
            continue
        found = root is not None and (root / existing / "spec.md").is_file()
        if not found or existing in existing_seen:
            err("existing-spec", f"target.features[{i}].existing_spec", f"{existing} is not an existing spec of the new project or is used twice")
        existing_seen.append(existing)

    has_principles = bool(target["principles"])
    existing_constitution = root is not None and G().constitution_state(root) == "written"
    allowed = ("keep", "amend") if existing_constitution and has_principles else \
        ("keep", "none") if not has_principles else ("create",)
    if progress["constitution"]["action"] not in allowed:
        err("constitution", "constitution.action", "must be " + " or ".join(allowed) + " for this project")
    if progress["language"] is None:
        err("language", "language", "the language of the documents is not decided")
    if not features:
        err("empty", "target.features", "nothing would be generated: no feature is kept")
    return errors


def summary_of_progress(progress: dict) -> dict:
    items = progress["items"]
    by = {d: [{"id": i["id"], "title": i["title"]} for i in items if i["decision"] == d] for d in DECISIONS}
    doubts = {d: sum(1 for x in progress["doubts"] if x["decision"] == d) for d in DOUBT_DECISIONS}
    doubts["undecided"] = sum(1 for x in progress["doubts"] if x["decision"] is None)
    return {
        "kept": by["keep"], "modified": by["modify"], "merged": by["merge"], "dropped": by["drop"], "doubts": doubts,
        "constitution": progress["constitution"]["action"],
        "order": [{"id": f["id"], "title": f["title"], "from": f["from"], "depends_on": f["depends_on"],
                   "existing_spec": f["existing_spec"]} for f in progress["target"]["features"]],
        "scope": progress["scope"], "language": progress["language"],
    }


# ---------------------------------------------------------- next step


def generated(progress: dict) -> list[dict]:
    return [f for f in progress["target"]["features"] if f["existing_spec"] is None]


def candidates_of(root: Path, progress: dict) -> tuple[list[str], list[str]]:
    """New spec folders a claim may record, and new folders without a spec.md."""
    baseline = (progress.get("baseline") or {}).get("specs") or {}
    recorded = {f.get("spec_dir") for f in progress["target"]["features"]} | \
               {f.get("existing_spec") for f in progress["target"]["features"]}
    candidates, incomplete = [], []
    specs = root / SPECS_DIR
    if specs.is_dir():
        for entry in sorted(specs.iterdir(), key=lambda p: p.name):
            folder = f"{SPECS_DIR}/{entry.name}"
            if entry.is_symlink() or not entry.is_dir() or f"{folder}/spec.md" in baseline or folder in recorded:
                continue
            (candidates if (entry / "spec.md").is_file() else incomplete).append(folder)
    return candidates, incomplete


def focus_target(progress: dict) -> str | None:
    features = generated(progress)
    return features[0]["spec_dir"] if features else None


def next_step(root: Path, progress: dict | None) -> dict:
    step = {"step": "start", "feature": None, "candidates": []}
    if progress is None:
        return step
    if progress["phase"] == "deciding":
        return {**step, "step": "decide"}
    constitution = progress["generation"]["constitution"]
    if constitution == "pending":
        return {**step, "step": "constitution"}
    if constitution == "written":
        return {**step, "step": "review-constitution"}
    for feature in generated(progress):
        if feature["spec_dir"] is None:
            candidates, _ = candidates_of(root, progress)
            if candidates:
                return {"step": "claim", "feature": feature["id"], "candidates": candidates}
            return {**step, "step": "specify", "feature": feature["id"]}
        if not feature["reviewed"]:
            return {**step, "step": "review", "feature": feature["id"]}
    target = focus_target(progress)
    path = root / FEATURE_JSON_PATH
    current = G().read_feature_directory(path) if path.is_file() else None
    return {**step, "step": "clear" if target is None or current == target else "focus"}


# ------------------------------------------------------------------- Io


class Io:
    def __init__(self, root: Path, stdin, stdout, stderr):
        self.root = root
        self.stdin = stdin
        self.stdout = stdout
        self.stderr = stderr

    def emit(self, data: dict, code: int = EXIT_OK) -> int:
        data = printable_data(data)
        self.stdout.write(dumps(data))
        if "error" in data:
            self.stderr.write((data["error"] + "\n").encode("utf-8"))
        return code

    def fail(self, message: str, reason: str, code: int = EXIT_FAILED, **fields) -> int:
        return self.emit({**fields, "error": message, "reason": reason}, code)


def parse_args(argv: list[str]) -> tuple[str, dict]:
    if not argv or argv[0] not in COMMANDS:
        raise Usage()
    command, rest = argv[0], list(argv[1:])
    options: dict = {"old": None, "scope": [], "lines": None, "refresh": False, "feature": None, "dir": None,
                     "path": None}
    flags = {
        "check": ("--old",), "files": ("--old", "--scope"), "show": ("--old", "--lines"),
        "save": ("--refresh-source",), "claim": ("--dir",),
    }.get(command, ())
    positional = command in ("show", "claim")
    while rest:
        word = rest.pop(0)
        if word.startswith("--"):
            name, has_value, value = word.partition("=")
            if name not in flags:
                raise Usage()
            if name == "--refresh-source":
                if has_value or options["refresh"]:
                    raise Usage()
                options["refresh"] = True
                continue
            if not has_value:
                if not rest:
                    raise Usage()
                value = rest.pop(0)
            if not value:
                raise Usage()
            key = name[2:]
            if key == "scope":
                options["scope"].append(value)
            elif options[key] is not None:
                raise Usage()
            else:
                options[key] = value
        elif positional and options["path" if command == "show" else "feature"] is None:
            options["path" if command == "show" else "feature"] = word
        else:
            raise Usage()
    if positional and options["path" if command == "show" else "feature"] is None:
        raise Usage()
    if options["lines"] is not None and not re.fullmatch(r"\d+-\d+", options["lines"]):
        raise Usage()
    return command, options


# ------------------------------------------------------------------- check

CHECK_ERRORS = {
    "speckit-missing": "Spec Kit is not set up in this project; run /sdd-init first",
    "speckit-incomplete": "Spec Kit in this project lacks files needed to generate a constitution and specs",
    "old-required": "give the old project's path with --old; there is no saved progress",
    "old-missing": "the old project's path does not exist",
    "old-not-folder": "the old project's path is not a folder",
    "old-empty": "the old project has no readable files",
    "same-project": "the old project is this project",
    "old-inside-new": "the old project is inside this project",
    "new-inside-old": "this project is inside the old project",
    "progress-unreadable": "the saved progress in .specify/sdd-rebuild/ cannot be read; clear it to start over",
    "progress-outdated": "the saved progress was written by an older sdd-rebuild; clear it to start over",
    "old-mismatch": "the progress belongs to another old project ({}); clear it or use that path",
}
OLD_STATE_REASONS = {"missing": "old-missing", "not-folder": "old-not-folder", "empty": "old-empty",
                     "same": "same-project", "old-inside-new": "old-inside-new", "new-inside-old": "new-inside-old"}


def changed_since(root: Path, saved: dict) -> list[str]:
    now = G().fingerprint(root)
    then = saved["fingerprint"]
    changed = [key for key in ("constitution", "specs") if now[key] != then.get(key)]
    if now["head"] is not None and now["head"] != then.get("head"):
        changed.append("head")
    return changed


def public_saved(saved: dict) -> dict:
    out = dict(saved)
    out["source"] = {"documents": [{k: v for k, v in d.items() if k != "text"} for d in saved["source"]["documents"]]}
    return out


def source_changes(old: OldProject, saved: dict) -> list[dict]:
    now = {d["path"]: d["sha256"] for d in old.documents}
    changes = []
    for doc in saved["source"]["documents"]:
        if doc["path"] not in now:
            changes.append({"path": doc["path"], "why": "missing"})
        elif now[doc["path"]] != doc["sha256"]:
            changes.append({"path": doc["path"], "why": "changed"})
    return changes


def command_check(io: Io, options: dict) -> int:
    root = io.root
    speckit, missing = G().speckit_state(root)
    progress_state, saved = load_progress(root)
    out = {
        "speckit": speckit, "missing": missing, "constitution": G().constitution_state(root),
        "numbering": G().numbering(root), "specs": G().existing_specs(root),
        "old": {"path": None, "state": None, "documents": [], "irregular": [], "leftovers": [], "inventory": None},
        "progress": progress_state, "saved": public_saved(saved) if saved else None,
        "changed": changed_since(root, saved) if saved else [], "source_changed": [],
        "next": next_step(root, saved),
    }
    given = options["old"]
    old_path = given if given is not None else (saved["old_project"] if saved else None)
    old = None
    if old_path is not None:
        old = OldProject(root, old_path)
        out["old"] = old.public()
        if saved and old.state == "ok":
            out["source_changed"] = source_changes(old, saved)
    has_progress = progress_state == "present"
    reason = None
    if speckit != "ok":
        reason = f"speckit-{speckit}"
    elif not has_progress and old_path is None and progress_state not in ("unreadable", "outdated"):
        reason = "old-required"
    elif old is not None and old.state in ("missing", "not-folder", "empty") and not has_progress:
        reason = OLD_STATE_REASONS[old.state]
    elif old is not None and old.state in ("same", "old-inside-new", "new-inside-old"):
        reason = OLD_STATE_REASONS[old.state]
    elif progress_state == "unreadable":
        reason = "progress-unreadable"
    elif progress_state == "outdated":
        reason = "progress-outdated"
    elif saved and given is not None and path_key(root / given) != path_key(saved["old_project"]):
        reason = "old-mismatch"
    if reason is None:
        return io.emit(out)
    message = CHECK_ERRORS[reason]
    if reason == "old-mismatch":
        message = message.format(saved["old_project"])
    return io.fail(message, reason, EXIT_FAILED if reason == "old-mismatch" else EXIT_STATE, **out)


# --------------------------------------------------------- files and show


def usable_old(io: Io, options: dict, saved: dict | None) -> tuple[OldProject | None, int | None]:
    """The old project for files and show, or the failure to emit."""
    given = options["old"] if options["old"] is not None else (saved["old_project"] if saved else None)
    if given is None:
        return None, io.fail(CHECK_ERRORS["old-required"], "old-required", EXIT_STATE)
    old = OldProject(io.root, given)
    if old.state != "ok":
        reason = OLD_STATE_REASONS[old.state]
        return None, io.fail(CHECK_ERRORS[reason], reason, EXIT_STATE)
    return old, None


def readable_within(scan: "Scan", scopes: list[str]) -> dict[str, int]:
    """The files that may be opened under the scopes: when they are still too large, only the canonical documents."""
    readable, skipped = scan.within(scopes)
    if summary_of(readable, skipped)["too_large"]:
        return {path: size for path, size in readable.items() if always_read(path)}
    return readable


def command_files(io: Io, options: dict) -> int:
    _, saved = load_progress(io.root)
    old, failure = usable_old(io, options, saved)
    if old is None:
        return failure
    scopes = sorted({normalized_scope(scope) for scope in options["scope"]})
    for scope in scopes:
        problem = scope_problem(Path(old.path), old.scan, scope)
        if problem:
            return io.fail(problem, "usage")
    readable, skipped = old.scan.within(scopes)
    summary = summary_of(readable, skipped)
    readable = readable_within(old.scan, scopes)
    files = []
    for path, size in sorted(readable.items()):
        try:
            hits = secret_lines(normalize_newlines((Path(old.path) / path).read_bytes()).decode("utf-8", errors="replace"))
        except OSError:
            hits = []
        files.append({"path": path, "bytes": size, "masked": bool(hits)})
    return io.emit({"scope": scopes, "too_large": summary["too_large"], "files": files,
                    "skipped": summary["skipped"], "secret_files": summary["secret_files"]})


def command_show(io: Io, options: dict) -> int:
    _, saved = load_progress(io.root)
    path = options["path"]
    problem = path_problem(path)
    if problem:
        return io.fail(f"the path {problem}", "usage")
    snapshot = {d["path"]: d for d in saved["source"]["documents"]} if saved else {}
    withheld: list[int]
    if path in snapshot:
        origin, text = "snapshot", snapshot[path]["text"]
    else:
        old, failure = usable_old(io, options, saved)
        if old is None:
            return failure
        scopes = saved["scope"]["paths"] if saved and saved["scope"]["derive"] else []
        readable = readable_within(old.scan, scopes)
        if path not in readable:
            category = excluded_category(path)
            if category is None:
                shown = printable(path)  # the exclusions are recorded in this form
                category = next((c for c, p in old.scan.skipped if shown == p or shown.startswith(p + "/")), None)
            if category is None:
                if path in old.scan.within(scopes)[0]:
                    category = "too-large"
                else:
                    category = "outside-scope" if path in old.scan.readable else "missing"
            return io.fail(f"{path} is not a readable file of the old project ({category})", "not-readable",
                           path=path, category=category)
        try:
            raw = (Path(old.path) / path).read_bytes()
        except OSError:
            return io.fail(f"{path} cannot be read", "not-readable", path=path, category="unreadable")
        text, _ = mask_text(normalize_newlines(raw).decode("utf-8", errors="replace"))
    lines = text.split("\n")
    total = len(lines)
    start, end = 1, total
    if options["lines"] is not None:
        a, b = (int(v) for v in options["lines"].split("-"))
        if a < 1 or b < a:
            return io.fail("--lines must be <from>-<to> with 1 <= from <= to", "usage")
        start, end = a, min(b, total)
    chosen = lines[start - 1:end]
    withheld = [start + n for n, line in enumerate(chosen) if WITHHELD.match(line)]
    return io.emit({"path": path, "from": origin if path in snapshot else "old", "lines": total,
                    "range": [start, end], "text": "\n".join(chosen), "withheld": withheld})


# -------------------------------------------------------------------- save

NOT_JSON = "the progress is not a JSON object in UTF-8"
SECRET = "the progress at {} looks like a secret; describe what is needed instead of recording the value"
FROZEN = "the confirmed summary cannot change at {}"
SOURCE = "the old project cannot be read now; check again"
CONFLICT = ".specify/sdd-rebuild/ holds files sdd-rebuild did not create; nothing was written"
COULD_NOT_WRITE = "could not write: {}"
PREVIEW_INVALID = "the decisions cannot be confirmed yet"
NO_PROGRESS = "there is no saved progress for this"
NO_CONFIRMED = "there is no confirmed summary yet"


def frozen_part(target: dict) -> dict:
    """The target without what may still move after the confirmation (spec_dir, reviewed, appended governance)."""
    result = copy.deepcopy(target)
    for feature in result["features"]:
        feature.pop("spec_dir", None)
        feature.pop("reviewed", None)
    result.pop("governance")
    return result


def documents_generated(root: Path, previous: dict) -> bool:
    """True when the new project already holds a document of this rebuild, recorded in the progress or not."""
    if any(f["spec_dir"] for f in generated(previous)) or \
            previous["generation"]["constitution"] not in ("pending", "not-needed"):
        return True
    baseline = previous["baseline"]
    if baseline is not None and G().fingerprint(root)["constitution"] != baseline["constitution"]:
        return True
    return bool(candidates_of(root, previous)[0])


def frozen_problem(root: Path, progress: dict, previous: dict) -> str | None:
    """The first field that a save of confirmed progress may not change, or None."""
    if progress["phase"] == "deciding":
        return "phase" if documents_generated(root, previous) else None
    for key in ("language", "scope", "items", "doubts", "stage"):
        if progress[key] != previous[key]:
            return key
    if frozen_part(progress["target"]) != frozen_part(previous["target"]):
        return "target"
    before, now = previous["target"]["governance"], progress["target"]["governance"]
    if now[:len(before)] != before:
        return "target.governance"
    for extra in now[len(before):]:
        if extra["from"]:
            return "target.governance"
    if progress["constitution"]["action"] != previous["constitution"]["action"]:
        return "constitution.action"
    if GENERATION_ORDER[progress["generation"]["constitution"]] < GENERATION_ORDER[previous["generation"]["constitution"]]:
        return "generation.constitution"
    for index, (now_f, then_f) in enumerate(zip(progress["target"]["features"], previous["target"]["features"])):
        if then_f["reviewed"] and not now_f["reviewed"]:
            return f"target.features[{index}].reviewed"
    return None


def read_stdin_json(io: Io):
    raw = io.stdin.read()
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise Invalid("(top level)", "is not JSON in UTF-8") from None
    if not encodable(json.dumps(data, ensure_ascii=False)):
        raise Invalid("(top level)", "holds text that cannot be written as UTF-8")
    return data


def evidence_paths(progress: dict) -> set[str]:
    found: set[str] = set()
    for item in progress["items"]:
        for derived in item["derived"]:
            found.update(derived["evidence"])
    for doubt in progress["doubts"]:
        found.update(doubt["evidence"])
    return found


def command_save(io: Io, options: dict) -> int:
    root = io.root
    if own_folder_state(root / OWN_DIR) == "conflict":
        return io.fail(CONFLICT, "conflict")
    state, previous = load_progress(root)
    if state == "outdated":
        return io.fail(CHECK_ERRORS["progress-outdated"], "progress-outdated", EXIT_STATE)
    try:
        progress = validate_progress(read_stdin_json(io))
    except Invalid as error:
        if error.secret:
            return io.fail(SECRET.format(error.path), "secret", path=error.path)
        if G().looks_like_secret(str(error)):
            where = "(not shown)" if G().looks_like_secret(error.path) else error.path
            return io.fail(SECRET.format(where), "secret", path=where)
        return io.fail(str(error), "invalid", path=error.path)
    secret = G().find_secret(progress)
    if secret is not None:
        return io.fail(SECRET.format(secret), "secret", path=secret)
    confirming = progress["phase"] == "confirmed"
    for feature in progress["target"]["features"]:
        if feature["existing_spec"] is not None:
            feature["reviewed"] = True
            feature["spec_dir"] = feature["existing_spec"] if confirming else None
    if previous is not None:
        if path_key(progress["old_project"]) != path_key(previous["old_project"]):
            error = Invalid("old_project", "must stay the old project of the saved progress")
            return io.fail(str(error), "invalid", path=error.path)
        if options["refresh"] and (confirming or previous["phase"] == "confirmed" and frozen_problem(root, progress, previous)):
            return io.fail(FROZEN.format("the snapshot (--refresh-source works only before the confirmation)"), "frozen")
        if previous["phase"] == "confirmed":
            field = frozen_problem(root, progress, previous)
            if field is not None:
                return io.fail(FROZEN.format(field), "frozen", path=field)
    before = {f["id"]: f["spec_dir"] for f in previous["target"]["features"]} if previous else {}
    for index, feature in enumerate(progress["target"]["features"]):
        if feature["existing_spec"] is None and feature["spec_dir"] != before.get(feature["id"]):
            path = f"target.features[{index}].spec_dir"
            error = Invalid(path, "is recorded by claim; send the value the saved progress holds")
            return io.fail(str(error), "invalid", path=path)

    old = None
    if previous is None or options["refresh"]:
        old = OldProject(root, progress["old_project"])
        if old.state != "ok":
            return io.fail(SOURCE, "source")
        snapshot = {"documents": [{k: d[k] for k in ("path", "kind", "sha256", "text")} for d in old.documents]}
        made = "created" if previous is None else "refreshed"
    else:
        snapshot, made = previous["source"], "kept"
    known = {d["path"] for d in snapshot["documents"]}
    for index, item in enumerate(progress["items"]):
        if item["document"] is not None and item["document"] not in known:
            return io.fail(f'items[{index}].document is not a document of the snapshot', "invalid",
                           path=f"items[{index}].document")
    old_evidence = evidence_paths(previous) if previous is not None else set()
    new_evidence = evidence_paths(progress) - old_evidence - known
    if new_evidence:
        if old is None:
            old = OldProject(root, progress["old_project"])
        if old.state != "ok":
            return io.fail(SOURCE, "source")
        scopes = progress["scope"]["paths"] if progress["scope"]["derive"] else []
        readable = readable_within(old.scan, scopes)
        for path in sorted(new_evidence):
            if path not in readable:
                return io.fail(f"the evidence {path} is not a readable file of the old project", "invalid",
                               path="evidence", file=path)
    if confirming and (previous is None or previous["phase"] != "confirmed"):
        for index, rule in enumerate(progress["target"]["governance"]):
            if not rule["from"]:  # the maintainer never saw it in the summary
                error = Invalid(f"target.governance[{index}].from",
                                "may be empty only for a governance rule added after the summary was confirmed")
                return io.fail(str(error), "invalid", path=error.path)
        errors = confirm_problems(progress, snapshot, root)
        if errors:
            return io.fail(PREVIEW_INVALID, "invalid", errors=errors)
    fingerprint = G().fingerprint(root)
    recorded = False
    baseline = None
    if confirming:
        if previous is not None and previous["phase"] == "confirmed" and previous["baseline"] is not None:
            baseline = previous["baseline"]
        else:
            baseline = {"constitution": fingerprint["constitution"], "specs": fingerprint["specs"]}
            recorded = True
    data = stored(progress, {"source": snapshot, "baseline": baseline, "saved_at": utc_now(),
                             "fingerprint": fingerprint})
    ensure_own_folder(root)
    write_file(root / OWN_DIR / PROGRESS_NAME, dumps(data))
    return io.emit({"saved": f"{OWN_DIR}/{PROGRESS_NAME}", "phase": progress["phase"], "baseline": recorded,
                    "snapshot": made})


def command_preview(io: Io, options: dict) -> int:
    state, saved = load_progress(io.root)
    if saved is None:
        return io.fail(NO_PROGRESS, "no-progress")
    errors = confirm_problems(saved, saved["source"], io.root)
    out = {"ok": not errors, "errors": errors, "summary": summary_of_progress(saved)}
    if errors:
        return io.fail(PREVIEW_INVALID, "invalid", **out)
    return io.emit(out)


# ------------------------------------------------- claim, verify, focus

def confirmed_progress(io: Io) -> tuple[dict | None, int | None]:
    state, progress = load_progress(io.root)
    if progress is None or progress["phase"] != "confirmed":
        return None, io.fail(NO_CONFIRMED, "no-progress")
    return progress, None


NOT_NEXT = "{} is not the next feature whose spec is to be generated"
CLAIM_ERRORS = {
    "none": "no new spec folder with a spec.md was found; speckit-specify did not generate the spec",
    "ambiguous": "more than one new spec folder was found; choose one with --dir after the maintainer confirms",
    "mismatch": "the new spec folder is not the one .specify/feature.json points at; confirm it and use --dir",
}
PATTERN_NAME = (
    "the name of the new spec folder has the form of a secret pattern (for example sk- followed by 20 or more "
    "letters, digits or hyphens), so it cannot be recorded in the progress; nothing was written. "
    "Rename the folder to a name without that form, then run claim <feature-id> --dir <the renamed folder>"
)


def pattern_name(folder: str) -> bool:
    return G().looks_like_secret(folder) or G().looks_like_secret(f"{folder}/spec.md")


def command_claim(io: Io, options: dict) -> int:
    root = io.root
    if own_folder_state(root / OWN_DIR) == "conflict":
        return io.fail(CONFLICT, "conflict")
    progress, failure = confirmed_progress(io)
    if progress is None:
        return failure
    feature_id = options["feature"]
    pending = [f for f in generated(progress) if f["spec_dir"] is None]
    if not pending or pending[0]["id"] != feature_id:
        return io.fail(NOT_NEXT.format(feature_id), "not-next")
    candidates, incomplete = candidates_of(root, progress)
    path = root / FEATURE_JSON_PATH
    directory = G().read_feature_directory(path) if path.is_file() else None
    out = {"feature": feature_id, "spec_dir": None, "feature_directory": directory, "candidates": candidates,
           "incomplete": incomplete}
    if options["dir"] is not None:
        if options["dir"] not in candidates:
            return io.fail(f"--dir must be one of the candidates: {', '.join(candidates) or 'none'}", "usage", **out)
        chosen = options["dir"]
    elif not candidates:
        return io.fail(CLAIM_ERRORS["none"], "none", **out)
    elif len(candidates) > 1:
        return io.fail(CLAIM_ERRORS["ambiguous"], "ambiguous", **out)
    elif candidates[0] != directory:
        return io.fail(CLAIM_ERRORS["mismatch"], "mismatch", **out)
    else:
        chosen = candidates[0]
    if pattern_name(chosen):
        return io.fail(PATTERN_NAME, "secret", **out)
    for feature in progress["target"]["features"]:
        if feature["id"] == feature_id:
            feature["spec_dir"] = chosen
    resave(root, progress)
    return io.emit({**out, "spec_dir": chosen})


MISMATCH = "the generated documents do not match the confirmed summary"
NOT_REGULAR = ".specify/feature.json is not a regular file; nothing was written"
FOCUS_MISMATCH = MISMATCH + "; .specify/feature.json was not changed"


def verify_documents(root: Path, progress: dict) -> dict:
    """sdd-grill's verify_generated on the generated features, plus the existing specs and the comparisons."""
    features = progress["target"]["features"]
    existing = {f["id"]: f["existing_spec"] for f in features if f["existing_spec"] is not None}
    action = progress["constitution"]["action"]
    shaped = {
        "baseline": progress["baseline"],
        "constitution": {"action": "keep" if action == "none" else action},
        "features": [{"id": f["id"], "spec_dir": f["spec_dir"], "depends_on": [existing.get(d, d) for d in f["depends_on"]]}
                     for f in generated(progress)],
    }
    result = G().verify_generated(root, shaped)
    failures = list(result["failures"])
    for feature in features:
        if feature["existing_spec"] is not None and not (root / feature["existing_spec"] / "spec.md").is_file():
            failures.append({"check": "existing-spec-missing", "detail": f'feature "{feature["id"]}" is matched to '
                             f'{feature["existing_spec"]}, but its spec.md does not exist'})
    if progress["generation"]["constitution"] not in ("reviewed", "not-needed"):
        failures.append({"check": "not-reviewed", "detail": "the constitution was not compared with the summary yet"})
    for feature in features:
        if not feature["reviewed"]:
            failures.append({"check": "not-reviewed", "detail": f'the spec of feature "{feature["id"]}" was not '
                             "compared with the summary yet"})
    dirs = {f["id"]: f["spec_dir"] or f["existing_spec"] for f in features}
    return {
        "ok": not failures,
        "failures": failures,
        "constitution": result["constitution"],
        "specs": [{"feature": f["id"], "dir": dirs[f["id"]], "depends_on": [dirs.get(d) or d for d in f["depends_on"]],
                   "existing": f["existing_spec"] is not None} for f in features],
        "unexpected": [d for d in result["unexpected"] if d not in existing.values()],
    }


def command_verify(io: Io, options: dict) -> int:
    progress, failure = confirmed_progress(io)
    if progress is None:
        return failure
    result = verify_documents(io.root, progress)
    if not result["ok"]:
        return io.fail(MISMATCH, "mismatch-documents", **result)
    return io.emit(result)


def command_focus(io: Io, options: dict) -> int:
    root = io.root
    progress, failure = confirmed_progress(io)
    if progress is None:
        return failure
    result = verify_documents(root, progress)
    if not result["ok"]:
        return io.fail(FOCUS_MISMATCH, "mismatch-documents", failures=result["failures"])
    path = root / FEATURE_JSON_PATH
    if (path.exists() or path.is_symlink()) and (path.is_symlink() or not path.is_file()):
        return io.fail(NOT_REGULAR, "not-regular")
    previous = G().read_feature_directory(path) if path.is_file() else None
    target = focus_target(progress)
    if target is None:
        return io.emit({"feature_directory": None, "previous": previous, "changed": False})
    changed = previous != target
    if changed:
        write_file(path, dumps({"feature_directory": target}))
    return io.emit({"feature_directory": target, "previous": previous, "changed": changed})


def command_clear(io: Io, options: dict) -> int:
    folder = io.root / OWN_DIR
    state = own_folder_state(folder)
    if state == "conflict":
        return io.fail(CONFLICT.replace("written", "removed"), "conflict")
    if state == "absent":
        return io.emit({"cleared": False})
    return io.emit({"cleared": remove_own_files(folder)})


HANDLERS = {
    "check": command_check, "files": command_files, "show": command_show, "save": command_save,
    "preview": command_preview, "claim": command_claim, "verify": command_verify, "focus": command_focus,
    "clear": command_clear,
}

DEPENDENCY = "sdd-rebuild needs the sdd-grill skill installed next to it; missing: {}"


def main(argv: list[str] | None = None, root: Path | None = None, stdin=None, stdout=None, stderr=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    io = Io(
        Path(root) if root is not None else Path.cwd(),
        stdin if stdin is not None else sys.stdin.buffer,
        stdout if stdout is not None else sys.stdout.buffer,
        stderr if stderr is not None else sys.stderr.buffer,
    )
    try:
        command, options = parse_args(argv)
    except Usage:
        return io.fail(USAGE, "usage")
    if options["old"] is not None and not encodable(options["old"]):
        return io.fail("the path given with --old is not valid UTF-8", "usage")
    missing = neighbours()
    if missing:
        return io.fail(DEPENDENCY.format(", ".join(missing)), "dependency", EXIT_STATE, missing=missing)
    try:
        return HANDLERS[command](io, options)
    except OSError as error:
        return io.fail(COULD_NOT_WRITE.format(error.strerror or error), "os-error")


if __name__ == "__main__":
    sys.exit(main())
