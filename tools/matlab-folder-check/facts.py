"""Facts that a tree of tree-sitter-matlab and one of MATLAB's mtree both state.

A fact is a tuple: a group, a kind, and byte offsets. Two trees of one file agree
when they give the same set of facts.
"""

import re

BINARY = {
    "PLUS": "+", "MINUS": "-", "MUL": "*", "DIV": "/", "LDIV": "\\", "EXP": "^",
    "DOTMUL": ".*", "DOTDIV": "./", "DOTLDIV": ".\\", "DOTEXP": ".^",
    "AND": "&", "OR": "|", "ANDAND": "&&", "OROR": "||",
    "LT": "<", "GT": ">", "LE": "<=", "GE": ">=", "EQ": "==", "NE": "~=",
}  # fmt: skip
PREFIX = {"UMINUS": "-", "UPLUS": "+", "NOT": "~"}
POSTFIX = {"TRANS": "'", "DOTTRANS": ".'"}
NUMBERS = {"INT", "DOUBLE", "HEX", "BINARY"}
# Statements and blocks: from the keyword to the `end`.
SPANS = {
    "IF": "if", "SWITCH": "switch", "FOR": "for", "PARFOR": "parfor", "WHILE": "while",
    "TRY": "try", "SPMD": "spmd", "FUNCTION": "function", "CLASSDEF": "classdef",
    "PROPERTIES": "properties", "METHODS": "methods", "EVENTS": "events",
    "ENUMERATION": "enumeration", "ARGUMENTS": "arguments",
}  # fmt: skip
STARTS = {
    "ELSEIF": "elseif", "ELSE": "else", "CASE": "case", "OTHERWISE": "otherwise",
    "CATCH": "catch", "BREAK": "break", "RETURN": "return", "CONTINUE": "continue",
    "GLOBAL": "global", "PERSISTENT": "persistent",
}  # fmt: skip
CONDITIONS = {"IFHEAD", "ELSEIF", "WHILE", "SWITCH", "CASE"}
SECTIONS = {"PROPERTIES", "METHODS", "EVENTS", "ENUMERATION"}
# What mtree leaves out of the start of a method without a body.
SIGNATURE = re.compile(rb"(?:\[\s*(?:\]\s*)?)?")
# The title of a section. Alone on a line in a matrix or a cell, mtree has no node for it.
SECTION = re.compile(rb"%%(?=[ \t\r\n]|$)")
IDENTIFIER = re.compile(rb"[A-Za-z]\w*")


def comment_lines(source, start, end):
    """Give the first character that is not blank of each line of a comment."""
    found = []
    # The parser counts a byte order mark to a comment at the start of the file.
    at = 3 if start == 0 and source.startswith(b"\xef\xbb\xbf") else start
    while at < end:
        stop = at
        while stop < end and source[stop] not in b"\r\n":
            stop += 1
        first = at
        while first < stop and source[first] in b" \t\f\v":
            first += 1
        if first < stop:
            found.append(first)
        at = stop + 1
    return found


