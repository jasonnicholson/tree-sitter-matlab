# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter==0.27.0", "ziglang==0.17.1"]
# ///
"""Compare tree-sitter-matlab with MATLAB on all .m files below a folder, or of a whole drive.

    uv run --no-project scan_drive.py D:\\ --matlab "C:\\Program Files\\MATLAB\\R2026b" --state <folder>

With --commits it compares several parsers, the oldest first, each with the next, and the
last one with MATLAB. The default is in reasons.toml: 1.3.6 and read-code-as-matlab-does.

It is for other codebases. All that names or places a file stays in the state folder. Only
report.txt in it is made to be shown to others: it has rounded numbers and names of reasons.
It runs no file, follows no link and parses each distinct content once. Start it again with
the same state folder to go on after a stop. See SCAN.md.
"""

import argparse
import collections
import concurrent.futures
import ctypes
import hashlib
import multiprocessing
import os
import pathlib
import re
import sqlite3
import stat
import sys
import tempfile
import time

import tomllib

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import explain  # noqa: E402
import facts  # noqa: E402
import show  # noqa: E402
import matlab_folder_check as check  # noqa: E402
import trees  # noqa: E402

NEVER = {"$recycle.bin", "system volume information", ".git"}
TABLES = """
create table if not exists paths(path text primary key, size, time, hash, codebase, run);
create table if not exists known(path text primary key, size, time, hash);
create table if not exists done(hash text primary key, state, verdict);
create table if not exists places(hash, reason, sign, line);
create table if not exists changes(hash, step, what, nodes);
create table if not exists meta(key text primary key, value);
create index if not exists of_hash on paths(hash);
"""
# All words of the facts that may appear in the report. A name from the code is never one.
WORDS = set(
    "function classdef properties methods events enumeration arguments if for parfor while switch "
    "try catch spmd case otherwise else elseif global persistent input output".split()
)


# ---- Find the files --------------------------------------------------------------------


def is_link(entry):
    """Say whether an entry is a symbolic link or, on Windows, a junction."""
    if entry.is_symlink():
        return True
    tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
    return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def same(path):
    """Give one form for a path, with or without the prefix for long paths."""
    return os.path.normcase(os.path.abspath(path)).removeprefix("\\\\?\\")


def leads_out(path, root):
    """Give the target of a link, when it is a folder or a .m file outside of the root."""
    target = os.path.realpath(path)
    top = same(root).rstrip(os.sep) + os.sep
    if (same(target) + os.sep).startswith(top):
        return None
    wanted = os.path.isdir(target) or (target.lower().endswith(".m") and os.path.isfile(target))
    return target if wanted else None


def walk(root, skip, counts, whole=False, outside=None):
    """Give (path, size, time) of each .m file, the folders with a .git, and the MATLABs.

    It does not enter a MATLAB, unless `whole` is set.
    """
    files, repositories, installs = [], [], []
    folders = [root]
    while folders:
        folder = folders.pop()
        try:
            with os.scandir(folder) as found:
                entries = list(found)
        except OSError:
            counts["folders that cannot be read"] += 1
            continue
        names = {x.name.lower() for x in entries}
        if not whole and "versioninfo.xml" in names and "bin" in names and "toolbox" in names:
            installs.append(folder)
            continue
        if ".git" in names:
            repositories.append(folder)
        for entry in entries:
            try:
                if is_link(entry):
                    counts["links that were not followed"] += 1
                    if outside is not None and (target := leads_out(entry.path, root)):
                        outside[same(target)] += 1
                elif entry.is_dir(follow_symlinks=False):
                    if entry.name.lower() not in NEVER and same(entry.path) not in skip:
                        folders.append(entry.path)
                elif entry.name.lower().endswith(".m"):
                    state = entry.stat(follow_symlinks=False)
                    files.append((entry.path, state.st_size, state.st_mtime_ns))
            except OSError:
                counts["entries that cannot be read"] += 1
    return files, repositories, installs


