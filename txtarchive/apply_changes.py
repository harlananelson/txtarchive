"""Apply a change file written by an LLM to a repository (issue #6).

The format is specified in ``change_file_spec.md`` (shipped in this package;
print it with ``txtarchive change-spec``). The command is all-or-nothing:
every entry is parsed and checked in memory first, and nothing is written
unless every entry applies exactly. There is no fuzzy matching.
"""

from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

SPEC_FILE = Path(__file__).with_name("change_file_spec.md")

MARK = "=== txtarchive:"
_CTRL = re.compile(r"^=== txtarchive:\s*(.*?)\s*$")
_ACTION = re.compile(r"^(EDIT|REPLACE|CREATE|DELETE)\s+(.+)$")
_REPO = re.compile(r"^REPO\s+(.+?)(?:\s+@\s+(\S+))?$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LINE_NUMBER = re.compile(r"^\s*\d+\|")
_CELL_MARKER = re.compile(r"^# (?:Markdown |Raw )?Cell \d+\s*$", re.M)
_HTML_TAG = re.compile(r"<[A-Za-z!/]")


class ChangeFileError(ValueError):
    """The change file itself is malformed."""


@dataclass
class Entry:
    action: str
    path: str
    line: int  # 1-based line of the action marker in the change file
    body: Optional[str] = None  # REPLACE / CREATE
    pairs: list[tuple[str, str]] = field(default_factory=list)  # EDIT


@dataclass
class ChangeSet:
    repo: Optional[str]
    commit: Optional[str]
    entries: list[Entry]


@dataclass
class Problem:
    path: str
    message: str
    detail: str = ""


@dataclass
class FilePlan:
    entry: Entry
    target: Path
    old_text: Optional[str]  # None for CREATE
    new_text: Optional[str]  # None for DELETE
    newline: str = "\n"
    bom: bool = False


# --------------------------------------------------------------------------- parsing


def _strip_wrapper(lines: list[str]) -> list[str]:
    """Drop a BOM, surrounding blank lines and one surrounding code fence."""
    if lines and lines[0].startswith("\ufeff"):
        lines[0] = lines[0][1:]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and _FENCE.match(lines[0]) and len(lines) >= 2 and _FENCE.match(lines[-1]):
        lines = lines[1:-1]
    return lines


def _content_line(line: str) -> str:
    """Undo the escape for content lines that start with the control prefix."""
    if line.startswith("\\" + MARK):
        return line[1:]
    return line


def _join(lines: list[str]) -> str:
    return "".join(_content_line(l) + "\n" for l in lines)


def is_unified_diff(text: str) -> bool:
    lines = _strip_wrapper(text.replace("\r\n", "\n").split("\n"))
    for line in lines:
        if line.startswith(MARK):
            return False
        if line.startswith("diff --git ") or line.startswith("--- "):
            return True
    return False


def parse_change_file(text: str) -> ChangeSet:
    """Parse change-file text. Raises :class:`ChangeFileError` on bad syntax."""
    lines = _strip_wrapper(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    if not lines or _CTRL.match(lines[0]) is None or _CTRL.match(lines[0]).group(1) != "CHANGES v1":
        raise ChangeFileError(f"the first line must be '{MARK} CHANGES v1'")

    repo = commit = None
    entries: list[Entry] = []
    i = 1
    n = len(lines)

    def ctrl(idx):
        m = _CTRL.match(lines[idx])
        return m.group(1) if m else None

    while i < n:
        line = lines[i]
        word = ctrl(i)
        if word is None:
            if line.strip():
                raise ChangeFileError(
                    f"line {i + 1}: text outside an entry: {line[:60]!r} "
                    f"(an earlier entry may be missing its '{MARK} END')"
                )
            i += 1
            continue
        m = _REPO.match(word)
        if m:
            if entries:
                raise ChangeFileError(f"line {i + 1}: REPO must come before the first entry")
            repo, commit = m.group(1).strip(), m.group(2)
            if commit and commit.lower() == "none":
                commit = None
            i += 1
            continue
        m = _ACTION.match(word)
        if not m:
            raise ChangeFileError(f"line {i + 1}: unexpected control line: {line!r}")
        action, path = m.group(1), m.group(2).strip()
        entry = Entry(action=action, path=path, line=i + 1)
        i += 1
        if action == "DELETE":
            entries.append(entry)
            continue
        if action in ("REPLACE", "CREATE"):
            start = i
            while i < n and ctrl(i) is None:
                i += 1
            if i >= n or ctrl(i) != "END":
                raise ChangeFileError(f"line {entry.line}: {action} {path} has no '{MARK} END'")
            entry.body = _join(lines[start:i])
            i += 1
            entries.append(entry)
            continue
        # EDIT: (OLD ... NEW ...)+ END
        if i >= n or ctrl(i) != "OLD":
            raise ChangeFileError(f"line {entry.line}: EDIT {path} must start with '{MARK} OLD'")
        while True:
            if i >= n or ctrl(i) != "OLD":
                raise ChangeFileError(f"line {entry.line}: EDIT {path}: expected OLD or END")
            i += 1
            start = i
            while i < n and ctrl(i) is None:
                i += 1
            if i >= n or ctrl(i) != "NEW":
                raise ChangeFileError(f"line {entry.line}: EDIT {path}: OLD without a matching NEW")
            old = _join(lines[start:i])
            i += 1
            start = i
            while i < n and ctrl(i) is None:
                i += 1
            if i >= n or ctrl(i) not in ("OLD", "END"):
                raise ChangeFileError(f"line {entry.line}: EDIT {path} has no '{MARK} END'")
            new = _join(lines[start:i])
            if not old.strip("\n"):
                raise ChangeFileError(
                    f"line {entry.line}: EDIT {path} block {len(entry.pairs) + 1}: OLD is empty"
                )
            entry.pairs.append((old, new))
            if ctrl(i) == "END":
                i += 1
                break
        entries.append(entry)

    if not entries:
        raise ChangeFileError("the change file has no entries")
    return ChangeSet(repo=repo, commit=commit, entries=entries)


# --------------------------------------------------------------------------- paths


def safe_target(repo: Path, rel: str) -> tuple[Optional[Path], str]:
    """Resolve ``rel`` inside ``repo``. Returns (path, "") or (None, reason)."""
    text = rel.strip()
    if not text:
        return None, "empty path"
    if "\\" in text:
        return None, "backslash in path (use / separators)"
    if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text):
        return None, "absolute path"
    parts = PurePosixPath(text).parts
    if ".." in parts:
        return None, "path contains '..'"
    if parts and parts[0] == ".git":
        return None, "path inside .git"
    root = repo.resolve()
    candidate = (root / text).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None, "path resolves outside the repository (symlink?)"
    return candidate, ""


# --------------------------------------------------------------------------- planning


def _read_text(path: Path) -> tuple[str, str, bool]:
    """Return (text with \\n line ends, original newline, had BOM)."""
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    if bom:
        raw = raw[3:]
    text = raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), newline, bom


