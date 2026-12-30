# Task 2: write examples for the new differences

This task is for an agent that may read the scanned code, on the computer where the scan
of [SCAN.md](SCAN.md) ran. Each example becomes a public issue, so it must hold nothing
from that code.

## Rules

- Copy nothing from the scanned code: no name, text, comment, number or structure beyond the
  few tokens that cause the difference. Also not into the texts of the issues, commits or
  file names.
- Do not say where a bug was found. Name no project, product, file or path.
- Push nothing and post nothing. The user reads each file and pushes it.
- Do not run the scanned code.

## Work

1. Read `local/exact-numbers.txt` in the state folder. The groups under `NOT EXPLAINED YET`
   are sorted by the number of files. Work in this order. You can stop after any group.
2. Read `local/shrunk/<group>.txt`. It has the smallest code found, both readings and the
   tree. Open a scanned file only if this is not enough: `local/not-explained.txt` lists
   some, the smallest first.
3. Find the cause. Several groups can have one cause, and one group can have several. Compare
   with `reasons.toml`: a known bug can appear in a new form.
4. Is MATLAB's reading different, or does only this tool compare it wrongly? For the second,
   write one line into `not-bugs.md`: the group and the reason, in general words.
5. For a parser bug, write a new example from the cause, not by renaming the scanned code.
   Save it as `bug1.m`, `bug2.m` and so on in a new folder of its own.
6. Beside it, write `bug1.md`, the text of the issue:
   - a title that says what is wrong,
   - the example, exactly as in `bug1.m`,
   - what MATLAB does, and the tree that would be right,
   - the tree of the parser that the scan compared with MATLAB, the last of its
     `--commits` (by default `check/read-code-as-matlab-does`), and the one of 1.3.6 when it
     differs,
   - the cause in `grammar.js` or `src/scanner.c`, if you found it,
   - the group, such as `g1ed7f8`, but no number of files.

## Check

```powershell
uv run --no-project C:\scan\tool\tools\matlab-folder-check\check_examples.py C:\scan\examples --temp C:\scan --matlab "C:\Program Files\MATLAB\R2026b" "C:\Program Files\MATLAB\R2024b" "C:\Program Files\MATLAB\R2027a"
```

It checks the examples with the parsers of the scan: give the same `--commits` as there, if
the scan had any. The default is the same as for the scan, 1.3.6 and
`check/read-code-as-matlab-does`; the last one must show the difference, and each line
`tree of ... to ...` says how the trees of the two parsers differ.

Each example must be `good`: it shows a new difference with each release, has only words of
a fixed list, and is short. When a release reads it in another way, say so in the issue.
The check cannot read the `.md` files, so read each one again for names.

The task is done when each group has an example or a line in `not-bugs.md`. Tell the user
which groups are left.
