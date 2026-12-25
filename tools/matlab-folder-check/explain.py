"""Find the cause of each difference between the facts of MATLAB and of the parser.

Each function looks for one known way in which the parser misreads valid code. What is
left has no known cause. The names of the causes are the ones in reasons.toml.
"""

import re

COMPARISONS = {"<", ">", "<=", ">=", "==", "~="}
POWERS = {"^", ".^"}
CONTINUED_ASSIGNMENT = re.compile(rb"\][ \t]*(?:\.\.\.[^\r\n]*\r\n[ \t]*)+=(?!=)")
PARFOR_OPTION = re.compile(rb"[ \t]*parfor[ \t]*\([^\r\n]*,")
LINES_BETWEEN = re.compile(rb"(?:\s|%[^\r\n]*)*[\r\n](?:\s|%[^\r\n]*)*")
AFTER_NAME = re.compile(rb"(?:!?[\w.]+)[ \t]*(?P<dots>\.\.\.[^\r\n]*(?:\r\n?|\n)\s*)?")


def line_end(source, at):
    found = re.compile(rb"[\r\n]").search(source, at)
    return found.start() if found else len(source)


def statement_end(source, at):
    """Give the end of a statement, which `...` takes to the next line."""
    stop = line_end(source, at)
    while re.search(rb"^[^%]*\.\.\.", source[at:stop]) and stop < len(source):
        at = stop + 1 + (source[stop : stop + 2] == b"\r\n")
        stop = line_end(source, at)
    return stop


def whole_numbers(facts, source):
    """Give the facts as they are when `1./x` is the number `1` and the operator `./`.

    Also give the places where that made a difference.
    """
    places = {}
    for fact in facts:
        if fact[0] == "number" and source[fact[3] - 1 : fact[3]] == b".":
            if source[fact[3] : fact[3] + 1] in (b"*", b"/", b"\\", b"^", b"'"):
                places[fact[3]] = fact[2]
    if not places:
        return facts, []
    changed = set()
    for fact in facts:
        # The number no longer holds the point, so all that ends with it is shorter.
        fact = tuple(x - 1 if n > 2 and x in places else x for n, x in enumerate(fact))
        if fact[0] == "operator" and fact[2] in places:
            fact = ("operator", "." + fact[1], fact[2] - 1, *fact[3:])
        changed.add(fact)
    return changed, sorted(places.values())


def swapped(outer, inner):
    """Name the cause when MATLAB has `inner` inside of `outer`, and the parser the reverse."""
    one, two = outer[1], inner[1]
    prefix = outer[2] == outer[3] and one in "+-~"
    if one in "&|" and (two in COMPARISONS or two == ":"):
        return "and-or-before-comparison"
    if two == "~":
        return "not-over-whole-argument"
    if prefix and two in POWERS:
        return "sign-before-power"
    if one in ("'", ".'") and two in POWERS:
        return "transpose-before-power"
    if one in POWERS and two in POWERS:
        return "power-from-the-right"
    return None


def operators(ours, theirs):
    """Pair the operators that both have, but with other operands."""
    mine = {(x[1], x[2]): x for x in ours if x[0] == "operator" and len(x) == 5}
    pairs = [
        (x, mine[x[1], x[2]]) for x in theirs
        if x[0] == "operator" and len(x) == 5 and (x[1], x[2]) in mine
    ]  # fmt: skip
    pairs.sort(key=lambda pair: min(pair[0][3], pair[1][3]))
    group = list(range(len(pairs)))

    def first(number):
        while group[number] != number:
            number = group[number]
        return number

    causes = [set() for _ in pairs]
    for one, (matlab, parser) in enumerate(pairs):
        until = max(matlab[4], parser[4])
        for two in range(one + 1, len(pairs)):
            other, seen = pairs[two]
            if min(other[3], seen[3]) >= until:
                break
            for (a, b), (c, d) in (
                ((matlab, parser), (other, seen)), ((other, seen), (matlab, parser)),
            ):  # fmt: skip
                if (
                    a[3] <= c[3] and c[4] <= a[4] and a[3:] != c[3:]
                    and d[3] <= b[3] and b[4] <= d[4] and b[3:] != d[3:]
                ):  # fmt: skip
                    group[first(two)] = first(one)
                    cause = swapped(a, c)
                    if cause:
                        causes[one if a is matlab else two].add(cause)
    # One misreading also moves the operators beside it, so a cause counts for its group.
    of_group = {}
    for number, known in enumerate(causes):
        of_group.setdefault(first(number), set()).update(known)
    return [
        (matlab, parser, causes[number] if of_group[first(number)] else {None})
        for number, (matlab, parser) in enumerate(pairs)
    ]


