# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter==0.27.0", "ziglang==0.17.1"]
# ///
"""Check examples that were written for differences found in other codebases.

    uv run --no-project check_examples.py <folder with bug1.m, bug2.m, ...> --matlab <MATLAB folder> ...

Each must show a difference that has no reason yet, and hold only words from a fixed list.
The parser is the last one of --commits, as in scan_drive.py. The default is in reasons.toml.
"""

import argparse
import multiprocessing
import os
import pathlib
import re
import sys
import tempfile

import tomllib

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import matlab_folder_check as check  # noqa: E402
import scan_drive  # noqa: E402

# The language, and the names that an example may use. Do not add a name from the scanned code.
ALLOWED = set(
    """
break case catch classdef continue else elseif end for function global if otherwise parfor
persistent return spmd switch try while arguments enumeration events methods properties import
Input Output Repeating Access GetAccess SetAccess Constant Static Hidden Dependent Abstract
Sealed Transient Observable SetObservable GetObservable AbortSet NonCopyable public private
protected immutable handle true false varargin varargout nargin nargout ans pi inf nan eps get
set disp zeros ones numel size double single char string cell struct logical int8 uint8 int32
hold on off close all clear format long
foo bar baz note text value name obj self example comment block
""".split()
)
MOST_LINES = 20


def not_allowed(text):
    """Give the words and the numbers that an example must not have."""
    words = re.findall(r"[^\W\d]\w*", text)
    # A letter alone or with a digit, and the name of the file, are free.
    bad = [x for x in words if x not in ALLOWED and not re.fullmatch(r"[A-Za-z]\d?|bug\d+", x)]
    return sorted(set(bad + re.findall(r"\d{3,}", text)))


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("folder", type=pathlib.Path)
    options.add_argument("--matlab", nargs="+", required=True, help="folders of MATLAB releases")
    options.add_argument("--temp", help="where the temporary copies go")
    options.add_argument(
        "--commits", nargs="+", help="parsers, the oldest first, as for scan_drive.py"
    )
    arguments = options.parse_args()
    files = sorted(arguments.folder.resolve().glob("*.m"))
    if not files:
        sys.exit("There are no .m files in this folder.")
    config = tomllib.loads((HERE / "reasons.toml").read_text(encoding="utf-8"))
    prepared = check.prepare(arguments.commits or check.default_commits(config))
    labels = check.labels_of(config, prepared)
    beyond = tuple(x["verdict"] for x in config["reason"] if "verdict" in x)
    problems = {x.name: [] for x in files}
    results = {x.name: [] for x in files}
    for file in files:
        text = file.read_text(encoding="utf-8", errors="replace")
        if not re.fullmatch(r"bug\d+\.m", file.name):
            problems[file.name].append("its name is not like bug1.m")
        if bad := not_allowed(text):
            problems[file.name].append("not allowed: " + ", ".join(bad))
        if len(text.splitlines()) > MOST_LINES:
            problems[file.name].append(f"more than {MOST_LINES} lines")
    work = pathlib.Path(tempfile.mkdtemp(prefix="examples-", dir=arguments.temp))
    try:
        libraries = [check.build(x, work) for x in prepared]
        for folder in map(pathlib.Path, arguments.matlab):
            matlab = str(folder / "bin" / ("matlab.exe" if os.name == "nt" else "matlab"))
            release = check.release_of(folder)[1]
            with multiprocessing.get_context("spawn").Pool(1) as pool:
                paths = [str(x) for x in files]
                found = scan_drive.scan(paths, libraries, beyond, matlab, 1, pool, arguments.temp)
                pool.close()
                pool.join()
            for number, state, _, places, changes in found:
                name = files[number].name
                new = sorted({f"{scan_drive.group_of(x[1])} ({x[1]})" for x in places if not x[0]})
                known = sorted({x[0] for x in places if x[0]})
                results[name].append(f"{release}, {labels[-1]}: {state}. " + "; ".join(new + known))
                results[name] += [
                    f"  tree of {labels[step]} to {labels[step + 1]}: {what} [{nodes}]"
                    for step, what, nodes in changes
                ]
                if not new:
                    problems[name].append(f"no new difference with {release}")
    finally:
        check.remove(work)
    for name in results:
        print(f"{name}: {'NOT GOOD' if problems[name] else 'good'}")
        for line in (*problems[name], *results[name]):
            print(f"  {line}")
    sys.exit(any(problems.values()))


if __name__ == "__main__":
    main()