def text_of(path):
    try:
        return pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def codebases(repositories):
    """Give the codebase of each folder with a .git.

    A submodule belongs to the repository around it. Worktrees and clones of one remote are
    one codebase.
    """
    found = {}
    for folder in sorted(repositories, key=len):
        above = os.path.dirname(folder)
        while above not in found and above != os.path.dirname(above):
            above = os.path.dirname(above)
        git = os.path.join(folder, ".git")
        if os.path.isfile(git):
            git = text_of(git).partition("gitdir:")[2].strip().replace("/", os.sep)
            git = os.path.normpath(os.path.join(folder, git))
            module, tree = (git.rfind(f"{os.sep}{x}{os.sep}") for x in ("modules", "worktrees"))
            if module > tree and above in found:
                found[folder] = found[above]
                continue
            if tree >= 0:
                git = git[:tree]
        elif above in found:
            inside = os.path.relpath(folder, above).replace(os.sep, "/")
            modules = text_of(os.path.join(above, ".gitmodules"))
            if re.search(rf"(?m)^\s*path\s*=\s*{re.escape(inside)}\s*$", modules):
                found[folder] = found[above]
                continue
        remote = re.search(
            r'(?m)^\[remote "origin"\]\s*\n(?:(?!\[).*\n)*?\s*url\s*=\s*(.+?)\s*$',
            text_of(os.path.join(git, "config")),
        )
        name = re.sub(r"(\.git)?/*$", "", remote[1].lower()) if remote else same(git)
        found[folder] = name
    return found