def regions(source, theirs, ours):
    """Give the parts of the source that one known misreading covers."""
    found = []
    of_matlab = {(x[0], x[2]) for x in theirs}
    keywords = [x.start() for x in re.finditer(rb"(?<![\w.])catch(?!\w)", source)]
    for fact in ours:
        group, kind, at = fact[:3]
        if group == "command":
            after = AFTER_NAME.match(source, at)
            following = source[after.end() : after.end() + 1] if after else b""
            if following in (b";", b",") and source[after.end() - 1 : after.end()] in b" \t":
                found.append((at, after.end() + 1, "blank-before-separator"))
            elif following == b"{" and not after["dots"]:
                found.append((at, statement_end(source, at), "brace-index-after-blank"))
            elif after and after["dots"] and following == b".":
                stop = statement_end(source, at)
                found.append((at, stop, "member-after-continuation"))
        elif group == "call or index" and (
            ("matrix or cell", at) in of_matlab or ("parentheses", at) in of_matlab
        ):
            rows = [x for x in theirs if x[0] in ("row", "element") and x[2] <= at <= x[3]]
            rows += [x for x in ours if x[0] in ("row", "element") and x[2] <= at <= x[3]]
            start = min([x[2] for x in rows], default=at)
            stop = max([x[3] for x in rows], default=fact[3])
            found.append((start, stop, "element-after-dotted-call"))
        elif group == "statement":
            line = source.rfind(b"\n", 0, at) + 1
            if re.search(rb"(?<![\w.])catch[ \t]+$", source[line:at]) and re.match(
                rb"\w+[ \t]*%", source[at : line_end(source, at)]
            ):
                found.append((at, at + 1, "comment-after-catch-name"))
    ignored = {x[:3] for x in ours if x[0] == "ignored"}
    blocks = {(x[1], x[2]): x[3] for x in ours if x[0] == "block"}
    for fact in theirs:
        group, kind, at = fact[:3]
        if group == "statement":
            # The word can also be in a comment between `catch` and the name.
            for before in [x for x in keywords if x < at][-3:]:
                if re.fullmatch(LINES_BETWEEN, source[before + 5 : at]):
                    found.append((at, at + 1, "name-on-line-after-catch"))
        elif group == "block" and 0 < fact[3] < blocks.get((kind, at), 0):
            if re.fullmatch(rb"[ \t]*[;,]", source[fact[3] : blocks[kind, at]]):
                found.append((at, at + 1, "separator-in-range-of-block"))
        elif group == "operator" and kind == "~" and ("ignored", "~", at) in ignored:
            stop = max([x[3] for x in theirs if x[0] == "element" and x[2] == at], default=at + 1)
            found.append((at, stop, "not-at-start-of-element"))
        elif group == "row":
            last = fact[3]
            if re.match(rb"\s*,(?:\s|%[^\r\n]*)*[\r\n](?:\s|%[^\r\n]*)*[\"']", source[last:]):
                # From this row to the end of the row that the parser made of several.
                stop = max(x[3] for x in ours if x[0] == "row" and x[2] <= at and last <= x[3])
                found.append((at, stop, "comma-and-line-end-before-string"))
        elif group == "signature" or group == "function name":
            line = source.rfind(b"\n", 0, at) + 1
            if re.match(rb"[^%\r\n]*?(?<![\w.])end\s*\(", source[line : line_end(source, line)]):
                found.append((line, line_end(source, line), "method-named-end"))
    return found


def rejected(source, line):
    """Name the cause when the line at which MATLAB stops shows it."""
    if re.match(rb"V\dMCC\d", source):
        return "matlab-runtime"
    if re.match(
        rb"\s*(?:#(?:ifn?def|include|import|if|define)\b|@(?:interface|implementation)\b)", source
    ):
        return "other-language"
    lines = re.split(rb"\r\n?|\n", source)
    text = lines[line - 1] if 0 < line <= len(lines) else b""
    if re.match(rb"\s*function\b", text) and re.search(
        rb"\{\w+\}|\$\w+|function\s+[A-Z][A-Z_]+\s+\w+\s*\(", text
    ):
        return "code-template"
    if re.match(rb"\s*\$", text):
        return "dollar-in-code"
    if re.search(rb"(?<![\w.])\d+(?:\.\d*)?~(?!=)", text):
        return "not-after-number"
    return None


def by_path(name, reasons):
    """Name the reason that a rejected file has by its path alone."""
    return next((x["id"] for x in reasons if "path" in x and re.search(x["path"], name)), None)


def only_parser_rejects(source, root, parser):
    """Name the cause of an error in a file that MATLAB accepts, and where it is."""
    node = root
    while not node.is_error and not node.is_missing:
        inner = [x for x in node.children if x.has_error]
        if not inner:
            break
        node = inner[0]
    at = node.start_byte
    places = list(CONTINUED_ASSIGNMENT.finditer(source))
    if places:
        # Without the carriage returns at these places, is there still an error?
        other = CONTINUED_ASSIGNMENT.sub(lambda x: x[0].replace(b"\r\n", b"\n"), source)
        if not parser.parse(other).root_node.has_error:
            return "continued-assignment-with-crlf", places[0].start()
    # A NUL starts a comment for MATLAB. Is there still an error when it does here?
    if b"\0" in source and not parser.parse(source.replace(b"\0", b"%")).root_node.has_error:
        return "nul-starts-a-comment", source.index(b"\0")
    line = source.rfind(b"\n", 0, at) + 1
    if PARFOR_OPTION.match(source, line):
        return "parfor-option-is-an-expression", line
    return None, at


def explain(source, theirs, ours):
    """Give (cause or None, offset) for each place where the parser (ours) is not like MATLAB."""
    if theirs == ours:
        return []
    ours, places = whole_numbers(ours, source)
    found = [("number-takes-the-point", at) for at in places]
    one, two = theirs - ours, ours - theirs
    known = regions(source, one, two)
    found += sorted({(cause, start) for start, _, cause in known})
    inside = lambda fact: any(start <= fact[2] < stop for start, stop, _ in known)  # noqa: E731
    one = {x for x in one if not inside(x)}
    two = {x for x in two if not inside(x)}
    for matlab, parser, causes in operators(two, one):
        one.discard(matlab)
        two.discard(parser)
        for cause in causes:
            found.append((cause, matlab[2]))
    # MATLAB ends the line at a form feed or a vertical tab, so all after it is different.
    cause = "form-feed-in-a-line" if b"\f" in source or b"\v" in source else None
    found += [(cause, x[2]) for x in one | two]
    return found
