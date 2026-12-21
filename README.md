# TxtArchive: Code Archiving and File Transfer Toolkit

> **For LLMs Reading This**: This tool creates text-based archives of codebases in two formats: **Standard** (for exact reconstruction) and **LLM-Friendly** (optimized for AI analysis). The key thing to understand is which commands work with which formats - see the compatibility matrix below.

## Quick Reference for LLMs

### Archive Formats Explained

TxtArchive supports **two distinct archive formats**:

| Format | Separator Pattern | Purpose | Unpacking |
|--------|------------------|---------|-----------|
| **Standard** | `---\nFilename: path/to/file.py\n---` | Exact file reconstruction | ✅ `unpack` command |
| **LLM-Friendly** | `# FILE 1: path/to/file.py\n###...###` | AI analysis, stripped metadata | `unpack --force` (best-effort, lossy) or `extract-notebooks` for .ipynb |

### Format Selection Decision Tree

```
Are you creating an archive?
├─ For transfer/reconstruction → Use standard format (default, no --llm-friendly flag)
├─ For LLM analysis → Use --llm-friendly flag
└─ For Ask Sage ingestion → Use --llm-friendly flag
```

### Command + Format Compatibility Matrix

| Command | Standard Format | LLM-Friendly Format | Notes |
|---------|----------------|---------------------|-------|
| `archive` | ✅ Creates | ✅ Creates with `--llm-friendly` | Choose format at creation |
| `unpack` | ✅ Unpacks | ⚠️ Requires `--force` (lossy) | LLM-friendly is lossy; use `extract-notebooks` for .ipynb |
| `extract-notebooks` | ❌ | ✅ Extracts .ipynb | Reconstructs notebooks from cell markers |
| `extract-notebooks-and-quarto` | ❌ | ✅ Extracts .ipynb + .qmd | LLM format only |
| `archive-and-ingest` | N/A | ✅ Recommended for AI | Uses LLM format |

### Format Auto-Detection

The `unpack` command automatically detects the archive format:

```bash
# Standard format: faithful reconstruction
python -m txtarchive archive myproject/ archive.txt
python -m txtarchive unpack archive.txt restored_project/

# LLM-friendly format: lossy, requires --force
python -m txtarchive archive myproject/ archive.txt --llm-friendly
python -m txtarchive unpack archive.txt restored_project/ --force  # Best-effort, lossy

# For notebooks in LLM-friendly archives, prefer extract-notebooks:
python -m txtarchive extract-notebooks archive.txt restored_project/
```

**Important:** LLM-friendly archives are optimized for AI consumption and strip metadata, cell outputs, and notebook structure. Use `--force` to extract anyway (best-effort), or use `extract-notebooks` to reconstruct `.ipynb` files with proper cell structure from the `# Cell N` markers.

## Architecture Overview (for LLM Understanding)

### How txtarchive Represents Files

**Standard Format Example:**
```
# Archive created on: 2026-10-06 12:00:00
# Standard Archive Format
# repo: demo
# commit: a1b2c3d
# branch: main

# SOURCE MANIFEST
# path is the repository-relative checkout path (POSIX) for git apply.
# numbered-name | path | lines
# 1-status-validity.txt | docs/status-validity.qmd | 2
# 2-helper.txt | src/helper.py | 1

# TABLE OF CONTENTS
1. docs/status-validity.qmd
2. src/helper.py

---
Filename: docs/status-validity.qmd
path: docs/status-validity.qmd
alias: docs/status-validity.qmd
numbered: 1-status-validity.txt
lines: 2
---
title: example
value: 1
```

**LLM-Friendly Format Example:**
```
# Archive created on: 2026-10-06 12:00:00
# LLM-FRIENDLY CODE ARCHIVE
# Generated from: demo
# Date: 2026-10-06 12:00:00
# repo: demo
# commit: a1b2c3d
# branch: main

# PATCH INSTRUCTIONS
# When proposing changes, answer with one txtarchive change file in a single code block (applied with `txtarchive apply-changes`; full format: `txtarchive change-spec`). Use the exact `path:` values; do not invent paths.
# Change file format (every control line starts with '=== txtarchive:'):
#   === txtarchive: CHANGES v1
#   === txtarchive: REPO <repo> @ <commit>     (from the # repo: and # commit: lines)
#   === txtarchive: EDIT <path>                (then one or more OLD/NEW pairs, then END)
#   === txtarchive: OLD
#   <whole lines copied exactly from the file; must match exactly once>
#   === txtarchive: NEW
#   <the lines that replace them>
#   === txtarchive: END
#   === txtarchive: REPLACE <path>             (whole new file, then END; best for short files)
#   === txtarchive: CREATE <path>              (new file, then END)
#   === txtarchive: DELETE <path>              (one line, no END)
# If nothing applies exactly, nothing is written and the user sends back a report;
# then write a new, complete change file.

# SOURCE MANIFEST
# path is the repository-relative checkout path (POSIX) for git apply.
# numbered-name | path | lines
# 1-status-validity.txt | docs/status-validity.qmd | 2

# TABLE OF CONTENTS
1. docs/status-validity.qmd

################################################################################
# FILE 1: docs/status-validity.qmd
# path: docs/status-validity.qmd
# alias: docs/status-validity.qmd
# numbered: 1-status-validity.txt
# lines: 2
################################################################################

title: example
value: 1
```

