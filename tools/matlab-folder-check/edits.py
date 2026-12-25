"""Edit a source and check that the edited tree is the one of a fresh parse.

An editor gives the parser its old tree and the place of the edit, and the parser uses
again what it can. The result must not depend on that.
"""

import random
import re
import zlib

# What is typed. All of it is written for this file.
PIECES = [b"\n", b" ", b"x", b"%", b"x = 1;\n", b"% x\n", b"end\n", b"'", b"(", b"]", b"...\n"]
BEFORE_A_BLOCK = [b"", b"\n", b" ", b"x; ", b"x\n", b";", b"% x\n"]
BLOCK = re.compile(rb"^[ \t]*%\{[ \t]*\r?$", re.MULTILINE)


def edits_of(source, name):
    """Give edits as start, end of the deleted text and new text, always the same for a file."""
    chance = random.Random(zlib.crc32(name.encode("utf-8", "replace")))
    length = len(source)

    def whole(at):
        """Do not stand inside a character of UTF-8."""
        while 0 < at < length and source[at] & 0xC0 == 0x80:
            at -= 1
        return at

    start = whole(chance.randint(0, length))
    found = [
        ("delete", start, whole(min(length, start + chance.randint(1, 30))), b""),
        ("insert", start, start, chance.choice(PIECES)),
    ]
    blocks = [x.start() for x in BLOCK.finditer(source)]
    # Few files have a block comment, so those get more edits.
    for turn in range(6 if blocks else 0):
        at = chance.choice(blocks)
        if chance.random() < 0.5:
            at = source.index(b"%", at)
        # Every other one takes only the line end, so that the block follows the last line.
        size = chance.randint(2, 40) if turn % 2 else 1 + (source[at - 2 : at] == b"\r\n")
        piece = chance.choice(BEFORE_A_BLOCK)
        found.append(("before a block", whole(max(0, at - size)), at, piece))
    return [x for x in found if x[1] < x[2] or x[3]]


def point(source, at):
    return source.count(b"\n", 0, at), at - (source.rfind(b"\n", 0, at) + 1)


def differences(parser, tree, source, edits, nodes_of):
    """Give the kind of each edit after which the tree is another one, and what differs."""
    found = []
    for kind, start, end, piece in edits:
        after = source[:start] + piece + source[end:]
        # An edit changes the tree, so it needs a copy.
        old = tree.copy()
        old.edit(
            start, end, start + len(piece),
            point(source, start), point(source, end), point(after, start + len(piece)),
        )  # fmt: skip
        fresh = parser.parse(after)
        one, two = nodes_of(parser.parse(after, old)), nodes_of(fresh)
        if one != two:
            if fresh.root_node.has_error:
                what = "error"
            elif [x[:3] for x in one] == [x[:3] for x in two]:
                what = "range"
            else:
                what = "node"
            found.append((kind, what))
    return found