def _occurrences(text: str, needle: str) -> list[int]:
    out, start = [], 0
    while True:
        idx = text.find(needle, start)
        if idx < 0:
            return out
        out.append(idx)
        start = idx + 1


def _quote(text: str, limit: int = 20) -> str:
    lines = text.rstrip("\n").split("\n")
    shown = lines[:limit]
    body = "\n".join(f"    | {l}" for l in shown)
    if len(lines) > limit:
        body += f"\n    | ... ({len(lines) - limit} more lines)"
    return body


def _closest(text: str, old: str) -> str:
    """Point at the region of the file most like ``old`` (a hint, never applied)."""
    file_lines = text.split("\n")
    first = next((l for l in old.split("\n") if l.strip()), "")
    if not first:
        return ""
    best = difflib.get_close_matches(first, file_lines, n=1, cutoff=0.6)
    if not best:
        return "    (no similar line found in the file)"
    idx = file_lines.index(best[0])
    span = max(1, len(old.rstrip("\n").split("\n")))
    lo, hi = max(0, idx - 2), min(len(file_lines), idx + span + 2)
    excerpt = "\n".join(f"    {n + 1:>5}| {file_lines[n]}" for n in range(lo, hi))
    return f"    Most similar part of the file (lines {lo + 1}-{hi}):\n{excerpt}"


