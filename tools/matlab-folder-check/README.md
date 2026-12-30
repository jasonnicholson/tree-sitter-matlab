# Compare the parser with MATLAB on a whole MATLAB folder

This tool is for this fork only. It parses each `.m` file of a MATLAB folder with
tree-sitter-matlab and with MATLAB's own parsers, and reports each place where the two do
not agree. Each discrepancy that we know has a reason.

| File | Content |
| --- | --- |
| `matlab_folder_check.py` | the command |
| `dump_trees.m`, `serve_trees.m` | the part that MATLAB runs |
| `trees.py` | loads the parsers and compares two trees |
| `facts.py` | what is compared |
| `explain.py` | finds the known cause of a discrepancy |
| `edits.py` | the test of edits |
| `show.py` | shows why one file differs, for `--show` |
| `scan_drive.py`, `check_examples.py` | the same comparison for other codebases, see [SCAN.md](SCAN.md) and [EXAMPLES.md](EXAMPLES.md) |
| `reasons.toml` | the reasons, and for each parser bug a small example of our own |

No file here has code from MATLAB. The result file does not have any either: only paths
relative to the MATLAB folder, line numbers and names of reasons.

## Run it

You need [uv](https://docs.astral.sh/uv/), git, a MATLAB that starts, and a full clone of
this fork. A C compiler is not needed: `uv` gets one as a Python package, and neither are
Node.js and the tree-sitter CLI: the parsers come from commits that have their generated
files. Always give `--no-project`: the clone holds the parser's own Python package, and
without it `uv` may try to build that package, which needs a C compiler of its own. The
command needs about 5 GB in the folder for temporary files and removes them at
the end.

On Windows, in PowerShell, with your own MATLAB folder:

```powershell
git clone --branch matlab-folder-check https://github.com/jasonnicholson/tree-sitter-matlab.git tree-sitter-matlab-check
cd tree-sitter-matlab-check
uv run --no-project tools/matlab-folder-check/matlab_folder_check.py "C:\Program Files\MATLAB\R2026b"
```

Without `--commits` it compares 1.3.6 (`057bdcc339`) with `check/read-code-as-matlab-does`,
the fixes of `fix/read-code-as-matlab-does` (see [The branches](#the-branches)), and the
second with MATLAB. A clone has that branch as `origin/check/read-code-as-matlab-does`; the
command finds it there. The same with the commits written out:

```powershell
uv run --no-project tools/matlab-folder-check/matlab_folder_check.py "C:\Program Files\MATLAB\R2026b" --commits 057bdcc339 check/read-code-as-matlab-does
```

It takes about 3 minutes on a Linux computer with 20 processor threads, and longer on Windows.
The result is `tools/matlab-folder-check/results/R2026b-windows.txt`. Keep it on your
computer: it names the files of the MATLAB folder, and so the products that are installed.
Git ignores the folder `results`.

To see first whether all works, add `--below toolbox/matlab/general` to the command. That
takes less than a minute, and its result file ends in `-part.txt`, which git ignores.

Options:

- `--processes 4` starts fewer MATLABs at the same time. The default is half of the
  processor threads, 8 at most. Each needs 1 to 2 GB of memory.
- `--temp D:\temp` puts the temporary files somewhere else.
- `--commits 057bdcc339 check/read-code-as-matlab-does` compares other parsers, the oldest
  first: commits, tags or branches. The last one is compared with MATLAB. Each needs a
  `src/parser.c` that is made from its own `grammar.js`. When `grammar.js` changed after
  the last change of `src/parser.c`, as on `fix/read-code-as-matlab-does`, the command says
  so and stops before it starts MATLAB: a build would give the parser of another grammar.
  With the tree-sitter CLI on the `PATH`, or its path in `TREE_SITTER_CLI`, and Node.js, it
  generates the parser instead, and the result says `generated here`.
- `--no-edits` leaves out the test of edits.
- `--below toolbox/matlab` checks only this part.
- `--out FILE` writes the result to another place.
- `--write-known FILE` writes a table such as `known-r2026b-linux.tsv`: which file has which
  reason. Put it next to the script to compare a later run with it. It names the files of the
  MATLAB folder, so it stays on your computer too; git ignores `known-*.tsv`.

The command writes nothing into the MATLAB folder, and checks at the end that no `.m` file
there has changed. It runs no file of that folder: `mtree` reads text, and `pcode` works on
a copy in the temporary folder, which is never on the path of MATLAB. The copies are
removed at the end. If a MATLAB fails, its message appears on the screen only.

## Read the result

With a table `known-*.tsv` next to the script, the top says whether the MATLAB is the same
version as the one of the table. With another update, other files can differ for that
reason alone. Without a table, every file with a discrepancy is a `new file`.

Then look at `NEW, UNEXPLAINED`. It appears in three places: in the discrepancies, in the
trees of the parsers, and at the end in the full list with the lines. Then:

- `known file` means that the table has this file with this reason.
- `new file` means that the file is not in the table, but the discrepancy has a cause that
  we know.
- `Known discrepancies that are gone` can come from another update of MATLAB.
  `other-class-rule` can also come and go by itself. A parser bug that the last parser
  fixes is counted on one line, `fixed in ...`, and the check of the examples says `FIXED`
  for it: its example shows the bug with the first parser and not with the last.
- `farther from MATLAB` and `new error` are steps back between two parsers. They are always
  listed with their files.

## Find the cause of a discrepancy

```powershell
uv run --no-project tools/matlab-folder-check/matlab_folder_check.py "C:\Program Files\MATLAB\R2026b" --show toolbox/matlab/general/what.m
```

`--show` only writes to the screen, and it shows code of MATLAB there. Do not copy that into a
file, a commit or an issue. It takes

- paths in the MATLAB folder, relative and with `/`;
- a file or a folder of your own, to check an example;
- a folder in the MATLAB folder with `/` at the end, which only says how its files begin;
- `@FILE`, a text file with one path on each line.

For each file it prints the first bytes, the encoding, the line ends and the unusual
characters, what `mtree`, `pcode` and the parser say, the lines and the nodes at each
discrepancy without a reason, and then the smallest code with the same difference. For that it
takes away all that does not matter and gives the rest plain names. With `--all` it also does
so for known reasons. `--seconds 60` limits the time for one place, the default is 180.

A new reason needs an entry in `reasons.toml` with an example of our own, and code in
`explain.py` that finds it.

## The branches

- `matlab-folder-check`, this branch: the tool. It is not for upstream. Its history also
  has the parsers of the older results below: 1.3.1, 1.3.5, 1.3.6, the edit fix, the block
  comment fix and both fixes.
- `fix/read-code-as-matlab-does`: all fixes, one commit for each, for a pull request to
  upstream. As upstream wants, it has no generated files, so its `src/parser.c` is the one
  of 1.3.6 and the tool cannot build from it.
- `check/read-code-as-matlab-does`: the same and one commit more, with the generated
  parser. Not for upstream. It is the parser of the tool's default. After a new version of
  the fixes it is made again in the same way: the new head of the fixes, `tree-sitter
  generate`, and one commit with `src/parser.c`, `src/grammar.json`, `src/node-types.json`
  and `src/tree_sitter/`.

The two fixes of the older results, `fix/block-comment-mark-after-percent` and
`fix/block-comment-after-an-edit`, are part of `fix/read-code-as-matlab-does` now.

## What is compared

1. Does the file parse? `mtree` (the parser of the Code Analyzer), `pcode` (the parser that
   runs code) and tree-sitter-matlab each say yes or no.
2. When all say yes, does the tree say the same? Both trees become a list of facts with
   byte offsets: names, numbers, strings, each line of each comment, operators with their
   operands, calls and indices, matrices with rows and elements, commands with their
   arguments, statements, conditions, blocks from the keyword to the `end`, functions with
   inputs and outputs, methods, properties, events and enumeration members.
   When only the parser rejects a file, that is a discrepancy too.
3. Did the parser change? The full trees of the parsers of `--commits` are compared, each
   with the next. `reasons.toml` names the changes that are known, as `[[change]]`.
4. Is the tree after an edit the one of a fresh parse? An editor gives the parser its old
   tree and the place of an edit. For each parser (but those with `edits = false` in
   `reasons.toml`), each file gets one deletion and one insertion at a random place. A file with a block comment gets six more
   right before a `%{`. The places are the same in each run.

The comparison does not see:

- commas and semicolons: how many arguments a call has, and whether a statement prints;
- the attributes in parentheses after `properties`, `methods` and `classdef`, the
  superclasses, and which part of an `arguments` or `properties` line is size, class,
  validator or default value;
- what is inside of a string, such as escape sequences;
- the names that the grammar gives to nodes and fields;
- the tree of a file that MATLAB rejects;
- a second misreading in a statement that already has a known one. For the reasons about
  operators this holds for operators that share operands. For the other reasons it holds for
  the statement or the row;
- `.mlx`, `.mlapp` and `.p` files.

## Result for MATLAB R2026b Update 4 on Linux

This result and the next two are of the six older parsers, with
`--commits f03d0347ac 04fc94a9e3 057bdcc339 47e2453842 65fba6d 13186fd130`.

64,415 files. With both fixes:

| Does it parse? | Files |
| --- | --- |
| MATLAB and the parser accept it | 64,384 |
| MATLAB and the parser reject it | 31 |
| Only one of them rejects it | 0 |

So no file has a syntax that is deprecated or removed and that only one of the two still
accepts. `pcode` refuses 26 of the accepted files by a rule beyond the syntax.

1,927 of the accepted files have a tree without an error that is not what MATLAB reads.
A file can have more than one reason.

| Reason | Kind | Files | Places | Since |
| --- | --- | --- | --- | --- |
| `code-template` | code template | 30 | 30 | |
| `other-language` | not MATLAB | 1 | 1 | |
| `class-hides-built-in-class` | rule beyond the syntax | 17 | 17 | |
| `class-without-its-package` | rule beyond the syntax | 3 | 3 | |
| `class-name-is-not-file-name` | rule beyond the syntax | 3 | 3 | |
| `import-not-allowed` | rule beyond the syntax | 2 | 2 | |
| `other-class-rule` | rule beyond the syntax | 1 | 1 | |
| `and-or-before-comparison` | parser bug | 1,221 | 2,852 | 1.0.0 |
| `number-takes-the-point` | parser bug | 680 | 1,475 | 1.0.0 |
| `not-over-whole-argument` | parser bug | 151 | 252 | 1.0.0 |
| `sign-before-power` | parser bug | 57 | 127 | 1.0.0 |
| `transpose-before-power` | parser bug | 17 | 21 | 1.0.0 |
| `method-named-end` | parser bug | 10 | 10 | 1.2.3 |
| `brace-index-after-blank` | parser bug | 5 | 12 | 1.0.0 |
| `element-after-dotted-call` | parser bug | 3 | 5 | 1.3.0 |
| `name-on-line-after-catch` | parser bug | 3 | 3 | 1.2.3 |
| `comma-and-line-end-before-string` | parser bug | 1 | 6 | 1.0.0 |
| `member-after-continuation` | parser bug | 1 | 2 | 1.3.5 |
| `comment-after-catch-name` | parser bug | 1 | 2 | 1.2.3 |

Eight more parser bugs are not in this folder:

| Reason | Kind | Since |
| --- | --- | --- |
| `continued-assignment-with-crlf` | parser bug, gives an error | 1.0.0 |
| `parfor-option-is-an-expression` | parser bug, gives an error | 1.0.0 |
| `nul-starts-a-comment` | parser bug, gives an error | 1.0.0 |
| `blank-before-separator` | parser bug | 1.2.0, with a tab 1.3.6 |
| `separator-in-range-of-block` | parser bug | 1.0.0 |
| `not-at-start-of-element` | parser bug | 1.0.0 |
| `power-from-the-right` | parser bug | 1.0.0 |
| `form-feed-in-a-line` | parser bug | 1.0.0 |

Nearly all files here have LF. The first one came up in a test with a copy of the whole
folder in which all line ends were changed to CRLF: 205 files that parse with LF gave an
error, all with this cause. The other files had the same discrepancies as with LF.

For the reasons about operators, a place is an operator that got other operands. "Since" is
the first release that shows the bug on our example. `reasons.toml` explains each reason.
Every example was checked with MATLAB, and the command checks them again in each run.

| Trees of the parsers | Files that differ | Why |
| --- | --- | --- |
| 1.3.1 to 1.3.5 | 4,773 | |
| | 4,733 | an error is gone: a last line without a line end, or an empty `{}` validator |
| | 27 | files that MATLAB rejects too, the error covers another part |
| | 10 | comment lines with CRLF now are one comment, as with LF |
| | 2 | `1 + ~a:2:b` now is a range, as in MATLAB |
| | 1 | a step back: `member-after-continuation`, from the fix of #180 |
| 1.3.5 to 1.3.6 | 186 | the unnamed line end after the `end` of a nested function is no node any more |
| 1.3.6 to only the edit fix | 0 | |
| only the edit fix to only the block comment fix | 0 | |
| only the block comment fix to both | 0 | |

The fixes change no tree in this folder, also not in the copy with CRLF. So the folder shows
that they break nothing here. That they work is shown by their own tests.

**No real file has the case of the form feed.** The fix for block comments also ends a line
at a form feed and at a vertical tab, as MATLAB does. None of the 64,415 files here has one of
these characters, and none of the 23,590 files of the open source projects that we test
with. Only generated files, which we compared with MATLAB, and a corpus test cover it.

Trees after an edit that are not the one of a fresh parse:

| Edits | Number | 1.3.5 | 1.3.6 | Both fixes |
| --- | --- | --- | --- | --- |
| Before a block | 959 | 0 | 5 | 0 |
| Deletions | 64,283 | 8 | 8 | 8 |
| Insertions | 64,415 | 15 | 15 | 15 |

The 5 of 1.3.6 are the bug that the edit fix is for. Of the 23 others, 16 are one older bug
that changes only a range: after an edit, a `...` in a matrix can end at the line end and not
after the indentation of the next line. The other 7 are in code that the edit made invalid.

## Result for MATLAB R2026b Update 4 on Windows

172,626 files, with a copy of the MATLAB Runtime in `mcr`.

| Does it parse? | Files |
| --- | --- |
| MATLAB and the parser accept it | 99,689 |
| MATLAB and the parser reject it | 72,936 |
| Only the parser rejects it | 1 |

- 72,865 of the rejected files are the ones in `mcr` that begin with `V2MCC`
  (`matlab-runtime`). They hold no code. The other 272 `.m` files there are plain, and the
  parser agrees with MATLAB on them.
- The other 71 are 68 templates, 1 file in another language and 2 with broken code
  (`not-after-number`, `dollar-in-code`).
- The one that only the parser rejects ends with NUL bytes (`nul-starts-a-comment`).

| Reason | Files on Linux | Files on Windows |
| --- | --- | --- |
| `and-or-before-comparison` | 1,221 | 2,255 |
| `number-takes-the-point` | 680 | 1,252 |
| `not-over-whole-argument` | 151 | 213 |
| `sign-before-power` | 57 | 130 |
| `transpose-before-power` | 17 | 32 |
| `brace-index-after-blank` | 5 | 13 |
| `method-named-end` | 10 | 12 |
| `name-on-line-after-catch` | 3 | 6 |
| `element-after-dotted-call` | 3 | 3 |
| `comma-and-line-end-before-string` | 1 | 1 |
| `member-after-continuation` | 1 | 1 |
| `comment-after-catch-name` | 1 | 1 |
| `nul-starts-a-comment` | 0 | 1 |

The fixes change no tree here either. Of the 1,316 edits right before a `%{`, 1.3.6 gives 9
wrong trees and both fixes give none. From 1.3.5 to 1.3.6, three trees came nearer to MATLAB:
the name after `catch` with a tab after it (`tab-after-caught-name`).

The run left 15 files without a reason. `--show` found the causes on that computer, and
each was checked again on Linux with an example of our own. Two of them were gaps in this
tool and no bug of the parser: `mtree` has no node for the title of a section (`%% Title`) in
a cell, and `!command` is a statement. The rules changed after the run, so its
result file still had the counts of before.

## Result for 15 open source projects

22,799 `.m` files of Chebfun, EEGLAB, FieldTrip, matlab2tikz, MatNWB, MATPOWER, MTEX,
Psychtoolbox-3, regularizeNd, Spatial Math Toolbox, vhlab-toolbox-matlab, WEC-Sim and its
applications, Widgets Toolbox and YALMIP, with 1.3.6 and the MATLAB of the Linux result.

Of the 22,750 files that MATLAB's parsers accept, the parser gives an error for one
(`continued-assignment-with-crlf`). Each difference in the trees of these files has a reason:

| Reason | Places | Files |
| --- | --- | --- |
| `and-or-before-comparison` | 3,488 | 1,196 |
| `number-takes-the-point` | 1,858 | 796 |
| `sign-before-power` | 448 | 213 |
| `name-on-line-after-catch` | 105 | 96 |
| `not-over-whole-argument` | 140 | 70 |
| `transpose-before-power` | 61 | 30 |
| `comma-and-line-end-before-string` | 242 | 21 |
| `blank-before-separator` | 13 | 6 |
| `separator-in-range-of-block` | 6 | 5 |
| `brace-index-after-blank` | 2 | 1 |
| `not-at-start-of-element` | 1 | 1 |

`blank-before-separator`, `separator-in-range-of-block` and `not-at-start-of-element` came up
only here.
MATLAB's parsers reject 49 more files, for example code for Octave and files that are broken
on purpose. For these there is no reason in the table.
