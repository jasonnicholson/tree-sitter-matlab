# Task 1: compare the parser with MATLAB on other codebases

`scan_drive.py` finds all `.m` files below a folder or on a whole drive, and compares how
MATLAB and tree-sitter-matlab read each of them. It needs no agent.

It compares two parsers, each file with both: 1.3.6 (`057bdcc339`) and
`check/read-code-as-matlab-does`, which is `fix/read-code-as-matlab-does` with its generated
parser (see "The branches" in [README.md](README.md)). The second one is compared with
MATLAB, and the report also says how its trees differ from those of 1.3.6. `--commits` gives
other parsers, the oldest first; each needs its generated files, as for
`matlab_folder_check.py`. The examples for
new bugs are a task of their own, in [EXAMPLES.md](EXAMPLES.md), and can wait: all that they
need stays in the state folder.

## Run it on Windows

You need [uv](https://docs.astral.sh/uv/), git and MATLAB. Do not clone onto the drive to
scan:

```powershell
git clone --branch matlab-folder-check https://github.com/jasonnicholson/tree-sitter-matlab.git C:\scan\tool
```

First a trial with 2,000 files, taken at random. It also lists and hashes all files, which
the next run does not repeat. Change the paths:

```powershell
uv run --no-project C:\scan\tool\tools\matlab-folder-check\scan_drive.py D:\ --matlab "C:\Program Files\MATLAB\R2026b" --state C:\scan\state --temp C:\scan --known D:\sphinx_workspace --limit 2000
```

The same with the parsers written out, which is the default:

```powershell
uv run --no-project C:\scan\tool\tools\matlab-folder-check\scan_drive.py D:\ --matlab "C:\Program Files\MATLAB\R2026b" --state C:\scan\state --temp C:\scan --known D:\sphinx_workspace --limit 2000 --commits 057bdcc339 check/read-code-as-matlab-does
```

Then all of it, with the same command without `--limit 2000`. It prints how many minutes
are left. Stop it with Ctrl+C whenever you want: the same command goes on from the last
10,000 files that were saved.

- `--known FOLDER ...` leaves out these folders, and each file elsewhere with the same
  content as one in them. The release of `--matlab` is always left out in this way. So is
  each MATLAB that is found on the scanned drive. Name other releases on other drives here.
- `--skip FOLDER ...` does not enter these folders. Copies of their files elsewhere are still
  compared. You can add it later: the next run leaves the folders out of the numbers.
- `--processes 4` starts fewer MATLABs. The default is half of the processor threads, 8 at
  most. Each needs 1 to 2 GB of memory. All of it runs with a low priority.
- `--largest 5` also takes files up to 5 MB. The default is 2 MB.
- `--commits A B` compares other parsers. A state folder keeps the results of one set of
  parsers: for others, give a new `--state` folder. The command says so when they differ.

## What it does with the files

- It runs no file and changes none. MATLAB gets copies in the `--temp` folder, and they are
  removed. Only when the computer or the command is killed can a folder `scan-*` stay there:
  delete it then.
- It enters no symbolic link and no junction. It hashes each hard link, and parses each
  content once.
- A codebase is a Git repository with its submodules. Worktrees and clones of the same
  remote count once. Files outside of any repository are compared, but in no codebase.
- Files that MATLAB rejects are only counted.

## The results

| In the state folder | Content |
| --- | --- |
| `report.txt` | rounded numbers, reasons and kinds of differences. No name, path or code. Read it before you show it to anybody |
| `local/exact-numbers.txt` | the same with exact numbers |
| `local/not-explained.txt` | files and lines for each group of new differences |
| `local/links-outside.txt` | the folders outside of the scanned one that links lead to. They are not scanned |
| `local/shrunk/` | the smallest code for each group, made from two files of it |
| `scan.sqlite` | the paths, the hashes and the results |

**Only `report.txt` may leave the computer.** The other files name or quote the scanned code.
Keep the state folder until the examples are done.

In `report.txt`, `TREES OF 1.3.6 AND read-code-as-matlab-does` lists how the trees of the
two parsers differ, with the reason from `reasons.toml` or `NEW, UNEXPLAINED`. `new error`
and `farther from MATLAB` are steps back of the fixes. `local/not-explained.txt` lists their
files at the end, the smallest first.

After a new version of this tool: with new rules in `explain.py` or `reasons.toml`, start
with a new state folder, because files that were compared are not compared again. The same
after a new `check/read-code-as-matlab-does`.