def _match(text: str, old: str) -> list[tuple[int, int]]:
    """Exact matches of ``old`` as (start, length), whole lines only.

    A match must start at the beginning of a line (OLD always ends with a
    newline, so it also ends at a line end). ``x = 1`` therefore does not match
    inside ``max = 1``, and OLD with its indentation dropped does not match.

    The one allowance: OLD always ends in a newline, so when it reaches the last
    line of a file that has no final newline, it matches without that newline.
    """
    def line_start(at):
        return at == 0 or text[at - 1] == "\n"

    hits = [(at, len(old)) for at in _occurrences(text, old) if line_start(at)]
    tail = old[:-1]
    if old.endswith("\n") and not text.endswith("\n") and text.endswith(tail):
        at = len(text) - len(tail)
        if line_start(at) and all(h[0] != at for h in hits):
            hits.append((at, len(tail)))
    return hits


def _view_problem(path: str, old_text: Optional[str], new_text: str) -> Optional[str]:
    """Refuse new contents that look like txtarchive's packed view, not the real file.

    Knowledge files and archives can show some file types transformed:
    ``.html`` as markdown, and ``.ipynb`` / ``.qmd`` / ``.Rmd`` as ``# Cell N``
    text (with ``--extract-code-only``). Writing that view back would replace
    the real file with a different format.
    """
    lower = path.lower()
    if lower.endswith(".ipynb"):
        import json
        try:
            data = json.loads(new_text)
        except ValueError:
            data = None
        if not isinstance(data, dict) or "cells" not in data:
            return ("the new contents are not notebook JSON (knowledge files may show "
                    "notebooks as flattened cells, not the JSON on disk)")
    elif lower.endswith((".qmd", ".rmd")):
        if _CELL_MARKER.search(new_text) and not _CELL_MARKER.search(old_text or ""):
            return ("the new contents contain '# Cell N' markers (knowledge files may show "
                    "Quarto/R Markdown as flattened cells, not the file on disk)")
    elif lower.endswith((".html", ".htm")):
        if not _HTML_TAG.search(new_text):
            return ("the new contents contain no HTML tags (knowledge files show HTML "
                    "converted to markdown, not the file on disk)")
    return None


