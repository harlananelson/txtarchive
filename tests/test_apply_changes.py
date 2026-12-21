"""Tests for ``txtarchive apply-changes`` (issue #6)."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from txtarchive.apply_changes import (
    SPEC_FILE, ChangeFileError, apply_changes, parse_change_file,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}


def snapshot(root: Path) -> dict:
    """Every file under root (except .git) with its bytes."""
    out = {}
    for p in sorted(root.rglob("*")):
        if ".git" in p.relative_to(root).parts or not p.is_file():
            continue
        out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    r = tmp_path / "proj"
    (r / "src").mkdir(parents=True)
    (r / "src" / "app.py").write_text(
        "def greet(name):\n    return 'hi ' + name\n\n\ndef bye():\n    return 'bye'\n")
    (r / "small.txt").write_text("one\ntwo\n")
    (r / "old.py").write_text("print('old')\n")
    git(r, "init", "-q", "-b", "main")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "init")
    return r


def head(repo):
    return git(repo, "rev-parse", "--short", "HEAD")


def run(tmp_path, repo, text, **kw):
    cf = tmp_path / "changes.txt"
    cf.write_text(text)
    out, err = _Buf(), _Buf()
    code = apply_changes(cf, repo, out=out, err=err, **kw)
    return code, out.text, err.text


class _Buf:
    def __init__(self):
        self.text = ""

    def write(self, s):
        self.text += s


def full_change(sha):
    return f"""=== txtarchive: CHANGES v1
=== txtarchive: REPO proj @ {sha}

=== txtarchive: EDIT src/app.py
=== txtarchive: OLD
def greet(name):
    return 'hi ' + name
=== txtarchive: NEW
def greet(name):
    return 'hello ' + name
=== txtarchive: OLD
    return 'bye'
=== txtarchive: NEW
    return 'goodbye'
=== txtarchive: END

=== txtarchive: REPLACE small.txt
uno
dos
=== txtarchive: END

=== txtarchive: CREATE docs/new.md
# New

text
=== txtarchive: END

