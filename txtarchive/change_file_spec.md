# txtarchive change file format (version 1)

A change file tells `txtarchive apply-changes` how to change files in a
repository. Write the change file as a single code block in your reply. If the
content contains a line of three backticks, open and close the block with four
(` ```` `) so the block does not end early. The user saves it and runs, from
anywhere, with the repository's root folder as `<repo dir>`:

```
txtarchive apply-changes changes.txt <repo dir>            # dry run: shows the changes, writes nothing
txtarchive apply-changes changes.txt <repo dir> --write    # applies them
txtarchive apply-changes changes.txt <repo dir> --branch fix-x   # new branch + one commit
```

If any part of the change file does not apply, nothing is written, and the
command prints a report. When you get a report back, write a new, complete
change file. Do not send only the corrected part.

## Layout

Every control line starts with `=== txtarchive:`. All other lines are file
content.

```
=== txtarchive: CHANGES v1
=== txtarchive: REPO <repo name> @ <commit>

=== txtarchive: EDIT <path>
=== txtarchive: OLD
<exact lines copied from the current file>
=== txtarchive: NEW
<the lines that replace them>
=== txtarchive: END

=== txtarchive: REPLACE <path>
<the complete new contents of the file>
=== txtarchive: END

=== txtarchive: CREATE <path>
<the contents of the new file>
=== txtarchive: END

=== txtarchive: DELETE <path>
```

- **CHANGES v1** must be the first line.
- **REPO** gives the repository name and the commit from the `# source:` line
  of the knowledge files (`# source: <path> (repo <name> @ <commit>)`). Use
  `REPO <name>` alone when the source line shows no commit. The command warns
  when the commit is not the repository's current commit.
- **`<path>`** is the checkout path from the file's `# source:` line (or the
  `path:` line of an archive). It is relative to the repository root and uses
  `/`. Never write an absolute path, a path that starts with `~`, or a path
  that contains `..`.
- Blank lines between entries are allowed. Any other text outside an entry is
  an error.

## The four actions

| Action | Use it to | The file must |
|---|---|---|
| `EDIT` | change part of a file | exist |
| `REPLACE` | write a complete new version of a file | exist |
| `CREATE` | add a new file | not exist |
| `DELETE` | remove a file (one line, no END) | exist |

Each path may appear in only one entry.

## EDIT rules

- An EDIT entry has one or more OLD/NEW pairs, then END.
- The OLD text must be **copied exactly** from the current file: whole lines,
  with every space, every indent and every blank line. It is matched as whole
  lines only, so a line with its indentation dropped does not match. It must
  occur **exactly once** in the file. If it could match in two places, include
  more surrounding lines.
- Pairs are applied in order. Each OLD is matched against the file as the
  earlier pairs left it.
- An empty NEW deletes the OLD text. OLD may not be empty.
- If the knowledge file shows line-number prefixes (`  12|text`), do not copy
  the prefixes. They are not part of the file.

## Which action to choose

- For a file of about 100 lines or fewer, or when you change most of a file,
  use **REPLACE** with the whole file. It cannot fail to match.
- For a small change in a long file, use **EDIT** with a few lines of
  unchanged context in each OLD.
- Some files are shown to you in a different form than the one on disk.
  HTML is shown as markdown. Notebooks (`.ipynb`), Quarto (`.qmd`) and R
  Markdown (`.Rmd`) may be shown as flattened `# Cell N` text. Do not REPLACE
  or CREATE such a file from that view. The command refuses new contents that
  are not notebook JSON for `.ipynb`, that add `# Cell N` markers to `.qmd` or
  `.Rmd`, or that have no HTML tags for `.html`. An EDIT can only succeed when
  its OLD text matches the real file.

## Content that contains a control line

If a line of file content starts with `=== txtarchive:` (for example, when you
change this spec), write it with a backslash in front: `\=== txtarchive:`.
The command removes one leading backslash from such lines.

## Unified diffs

The command also accepts a unified diff (`diff --git ...` or `--- a/...`). It
checks the diff with `git apply --check` and applies it with `git apply`, so the
target must be a git repository. Diffs fail when their line counts or context
lines are wrong, so prefer the format above.

## Example

```
=== txtarchive: CHANGES v1
=== txtarchive: REPO txtarchive @ 3d4a63d

=== txtarchive: EDIT txtarchive/header.py
=== txtarchive: OLD
logger = logging.getLogger('txtarchive')
=== txtarchive: NEW
logger = logging.getLogger('txtarchive')
logger.propagate = False
=== txtarchive: END

=== txtarchive: CREATE docs/notes.md
# Notes

First note.
=== txtarchive: END

=== txtarchive: DELETE old_script.py
```