def plan_changes(changes: ChangeSet, repo: Path) -> tuple[list[FilePlan], list[Problem]]:
    """Check every entry against the files on disk, writing nothing."""
    repo = Path(repo)
    plans: list[FilePlan] = []
    problems: list[Problem] = []
    seen: dict[str, int] = {}

    for entry in changes.entries:
        if entry.path in seen:
            problems.append(Problem(entry.path, f"path appears in more than one entry "
                                    f"(lines {seen[entry.path]} and {entry.line})"))
            continue
        seen[entry.path] = entry.line
        target, reason = safe_target(repo, entry.path)
        if target is None:
            problems.append(Problem(entry.path, f"{entry.action} refused: {reason}"))
            continue
        blocker = next((a for a in target.parents if a != repo.resolve() and
                        a.is_relative_to(repo.resolve()) and a.exists() and not a.is_dir()), None)
        if blocker is not None:
            problems.append(Problem(entry.path, f"{entry.action} refused: "
                                    f"{blocker.relative_to(repo.resolve()).as_posix()} is a file, "
                                    "not a folder"))
            continue
        exists = target.exists()
        if exists and not target.is_file():
            problems.append(Problem(entry.path, f"{entry.action} refused: not a regular file"))
            continue

        if entry.action == "CREATE":
            if exists:
                problems.append(Problem(entry.path, "CREATE refused: the file already exists "
                                        "(use REPLACE or EDIT)"))
                continue
            view = _view_problem(entry.path, None, entry.body)
            if view:
                problems.append(Problem(entry.path, f"CREATE refused: {view}"))
                continue
            plans.append(FilePlan(entry, target, None, entry.body))
            continue

        if not exists:
            problems.append(Problem(entry.path, f"{entry.action} refused: the file does not exist"
                                    + (" (use CREATE)" if entry.action != "DELETE" else "")))
            continue
        try:
            text, newline, bom = _read_text(target)
        except UnicodeDecodeError:
            problems.append(Problem(entry.path, f"{entry.action} refused: not a UTF-8 text file"))
            continue

        if entry.action == "DELETE":
            plans.append(FilePlan(entry, target, text, None, newline, bom))
        elif entry.action == "REPLACE":
            view = _view_problem(entry.path, text, entry.body)
            if view:
                problems.append(Problem(entry.path, f"REPLACE refused: {view}"))
                continue
            plans.append(FilePlan(entry, target, text, entry.body, newline, bom))
        else:  # EDIT
            current, ok = text, True
            for k, (old, new) in enumerate(entry.pairs, 1):
                hits = _match(current, old)
                if len(hits) == 1:
                    at, span = hits[0]
                    repl = new
                    if span < len(old) and repl.endswith("\n"):
                        repl = repl[:-1]  # keep the file's missing final newline
                    current = current[:at] + repl + current[at + span:]
                    continue
                ok = False
                detail = f"  OLD text:\n{_quote(old)}\n"
                if not hits:
                    msg = f"EDIT block {k}: OLD text matched 0 times"
                    if all(_LINE_NUMBER.match(l) for l in old.rstrip("\n").split("\n")):
                        detail += ("  Every OLD line starts with a line-number prefix "
                                   "(digits and |). Copy the text without the prefixes.\n")
                    detail += _closest(current, old)
                else:
                    lines = [current.count("\n", 0, h) + 1 for h, _ in hits]
                    msg = (f"EDIT block {k}: OLD text matched {len(hits)} times "
                           f"(at lines {', '.join(map(str, lines))}); add surrounding lines "
                           "so it matches once")
                problems.append(Problem(entry.path, msg, detail))
            if ok:
                view = _view_problem(entry.path, text, current)
                if view:
                    problems.append(Problem(entry.path, f"EDIT refused: {view}"))
                    continue
                plans.append(FilePlan(entry, target, text, current, newline, bom))

    # One entry may not need another entry's file to be a folder (a.txt and a.txt/b).
    written = {p.target for p in plans if p.new_text is not None}
    for p in plans:
        if p.new_text is not None and any(a in written for a in p.target.parents):
            problems.append(Problem(p.entry.path, f"{p.entry.action} refused: a parent folder "
                                    "of this path is a file written by another entry"))
    return plans, problems


# --------------------------------------------------------------------------- git helpers