def of_mtree(source, kinds, rows):
    """Give the facts of a node table of mtree, or None for a file that mtree rejects."""
    facts = set()
    add = facts.add
    # The `<` and `&` between a class and its superclasses are no operators.
    heads = set()
    # Where a block that must have an `end` ends. A function that ends there has none.
    ends = {
        row[8] for row in rows
        if kinds[row[0] - 1] in ("COMMENT", "BLKCOM")
        or (kinds[row[0] - 1] in SPANS and kinds[row[0] - 1] != "FUNCTION")
    }  # fmt: skip
    for number, row in enumerate(rows, 1):
        kind = kinds[row[0] - 1]
        _, left, right, _, at, size, parent, first, last = row
        at -= 1
        first -= 1
        if kind == "CEXPR" or (parent in heads and kind in ("LT", "AND")):
            heads.add(number)
            continue
        above = kinds[rows[parent - 1][0] - 1] if parent else ""
        if kind == "ERR":
            return None
        if kind in CONDITIONS and left:
            item = rows[left - 1]
            add(("condition", "", item[7] - 1, item[8]))
        elif kind in ("FUNCTION", "PROTO"):
            head = rows[rows[left - 1][2] - 1]
            name = rows[head[1] - 1]
            add(("function name", "", name[4] - 1 + name[5]))
            for role, child in (("output", rows[left - 1][1]), ("input", head[2])):
                while child:
                    add((role, "", rows[child - 1][4] - 1))
                    child = rows[child - 1][3]
        if kind == "ANONID" and source[at : at + 1] == b"~":
            add(("ignored", "~", at))
        elif kind in ("ID", "ANONID", "FIELD"):
            for part in IDENTIFIER.finditer(source, at, at + size):
                add(("name", "", part.start(), part.end()))
        elif kind in NUMBERS:
            add(("number", "", at, at + size))
        elif kind == "STRING":
            add(("string", "", at, at + size))
        elif kind == "CHARVECTOR":
            add(("command argument" if above == "DCALL" else "string", "", at, at + size))
        elif kind == "BANG":
            # All of the line belongs to it, but the parser leaves out blanks at the end.
            add(("shell command", "", at, at + len(source[at : at + size].rstrip())))
            add(("statement", "", at))
        elif kind in ("COMMENT", "BLKCOM"):
            for place in comment_lines(source, at, max(at + size, last if kind == "BLKCOM" else 0)):
                add(("comment", "", place))
        elif kind == "COLON" and not left:
            add(("colon", "", at))
        elif kind == "COLON":
            add(("operator", ":", at, first, last))
        elif kind in BINARY:
            add(("operator", BINARY[kind], at, first, last))
        elif kind in PREFIX and left:
            add(("operator", PREFIX[kind], at, first, last))
        elif kind == "NOT":
            add(("ignored", "~", at))
        elif kind in POSTFIX:
            add(("operator", POSTFIX[kind], at, first, last))
        elif kind == "ANON":
            add(("operator", "@()", at, first, last))
        elif kind == "AT":
            add(("operator", "@", at, first, last))
        elif kind == "QUEST":
            add(("operator", "?", at))
        elif kind == "EQUALS" or (kind == "ARGUMENT" and size):
            # A property without a value also is an EQUALS, of size 0.
            if size:
                add(("assignment", "", at))
        elif kind == "NAMEVALUE":
            add(("name=value", "", at))
        elif kind in ("CALL", "SUBSCR", "LP") and size:
            add(("call or index", "(", at, last))
        elif kind == "CELL":
            add(("call or index", "{", at, last))
        elif kind in ("DOT", "DOTLP"):
            add(("dot", "", at))
        elif kind == "PARENS" and above != "SPMD":
            add(("parentheses", "", at, last))
        elif kind in ("LB", "LC"):
            add(("matrix or cell", "", at, last))
        elif kind == "ROW" and left:
            add(("row", "", first, last))
            child = left
            while child:
                item = rows[child - 1]
                if kinds[item[0] - 1] not in ("COMMENT", "BLKCOM"):
                    add(("element", "", item[7] - 1, item[8]))
                child = item[3]
        elif kind == "DCALL":
            add(("command", "", first))
            add(("statement", "", first))
        elif kind in SPANS:
            # Without an `end`, the last character is where the parser went on.
            ended = kind != "FUNCTION" or (
                re.search(rb"(?<!\w)end\Z", source[max(0, last - 4) : last]) and last not in ends
            )
            add(("block", SPANS[kind], at, last if ended else 0))
            if kind == "FUNCTION":
                add(("inside", above if above in ("METHODS", "FUNCTION") else "", at))
            if kind in SECTIONS:
                child = right
                while child:
                    item = rows[child - 1]
                    what = kinds[item[0] - 1]
                    if what not in ("COMMENT", "BLKCOM", "FUNCTION", "PROTO"):
                        add(("member", kind, item[7] - 1))
                    child = item[3]
        elif kind in STARTS:
            add(("keyword", STARTS[kind], at))
        elif kind in ("EXPR", "PRINT"):
            add(("statement", "", first))
        elif kind == "PROTO":
            add(("signature", "", first))
    return facts