`path:` is the checkout path to use in a change file (`=== txtarchive: EDIT <path>`) or a unified diff (`--- a/<path>` / `+++ b/<path>`). Inside a git work tree it is relative to `git rev-parse --show-toplevel` and keeps the original suffix (`.qmd`, `.R`, `.py`). Outside a work tree it is relative to the archive root. `Filename:` / `# FILE N:` stays the archive-relative name that `unpack` restores. The archive records the repo directory name, short commit, and branch. It does not record an absolute path.

Flattened knowledge files (see `--knowledge`) start with:

```
# source: docs/status-validity.qmd (repo demo @ a1b2c3d)
```

### Why Two Formats?

1. **Standard Format**: Preserves exact file structure for reconstruction
   - Every file section starts with `---\nFilename: `
   - Parser: `sections = content.split("---\nFilename: ")[1:]`

2. **LLM-Friendly Format**: Optimized for token efficiency
   - Strips notebook outputs, removes metadata
   - Clear visual boundaries with `#` separators
   - Parser: `sections = content.split("################################################################################\n# FILE ")`

## Installation

```bash
git clone https://github.com/harlananelson/txtarchive.git
cd txtarchive
pip install -e .

# Optional: For Ask Sage integration
export ACCESS_TOKEN="your_ask_sage_token"

# Verify
python -m txtarchive --version
```

## ❄️ Nix Development Environment (Recommended)

This project supports **Nix**, a powerful package manager that ensures every developer uses the *exact* same version of Python, Pandoc, and system libraries. This eliminates "it works on my machine" errors.

### Why use Nix?
* **Hermetic Dependencies:** Installs the correct version of `pandoc` automatically (no need for `brew install` or `apt-get`).
* **Reproducible Builds:** The `flake.lock` file guarantees identical environments across all machines.
* **Dual-Support:** You can still use standard `pip` / `python -m` if you prefer (see standard installation above).

### 1. Install Nix (macOS / Linux)
If you don't have Nix, install it using the Determinate Systems installer (recommended):
```bash
curl --proto '=https' --tlsv1.2 -sSf -L [https://install.determinate.systems/nix](https://install.determinate.systems/nix) | sh -s -- install

```

### 2. Enter the Dev Shell

To start developing with all dependencies (Python 3.x, Pandoc, etc.) pre-configured:

```bash
# This downloads and sets up the environment in a temporary shell
nix develop

```

*Once inside this shell, you can run `python -m txtarchive ...` immediately.*

### 3. Build the Production Binary

To create a standalone, optimized executable of `txtarchive`:

```bash
nix build

```

This creates a `./result` symlink. You can run the binary directly:

```bash
./result/bin/txtarchive --help

```

### 4. Troubleshooting

* **Pandoc Errors:** If you are *not* using Nix and see a "Pandoc not found" error, you must install it manually (`brew install pandoc`). The Nix environment handles this for you automatically.

## Core Commands with Format Guidance

### `archive` - Create an Archive

**Syntax:**
```bash
python -m txtarchive archive <directory> <output_file> [options]
```

**Format Selection:**
- **Default**: Standard format (no flag needed)
- **LLM-friendly**: Add `--llm-friendly` flag

