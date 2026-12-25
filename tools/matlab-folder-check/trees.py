"""Load the parsers, read what MATLAB found, and compare the trees of two parsers."""

import array
import collections
import ctypes

import facts
import tree_sitter

COLUMNS = 9
LOADED = []


def parser_of(library):
    """Load a parser. The process that does so keeps the file open until it ends."""
    loaded = ctypes.CDLL(library)
    LOADED.append(loaded)
    language = loaded.tree_sitter_matlab
    language.restype = ctypes.c_void_p
    capsule = ctypes.pythonapi.PyCapsule_New
    capsule.restype = ctypes.py_object
    capsule.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return tree_sitter.Parser(
        tree_sitter.Language(capsule(language(), b"tree_sitter.Language", None))
    )


def read_part(job, first):
    """Give number, source, facts of mtree or None, verdict and message of pcode for each file."""
    with open(job / "index.txt") as file:
        index = [tuple(map(int, line.split("\t"))) for line in file]
    with open(job / f"part{first}.txt", encoding="utf-8") as file:
        kinds = file.readline().rstrip("\n").split("\t")[1].split(" ")
        notes = dict((int(x[0]), x[1:]) for x in (y.rstrip("\n").split("\t") for y in file))
    table = job / f"part{first}"
    with open(table, "rb") as nodes, open(job / "files.bin", "rb") as data:
        while nodes.tell() < table.stat().st_size:
            number, count = array.array("i", nodes.read(8))
            cells = array.array("i", nodes.read(4 * COLUMNS * count))
            rows = [cells[n : n + COLUMNS] for n in range(0, COLUMNS * count, COLUMNS)]
            offset, length = index[number - 1]
            data.seek(offset)
            source = data.read(length)
            wrong, verdict, *message = notes[number]
            matlab = None if wrong else facts.of_mtree(source, kinds, rows)
            yield number, source, matlab, verdict, "".join(message)


def nodes_of(tree):
    """Give all nodes of a tree with field, type, place and flags."""
    found = []
    cursor = tree.walk()
    depth = 0
    while True:
        node = cursor.node
        found.append((
            depth, cursor.field_name, node.type, node.start_byte, node.end_byte,
            node.is_named, node.is_missing, node.is_error, node.is_extra,
        ))  # fmt: skip
        if cursor.goto_first_child():
            depth += 1
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return found
            depth -= 1


def change(source, trees, matlab):
    """Say how the tree of a later parser differs from the one of an earlier parser."""
    old, new = (tree.root_node.has_error for tree in trees)
    if old and new:
        return "both have an error", ""
    if old:
        return "the error is gone", ""
    if new:
        return "new error", ""
    one, two = (
        collections.Counter(x[1:5] for x in nodes_of(tree)) for tree in trees
    )  # fmt: skip
    kinds = " ".join(sorted({repr(x[1])[1:-1] for x in (one - two) + (two - one)}))
    if matlab is None:
        return "MATLAB rejects the file", kinds
    before, after = (len(matlab ^ facts.of_tree(source, tree.root_node)) for tree in trees)
    if before == after:
        return "as near to MATLAB", kinds
    return ("nearer to MATLAB" if after < before else "farther from MATLAB"), kinds