def walk(node):
    """Give each node with its parent, in order."""
    cursor = node.walk()
    above = [None]
    while True:
        here = cursor.node
        yield here, above[-1]
        if cursor.goto_first_child():
            above.append(here)
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return
            above.pop()


def is_section_in_brackets(source, place, comment):
    """Say whether a line of a comment is the title of a section, in a matrix or a cell."""
    if not SECTION.match(source, place) or source.startswith(b"%{", comment.start_byte):
        return False
    if source[source.rfind(b"\n", 0, place) + 1 : place].strip():
        return False
    above = comment.parent
    while above is not None and above.type not in BODIES:
        if above.type in ("matrix", "cell"):
            return True
        above = above.parent
    return False


OPERATOR_NODES = {"binary_operator", "boolean_operator", "comparison_operator"}
COMPOUND = {
    "if_statement": "if", "switch_statement": "switch", "while_statement": "while",
    "try_statement": "try", "spmd_statement": "spmd", "function_definition": "function",
    "class_definition": "classdef", "properties": "properties", "methods": "methods",
    "events": "events", "enumeration": "enumeration", "arguments_statement": "arguments",
}  # fmt: skip
CLAUSES = {
    "elseif_clause": "elseif", "else_clause": "else", "case_clause": "case",
    "otherwise_clause": "otherwise", "catch_clause": "catch", "break_statement": "break",
    "return_statement": "return", "continue_statement": "continue",
    "global_operator": "global", "persistent_operator": "persistent",
}  # fmt: skip
HEADED = {
    "if_statement", "elseif_clause", "while_statement", "switch_statement", "case_clause",
}  # fmt: skip
BODIES = {"block", "source_file"}
NO_STATEMENTS = {*COMPOUND, *CLAUSES, "for_statement", "comment", "line_continuation"}
MEMBERS = {"property": "PROPERTIES", "enum": "ENUMERATION"}