def hash_of(path):
    try:
        with open(path, "rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return None


def hash_all(database, table, files, run):
    """Hash the files that are new or changed since the last run."""
    have = {x[0]: x[1:] for x in database.execute(f"select path, size, time, hash from {table}")}
    todo = [x for x in files if have.get(x[0], (0, 0, None))[:2] != x[1:] or not have[x[0]][2]]
    print(f"Hashing {len(todo)} of {len(files)} files", flush=True)
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        for at in range(0, len(todo), 20000):
            part = todo[at : at + 20000]
            rows = [(*x, y) for x, y in zip(part, pool.map(hash_of, [x[0] for x in part]))]
            rest = "null, null" if table == "paths" else ""
            marks = "?, ?, ?, ?" + (", " + rest if rest else "")
            database.executemany(f"insert or replace into {table} values ({marks})", rows)
            database.commit()
    if table == "paths":
        database.executemany(
            "update paths set run = ? where path = ?", [(run, x[0]) for x in files]
        )
        database.commit()


def group_of(sign):
    """Give a short name for a kind of difference. It is the same in each run."""
    return "g" + hashlib.sha256(sign.encode()).hexdigest()[:6]


# ---- Compare ---------------------------------------------------------------------------


def sign_of(fact):
    """Describe a fact without any text of the code."""
    kind = str(fact[1])
    safe = kind in WORDS or re.fullmatch(r"[^\w\s]{1,3}", kind)
    return f"{fact[0]} {kind}" if safe else fact[0]


def above_of(root, at):
    """Give the kinds of the nodes around the first error."""
    node = root
    kinds = []
    while node is not None and not node.is_error and not node.is_missing:
        kinds.append(node.type)
        node = next((x for x in node.children if x.has_error), None)
    return "error in " + (kinds[-1] if kinds else "the file")


def look_at(source, matlab, verdict, parser, beyond, tree=None):
    """Give the state of a file, and (reason, sign, line) for each difference."""
    root = (tree or parser.parse(source)).root_node
    refused = verdict != "ok" and not any(verdict.startswith(x) for x in beyond)
    if matlab is None or (root.has_error and refused):
        return "MATLAB rejects it", []
    if root.has_error:
        reason, at = explain.only_parser_rejects(source, root, parser)
        found = [(reason, "" if reason else above_of(root, at), at)]
        return "only the parser rejects it", found
    ours = facts.of_tree(source, root)
    found = []
    for reason, at in explain.explain(source, matlab, ours):
        sign = ""
        if reason is None:
            sides = [("MATLAB", matlab - ours), ("parser", ours - matlab)]
            signs = {f"only {who}: {sign_of(x)}" for who, some in sides for x in some if x[2] == at}
            sign = "; ".join(sorted(signs))
        found.append((reason, sign, at))
    return "read differently" if found else "the same", found


def compare_part(task):
    job, first, libraries, beyond = task
    parsers = [trees.parser_of(library) for library in libraries]
    result = []
    for number, source, matlab, verdict, _ in trees.read_part(job, first):
        changes = []
        try:
            parsed = [parser.parse(source) for parser in parsers]
            state, found = look_at(source, matlab, verdict, parsers[-1], beyond, parsed[-1])
            marks = [hashlib.md5(repr(trees.nodes_of(x)).encode()).digest() for x in parsed]
            changes = [
                (n, *trees.change(source, parsed[n : n + 2], matlab))
                for n in range(len(parsed) - 1)
                if marks[n] != marks[n + 1]
            ]
        except Exception as error:  # One odd file must not stop the scan.
            state, found = "not compared", [(None, "failed: " + type(error).__name__, 0)]
        lines = [(x, y, source.count(b"\n", 0, at) + 1) for x, y, at in found]
        result.append((number - 1, state, verdict, lines, changes))
    return result


def probe(matlab, temp):
    """Say whether MATLAB can parse a file that is known to work."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="scan-probe-", dir=temp))
    try:
        check.write_job("", [], [("probe", b"r = 1./x;\n")], work)
        check.run_matlab(matlab, work, 1, 1)
        return next(trees.read_part(work, 1))[2] is not None
    except Exception as error:
        print(error, flush=True)
        return False
    finally:
        check.remove(work)


def scan(paths, libraries, beyond, matlab, processes, pool, temp):
    """Compare a batch. When MATLAB fails on it, halve it until the file is found."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="scan-", dir=temp))
    try:
        job = work / "job"
        job.mkdir()
        # By the long path, and only the last part of the name goes to MATLAB.
        at = 0
        with open(job / "files.bin", "wb") as data, open(job / "index.txt", "w") as index:
            for path in paths:
                try:
                    content = pathlib.Path(path).read_bytes()
                except OSError:
                    content = b""
                data.write(content)
                index.write(f"{at}\t{len(content)}\n")
                at += len(content)
        names = "\n".join(os.path.basename(x) for x in paths)
        (job / "names.txt").write_text(names, encoding="utf-8", errors="replace", newline="\n")
        parts = check.run_matlab(matlab, job, len(paths), processes)
        tasks = [(job, first, libraries, beyond) for first in parts]
        return [x for part in pool.imap_unordered(compare_part, tasks) for x in part]
    except Exception:
        # Is it a file, or does MATLAB not work at all, for example without a licence?
        if not probe(matlab, temp):
            sys.exit("MATLAB does not work any more. Start the scan again later to go on.")
        if len(paths) == 1:
            return [(0, "not compared", "", [(None, "failed: the whole file", 0)], [])]
        print(f"A failure. Trying {len(paths)} files in two halves.", flush=True)
    finally:
        check.remove(work)
    half = len(paths) // 2
    rest = (libraries, beyond, matlab, processes, pool, temp)
    second = scan(paths[half:], *rest)
    return scan(paths[:half], *rest) + [(x[0] + half, *x[1:]) for x in second]


# ---- Report ----------------------------------------------------------------------------


def rounded(number):
    """Round so that no exact number of the scanned code is given."""
    if number < 10:
        return "under 10" if number else "0"
    step = 1000 if number >= 1000 else 100 if number >= 100 else 10
    return f"{(number + step // 2) // step * step:,}"


def write_reports(database, state, run, release, labels, explained, shown=20):
    """Write the report for others, and the lists that stay on this computer."""
    one = lambda text, *values: database.execute(text, values).fetchone()[0]  # noqa: E731
    seen = "(select distinct hash, codebase from paths where run = ?)"
    states = dict(
        database.execute(
            f"select state, count(distinct d.hash) from done d join {seen} using(hash) group by 1",
            [run],
        )
    )
    rows = database.execute(
        "select coalesce(reason, ''), sign, count(distinct p.hash), "
        "count(distinct nullif(s.codebase, '')), count(distinct p.rowid) "
        f"from places p join {seen} s using(hash) group by 1, 2 order by 3 desc, 1, 2",
        [run],
    ).fetchall()
    bases = one("select count(distinct nullif(codebase, '')) from paths where run = ?", run)
    distinct = one("select count(distinct hash) from paths where run = ?", run)
    total = one("select count(*) from paths where run = ?", run)
    known = [x for x in rows if x[0]]
    new = [x for x in rows if not x[0]]
    steps = database.execute(
        "select step, what, nodes, count(distinct c.hash), count(distinct nullif(s.codebase, '')) "
        f"from changes c join {seen} s using(hash) group by 1, 2, 3 order by 1, 4 desc, 2, 3",
        [run],
    ).fetchall()

    def why(step, what, nodes):
        one, two = labels[step : step + 2]
        found = explained.get((one, two, what, nodes)) or explained.get((one, two, what, "*"))
        return found or "NEW, UNEXPLAINED"

    def text(number):
        lines = [
            f"Comparison of tree-sitter-matlab {labels[-1]} with MATLAB's own parsers",
            "Parsers: " + ", ".join(labels),
            "",
            f"MATLAB: {release}",
            f"Codebases: {number(bases)}",
            f".m files: {number(total)}, with different content: {number(distinct)}",
            f"Compared: {number(sum(states.values()))}",
            *(f"  {number(count)}  {name}" for name, count in sorted(states.items())),
            "",
            "KNOWN REASONS  (files, codebases, places)",
            *(f"  {number(x[2])}  {number(x[3])}  {number(x[4])}  {x[0]}" for x in known),
            "",
            "NOT EXPLAINED YET  (group, files, codebases, places, what differs)",
            *(
                f"  {group_of(x[1])}  {number(x[2])}  {number(x[3])}  {number(x[4])}  {x[1]}"
                for x in new
            ),
        ]
        for step in range(len(labels) - 1):
            lines += [
                "",
                (
                    f"TREES OF {labels[step]} AND {labels[step + 1]}  (files, codebases, "
                    "change, changed nodes, reason)"
                ),
                *(
                    f"  {number(x[3])}  {number(x[4])}  {x[1]}  [{x[2]}]  {why(*x[:3])}"
                    for x in steps
                    if x[0] == step
                ),
            ]
        return "\n".join(lines) + "\n"

    (state / "report.txt").write_text(text(rounded), encoding="utf-8", newline="\n")
    local = state / "local"
    local.mkdir(exist_ok=True)
    (local / "exact-numbers.txt").write_text(text(str), encoding="utf-8", newline="\n")
    lists = ["# For each group of report.txt that is not explained: size, line and path."]
    for _, sign, files, _, _ in new:
        lists += ["", f"## {group_of(sign)}, {files} files: {sign}"]
        lists += [
            f"{size}\t{line}\t{path}"
            for size, line, path in database.execute(
                "select min(size), line, path from places join paths using(hash) "
                "where reason is null and sign = ? and run = ? group by hash order by 1 limit ?",
                [sign, run, shown],
            )
        ]
    lists += ["", "# Trees of two parsers: the changes without a reason, and steps back."]
    for step, what, nodes, files, _ in steps:
        back = what in ("new error", "farther from MATLAB")
        if why(step, what, nodes) != "NEW, UNEXPLAINED" and not back:
            continue
        lists += ["", f"## {labels[step]} to {labels[step + 1]}, {files} files: {what} [{nodes}]"]
        lists += [
            f"{size}\t{path}"
            for size, path in database.execute(
                "select min(size), min(path) from changes join paths using(hash) where step = ? "
                "and what = ? and nodes = ? and run = ? group by hash order by 1 limit ?",
                [step, what, nodes, run, shown],
            )
        ]
    (local / "not-explained.txt").write_text(
        "\n".join(lists) + "\n", encoding="utf-8", errors="replace", newline="\n"
    )


def shrink_some(task):
    """Write for each group the smallest code that still shows the difference."""
    groups, library, label, matlab, job, config, out, seconds = task
    job.mkdir()
    server = show.Matlab(matlab, HERE, job)
    try:
        look = show.Look(server, [trees.parser_of(library)], [label], config["reason"], set())
        for sign, paths in groups:
            text = [f"{group_of(sign)}: {sign}"]
            for path in paths:
                text += ["", f"FILE {path}"]
                try:
                    source = pathlib.Path(path).read_bytes()
                    name = os.path.basename(path)
                    text += show.show_file(look, name, source, False, seconds, places=2)
                except Exception as error:  # The next group can still work.
                    text.append(f"  This failed: {type(error).__name__}")
            path = out / f"{group_of(sign)}.txt"
            path.write_text("\n".join(text) + "\n", "utf-8", errors="replace", newline="\n")
            print(f"  Shrunk: {group_of(sign)}", flush=True)
    finally:
        server.close()


def shrink(database, state, run, library, label, config, matlab, arguments, processes, work):
    """Shrink two files of each group that has no text yet, the largest group first."""
    out = state / "local" / "shrunk"
    out.mkdir(exist_ok=True)
    groups = []
    for (sign,) in database.execute(
        "select sign from places join paths using(hash) where reason is null and run = ? "
        "and sign not like 'failed%' group by sign order by count(distinct hash) desc",
        [run],
    ).fetchall():
        if not (out / f"{group_of(sign)}.txt").exists():
            paths = database.execute(
                "select path from places join paths using(hash) where reason is null "
                "and sign = ? and run = ? group by hash order by min(size) limit 2",
                [sign, run],
            )
            groups.append((sign, [x[0] for x in paths]))
    if not groups:
        return
    print(f"Shrinking the code of {len(groups)} groups", flush=True)
    count = min(4, processes, len(groups))
    seconds = arguments.seconds
    tasks = [
        (groups[n::count], library, label, matlab, work / f"shrink{n}", config, out, seconds)
        for n in range(count)
    ]
    with multiprocessing.get_context("spawn").Pool(count) as pool:
        pool.map(shrink_some, tasks)
        pool.close()
        pool.join()


# ---- The command -----------------------------------------------------------------------


def be_nice():
    """Leave the computer usable. The processes of MATLAB inherit this."""
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)
    else:
        os.nice(10)


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("folder", help="the drive or the folder to scan")
    options.add_argument("--matlab", required=True, help="the folder of a MATLAB release")
    options.add_argument("--state", required=True, type=pathlib.Path, help="where all results go")
    options.add_argument(
        "--known", nargs="*", default=[], metavar="FOLDER",
        help="leave out this folder, and each file with the same content as one in it",
    )  # fmt: skip
    options.add_argument(
        "--skip", nargs="*", default=[], metavar="FOLDER",
        help="do not enter this folder. Copies of its files elsewhere are still compared",
    )  # fmt: skip
    options.add_argument("--limit", type=int, help="stop after so many files, for a trial")
    options.add_argument("--batch", type=int, default=10000, help="files between two saves")
    options.add_argument("--largest", type=float, default=2, help="leave out files over so many MB")
    options.add_argument("--processes", type=int, help="how many MATLABs run at the same time")
    options.add_argument("--temp", help="where the temporary copies go")
    options.add_argument("--no-shrink", action="store_true", help="do not shrink the code found")
    options.add_argument("--seconds", type=int, default=60, help="the longest time to shrink one")
    options.add_argument("--report", action="store_true", help="only write the reports again")
    options.add_argument(
        "--commits", nargs="+",
        help="parsers to compare, the oldest first. The last one is compared with MATLAB. "
        "The default is in reasons.toml",
    )  # fmt: skip
    arguments = options.parse_args()
    sys.stdout.reconfigure(errors="replace")

    folder = pathlib.Path(arguments.matlab).resolve()
    matlab = folder / "bin" / ("matlab.exe" if os.name == "nt" else "matlab")
    if not matlab.exists():
        sys.exit("--matlab is not the folder of a MATLAB release: it has no bin/matlab.")
    state = arguments.state.resolve()
    state.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(state / "scan.sqlite")
    database.executescript(TABLES)
    release = check.release_of(folder)[1]
    config = tomllib.loads((HERE / "reasons.toml").read_text(encoding="utf-8"))
    explained = {
        (x["from"], x["to"], x["change"], x.get("nodes", "")): x["id"] for x in config["change"]
    }
    prepared = check.prepare(arguments.commits or check.default_commits(config))
    labels = check.labels_of(config, prepared)
    # The results of the parsers stay in the state folder. Other parsers need another one.
    parsers = " ".join(x[1] for x in prepared)
    had = database.execute("select value from meta where key = 'parsers'").fetchone()
    if had is None and database.execute("select count(*) from done").fetchone()[0]:
        had = (check.resolve(check.git_command(), "057bdcc339"),)  # A state of the old tool.
    if had is not None and had[0] != parsers:
        sys.exit(
            "This state folder holds the results of other parsers. Give a new --state folder, "
            "or the --commits of that run."
        )
    database.execute("insert or replace into meta values ('parsers', ?)", [parsers])
    database.commit()
    if arguments.report:
        run = database.execute("select max(run) from paths").fetchone()[0]
        return write_reports(database, state, run, release, labels, explained)

    for path in (*arguments.known, *arguments.skip):
        if not os.path.isdir(check.long_path(path)):
            sys.exit(f"There is no folder {path}")
    be_nice()
    run = time.time_ns()
    counts = collections.Counter()
    known = [check.long_path(x) for x in (*arguments.known, folder)]
    print("Listing the files", flush=True)
    root = check.long_path(arguments.folder)
    outside = collections.Counter()
    skip = {same(x) for x in (*known, *arguments.skip, state)}
    files, repositories, installs = walk(root, skip, counts, outside=outside)
    print(f"{len(files)} .m files, {len(repositories)} folders with a .git", flush=True)
    for name, count in counts.items():
        print(f"  {count} {name}")
    print(f"  {sum(outside.values())} of them lead out of here, to {len(outside)} places")
    (state / "local").mkdir(exist_ok=True)
    (state / "local" / "links-outside.txt").write_text(
        "".join(f"{count}\t{path}\n" for path, count in outside.most_common()),
        encoding="utf-8", errors="replace", newline="\n",
    )  # fmt: skip
    of_known = []
    for path in {same(x): x for x in (*known, *installs)}.values():
        of_known += walk(path, set(), collections.Counter(), whole=True)[0]
    database.execute("create temp table now(path text primary key)")
    database.executemany("insert or ignore into now values (?)", [(x[0],) for x in of_known])
    database.execute("delete from known where path not in (select path from now)")
    hash_all(database, "known", of_known, run)
    hash_all(database, "paths", files, run)
    base_of = codebases(repositories)

    def base(path):
        while path not in base_of:
            above = os.path.dirname(path)
            if above == path:
                return ""
            path = above
        return base_of[path]

    folders = {os.path.dirname(x[0]) for x in files}
    bases = {x: base(x) for x in folders}
    database.executemany(
        "update paths set codebase = ? where path = ?",
        [(bases[os.path.dirname(x[0])], x[0]) for x in files],
    )
    # Outside of the run from here on: what is known, empty or too large.
    database.execute("update paths set run = 0 where hash in (select hash from known)")
    most = int(arguments.largest * 1e6)
    large = database.execute(
        "select count(distinct hash) from paths where run = ? and size > ?", [run, most]
    ).fetchone()[0]
    database.commit()
    # In the order of the hashes, a part of the files is a random sample.
    todo = database.execute(
        "select hash, min(path) from paths where run = ? and size <= ? and hash is not null "
        "and hash not in (select hash from done) group by hash order by hash",
        [run, most],
    ).fetchall()[: arguments.limit]
    print(f"{len(todo)} files to compare, {large} are too large", flush=True)

    beyond = tuple(x["verdict"] for x in config["reason"] if "verdict" in x)
    processes = arguments.processes or max(1, min(8, (os.cpu_count() or 2) // 2))
    work = pathlib.Path(tempfile.mkdtemp(prefix="scan-parser-", dir=arguments.temp))
    begin = time.time()
    try:
        if not probe(str(matlab), arguments.temp):
            sys.exit("MATLAB does not work, see above.")
        libraries = [check.build(x, work) for x in prepared]
        rest = (libraries, beyond, str(matlab), processes)
        for at in range(0, len(todo), arguments.batch):
            batch = todo[at : at + arguments.batch]
            # A new pool for each batch, so that none holds a parser at the end.
            with multiprocessing.get_context("spawn").Pool(processes) as pool:
                found = scan([x[1] for x in batch], *rest, pool, arguments.temp)
                pool.close()
                pool.join()
            for number, state_of, verdict, places, changes in found:
                key, path = batch[number]
                if hash_of(path) != key:
                    continue  # It changed or went away meanwhile. The next run takes it.
                database.execute(
                    "insert or replace into done values (?, ?, ?)", [key, state_of, verdict]
                )
                database.executemany(
                    "insert into places values (?, ?, ?, ?)", [(key, *x) for x in places]
                )
                database.execute("delete from changes where hash = ?", [key])
                database.executemany(
                    "insert into changes values (?, ?, ?, ?)", [(key, *x) for x in changes]
                )
            database.commit()
            write_reports(database, state, run, release, labels, explained)
            done = at + len(batch)
            left = (time.time() - begin) / done * (len(todo) - done) / 60
            print(f"Saved {done} of {len(todo)} files, about {left:.0f} minutes left", flush=True)
        write_reports(database, state, run, release, labels, explained)
        if not arguments.no_shrink:
            shrink(
                database, state, run, libraries[-1], labels[-1], config, str(matlab), arguments,
                processes, work,
            )  # fmt: skip
    finally:
        check.remove(work)
    print(f"Read {state / 'report.txt'}. The folder 'local' beside it stays on this computer.")


if __name__ == "__main__":
    main()