def _git(repo: Path, *args: str, input_text: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          input=input_text, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def _git_toplevel(repo: Path) -> Optional[Path]:
    r = _git(repo, "rev-parse", "--show-toplevel")
    return Path(r.stdout.strip()) if r.returncode == 0 else None


def base_warnings(changes: ChangeSet, repo: Path) -> list[str]:
    out = []
    if changes.repo and changes.repo != repo.resolve().name:
        out.append(f"change file names repo '{changes.repo}', but the target folder is "
                   f"'{repo.resolve().name}'")
    if _git_toplevel(repo) is None:
        out.append("target is not a git repository; the base commit was not checked")
        return out
    if changes.commit and not re.fullmatch(r"[0-9a-fA-F]{4,40}", changes.commit):
        out.append(f"REPO commit '{changes.commit}' is not a commit id; the base commit was "
                   "not checked")
    elif changes.commit:
        head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        if not head.lower().startswith(changes.commit.lower()):
            out.append(f"change file was written against commit {changes.commit}, but HEAD is "
                       f"{head[:12] or 'unknown'}")
    else:
        out.append("change file records no base commit")
    return out


# --------------------------------------------------------------------------- output


def preview(plans: list[FilePlan]) -> str:
    chunks = []
    for p in plans:
        a = [] if p.old_text is None else p.old_text.splitlines(keepends=True)
        b = [] if p.new_text is None else p.new_text.splitlines(keepends=True)
        name = p.entry.path
        diff = difflib.unified_diff(a, b, "/dev/null" if p.old_text is None else f"a/{name}",
                                    "/dev/null" if p.new_text is None else f"b/{name}")
        text = "".join(l if l.endswith("\n") else l + "\n\\ No newline at end of file\n"
                       for l in diff)
        chunks.append(f"{p.entry.action} {name}\n{text}")
    return "\n".join(chunks)


def failure_report(problems: list[Problem], source: str) -> str:
    lines = [f"txtarchive apply-changes: REFUSED {source} ({len(problems)} problem"
             f"{'s' if len(problems) != 1 else ''}). Nothing was written.", ""]
    for p in problems:
        lines.append(f"- {p.path}: {p.message}")
        if p.detail:
            lines.append(p.detail.rstrip("\n"))
    lines += ["", "Write a new, complete change file that fixes these problems. Copy OLD text "
              "exactly from the current file."]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- writing


def _atomic_write(target: Path, text: str, newline: str, bom: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", newline).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if target.exists():
            os.chmod(tmp, target.stat().st_mode & 0o7777)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_plans(plans: list[FilePlan]) -> None:
    for p in plans:
        if p.new_text is None:
            p.target.unlink()
        else:
            _atomic_write(p.target, p.new_text, p.newline, p.bom)


# --------------------------------------------------------------------------- command


def _start_branch(repo: Path, branch: str, rel_paths: list[str]) -> Optional[str]:
    """Check out a new branch. Returns an error message or None."""
    if _git_toplevel(repo) is None:
        return "--branch needs a git repository"
    if _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        return f"branch '{branch}' already exists"
    if rel_paths:
        dirty = _git(repo, "status", "--porcelain", "--", *rel_paths).stdout.strip()
        if dirty:
            return "the files to change have uncommitted changes:\n" + dirty
    r = _git(repo, "checkout", "-b", branch)
    if r.returncode != 0:
        return f"git checkout -b {branch} failed: {r.stderr.strip()}"
    return None


def _commit(repo: Path, rel_paths: list[str], message: str) -> Optional[str]:
    r = _git(repo, "add", "-A", "--", *rel_paths)
    if r.returncode != 0:
        return f"git add failed: {r.stderr.strip()}"
    r = _git(repo, "commit", "-m", message, "--", *rel_paths)
    if r.returncode != 0:
        return f"git commit failed: {(r.stderr or r.stdout).strip()}"
    return None


def _apply_diff(text: str, repo: Path, write: bool, branch: Optional[str], message: str,
                out, err) -> int:
    if _git_toplevel(repo) is None:
        err.write("REFUSED: a unified diff needs a git repository as the target\n")
        return 1
    check = _git(repo, "apply", "--check", "--verbose", "-", input_text=text)
    if check.returncode == 0 and "Skipped patch" in check.stderr:
        err.write("txtarchive apply-changes: REFUSED (git apply would skip some files). "
                  "Nothing was written.\n" + check.stderr)
        return 1
    if check.returncode != 0:
        err.write("txtarchive apply-changes: REFUSED (git apply --check failed). Nothing was "
                  "written.\n" + check.stderr)
        return 1
    stat = _git(repo, "apply", "--stat", "-", input_text=text).stdout
    if not write:
        out.write("Dry run: the diff applies cleanly. Nothing was written.\n" + stat)
        return 0
    if branch:
        if _git(repo, "diff", "--cached", "--quiet").returncode != 0:
            err.write("REFUSED: the index has staged changes, which the --branch commit would "
                      "include. Commit or unstage them first.\n")
            return 1
        problem = _start_branch(repo, branch, [])
        if problem:
            err.write(f"REFUSED: {problem}\n")
            return 1
    r = _git(repo, "apply", "--index" if branch else "-v", "-", input_text=text)
    if r.returncode != 0:
        where = f" (branch '{branch}' was created and is checked out)" if branch else ""
        err.write(f"git apply failed after a clean check{where}:\n" + r.stderr)
        return 1
    if branch:
        c = _git(repo, "commit", "-m", message)
        if c.returncode != 0:
            err.write(f"git commit failed: {(c.stderr or c.stdout).strip()}\n")
            return 1
        out.write(f"Applied the diff and committed it on branch '{branch}'.\n" + stat)
    else:
        out.write("Applied the diff.\n" + stat)
    return 0


def apply_changes(change_file: Path, repo: Path, *, write: bool = False,
                  branch: Optional[str] = None, message: Optional[str] = None,
                  report: Optional[Path] = None, require_base: bool = False,
                  out=None, err=None) -> int:
    """Run the command. Returns the exit code (0 applied / would apply, 1 refused)."""
    out = out or sys.stdout
    err = err or sys.stderr
    change_file, repo = Path(change_file), Path(repo)
    if branch:
        write = True
    message = message or f"Apply txtarchive change file {change_file.name}"

    if not repo.is_dir():
        err.write(f"REFUSED: target folder does not exist: {repo}\n")
        return 1
    try:
        text = change_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        err.write(f"REFUSED: cannot read change file: {exc}\n")
        return 1

    top = _git_toplevel(repo)
    if top is not None and top.resolve() != repo.resolve():
        err.write(f"REFUSED: {repo} is inside the git repository {top}, but is not its root. "
                  "Paths in change files and diffs are relative to the repository root, so "
                  "give the root folder.\n")
        return 1

    if is_unified_diff(text):
        body = "\n".join(_strip_wrapper(text.replace("\r\n", "\n").split("\n"))) + "\n"
        return _apply_diff(body, repo, write, branch, message, out, err)

    try:
        changes = parse_change_file(text)
    except ChangeFileError as exc:
        problems = [Problem(change_file.name, f"malformed change file: {exc}")]
        msg = failure_report(problems, change_file.name)
        err.write(msg)
        if report:
            Path(report).write_text(msg, encoding="utf-8")
        return 1

    warnings = base_warnings(changes, repo)
    for w in warnings:
        err.write(f"WARNING: {w}\n")
    plans, problems = plan_changes(changes, repo)
    if require_base and any("HEAD is" in w or "no base commit" in w or "not a git" in w
                            for w in warnings):
        problems.insert(0, Problem("(base)", "base commit does not match HEAD and "
                                   "--require-base was given"))
    if problems:
        msg = failure_report(problems, change_file.name)
        err.write(msg)
        if report:
            Path(report).write_text(msg, encoding="utf-8")
        return 1

    out.write(preview(plans))
    if not write:
        out.write(f"\nDry run: {len(plans)} file(s) would change. Nothing was written. "
                  "Use --write to apply.\n")
        return 0

    rel_paths = [p.entry.path for p in plans]
    if branch:
        problem = _start_branch(repo, branch, rel_paths)
        if problem:
            err.write(f"REFUSED: {problem}\n")
            return 1
    write_plans(plans)
    if branch:
        problem = _commit(repo, rel_paths, message)
        if problem:
            err.write(f"Files were written on branch '{branch}', but {problem}\n")
            return 1
        out.write(f"\nApplied {len(plans)} file(s) and committed them on branch '{branch}'.\n")
    else:
        out.write(f"\nApplied {len(plans)} file(s).\n")
    return 0