def of_tree(source, root):
    """Give the facts of a tree of tree-sitter-matlab."""
    facts = set()
    add = facts.add
    for node, parent in walk(root):
        kind = node.type
        start, end = node.start_byte, node.end_byte
        if not node.is_named:
            above = parent.type if parent else ""
            if kind == "." and above in ("field_expression", "handle_operator"):
                add(("dot", "", start))
            elif kind == "=":
                outer = parent.parent.type if above == "default_value" else ""
                if above == "assignment" or outer == "property":
                    add(("assignment", "", start))
                elif above == "arguments":
                    add(("name=value", "", start))
            elif kind in ("(", "{") and above in ("function_call", "enum"):
                add(("call or index", kind, start, parent.end_byte))
            elif kind in ("get.", "set."):
                add(("name", "", start, start + 3))
            continue
        if parent is not None and parent.type in BODIES and kind not in NO_STATEMENTS:
            add(("statement", "", start))
        if kind in ("function_definition", "function_signature"):
            name = node.child_by_field_name("name")
            if name is not None:
                add(("function name", "", name.end_byte))
            for item in node.named_children:
                role = {"function_output": "output", "function_arguments": "input"}.get(item.type)
                if role:
                    items = item.named_children
                    if items and items[0].type == "multioutput_variable":
                        items = items[0].named_children
                    for one in items:
                        if one.type in ("identifier", "ignored_argument"):
                            add((role, "", one.start_byte))
        elif kind in HEADED:
            value = node.child_by_field_name("condition")
            if value is not None:
                add(("condition", "", value.start_byte, value.end_byte))
        if kind in ("identifier", "end_keyword"):
            add(("name", "", start, end))
            if parent.type == "events":
                add(("member", "EVENTS", start))
        elif kind == "command_name":
            if source[start : start + 1] == b"!":
                last = start + len(source[start : parent.end_byte].rstrip())
                add(("shell command", "", start, last))
                continue
            for part in IDENTIFIER.finditer(source, start, end):
                add(("name", "", part.start(), part.end()))
            if parent.named_child_count > 1 and any(
                item.type == "command_argument" for item in parent.named_children
            ):
                add(("command", "", start))
        elif kind == "command_argument":
            if source[parent.start_byte : parent.start_byte + 1] != b"!":
                add(("command argument", "", start, end))
        elif kind == "number":
            add(("number", "", start, end))
        elif kind == "string":
            add(("string", "", start, end))
        elif kind == "comment":
            for place in comment_lines(source, start, end):
                if not is_section_in_brackets(source, place, node):
                    add(("comment", "", place))
        elif kind == "spread_operator":
            add(("colon", "", start))
        elif kind == "range":
            marks = [item for item in node.children if item.type == ":"]
            for mark in marks:
                operand = mark.next_named_sibling
                while operand is not None and operand.type in ("line_continuation", "comment"):
                    operand = operand.next_named_sibling
                if operand is not None:
                    add(("operator", ":", mark.start_byte, start, operand.end_byte))
        elif kind in OPERATOR_NODES:
            for item in node.children:
                if not item.is_named:
                    add(("operator", item.type, item.start_byte, start, end))
        elif kind in ("unary_operator", "not_operator"):
            add(("operator", node.children[0].type, start, start, end))
        elif kind == "postfix_operator":
            mark = node.children[-1]
            add(("operator", mark.type, mark.start_byte, start, end))
        elif kind == "lambda":
            add(("operator", "@()", start, start, end))
        elif kind == "handle_operator":
            add(("operator", "@", start, start, end))
        elif kind == "metaclass_operator":
            add(("operator", "?", start))
        elif kind == "ignored_argument":
            add(("ignored", "~", start))
        elif kind == "parenthesis":
            add(("parentheses", "", start, end))
        elif kind == "line_continuation":
            # mtree gives the text after the dots as a comment.
            for place in comment_lines(source, start + 3, end)[:1]:
                if not {10, 13} & set(source[start:place]):
                    add(("comment", "", place))
        elif kind == "multioutput_variable" and parent.type == "function_output":
            pass
        elif kind in ("matrix", "cell", "multioutput_variable"):
            add(("matrix or cell", "", start, end))
        elif kind == "row":
            items = [
                item for item in node.named_children
                if item.type not in ("comment", "line_continuation")
            ]  # fmt: skip
            if items:
                add(("row", "", items[0].start_byte, items[-1].end_byte))
            for item in items:
                add(("element", "", item.start_byte, item.end_byte))
        elif kind == "for_statement":
            add(("block", node.children[0].type, start, end))
        elif kind in COMPOUND:
            ended = any(item.type in ("end", "endfunction") for item in node.children[-2:])
            if ended:
                end = max(item.end_byte for item in node.children[-2:] if item.type != "\n")
            add(("block", COMPOUND[kind], start, end if ended else 0))
            if kind == "function_definition":
                above = parent.type
                outer = parent.parent.type if above == "block" and parent.parent else ""
                inside = "METHODS" if above == "methods" else ""
                if outer == "function_definition" or above == "function_definition":
                    inside = "FUNCTION"
                add(("inside", inside, start))
        elif kind in CLAUSES:
            add(("keyword", CLAUSES[kind], start))
        elif kind == "function_signature":
            add(("signature", "", SIGNATURE.match(source, start).end()))
        if kind in MEMBERS:
            above = parent.type
            if above in ("properties", "enumeration"):
                add(("member", MEMBERS[kind], start))
    return facts