**Key Options:**
- `--file_types .py .md .yaml` - File extensions to include (default: .yaml, .py, .r, .ipynb, .qmd)
- `--llm-friendly` - **Changes output format** to LLM-optimized
- `--extract-code-only` - Strip notebook outputs (only with `--llm-friendly`)
- `--split-output` - Split into chunks (useful for token limits)
- `--max-tokens 75000` - Maximum tokens per chunk
- `--exclude-dirs .venv __pycache__ .git` - Directories to skip
- `--root-files setup.py README.md` - Specific root files to always include
- `--include-subdirs src tests` - Only include these subdirectories
- `--no-patch-instructions` - Omit the LLM-friendly patch-instruction block (included by default)
- `--line-numbers` - Prefix each LLM-friendly content line with its line number (`unpack` strips them)
- `--knowledge` - Also write numbered flattened files in `<output_stem>_knowledge/`
- `--knowledge-dir DIR` - Where those knowledge files go (implies `--knowledge`)

**Examples:**

```bash
# Standard format for reconstruction
python -m txtarchive archive myproject/ myproject.txt \
    --file_types .py .yaml

# LLM-friendly format for AI analysis
python -m txtarchive archive myproject/ myproject_llm.txt \
    --file_types .py .md \
    --llm-friendly \
    --extract-code-only
```

### `unpack` - Extract Files from Archive

**Syntax:**
```bash
python -m txtarchive unpack <archive_file> <output_directory> [--replace_existing]
```

The `unpack` command automatically detects the archive format (standard or LLM-friendly) and extracts files accordingly.

**Smart notebook reconstruction** (LLM-friendly archives):
- `.ipynb` files → Reconstructed as JSON notebooks from `# Cell N`, `# Markdown Cell N`, and `# Raw Cell N` markers (markdown and raw cells must use `"""` triple-quote wrapping)
- `.py` files with `# MAGIC` patterns → Reconstructed as Databricks notebooks with `# COMMAND ----------` separators
- All other files → Extracted as plain text

**Options:**
- `--replace_existing` - Overwrite existing files

**Example:**
```bash
# Standard format
python -m txtarchive archive myproject/ archive.txt
python -m txtarchive unpack archive.txt restored/ --replace_existing

# LLM-friendly format (requires --force, lossy extraction)
python -m txtarchive archive myproject/ archive.txt --llm-friendly
python -m txtarchive unpack archive.txt restored/ --replace_existing --force
```

### `extract-notebooks` - Extract Jupyter Notebooks

**Syntax:**
```bash
python -m txtarchive extract-notebooks <archive_file> <output_directory> [--replace_existing]
```

**⚠️ FORMAT REQUIREMENT: LLM-FRIENDLY FORMAT ONLY**

This command parses the LLM-friendly format and reconstructs `.ipynb` files.

**Example:**
```bash
# Create LLM-friendly archive with notebooks
python -m txtarchive archive notebooks/ notebooks.txt \
    --file_types .ipynb \
    --llm-friendly \
    --extract-code-only

# Extract them back
python -m txtarchive extract-notebooks notebooks.txt restored_notebooks/ \
    --replace_existing
```

### `archive-and-ingest` - Create and Send to Ask Sage

**Syntax:**
```bash
python -m txtarchive archive-and-ingest <directory> <output_file> [options]
```

**Format:** Always uses LLM-friendly format (automatic)

**Additional Options:**
- `--ingestion-method auto|directory|archive` - How to ingest (default: auto)
- `--rm-archive` - Delete archive after successful ingestion

**Example:**
```bash
python -m txtarchive archive-and-ingest myproject/ analysis.txt \
    --file_types .py .md \
    --exclude-dirs .venv __pycache__ \
    --ingestion-method auto
```

### `apply-changes` - Apply an LLM's Change File to a Repository

**Syntax:**
```bash
python -m txtarchive apply-changes <change_file> <repo_dir> [--write | --branch NAME] [options]
```

Applies a txtarchive change file (or a unified diff) written by an agent such as Copilot. The format, which supports whole-file `REPLACE`, `EDIT` with exact `OLD`/`NEW` blocks, `CREATE` and `DELETE`, is in `txtarchive/change_file_spec.md`. Print it with `python -m txtarchive change-spec` and give it to the agent as a knowledge file.

- **Dry run by default:** shows a diff of what would change and writes nothing.
- **All or nothing:** if any `OLD` block matches zero times or more than once, or any path is unsafe (absolute, `..`, `.git/`, a symlink out of the repo), nothing is written. A report names each failing block and shows the most similar part of the file, so the agent can write a corrected change file. Blocks are never applied by a fuzzy match.
- `<repo_dir>` must be the repository root, because change-file paths are relative to it. A subfolder of a git work tree is refused.
- New contents that look like txtarchive's packed view (notebook or Quarto `# Cell N` text, HTML shown as markdown) are refused for `.ipynb`, `.qmd`, `.Rmd` and `.html`.
- `--write` applies the changes. `--branch NAME` creates a branch, applies, and commits only the changed files. It never pushes.
- The change file records the repo and base commit (`REPO <name> @ <sha>`). A mismatch with HEAD is a warning; `--require-base` makes it a refusal.
- `--report FILE` also writes the failure report to a file. Exit code 0 means the changes applied or would apply; 1 means refused.
- A unified diff goes through `git apply --check`, then `git apply`.

