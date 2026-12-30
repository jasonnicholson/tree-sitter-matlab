# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter==0.27.0", "ziglang==0.17.1"]
# ///
"""Compare tree-sitter-matlab with MATLAB's own parsers on all .m files of a MATLAB folder.

    uv run --no-project matlab_folder_check.py <MATLAB folder>

It writes one text file with the result and nothing into the MATLAB folder. No file of
that folder is run. The result holds paths relative to the MATLAB folder, line numbers
and names of reasons, but no source code. See README.md.
"""

import argparse
import collections
import concurrent.futures
import hashlib
import multiprocessing
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree

import tomllib

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import edits  # noqa: E402
import explain  # noqa: E402
import facts  # noqa: E402
import show  # noqa: E402
import trees  # noqa: E402

VERSION_MARK = "# version: "


def long_path(folder):
    """Give a form of the path that has no limit of 260 characters on Windows."""
    path = os.path.abspath(folder)
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def listing(root):
    """Give path relative to the root with /, size and time of all .m files."""
    found = {}
    for folder, _, names in os.walk(root):
        for name in names:
            if name.lower().endswith(".m"):
                path = os.path.join(folder, name)
                state = os.stat(path)
                relative = os.path.relpath(path, root).replace(os.sep, "/")
                found[relative] = (state.st_size, state.st_mtime_ns)
    return found


# ---- Build the parsers -----------------------------------------------------------------