=== txtarchive: DELETE old.py
"""


EXPECTED = {
    "src/app.py": b"def greet(name):\n    return 'hello ' + name\n\n\ndef bye():\n    return 'goodbye'\n",
    "small.txt": b"uno\ndos\n",
    "docs/new.md": b"# New\n\ntext\n",
}


# --- Done when 1: all four actions apply with --write; dry run changes nothing


def test_dry_run_changes_nothing(tmp_path, repo):
    before = snapshot(repo)
    code, out, err = run(tmp_path, repo, full_change(head(repo)))
    assert code == 0, err
    assert snapshot(repo) == before
    assert "Dry run" in out and "+    return 'goodbye'" in out
    assert "WARNING" not in err


def test_write_gives_expected_tree(tmp_path, repo):
    code, out, err = run(tmp_path, repo, full_change(head(repo)), write=True)
    assert code == 0, err
    assert snapshot(repo) == EXPECTED


def test_branch_commits_only_changed_files(tmp_path, repo):
    (repo / "unrelated.txt").write_text("untracked, must stay out of the commit\n")
    code, out, err = run(tmp_path, repo, full_change(head(repo)), branch="agent-fix",
                         message="agent change")
    assert code == 0, err
    assert git(repo, "branch", "--show-current") == "agent-fix"
    assert git(repo, "log", "-1", "--format=%s") == "agent change"
    changed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
    assert changed == {"src/app.py", "small.txt", "docs/new.md", "old.py"}
    assert "unrelated.txt" in git(repo, "status", "--porcelain")


def test_cli_exit_codes(tmp_path, repo):
    cf = tmp_path / "c.txt"
    cf.write_text(full_change(head(repo)))
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "TXTARCHIVE_LOG": "none"}
    ok = subprocess.run([sys.executable, "-m", "txtarchive", "apply-changes", str(cf), str(repo),
                         "--write"], env=env, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert snapshot(repo) == EXPECTED
    bad = subprocess.run([sys.executable, "-m", "txtarchive", "apply-changes", str(cf), str(repo)],
                         env=env, capture_output=True, text=True)
    assert bad.returncode == 1  # second time: CREATE target now exists, OLD no longer matches
    assert "REFUSED" in bad.stderr


# --- Done when 2: one bad block refuses the whole file, report names the block


def test_one_bad_block_refuses_everything(tmp_path, repo):
    text = full_change(head(repo)).replace("    return 'bye'\n=== txtarchive: NEW",
                                           "    return 'ciao'\n=== txtarchive: NEW")
    before = snapshot(repo)
    report = tmp_path / "report.txt"
    code, out, err = run(tmp_path, repo, text, write=True, report=report)
    assert code == 1
    assert snapshot(repo) == before
    assert "src/app.py: EDIT block 2: OLD text matched 0 times" in err
    assert "Nothing was written" in err
    assert "return 'bye'" in err  # closest-match hint points at the real text
    assert report.read_text() == err


def test_ambiguous_block_is_refused(tmp_path, repo):
    (repo / "dup.txt").write_text("x = 1\ny\nx = 1\n")
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: EDIT dup.txt\n=== txtarchive: OLD\n"
            "x = 1\n=== txtarchive: NEW\nx = 2\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1
    assert "matched 2 times (at lines 1, 3)" in err
    assert (repo / "dup.txt").read_text() == "x = 1\ny\nx = 1\n"


def test_line_number_prefix_hint(tmp_path, repo):
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: EDIT small.txt\n=== txtarchive: OLD\n"
            "   1|one\n=== txtarchive: NEW\nONE\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text)
    assert code == 1 and "line-number prefix" in err


# --- Done when 3: paths outside the repo are refused


@pytest.mark.parametrize("path", ["../escape.txt", "/etc/passwd", "~/x", "a/../../x",
                                  "C:/x", "src\\..\\..\\x", ".git/config"])
def test_unsafe_paths_refused(tmp_path, repo, path):
    text = f"=== txtarchive: CHANGES v1\n=== txtarchive: CREATE {path}\nboom\n=== txtarchive: END\n"
    before = snapshot(repo)
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1 and "refused" in err
    assert snapshot(repo) == before
    assert not (tmp_path / "escape.txt").exists()


def test_symlink_escape_refused(tmp_path, repo):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "link").symlink_to(outside)
    text = "=== txtarchive: CHANGES v1\n=== txtarchive: CREATE link/x.txt\nboom\n=== txtarchive: END\n"
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1 and "outside the repository" in err
    assert not (outside / "x.txt").exists()


# --- Done when 4: the spec ships and its example is valid


def test_spec_example_parses():
    spec = SPEC_FILE.read_text()
    blocks = re.findall(r"```\n(=== txtarchive: CHANGES v1\n.*?)```", spec, re.S)
    assert blocks, "spec has no complete example"
    cs = parse_change_file(blocks[-1])
    assert [e.action for e in cs.entries] == ["EDIT", "CREATE", "DELETE"]
    assert cs.repo == "txtarchive" and cs.commit == "3d4a63d"


def test_spec_in_built_wheel(tmp_path):
    """The spec must ship in the installed package, not only in the checkout."""
    import shutil
    import zipfile
    src = tmp_path / "src"  # build from a copy so no build/ folder lands in the repo
    src.mkdir()
    for name in ("pyproject.toml", "setup.py", "README.md"):
        shutil.copy(REPO_ROOT / name, src / name)
    shutil.copytree(REPO_ROOT / "txtarchive", src / "txtarchive",
                    ignore=shutil.ignore_patterns("__pycache__", "*.backup*"))
    out = tmp_path / "whl"
    if shutil.which("uv"):
        cmd = ["uv", "build", "--wheel", "-o", str(out), str(src)]
    else:
        pytest.importorskip("setuptools")
        cmd = [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
               "-w", str(out), str(src)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip(f"cannot build a wheel here: {r.stderr[-300:]}")
    wheel = next(out.glob("txtarchive-*.whl"))
    assert "txtarchive/change_file_spec.md" in zipfile.ZipFile(wheel).namelist()


def test_change_spec_command():
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "TXTARCHIVE_LOG": "none"}
    r = subprocess.run([sys.executable, "-m", "txtarchive", "change-spec"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == SPEC_FILE.read_text()


# --- format and file-handling edge cases


def test_fenced_crlf_bom_wrapper(tmp_path, repo):
    text = "\ufeff```text\r\n" + full_change(head(repo)).replace("\n", "\r\n") + "```\r\n"
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 0, err
    assert snapshot(repo) == EXPECTED


def test_preserves_crlf_and_bom_of_target(tmp_path, repo):
    (repo / "win.txt").write_bytes(b"\xef\xbb\xbfa\r\nb\r\nc\r\n")
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: EDIT win.txt\n=== txtarchive: OLD\n"
            "b\n=== txtarchive: NEW\nB\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 0, err
    assert (repo / "win.txt").read_bytes() == b"\xef\xbb\xbfa\r\nB\r\nc\r\n"


def test_edit_last_line_without_final_newline(tmp_path, repo):
    (repo / "nonl.txt").write_bytes(b"a\nlast")
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: EDIT nonl.txt\n=== txtarchive: OLD\n"
            "last\n=== txtarchive: NEW\nLAST\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 0, err
    assert (repo / "nonl.txt").read_bytes() == b"a\nLAST"


def test_escaped_control_line_in_content(tmp_path, repo):
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: CREATE doc.md\n"
            "\\=== txtarchive: END\nafter\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 0, err
    assert (repo / "doc.md").read_text() == "=== txtarchive: END\nafter\n"


def test_action_preconditions(tmp_path, repo):
    text = ("=== txtarchive: CHANGES v1\n"
            "=== txtarchive: CREATE small.txt\nx\n=== txtarchive: END\n"
            "=== txtarchive: REPLACE missing.txt\nx\n=== txtarchive: END\n"
            "=== txtarchive: DELETE gone.txt\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1
    assert "small.txt: CREATE refused: the file already exists" in err
    assert "missing.txt: REPLACE refused: the file does not exist" in err
    assert "gone.txt: DELETE refused: the file does not exist" in err


def test_duplicate_path_refused(tmp_path, repo):
    text = ("=== txtarchive: CHANGES v1\n=== txtarchive: DELETE old.py\n"
            "=== txtarchive: REPLACE old.py\nx\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1 and "more than one entry" in err
    assert (repo / "old.py").exists()


@pytest.mark.parametrize("text, msg", [
    ("hello\n", "first line"),
    ("=== txtarchive: CHANGES v1\n=== txtarchive: CREATE a.txt\nx\n", "no '=== txtarchive: END'"),
    ("=== txtarchive: CHANGES v1\nstray prose\n", "text outside an entry"),
    ("=== txtarchive: CHANGES v1\n=== txtarchive: EDIT a\n=== txtarchive: OLD\n"
     "=== txtarchive: NEW\nx\n=== txtarchive: END\n", "OLD is empty"),
    ("=== txtarchive: CHANGES v1\n", "no entries"),
])
def test_malformed(text, msg):
    with pytest.raises(ChangeFileError, match=re.escape(msg)):
        parse_change_file(text)


def test_base_commit_mismatch(tmp_path, repo):
    text = full_change("0000000")
    code, _, err = run(tmp_path, repo, text)
    assert code == 0 and "written against commit 0000000" in err
    code, _, err = run(tmp_path, repo, text, require_base=True)
    assert code == 1 and "--require-base" in err


def test_non_git_target_warns(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    (d / "a.txt").write_text("a\n")
    code, _, err = run(tmp_path, d, "=== txtarchive: CHANGES v1\n=== txtarchive: DELETE a.txt\n",
                       write=True)
    assert code == 0 and "not a git repository" in err
    assert not (d / "a.txt").exists()


def test_unified_diff_path(tmp_path, repo):
    diff = ("diff --git a/small.txt b/small.txt\n--- a/small.txt\n+++ b/small.txt\n"
            "@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n")
    before = snapshot(repo)
    code, out, err = run(tmp_path, repo, "```diff\n" + diff + "```\n")
    assert code == 0, err
    assert snapshot(repo) == before and "applies cleanly" in out
    code, _, err = run(tmp_path, repo, diff, write=True)
    assert code == 0, err
    assert (repo / "small.txt").read_text() == "ONE\ntwo\n"
    code, _, err = run(tmp_path, repo, diff)  # no longer applies
    assert code == 1 and "git apply --check failed" in err


# --- review fixes: whole-line matching, packed views, subfolders, git edge cases


def edit(path, old, new):
    return (f"=== txtarchive: CHANGES v1\n=== txtarchive: EDIT {path}\n=== txtarchive: OLD\n"
            f"{old}=== txtarchive: NEW\n{new}=== txtarchive: END\n")


def test_old_with_indentation_dropped_is_refused(tmp_path, repo):
    before = snapshot(repo)
    code, _, err = run(tmp_path, repo, edit("src/app.py", "return 'bye'\n", "return 'x'\n"),
                       write=True)
    assert code == 1 and "matched 0 times" in err
    assert "    return 'bye'" in err  # the hint shows the real, indented line
    assert snapshot(repo) == before


def test_old_does_not_match_inside_a_line(tmp_path, repo):
    (repo / "v.py").write_text("max = 1\nx = 1\n")
    code, _, err = run(tmp_path, repo, edit("v.py", "x = 1\n", "x = 2\n"), write=True)
    assert code == 0, err  # only the whole line 2 matches, not the tail of line 1
    assert (repo / "v.py").read_text() == "max = 1\nx = 2\n"


def _replace(path, body):
    return f"=== txtarchive: CHANGES v1\n=== txtarchive: REPLACE {path}\n{body}=== txtarchive: END\n"


def test_notebook_flattened_view_refused_json_allowed(tmp_path, repo):
    nb = '{\n "cells": [],\n "metadata": {},\n "nbformat": 4,\n "nbformat_minor": 5\n}\n'
    (repo / "nb.ipynb").write_text(nb)
    code, _, err = run(tmp_path, repo, _replace("nb.ipynb", "# Cell 1\nprint(1)\n"), write=True)
    assert code == 1 and "not notebook JSON" in err
    assert (repo / "nb.ipynb").read_text() == nb
    code, _, err = run(tmp_path, repo, edit("nb.ipynb", ' "metadata": {},\n',
                                            ' "metadata": {"a": 1},\n'), write=True)
    assert code == 0, err
    assert '"a": 1' in (repo / "nb.ipynb").read_text()


def test_qmd_cell_view_refused(tmp_path, repo):
    (repo / "r.qmd").write_text("---\ntitle: x\n---\n\n```{python}\n1\n```\n")
    code, _, err = run(tmp_path, repo, _replace("r.qmd", "# Cell 1\n1\n"), write=True)
    assert code == 1 and "'# Cell N' markers" in err
    code, _, err = run(tmp_path, repo, _replace("r.qmd", "---\ntitle: y\n---\n"), write=True)
    assert code == 0, err


def test_html_markdown_view_refused(tmp_path, repo):
    (repo / "p.html").write_text("<html><body><h1>Hi</h1></body></html>\n")
    code, _, err = run(tmp_path, repo, _replace("p.html", "# Hi\n"), write=True)
    assert code == 1 and "no HTML tags" in err


def test_subfolder_target_refused(tmp_path, repo):
    sub = repo / "src"
    code, _, err = run(tmp_path, sub, "=== txtarchive: CHANGES v1\n=== txtarchive: "
                       "CREATE app.py.bak\nx\n=== txtarchive: END\n", write=True)
    assert code == 1 and "not its root" in err
    diff = ("diff --git a/small.txt b/small.txt\n--- a/small.txt\n+++ b/small.txt\n"
            "@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n")
    code, _, err = run(tmp_path, sub, diff, write=True)
    assert code == 1 and "not its root" in err
    assert (repo / "small.txt").read_text() == "one\ntwo\n"


def test_file_used_as_folder_refused(tmp_path, repo):
    before = snapshot(repo)
    text = ("=== txtarchive: CHANGES v1\n"
            "=== txtarchive: CREATE small.txt/x.md\nx\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1 and "small.txt is a file, not a folder" in err
    text = ("=== txtarchive: CHANGES v1\n"
            "=== txtarchive: CREATE new\nx\n=== txtarchive: END\n"
            "=== txtarchive: CREATE new/inner.txt\ny\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, text, write=True)
    assert code == 1 and "parent folder of this path is a file" in err
    assert snapshot(repo) == before


@pytest.mark.parametrize("header, repo_name, commit", [
    ("REPO my repo @ abc1234", "my repo", "abc1234"),
    ("REPO proj @ none", "proj", None),
    ("REPO proj", "proj", None),
])
def test_repo_header_is_lenient(header, repo_name, commit):
    cs = parse_change_file(f"=== txtarchive: CHANGES v1\n=== txtarchive: {header}\n"
                           "=== txtarchive: DELETE a\n")
    assert (cs.repo, cs.commit) == (repo_name, commit)


def test_diff_branch_commits_and_refuses_staged(tmp_path, repo):
    diff = ("diff --git a/small.txt b/small.txt\n--- a/small.txt\n+++ b/small.txt\n"
            "@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n")
    (repo / "old.py").write_text("print('staged')\n")
    git(repo, "add", "old.py")
    code, _, err = run(tmp_path, repo, diff, branch="d1")
    assert code == 1 and "staged changes" in err
    assert git(repo, "branch", "--show-current") == "main"
    git(repo, "checkout", "-q", "--", ".")
    git(repo, "reset", "-q", "--hard")
    code, out, err = run(tmp_path, repo, diff, branch="d2", message="diff change")
    assert code == 0, err
    assert git(repo, "branch", "--show-current") == "d2"
    assert git(repo, "show", "--name-only", "--format=%s", "HEAD").split() == ["diff", "change",
                                                                               "small.txt"]


# --- the archive's own instruction block is enough to write a change file


def test_patch_format_lines_use_valid_control_lines():
    from txtarchive.source_paths import PATCH_FORMAT_LINES
    from txtarchive.apply_changes import _ACTION, _CTRL, _REPO
    controls = [l.strip() for l in PATCH_FORMAT_LINES if l.strip().startswith("=== txtarchive:")]
    assert len(controls) >= 9
    for line in controls:
        word = _CTRL.match(re.split(r"\s{2,}\(", line)[0]).group(1)
        assert (word in ("CHANGES v1", "OLD", "NEW", "END") or _ACTION.match(word)
                or _REPO.match(word)), line


def test_change_file_from_archive_header_applies(tmp_path, repo):
    from txtarchive.packunpack import archive_files
    from txtarchive.source_paths import PATCH_INSTRUCTION
    out = tmp_path / "pack.txt"
    archive_files(repo, out, file_types=[".py"], llm_friendly=True)
    text = out.read_text()
    assert PATCH_INSTRUCTION in text and "unified diff" not in text
    assert re.search(r"(?m)^#\s+=== txtarchive: EDIT <path>", text)
    name = re.search(r"^# repo: (.+)$", text, re.M).group(1)
    sha = re.search(r"^# commit: (.+)$", text, re.M).group(1)
    path = re.search(r"^# path: (src/app\.py)$", text, re.M).group(1)
    change = (f"=== txtarchive: CHANGES v1\n=== txtarchive: REPO {name} @ {sha}\n"
              f"=== txtarchive: EDIT {path}\n=== txtarchive: OLD\n    return 'bye'\n"
              "=== txtarchive: NEW\n    return 'later'\n=== txtarchive: END\n")
    code, _, err = run(tmp_path, repo, change, write=True)
    assert code == 0, err
    assert "WARNING" not in err
    assert "return 'later'" in (repo / "src" / "app.py").read_text()


def test_spec_file_survives_knowledge_repack(tmp_path, repo):
    """README Workflow 3 puts change-file-spec.md in the knowledge folder; a re-pack keeps it."""
    from txtarchive.packunpack import archive_files
    out = tmp_path / "pack.txt"
    archive_files(repo, out, file_types=[".py"], llm_friendly=True, knowledge=True)
    kdir = tmp_path / "pack_knowledge"
    assert kdir.is_dir()
    spec = kdir / "change-file-spec.md"
    spec.write_text(SPEC_FILE.read_text())
    archive_files(repo, out, file_types=[".py"], llm_friendly=True, knowledge=True)
    assert spec.read_text() == SPEC_FILE.read_text()