## Common Workflows

### Workflow 1: Project Transfer (Local → Remote)

**Use Standard Format:**
```bash
# Local machine: Create standard archive
python -m txtarchive archive myproject/ transfer.txt \
    --file_types .py .yaml .md \
    --exclude-dirs .venv __pycache__

# Copy transfer.txt to remote (scp, clipboard, etc.)

# Remote machine: Unpack
python -m txtarchive unpack transfer.txt myproject/ --replace_existing
```

### Workflow 2: AI Code Review

**Use LLM-Friendly Format:**
```bash
# Create optimized archive for LLM
python -m txtarchive archive src/ review.txt \
    --file_types .py \
    --llm-friendly \
    --split-output \
    --max-tokens 75000

# Send to LLM for analysis (copy/paste or API)
# LLM provides feedback

# If LLM generates modified code, use extract-notebooks if applicable
```

### Workflow 3: Ask an LLM for a change, then apply it

Pack from the git root (or any subdirectory; `path:` is still relative to the repository root). This regenerates a Copilot-ready archive, split parts, and flattened knowledge files:

```bash
python -m txtarchive archive PATH/TO/REPO archive/repo_llm.txt \
    --llm-friendly \
    --knowledge \
    --split-output \
    --max-tokens 75000 \
    --file_types .py .qmd .R .r .ipynb .md .yaml
```

Upload `archive/repo_llm.txt`, the files in `archive/split_repo_llm/`, or `archive/repo_llm_knowledge/`. Each split part repeats the source manifest. Each knowledge file starts with `# source: <path> (repo <name> @ <sha>)`.

The patch-instruction block at the top of an LLM-friendly archive asks the model to answer with a **change file** and summarizes the format. Knowledge files carry no instruction block, so add the full spec to the knowledge folder as a file of its own. A re-pack keeps it, because it removes only stale `<n>-<stem>.txt` files:

```bash
python -m txtarchive change-spec > archive/repo_llm_knowledge/change-file-spec.md
```

Then ask Copilot (or another model) for the change. For example:

> Answer with one txtarchive change file in a single code block. Use the exact paths from the `# source:` / `path:` lines, and copy OLD text exactly from the files.

Save the reply as `changes.txt` and apply it to the repository root:

```bash
python -m txtarchive apply-changes changes.txt PATH/TO/REPO              # dry run: shows the diff, writes nothing
python -m txtarchive apply-changes changes.txt PATH/TO/REPO --branch llm-fix   # new branch + one commit, for a PR
```

If any block does not match exactly, nothing is written and the command prints a report. Paste the report back to the model and ask for a new, complete change file.

A unified diff from the model still works. `apply-changes` passes it to `git apply --check`, then `git apply`. Diffs from chat models often have wrong line counts or drifted context, so change files are the default.

`--line-numbers` adds `   1|` prefixes in LLM-friendly file bodies to make hunks easier to place. Those prefixes are not part of the file; the instruction block says not to copy them into OLD text, and `unpack` strips them. `--no-patch-instructions` drops the short instruction block at the top of LLM-friendly archives. Leave off `--extract-code-only` when OLD text needs to match the files in git (that flag rewrites notebooks and Quarto into cell markers). Dotfiles such as `.env` are left out of the archive. Paths in the archive are relative; an absolute home directory is never written.

### Workflow 4: Ask Sage Integration

**Use archive-and-ingest (Automatic LLM Format):**
```bash
python -m txtarchive archive-and-ingest myproject/ analysis.txt \
    --file_types .py .md .yaml \
    --root-files requirements.txt setup.py \
    --exclude-dirs .venv __pycache__ .git \
    --ingestion-method auto \
    --max-tokens 75000
```

## Troubleshooting Guide for LLMs

### Issue: "Unpack creates empty directory"

**Diagnosis:** The archive format may not be recognized, or the archive is malformed.

**Solution:**
```bash
# Check format
head -n 10 your_archive.txt

# Standard format should have: "---\nFilename: "
# LLM-friendly format should have: "# LLM-FRIENDLY CODE ARCHIVE" and "# FILE 1:"

# Standard format
python -m txtarchive unpack your_archive.txt output_dir/ --replace_existing
# LLM-friendly format (requires --force)
python -m txtarchive unpack your_archive.txt output_dir/ --replace_existing --force
```