def git_command():
    """Give the start of a git command for the clone that holds this tool."""
    top = subprocess.run(
        ["git", "-C", str(HERE), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if top.returncode:
        sys.exit("This tool must be in a clone of the fork, made with git clone.")
    return ["git", "-C", top.stdout.strip()]


def git_out(git, *arguments):
    done = subprocess.run([*git, *arguments], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def resolve(git, commit):
    """Give the full hash of a commit, a tag or a branch, also of a branch only a remote has."""
    remotes = (git_out(git, "remote") or "").split()
    for name in (commit, *(f"{x}/{commit}" for x in remotes)):
        found = git_out(git, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        if found:
            return found
    return None


def stale_because(git, commit):
    """Say why src/parser.c of a commit is not made from its grammar.js, or give None.

    Git does not say whether a file is generated. But when grammar.js changed after the last
    change of src/parser.c, the parser.c belongs to an older grammar.
    """
    files = git_out(git, "ls-tree", "-r", "--name-only", commit, "--", "src", "grammar.js") or ""
    if "src/parser.c" not in files.split("\n"):
        return "it has no src/parser.c"
    if "grammar.js" not in files.split("\n"):
        return None
    grammar = git_out(git, "log", "-1", "--format=%H", commit, "--", "grammar.js")
    parser = git_out(git, "log", "-1", "--format=%H", commit, "--", "src/parser.c")
    if not parser:
        return "its src/parser.c has no history in this clone"
    if not grammar:
        return None
    later = subprocess.run([*git, "merge-base", "--is-ancestor", grammar, parser], check=False)
    if later.returncode:
        return (
            f"its grammar.js changed in {grammar[:10]}, after the last src/parser.c, which "
            f"is of {parser[:10]}"
        )
    return None


def cli():
    """Give the tree-sitter command, when there is one."""
    return os.environ.get("TREE_SITTER_CLI") or shutil.which("tree-sitter")


def prepare(commits):
    """Check all commits before the work starts. Give (commit, hash, generate) for each.

    A commit whose src/parser.c does not belong to its grammar.js would give another parser
    than its own, without any error. So such a commit needs the tree-sitter CLI, or it stops
    the run.
    """
    git = git_command()
    if git_out(git, "rev-parse", "--is-shallow-repository") == "true":
        sys.exit("This clone is shallow. Get the full history first: git fetch --unshallow")
    found = []
    for commit in commits:
        full = resolve(git, commit)
        if not full:
            sys.exit(
                f"{commit} is not in this clone. Get all branches with: git fetch --all\n"
                "Then give the commit, or a branch such as check/read-code-as-matlab-does."
            )
        why = stale_because(git, full)
        if why and not cli():
            sys.exit(
                f"The parser of {commit} cannot be built from the commit: {why}. A build from "
                "it would give another parser than the one of this commit.\n"
                "Give a commit with the generated files instead, such as "
                "check/read-code-as-matlab-does for fix/read-code-as-matlab-does. Or put the "
                "tree-sitter CLI on the PATH, or into TREE_SITTER_CLI. It needs Node.js."
            )
        if why:
            print(f"{commit}: {why}. Generating its parser with {cli()}", flush=True)
        found.append((commit, full, bool(why)))
    return found


def labels_of(config, prepared):
    """Give the name of each parser: from reasons.toml when it is there, else as given."""
    git = git_command()
    names = {}
    for parser in config["parser"]:
        full = resolve(git, parser["commit"])
        if full:
            names.setdefault(full, parser["name"])
    return [names.get(full, given) for given, full, _ in prepared]


def build(prepared, work):
    """Build the parser of a commit with the C compiler of the ziglang package."""
    commit, full, generate = prepared
    folder = work / full[:12]
    git = git_command()
    names = git_out(git, "ls-tree", "-r", "--name-only", full, "--", "src", "grammar.js")
    wanted = [x for x in names.split("\n") if x.endswith((".c", ".h"))]
    if generate:
        wanted += [x for x in ("grammar.js", "tree-sitter.json") if x in names.split("\n")]
    for name in wanted:
        # The bytes as git has them, also where git changes line ends in a checkout.
        blob = subprocess.run([*git, "show", f"{full}:{name}"], capture_output=True, check=True)
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(blob.stdout)
    if generate:
        done = subprocess.run(
            [cli(), "generate"], cwd=folder, capture_output=True, text=True, errors="replace",
            check=False,
        )  # fmt: skip
        if done.returncode:
            sys.exit(
                f"The tree-sitter CLI could not generate the parser of {commit}:\n"
                f"{done.stdout}{done.stderr}"
            )
    library = folder / ("parser.dll" if os.name == "nt" else "parser.so")
    command = [
        sys.executable, "-m", "ziglang", "cc", "-shared", "-O2", "-fPIC", "-std=c11",
        "-fno-sanitize=undefined", "-I", "src", "-o", library.name, "src/parser.c", "src/scanner.c",
    ]  # fmt: skip
    if os.name == "nt":
        machine = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
        command += ["-target", f"{machine}-windows-gnu"]
        command.remove("-fPIC")
    cache = {"ZIG_GLOBAL_CACHE_DIR": str(work / "zig"), "ZIG_LOCAL_CACHE_DIR": str(work / "zig")}
    done = subprocess.run(
        command, cwd=folder, env={**os.environ, **cache}, capture_output=True, text=True
    )
    if done.returncode:
        sys.exit(f"The parser of {commit} does not compile:\n{done.stderr}")
    return str(library)


def default_commits(config):
    """Give the parsers that a run compares when --commits is not given."""
    marked = [x["commit"] for x in config["parser"] if x.get("default")]
    return marked or [x["commit"] for x in config["parser"]]


# ---- MATLAB ----------------------------------------------------------------------------


def write_job(root, names, examples, job):
    """Put the bytes of all files, and of the examples, into one file."""
    at = 0
    unreadable = []
    with open(job / "files.bin", "wb") as data, open(job / "index.txt", "w", newline="\n") as index:
        for name in names:
            try:
                content = pathlib.Path(root, *name.split("/")).read_bytes()
            except OSError:
                content = b""
                unreadable.append(name)
            data.write(content)
            index.write(f"{at}\t{len(content)}\n")
            at += len(content)
        for _, code in examples:
            data.write(code)
            index.write(f"{at}\t{len(code)}\n")
            at += len(code)
    base = [name.rsplit("/", 1)[-1] for name in names] + ["example.m"] * len(examples)
    (job / "names.txt").write_text(
        "\n".join(base), encoding="utf-8", errors="replace", newline="\n"
    )
    return unreadable


def run_matlab(matlab, job, count, processes):
    """Let MATLAB parse all files, in several processes, and give the parts."""
    parts = min(count, processes * 3)
    ranges = [(1 + count * n // parts, count * (n + 1) // parts) for n in range(parts)]
    empty = job / "empty"
    empty.mkdir()
    # By the environment, so that no character of a path needs an escape.
    environment = {**os.environ, "FOLDER_CHECK_TOOL": str(HERE), "FOLDER_CHECK_JOB": str(job)}

    def one(limits):
        first, last = limits
        call = (
            "addpath(getenv('FOLDER_CHECK_TOOL')); "
            f"dump_trees(getenv('FOLDER_CHECK_JOB'), {first}, {last})"
        )
        done = subprocess.run(
            [matlab, "-batch", call], cwd=empty, env=environment, capture_output=True, text=True,
            errors="replace",
        )  # fmt: skip
        marker = job / f"part{first}.done"
        # Should the starter of MATLAB come back early, wait for the work itself.
        waited = 0
        while not marker.exists() and done.returncode == 0 and waited < 3600:
            time.sleep(1)
            waited += 1
        if not marker.exists():
            return f"MATLAB failed on files {first} to {last}:\n{done.stdout}\n{done.stderr}"
        print(f"  MATLAB: files {first} to {last} done", flush=True)
        return None

    with concurrent.futures.ThreadPoolExecutor(processes) as pool:
        failures = [x for x in pool.map(one, ranges) if x]
    if failures:
        raise RuntimeError(failures[0])
    return [first for first, _ in ranges]


# ---- Compare ---------------------------------------------------------------------------


def places_of(source, matlab, verdict, tree, parser):
    """Give (reason, line) for each place where the tree of a parser and MATLAB differ."""
    root = tree.root_node
    if matlab is not None and not root.has_error:
        return [
            (cause, source.count(b"\n", 0, at) + 1)
            for cause, at in explain.explain(source, matlab, facts.of_tree(source, root))
        ]
    if matlab is not None:
        cause, at = explain.only_parser_rejects(source, root, parser)
        return [(cause, source.count(b"\n", 0, at) + 1)]
    if root.has_error:
        line = int((verdict.split(" ") + ["0"])[1])
        return [(explain.rejected(source, line), line)]
    return []


def compare_part(task):
    """Compare all files of one part."""
    job, first, libraries, edited, names = task
    parsers = [trees.parser_of(library) for library in libraries]
    found = []
    for number, source, matlab, verdict, _ in trees.read_part(job, first):
        parsed = [parser.parse(source) for parser in parsers]
        root = parsed[-1].root_node
        places = places_of(source, matlab, verdict, parsed[-1], parsers[-1])
        # For an example, also what the first parser gives: is its bug fixed in the last one?
        before = set()
        if number > len(names) and len(parsers) > 1:
            before = {x[0] for x in places_of(source, matlab, verdict, parsed[0], parsers[0])}
        marks = [hashlib.md5(repr(trees.nodes_of(tree)).encode()).digest() for tree in parsed]
        changes = [
            (n, *trees.change(source, parsed[n : n + 2], matlab))
            for n in range(len(parsed) - 1)
            if marks[n] != marks[n + 1]
        ]
        done = edits.edits_of(source, names[number - 1]) if number <= len(names) else []
        stale = [
            (n, *x)
            for n in edited
            for x in edits.differences(parsers[n], parsed[n], source, done, trees.nodes_of)
        ]
        found.append(
            (
                number - 1,
                matlab is None,
                root.has_error,
                verdict,
                places,
                changes,
                b"\r\n" in source,
                collections.Counter(x[0] for x in done),
                stale,
                before,
            )
        )
    return found


# ---- Report ----------------------------------------------------------------------------


def release_of(folder):
    """Give version, release and update of the MATLAB folder."""
    try:
        info = xml.etree.ElementTree.parse(folder / "VersionInfo.xml").getroot()
    except (OSError, xml.etree.ElementTree.ParseError):
        return "unknown", "unknown"
    text = {item.tag: (item.text or "").strip() for item in info}
    release = text.get("release", "unknown")
    return release, " ".join(
        x for x in (release, text.get("description"), text.get("version")) if x
    )


def lines_text(lines, most=20):
    lines = sorted(set(lines))
    more = f" and {len(lines) - most} more" if len(lines) > most else ""
    return ",".join(map(str, lines[:most])) + more


def known_files():
    """Read which file had which reason in the folders that were explained before."""
    found = {}
    versions = []
    tables = {x: x.read_text(encoding="utf-8") for x in sorted(HERE.glob("known-*.tsv"))}
    # The files are not the same on each system, so the table of this one.
    own = [x for x, text in tables.items() if f"# system: {platform.system()}\n" in text]
    for table in own or tables:
        for line in tables[table].splitlines():
            if line.startswith(VERSION_MARK):
                versions.append(line.removeprefix(VERSION_MARK))
            elif line and not line.startswith("#"):
                path, reason = line.split("\t")[:2]
                found.setdefault(path, set()).add(reason)
    return found, versions


def edit_report(files, names, parsers):
    """Say how often the tree after an edit is not the one of a fresh parse."""
    tried = collections.Counter()
    stale = collections.defaultdict(list)
    for number, *_, done, found, _ in files:
        tried += done
        for parser, kind, what in found:
            stale[parser, kind, what].append(names[number])
    text = [
        "",
        "IS THE TREE AFTER AN EDIT THE ONE OF A FRESH PARSE?",
        "  (edits, other nodes, only another range of a node, code with a syntax error, edit)",
    ]
    for parser, label in parsers:
        text.append(f"  {label}")
        for kind, count in sorted(tried.items()):
            node, only, error = (len(stale[parser, kind, x]) for x in ("node", "range", "error"))
            text.append(f"    {count:7} {node:6} {only:6} {error:6}  {kind}")
    last = parsers[-1][0]
    for (parser, kind, what), paths in sorted(stale.items()):
        if parser == last and what != "error":
            text += [f"    {what}\t{kind}\t{path}" for path in paths[:200]]
    return text


def remove(work):
    """Delete the temporary folder. It holds copies of the files of MATLAB."""
    for _ in range(10):
        shutil.rmtree(long_path(work), ignore_errors=True)
        if not work.exists():
            return
        time.sleep(1)
    print(f"Delete this folder yourself, it holds copies of MATLAB files: {work}")


def show_one(task):
    """Show the files in a process of its own, so that no parser is in use at the end."""
    root, names, wanted, libraries, labels, matlab, job, config, everything, seconds = task
    sys.stdout.reconfigure(errors="replace")
    explained = {(x["from"], x["to"], x["change"], x.get("nodes", "")) for x in config["change"]}
    parsers = [trees.parser_of(library) for library in libraries]
    server = show.Matlab(matlab, HERE, job)
    try:
        look = show.Look(server, parsers, labels, config["reason"], explained)
        show.show(root, names, wanted, look, everything, seconds)
    finally:
        server.close()


def show_files(arguments, config, prepared, labels, folder, matlab):
    """Do the work of --show."""
    wanted = []
    for path in arguments.show:
        if path.startswith("@"):
            lines = pathlib.Path(path[1:]).read_text(encoding="utf-8").splitlines()
            wanted += [x.strip() for x in lines if x.strip() and not x.startswith("#")]
        elif pathlib.Path(path).is_dir() and not path.endswith("/"):
            # The shell of Windows does not expand *.m.
            wanted += sorted(str(x) for x in pathlib.Path(path).glob("*.m"))
        else:
            wanted.append(path)
    root = long_path(folder)
    print("Listing the files", flush=True)
    names = sorted(listing(root))
    work = pathlib.Path(tempfile.mkdtemp(prefix="folder-check-", dir=arguments.temp))
    try:
        print(f"Building {len(prepared)} parsers", flush=True)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            libraries = list(pool.map(lambda commit: build(commit, work), prepared))
        job = work / "job"
        job.mkdir()
        task = (
            root, names, wanted, libraries, labels, str(matlab),
            job, config, arguments.all, arguments.seconds,
        )  # fmt: skip
        with multiprocessing.get_context("spawn").Pool(1) as pool:
            pool.map(show_one, [task])
            pool.close()
            pool.join()
    finally:
        remove(work)


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("folder", type=pathlib.Path, help="the folder of a MATLAB release")
    options.add_argument("--below", default="", help="check only this part, such as toolbox/matlab")
    options.add_argument("--out", type=pathlib.Path, help="the result file")
    options.add_argument("--temp", help="where the temporary folder goes, needs about 5 GB")
    options.add_argument("--processes", type=int, help="how many MATLABs run at the same time")
    options.add_argument("--commits", nargs="+", help="parsers to compare, the oldest first")
    options.add_argument("--no-edits", action="store_true", help="leave out the test of edits")
    options.add_argument("--write-known", type=pathlib.Path, help="also write a known-*.tsv")
    options.add_argument(
        "--show", nargs="+", metavar="PATH",
        help="only show why these files differ, on the screen. A path in the MATLAB folder, a "
        "file or a folder of your own, a folder there with / at the end, or @FILE with one path "
        "on each line",
    )  # fmt: skip
    options.add_argument("--all", action="store_true", help="with --show: also known reasons")
    options.add_argument(
        "--seconds", type=int, default=180, help="with --show: the longest time for one place"
    )
    arguments = options.parse_args()

    config = tomllib.loads((HERE / "reasons.toml").read_text(encoding="utf-8"))
    prepared = prepare(arguments.commits or default_commits(config))
    labels = labels_of(config, prepared)
    reasons = {x["id"]: x for x in config["reason"]}
    git = git_command()
    skip = {resolve(git, x["commit"]) for x in config["parser"] if not x.get("edits", True)}
    edited = [n for n, x in enumerate(prepared) if x[1] not in skip and not arguments.no_edits]
    folder = arguments.folder.resolve()
    matlab = folder / "bin" / ("matlab.exe" if os.name == "nt" else "matlab")
    if not matlab.exists():
        sys.exit("This is not the folder of a MATLAB release: it has no bin/matlab.")
    release, version = release_of(folder)
    system = f"{platform.system()} {platform.machine()}"
    part = "-part" if arguments.below else ""
    out = arguments.out or HERE / "results" / f"{release}-{platform.system().lower()}{part}.txt"
    out = out.resolve()
    processes = arguments.processes or max(1, min(8, (os.cpu_count() or 2) // 2))
    for path in (out, arguments.write_known, arguments.temp or tempfile.gettempdir()):
        if path and pathlib.Path(path).resolve().is_relative_to(folder):
            sys.exit("Nothing is written into the MATLAB folder. Choose another place.")

    if arguments.show:
        sys.stdout.reconfigure(errors="replace")
        return show_files(arguments, config, prepared, labels, folder, matlab)

    out.parent.mkdir(parents=True, exist_ok=True)
    # A name can have a character that the console cannot show.
    sys.stdout.reconfigure(errors="replace")
    begin = time.time()
    root = long_path(folder)
    print("Listing the files", flush=True)
    before = listing(root)
    names = sorted(x for x in before if x.startswith(arguments.below))
    if not names:
        sys.exit("There are no .m files to check.")
    examples = [(x["id"], x["example"].encode()) for x in config["reason"] if "example" in x]
    work = pathlib.Path(tempfile.mkdtemp(prefix="folder-check-", dir=arguments.temp))
    try:
        print(f"Building {len(prepared)} parsers", flush=True)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            libraries = list(pool.map(lambda commit: build(commit, work), prepared))
        job = work / "job"
        job.mkdir()
        unreadable = write_job(root, names, examples, job)
        print(f"Parsing {len(names)} files in {processes} MATLAB processes", flush=True)
        parts = run_matlab(str(matlab), job, len(names) + len(examples), processes)
        print("Comparing", flush=True)
        workers = max(1, min(12, (os.cpu_count() or 2) - 2))
        # A new process for each task, so that none holds a parser at the end.
        with multiprocessing.get_context("spawn").Pool(workers) as pool:
            records = []
            tasks = [(job, first, libraries, edited, names) for first in parts]
            for done, part_records in enumerate(pool.imap_unordered(compare_part, tasks), 1):
                records += part_records
                print(f"  Compared: {done} of {len(tasks)} parts", flush=True)
            pool.close()
            pool.join()
    finally:
        remove(work)
    records.sort()
    unchanged = listing(root) == before

    known, versions = known_files()
    if not versions:
        update = "not compared: there is no table of known files"
    elif version in versions:
        update = "the same as the one of the known files"
    else:
        update = "NOT the one of the known files, which is " + " or ".join(versions)
    text = [
        "Comparison of tree-sitter-matlab with MATLAB's own parsers",
        "",
        f"MATLAB: {version}",
        f"This version is {update}.",
        f"System: {system}, Python {platform.python_version()}",
        "Parsers: "
        + ", ".join(
            f"{label} ({full[:10]}{', generated here' if made else ''})"
            for label, (_, full, made) in zip(labels, prepared)
        ),
        f"Part: {arguments.below or 'the whole folder'}",
        f"Reasons in reasons.toml: {len(reasons)}, files with a known reason: {len(known)}",
        f"Time: {time.time() - begin:.0f} s",
        "The .m files of the MATLAB folder are "
        + ("unchanged." if unchanged else "CHANGED since the start."),
        "",
    ]
    files = records[: len(names)]
    rejected = collections.Counter()
    # pcode also checks rules beyond the syntax. Its identifier says which.
    beyond = [(x["verdict"], x["id"]) for x in config["reason"] if "verdict" in x]
    rows = []  # path, reason, state, lines
    for number, matlab_no, parser_no, verdict, places, *_ in files:
        name = names[number]
        have = known.get(name, set())
        syntax_no = verdict != "ok" and verdict != "not checked"
        rule = next((x for start, x in beyond if verdict.startswith(start)), None)
        if rule and not matlab_no and not parser_no:
            reason = rule
            rows.append((name, reason, "known file" if reason in have else "new file", verdict))
            syntax_no = False
        rejected[matlab_no, syntax_no, parser_no] += 1
        if matlab_no or parser_no or syntax_no:
            who = [
                label for label, no in (
                    ("mtree", matlab_no), ("pcode", syntax_no), ("the parser", parser_no),
                ) if no
            ]  # fmt: skip
            reason = places[0][0] if places else None
            if reason is None and matlab_no and syntax_no and parser_no:
                reason = explain.by_path(name, config["reason"])
            state = "known file" if reason in have else "new file"
            where = verdict if matlab_no or syntax_no else [places[0][1]]
            rows.append((name, reason, f"{state}, rejected by " + " and ".join(who), where))
            places = []
        of_cause = collections.defaultdict(list)
        for cause, line in places:
            of_cause[cause].append(line)
        for cause, lines in sorted(of_cause.items(), key=str):
            rows.append((name, cause, "known file" if cause in have else "new file", lines))
    crlf = sum(x[6] for x in files)
    text += [
        "FILES",
        f"  {len(names)} .m files, {sum(before[x][0] for x in names)} bytes, {crlf} with CRLF",
        f"  {len(unreadable)} not readable" + "".join("\n    " + x for x in unreadable),
        f"  {sum(1 for x in files if x[3] == 'not checked')} not checked with pcode",
        "",
        "DOES THE FILE PARSE?  (mtree, pcode, the parser)",
    ]
    for (one, two, three), count in sorted(rejected.items()):
        answers = ", ".join("no" if x else "yes" for x in (one, two, three))
        text.append(f"  {count:6}  {answers}")
    text.append("  Files that pcode rejects by a rule beyond the syntax count as yes here.")

    counts = collections.defaultdict(lambda: [set(), 0, set()])
    for name, reason, state, detail in rows:
        entry = counts[reason]
        entry[0].add(name)
        entry[1] += len(detail) if isinstance(detail, list) else 1
        if reason in known.get(name, set()):
            entry[2].add(name)
    text += ["", "DISCREPANCIES BY REASON  (places, files, files known before, reason, kind)"]
    order = sorted(counts.items(), key=lambda x: (x[0] is not None, -x[1][1]))
    for reason, (paths, places, seen) in order:
        title = reasons[reason]["kind"] if reason else "look at these first"
        text.append(
            f"  {places:6} {len(paths):6} {len(seen):6}  {reason or 'NEW, UNEXPLAINED'}  ({title})"
        )
    # A bug whose example the first parser shows and the last one reads as MATLAB is fixed.
    fixed = set()
    for (name, _), record in zip(examples, records[len(names) :], strict=True):
        _, matlab_no, parser_no, verdict, places, *_, before_places = record
        if (
            reasons[name]["kind"] == "parser bug" and name in before_places
            and verdict == "ok" and not matlab_no and not parser_no and not places
        ):  # fmt: skip
            fixed.add(name)
    gone = []
    checked = set(names)
    of_path = collections.defaultdict(set)
    for name, reason, _, _ in rows:
        of_path[name].add(reason)
    for path, all_reasons in sorted(known.items()):
        for reason in sorted(all_reasons):
            if path in checked and reason not in of_path[path]:
                gone.append((path, reason))
    absent = sum(1 for path in known if path not in before)
    text.append(f"  Files with a known reason that this folder does not have: {absent}")
    text.append(f"  Known discrepancies that are gone: {len(gone)}")
    of_fixed = collections.Counter(reason for _, reason in gone if reason in fixed)
    text += [
        f"    {count:6}  {reason}  (fixed in {labels[-1]})"
        for reason, count in sorted(of_fixed.items())
    ]
    text += [f"    {reason}\t{path}" for path, reason in gone if reason not in fixed]

    text += ["", "TREES OF THE PARSERS, EACH WITH THE NEXT  (files, change, changed nodes, reason)"]
    explained = {
        (x["from"], x["to"], x["change"], x.get("nodes", "")): x["id"] for x in config["change"]
    }
    groups = collections.defaultdict(list)
    for number, _, _, _, _, changes, *_ in files:
        for step, what, kinds in changes:
            groups[step, what, kinds].append(names[number])
    for step in range(len(prepared) - 1):
        one, two = labels[step : step + 2]
        total = sum(len(v) for k, v in groups.items() if k[0] == step)
        text.append(f"  {one} to {two}: {total} of {len(names)} trees differ")
        for (at, what, kinds), paths in sorted(groups.items(), key=lambda x: -len(x[1])):
            if at != step:
                continue
            reason = explained.get((one, two, what, kinds)) or explained.get((one, two, what, "*"))
            text.append(f"    {len(paths):6}  {what}  [{kinds}]  {reason or 'NEW, UNEXPLAINED'}")
            if not reason or what in ("new error", "farther from MATLAB"):
                text += [f"            {path}" for path in paths[:200]]

    if edited:
        text += edit_report(files, names, [(n, labels[n]) for n in edited])

    text += ["", "CHECK OF THE EXAMPLES  (each must show its own reason and no other)"]
    good = 0
    for (name, _), record in zip(examples, records[len(names) :], strict=True):
        _, matlab_no, parser_no, verdict, places, *_ = record
        seen = {x[0] for x in places}
        if reasons[name]["about"] == "rejected":
            fine = matlab_no and parser_no and verdict != "ok"
        elif reasons[name]["about"] == "pcode":
            fine = verdict.startswith(reasons[name]["verdict"]) and not matlab_no and not seen
        else:
            error = reasons[name]["about"] == "error"
            fine = verdict == "ok" and parser_no == error and seen == {name}
        good += fine
        if not fine and name in fixed:
            text.append(f"  FIXED in {labels[-1]}: {name} (seen with {labels[0]})")
        elif not fine:
            text.append(
                f"  NOT AS EXPECTED: {name}, pcode {verdict}, found {sorted(map(str, seen))}"
            )
    text.append(
        f"  {good} of {len(examples)} as expected, {len(fixed)} fixed in {labels[-1]}, "
        f"{len(examples) - good - len(fixed)} not as expected"
    )

    text += ["", "ALL DISCREPANCIES  (reason, state, lines or verdict of pcode, path)"]
    short = {x for x in reasons if reasons[x].get("one_line")}
    for reason in sorted(short & {x[1] for x in rows}):
        count = sum(x[1] == reason for x in rows)
        text.append(f"{reason}\tone line for all\t{count}\t{reasons[reason]['one_line']}")
    rows = [x for x in rows if x[1] not in short]
    for name, reason, state, detail in sorted(
        rows, key=lambda x: (x[1] is not None, x[1] or "", x[0])
    ):
        detail = lines_text(detail) if isinstance(detail, list) else detail
        text.append(f"{reason or 'NEW, UNEXPLAINED'}\t{state}\t{detail}\t{name}")
    out.write_text(
        "\n".join(text) + "\n", encoding="utf-8", errors="backslashreplace", newline="\n"
    )
    if arguments.write_known:
        lines = [f"{name}\t{reason}" for name, reason, _, _ in rows if reason]
        arguments.write_known.write_text(
            "\n".join(
                [VERSION_MARK + version, f"# system: {platform.system()}", *sorted(set(lines))]
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(
        "\n".join(
            text[
                : text.index("CHECK OF THE EXAMPLES  (each must show its own reason and no other)")
                + 3
            ]
        )
    )
    print(f"\nWritten: {out}")


if __name__ == "__main__":
    main()
