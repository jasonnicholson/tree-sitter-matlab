"""Show why MATLAB and the parser do not agree on a file. Everything goes to the screen only.

For each file it prints the first bytes, what each parser says, the facts that differ and
the nodes around them. Then it takes away and renames all that does not matter, and prints
the smallest code that still shows the same difference.
"""

import collections
import math
import os
import pathlib
import re
import subprocess
import time

import explain
import facts
import trees

TOKEN = re.compile(
    rb"""\.\.\.[^\r\n]*|%[^\r\n]*|"(?:[^"\r\n]|"")*"|(?<![\w)\]}'.])'(?:[^'\r\n]|'')*'"""
    rb"""|\r\n|[\r\n]|[ \t]+|[A-Za-z]\w*|\d+(?:\.\d+)?|[\x80-\xff]+|.""",
    re.DOTALL,
)
KEYWORDS = set(
    b"break case catch classdef continue else elseif end for function global if otherwise "
    b"parfor persistent return spmd switch try while properties methods events enumeration "
    b"arguments get set import".split()
)
PAIRS = {b"(": b")", b"[": b"]", b"{": b"}"}
MARKS = [
    (b"\xef\xbb\xbf", "UTF-8 byte order mark"),
    (b"\xff\xfe", "UTF-16 LE byte order mark"),
    (b"\xfe\xff", "UTF-16 BE byte order mark"),
]


def visible(data):
    """Give bytes as text on one line, with an escape for all that is not plain ASCII."""
    names = {9: "\\t", 10: "\\n", 13: "\\r", 12: "\\f", 11: "\\v"}
    return "".join(names.get(x) or (chr(x) if 32 <= x < 127 else f"\\x{x:02x}") for x in data)


def line_of(source, at):
    return source.count(b"\n", 0, at) + 1


# ---- The bytes -------------------------------------------------------------------------