### Issue: "extract-notebooks doesn't find files"

**Diagnosis:** You're using standard format archive with extract-notebooks.

**Solution:**
```bash
# extract-notebooks requires LLM-friendly format
python -m txtarchive archive notebooks/ notebooks.txt --llm-friendly
python -m txtarchive extract-notebooks notebooks.txt output/
```

### Issue: "Too many tokens for LLM"

**Solution:**
```bash
# Use split-output with smaller chunks
python -m txtarchive archive large_project/ archive.txt \
    --llm-friendly \
    --split-output \
    --max-tokens 50000 \
    --split-output-dir chunks/
```

### Issue: "Files missing after unpack"

**Check:**
1. File types included: `--file_types .py .md` (defaults exclude .txt, .json, etc.)
2. Root files specified: `--root-files README.md setup.py`
3. Subdirectories: `--include-subdirs src tests` or remove `--no-subdirectories`

**Solution:**
```bash
# Be explicit about what to include
python -m txtarchive archive myproject/ archive.txt \
    --file_types .py .md .yaml .txt .json .toml \
    --root-files README.md setup.py pyproject.toml \
    --exclude-dirs .venv __pycache__ node_modules
```

## API Reference for Programmatic Use

```python
from txtarchive.packunpack import archive_files, unpack_files_auto

# Create standard archive
archive_files(
    directory="myproject",
    output_file_path="archive.txt",
    file_types=[".py", ".md"],
    llm_friendly=False  # Standard format
)

# Create LLM-friendly archive
archive_files(
    directory="myproject",
    output_file_path="archive_llm.txt",
    file_types=[".py", ".md"],
    llm_friendly=True  # LLM format
)

# Unpack any format (auto-detects)
unpack_files_auto(
    output_directory="restored",
    combined_file_path="archive.txt",
    replace_existing=True
)
```

## Environment Variables

```bash
# Required for Ask Sage integration
export ACCESS_TOKEN="your_ask_sage_api_token"
```

**CLI log file.** Log messages go to stderr and to a log file. The log file is never
written to the current directory. By default it is `$XDG_CACHE_HOME/txtarchive/txtarchive.log`
(or `~/.cache/txtarchive/txtarchive.log`).

```bash
export TXTARCHIVE_LOG=/path/to/txtarchive.log   # write the log here instead
export TXTARCHIVE_LOG=none                      # no log file, stderr only
```

## Feature Roadmap

### Current Capabilities

- **Auto-detection of archive format** - `unpack` command detects and handles both formats
- **General unpack for LLM-friendly format** - `unpack_llm_archive()` implemented
- **Jupyter notebook reconstruction** - Automatically rebuilds `.ipynb` files from `# Cell N` markers
- **Databricks notebook reconstruction** - Automatically rebuilds `.py` Databricks notebooks with `# COMMAND ----------` separators and `# MAGIC` prefixes

### Planned Improvements

1. Add `convert` command to switch between formats
2. Improve error messages for malformed archives

## Contributing

See issues for feature requests and bugs. Pull requests welcome!

## License

MIT License

## Changelog

### Unreleased
- Every archive records a repo-relative `path:` (git root when inside a work tree), a source manifest (`numbered-name | path | lines`), and `repo` / short `commit` / `branch`
- LLM-friendly archives include a patch-instruction block (`--no-patch-instructions` to omit) and optional `--line-numbers`
- `--knowledge` writes flattened `<n>-<stem>.txt` files whose first line is `# source: <path> (repo <name> @ <sha>)`
- Split parts each carry the full manifest. Old archives without these fields still unpack
- `apply-changes` applies an LLM-written change file (spec: `change-spec`), dry run by default and all-or-nothing
- The patch-instruction block in LLM-friendly archives now asks for a change file and summarizes its format (it asked for a unified diff before)
- The CLI log goes to `$XDG_CACHE_HOME/txtarchive/` (or `TXTARCHIVE_LOG`), never the current directory

### v0.2.0
- Auto-detection of archive format in `unpack` command
- `unpack_llm_archive()` for general LLM format unpacking
- Improved notebook cell parsing with markdown support
- Databricks notebook support - auto-reconstructs `.py` files with `# MAGIC` patterns

### v0.1.0
- Initial release with archive/unpack
- LLM-friendly format support
- Jupyter notebook handling
- Ask Sage integration
- Word document conversion