def first_bytes(source):
    """Describe the encoding of a file and its unusual characters."""
    text = [f"  {len(source)} bytes. The first 48, as hex and as text:"]
    head = source[:48]
    text += [f"    {head.hex(' ')}", f"    {visible(head)}"]
    mark = next((name for start, name in MARKS if source.startswith(start)), "none")
    try:
        source.decode("utf-8")
        encoding = "ASCII" if source.isascii() else "valid UTF-8"
    except UnicodeDecodeError as error:
        encoding = f"not valid UTF-8, first at byte {error.start}, line " + str(
            line_of(source, error.start)
        )
    if b"\0" in source:
        even, odd = source[::2].count(0), source[1::2].count(0)
        encoding += f", with NUL at {even} even and {odd} odd places (UTF-16 has many)"
    text.append(f"  Byte order mark: {mark}. Encoding: {encoding}.")
    crlf = source.count(b"\r\n")
    text.append(
        f"  Line ends: {crlf} CRLF, {source.count(bytes([10])) - crlf} LF, "
        f"{source.count(bytes([13])) - crlf} lone CR. "
        f"The last line has {'a' if source[-1:] in (bytes([10]), bytes([13])) else 'NO'} line end."
    )
    seen = collections.defaultdict(list)
    for match in re.finditer(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[\x80-\xff]+", source):
        seen[match[0]].append(match.start())
    if seen:
        text.append(f"  Unusual characters, {len(seen)} kinds. Bytes, count, first line:column:")
    for data, places in sorted(seen.items(), key=lambda x: x[1][0])[:12]:
        try:
            code = " ".join(f"U+{ord(x):04X}" for x in data[:12].decode("utf-8"))
        except UnicodeDecodeError:
            code = "not UTF-8"
        at = places[0]
        column = at - source.rfind(b"\n", 0, at)
        text.append(
            f"    {data[:12].hex(' ')}  {code}  {len(places)}  {line_of(source, at)}:{column}"
        )
    return text


def entropy(data):
    counts = collections.Counter(data)
    return -sum(x / len(data) * math.log2(x / len(data)) for x in counts.values()) if data else 0


def folder_heads(root, below, names):
    """Say how the files of a folder begin, to see whether they hold text at all."""
    heads, sizes, printable, bits, twins, same = collections.Counter(), 0, 0, 0.0, 0, 0
    samples = 0
    everything = set(names)
    chosen = [x for x in names if x.startswith(below)]
    for number, name in enumerate(chosen):
        path = pathlib.Path(root, *name.split("/"))
        with open(path, "rb") as file:
            start = file.read(4096)
        heads[start[:5]] += 1
        sizes += path.stat().st_size
        if number % max(1, len(chosen) // 500) == 0 and start:
            samples += 1
            printable += sum(32 <= x < 127 or x in (9, 10, 13) for x in start) / len(start)
            bits += entropy(start)
        if name.removeprefix(below) in everything:
            twins += 1
            twin = pathlib.Path(root, *name.removeprefix(below).split("/"))
            same += twin.stat().st_size == path.stat().st_size
    text = [
        f"  {len(chosen)} .m files, {sizes} bytes",
        f"  {len(heads)} different starts of 5 bytes. The most frequent, count and bytes:",
        *(f"    {n:7}  {x.hex(' ')}  {visible(x)}" for x, n in heads.most_common(8)),
        f"  {samples} samples of 4096 bytes: {printable / max(1, samples):.0%} plain text, "
        f"{bits / max(1, samples):.1f} bits per byte (code has about 4.5 to 5, encrypted about 8)",
        f"  {twins} files are also in this MATLAB without {below}, {same} of those have the "
        "same size",
    ]
    return text


# ---- MATLAB ----------------------------------------------------------------------------


class Matlab:
    """One MATLAB that parses job after job."""

    def __init__(self, matlab, here, job):
        self.job = job
        self.number = 0
        environment = {
            **os.environ, "FOLDER_CHECK_TOOL": str(here), "FOLDER_CHECK_JOB": str(job),
            "FOLDER_CHECK_MESSAGES": "1",
        }  # fmt: skip
        call = "addpath(getenv('FOLDER_CHECK_TOOL')); serve_trees(getenv('FOLDER_CHECK_JOB'))"
        empty = job / "empty"
        empty.mkdir()
        self.log = open(job / "log.txt", "wb")
        self.process = subprocess.Popen(
            [matlab, "-batch", call], cwd=empty, env=environment, stdout=self.log, stderr=self.log
        )

    def ask(self, name, sources):
        """Give (facts or None, verdict, message) for each source, parsed as a file `name`."""
        self.number += 1
        folder = self.job / str(self.number)
        folder.mkdir()
        at = 0
        with open(folder / "index.txt", "w", newline="\n") as index:
            for source in sources:
                index.write(f"{at}\t{len(source)}\n")
                at += len(source)
        (folder / "files.bin").write_bytes(b"".join(sources))
        (folder / "names.txt").write_text(
            "\n".join([name] * len(sources)), encoding="utf-8", newline="\n"
        )
        (folder / "wait").write_text(str(len(sources)))
        # Renamed, so that MATLAB never sees it half written.
        (folder / "wait").rename(folder / "ready")
        begin = time.time()
        while not (folder / "part1.done").exists():
            failed = self.process.poll() not in (None, 0)
            if failed or time.time() - begin > 600:
                self.log.flush()
                log = (self.job / "log.txt").read_text(errors="replace")
                raise RuntimeError(f"MATLAB does not answer:\n{log}")
            time.sleep(0.01)
        # The message begins with the path of the copy.
        path = re.compile(r"File: .*? (?=Line: )")
        return [(x[2], x[3], path.sub("", x[4])) for x in trees.read_part(folder, 1)]

    def close(self):
        (self.job / "stop").touch()
        begin = time.time()
        while not (self.job / "stopped").exists() and time.time() - begin < 60:
            if self.process.poll() not in (None, 0):
                break
            time.sleep(0.1)
        try:
            self.process.wait(60)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.log.close()


# ---- What differs ----------------------------------------------------------------------


class Look:
    """Say what is special about a source: a set of marks, each with its offset or None."""

    def __init__(self, matlab, parsers, labels, reasons, explained):
        self.matlab, self.parsers, self.labels = matlab, parsers, labels
        self.reasons, self.explained = reasons, explained
        self.by_path = None

    def __call__(self, name, sources):
        return [
            self.one(source, *answer)
            for source, answer in zip(sources, self.matlab.ask(name, sources), strict=True)
        ]

    def one(self, source, matlab, verdict, message):
        parsed = [parser.parse(source) for parser in self.parsers]
        root = parsed[-1].root_node
        identifier = verdict.split(" ")[0]
        marks = []
        ours = None
        if matlab is None:
            line = int((verdict.split(" ") + ["0"])[1] or 0)
            cause = explain.rejected(source, line) or self.by_path
            who = ["mtree"] + ["pcode"] * (identifier != "ok") + ["the parser"] * root.has_error
            marks.append((f"rejected by {' and '.join(who)}, pcode {identifier}", cause, None))
        elif root.has_error:
            cause, at = explain.only_parser_rejects(source, root, self.parsers[-1])
            marks.append((f"only the parser rejects it, pcode {identifier}", cause, None))
        else:
            ours = facts.of_tree(source, root)
            for cause, at in explain.explain(source, matlab, ours):
                marks.append((f"another tree, pcode {identifier}", cause, at))
            if verdict not in ("ok", "not checked"):
                rules = [x for x in self.reasons if identifier.startswith(x.get("verdict", "-"))]
                cause = rules[0]["id"] if rules else None
                marks.append((f"only pcode rejects it, {identifier}", cause, None))
        for step in range(len(parsed) - 1):
            if trees.nodes_of(parsed[step]) == trees.nodes_of(parsed[step + 1]):
                continue
            what, kinds = trees.change(source, parsed[step : step + 2], matlab)
            names = tuple(self.labels[step : step + 2])
            if (*names, what, kinds) not in self.explained:
                title = f"trees of {names[0]} and {names[1]}: {what} [{kinds}]"
                marks.append((title, None, None))
        return {
            "source": source, "matlab": matlab, "ours": ours, "verdict": verdict,
            "message": message, "root": root, "parsed": parsed, "marks": marks,
        }  # fmt: skip


def describe(fact, source):
    group, kind, *places = fact
    text = visible(source[places[0] : places[0] + 1]) if places else ""
    if len(places) >= 2 and places[-1] > places[-2]:
        text = visible(source[places[-2] : places[-1]])
    if len(text) > 60:
        text = text[:40] + " ... " + text[-15:]
    return f"{group} {kind}".strip() + f"  at byte {places[0] if places else '-'}: {text}"


def differing(state, most=12):
    """Give the facts that only one side has."""
    if state["matlab"] is None or state["ours"] is None:
        return []
    text = []
    for who, one, two in (
        ("only MATLAB", state["matlab"], state["ours"]),
        ("only the parser", state["ours"], state["matlab"]),
    ):
        rest = sorted(one - two, key=lambda x: (x[2:], x[:2]))
        text += [f"    {who}: {describe(x, state['source'])}" for x in rest[:most]]
        if len(rest) > most:
            text.append(f"    {who}: and {len(rest) - most} more")
    return text


def around(state, at):
    """Give the types of the nodes at an offset, the outermost first."""
    node = state["root"].descendant_for_byte_range(at, at + 1)
    found = []
    while node is not None:
        found.append(f"{node.type} [{node.start_point.row + 1}-{node.end_point.row + 1}]")
        node = node.parent
    return " > ".join(reversed(found))


def errors(root, most=5):
    found = []
    for node, _ in facts.walk(root):
        if node.is_error or node.is_missing:
            one, two = node.start_point, node.end_point
            what = "MISSING" if node.is_missing else "ERROR"
            found.append(
                f"    {what} {node.type if node.is_missing else ''} from {one.row + 1}:"
                f"{one.column + 1} to {two.row + 1}:{two.column + 1}"
            )
    return found[:most] + ([f"    and {len(found) - most} more"] if len(found) > most else [])


# ---- The smallest code -----------------------------------------------------------------


class Reducer:
    """Take away parts as long as the code still has the same mark."""

    def __init__(self, look, name, title, cause, line, seconds):
        self.look, self.name, self.title, self.cause = look, name, title, cause
        self.line = line
        self.until = time.time() + seconds

    def holds(self, state, units):
        for title, cause, at in state["marks"]:
            if title != self.title or cause != self.cause:
                continue
            if self.line is None or at is None:
                return True
            for data, line in units:
                at -= len(data)
                if at < 0:
                    break
            if line == self.line:
                return True
        return False

    def test(self, candidates):
        """Say for each candidate, a list of (bytes, line), whether it still has the mark."""
        found = []
        for start in range(0, len(candidates), 200):
            if time.time() > self.until:
                return found + [False] * (len(candidates) - len(found))
            group = candidates[start : start + 200]
            states = self.look(self.name, [b"".join(x[0] for x in units) for units in group])
            found += [self.holds(*pair) for pair in zip(states, group, strict=True)]
        return found

    def apply(self, units, changes):
        """Apply as many changes, each {position: new bytes or None}, as go together."""
        if not changes:
            return units, False

        def changed(parts):
            new = {}
            for part in parts:
                new.update(part)
            return [
                (new.get(n, x[0]), x[1])
                for n, x in enumerate(units)
                if new.get(n, x[0]) is not None
            ]

        good = [x for x, ok in zip(changes, self.test([changed([x]) for x in changes])) if ok]
        if not good:
            return units, False
        count = len(good)
        while count > 1:
            if self.test([changed(good[:count])])[0]:
                break
            count //= 2
        return changed(good[: max(1, count)]), True

    def shrink(self, units):
        size = max(1, len(units) // 2)
        while time.time() < self.until:
            parts = [
                dict.fromkeys(range(at, min(at + size, len(units))))
                for at in range(0, len(units), size)
            ]
            units, better = self.apply(units, parts)
            size = min(size, max(1, len(units) // 2))
            if not better:
                if size == 1:
                    break
                size //= 2
        return units

    def unwrap(self, units):
        """Take away the first and the last line of a block, but not what is in it."""
        while time.time() < self.until:
            source = b"".join(x[0] for x in units)
            state = self.look(self.name, [source])[0]
            if state["matlab"] is None:
                return units
            parts = []
            for fact in state["matlab"]:
                if fact[0] == "block" and fact[3]:
                    one, two = line_of(source, fact[2]) - 1, line_of(source, fact[3] - 1) - 1
                    if one < two:
                        parts.append({one: None, two: None})
            units, better = self.apply(units, parts)
            if not better:
                return units
            units = self.shrink(units)
        return units

    def windows(self, units):
        """Take away any neighbours, and brackets without what is in them."""
        better = len(units) <= 200
        while better and time.time() < self.until:
            parts = []
            for size in (40, 24, 16, 12, 10, 8, 7, 6, 5, 4, 3, 2, 1):
                parts += [
                    dict.fromkeys(range(at, at + size)) for at in range(len(units) - size + 1)
                ]
            stack = []
            for n, (data, _) in enumerate(units):
                if data in PAIRS:
                    stack.append(n)
                elif stack and data == PAIRS[units[stack[-1]][0]]:
                    parts.append({stack.pop(): None, n: None})
            good = [
                x for x, ok in zip(parts, self.test([self.without(units, x) for x in parts])) if ok
            ]
            better = bool(good)
            if better:
                units = self.without(units, max(good, key=len))
        return units

    @staticmethod
    def without(units, part):
        return [x for n, x in enumerate(units) if n not in part]

    def rename(self, units):
        """Give everything plain names, so that nothing of the original text is left."""
        names = {}
        for data, _ in units:
            # A class or a script must keep the name of its file.
            own = data == self.name.rsplit(".", 1)[0].encode()
            if re.fullmatch(rb"[A-Za-z]\w*", data) and data not in KEYWORDS and not own:
                names.setdefault(data, b"abcdghijklmnopqrstuvwxyz"[len(names) % 24 :][:1])
        parts = []
        for old, new in names.items():
            parts.append({n: new for n, x in enumerate(units) if x[0] == old})
        for n, (data, _) in enumerate(units):
            new = None
            if data[:1] == b"%":
                new = data[:1] + b" c" if len(data) > 1 else data
            elif data[:3] == b"...":
                new = b"..."
            elif len(data) > 2 and data[:1] in (b"'", b'"'):
                new = data[:1] + b"s" + data[-1:]
            elif data[:1].isdigit():
                new = b"1"
            elif data.isspace() and b"\n" not in data and b"\r" not in data:
                new = b" "
            if new and new != data:
                parts.append({n: new})
        parts = [x for x in parts if any(units[n][0] != new for n, new in x.items())]
        again = True
        while again and parts and time.time() < self.until:
            units, again = self.apply(units, parts)
            parts = [x for x in parts if any(units[n][0] != new for n, new in x.items())]
        return units, not parts

    def run(self, source):
        lines = [(x, n) for n, x in enumerate(re.findall(rb"[^\n]*\n|[^\n]+", source), 1)]
        if not self.test([lines])[0]:
            return None, False
        units = self.unwrap(self.shrink(lines))
        units = [(x, line) for data, line in units for x in TOKEN.findall(data)]
        units = self.windows(self.shrink(units))
        units, plain = self.rename(units)
        units = self.windows(units)
        return b"".join(x[0] for x in units), plain and time.time() < self.until


# ---- The files -------------------------------------------------------------------------


def show_file(look, name, source, everything, seconds, places=4):
    """Give the text for one file."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    state = look(base, [source])[0]
    text = [*first_bytes(source)]
    text.append(f"  mtree {'rejects' if state['matlab'] is None else 'accepts'} it.")
    text.append(f"  pcode: {state['verdict']}  {state['message']}".rstrip())
    text.append(f"  The parser {'rejects' if state['root'].has_error else 'accepts'} it.")
    text += errors(state["root"])
    marks = state["marks"]
    new = [x for x in marks if x[1] is None]
    if not marks:
        return [*text, "  RESULT: MATLAB and the parser agree on this file."]
    for title, cause in dict.fromkeys((x[0], x[1]) for x in marks):
        text.append(f"  RESULT: {cause or 'NEW, UNEXPLAINED'} ({title})")
    seen = []
    for title, cause, at in new or (marks if everything else []):
        line = line_of(source, at) if at is not None else None
        if (title, cause, line) not in seen:
            seen.append((title, cause, line))
            if len(seen) > places:
                text.append(f"  More places are left out. The first {places} are shown.")
                break
            text += show_place(look, base, state, title, cause, at, line, seconds)
    return text


def show_place(look, base, state, title, cause, at, line, seconds):
    source = state["source"]
    text = ["", f"  --- {cause or 'NEW'}: {title}" + (f", line {line}" if line else "")]
    if at is not None:
        lines = source.split(b"\n")
        for n in range(max(0, line - 3), min(len(lines), line + 2)):
            text.append(f"    {n + 1:6}: {visible(lines[n])[:160]}")
        text.append(f"    Nodes: {around(state, at)}")
    begin = time.time()
    small, plain = Reducer(look, base, title, cause, line, seconds).run(source)
    if small is None:
        return [*text, "  It could not be made smaller."]
    end = look(base, [small])[0]
    lines = re.findall(rb"[^\n]*\n|[^\n]+", small)
    text.append(
        f"  THE SMALLEST CODE WITH THE SAME DIFFERENCE ({len(small)} bytes, "
        f"{time.time() - begin:.0f} s"
        + (
            ", all names but the one of the file, numbers and texts replaced):"
            if plain
            else ", NOT all names replaced):"
        )
    )
    text += [f"    | {visible(x)}" for x in lines[:40]]
    if len(lines) > 40:
        text.append(f"    | and {len(lines) - 40} more lines")
    if end["matlab"] is None:
        text.append(f"  pcode for it: {end['verdict']}  {end['message']}")
    text += differing(end)
    trees_text = [(look.labels[-1], end["parsed"][-1])]
    if title.startswith("trees of"):
        trees_text = [
            (label, tree)
            for label, tree in zip(look.labels, end["parsed"], strict=True)
            if label in title
        ]
    if title.startswith("trees of"):
        one, two = (
            collections.Counter(x[2:5] for x in trees.nodes_of(tree)) for _, tree in trees_text
        )
        for (label, _), rest in zip(trees_text, (one - two, two - one), strict=True):
            for kind, start, stop in sorted(rest, key=lambda x: x[1:])[:12]:
                code = visible(small[start:stop])[:60]
                text.append(f"    only {label}: {visible(kind.encode())} {start}-{stop}: {code}")
    for label, tree in trees_text:
        tree_text = str(tree.root_node)
        text.append(f"  Tree of {label}: {tree_text[:900]}")
    return text


def show(root, names, wanted, look, everything, seconds):
    """Print everything about the files. `wanted` are paths in the MATLAB folder or own files."""
    known = set(names)
    for number, name in enumerate(wanted, 1):
        print(f"\n{'=' * 80}\n{number} of {len(wanted)}: {name}", flush=True)
        if name.endswith("/"):
            print("\n".join(folder_heads(root, name, names)), flush=True)
            continue
        inside = name in known
        path = pathlib.Path(root, *name.split("/")) if inside else pathlib.Path(name)
        if not path.is_file():
            print("  There is no such file.")
            continue
        look.by_path = explain.by_path(name, look.reasons) if inside else None
        text = show_file(look, name, path.read_bytes(), everything or not inside, seconds)
        print("\n".join(text), flush=True)
