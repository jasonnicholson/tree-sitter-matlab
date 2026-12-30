import locale
from pathlib import Path
from unittest import TestCase

import tree_sitter
import tree_sitter_matlab


class TestLanguage(TestCase):
    def test_can_load_grammar(self):
        try:
            tree_sitter.Language(tree_sitter_matlab.language())
        except Exception:
            self.fail("Error loading Matlab grammar")

    def test_crlf_corpus_preserves_line_endings(self):
        corpus = Path(__file__).resolve().parents[3] / "test" / "corpus" / "crlf.txt"
        source = corpus.read_bytes()
        self.assertGreater(source.count(b"\r\n"), 0)
        self.assertEqual(source.count(b"\n"), source.count(b"\r\n"))
        # Some tests also have a lone CR.
        self.assertGreater(source.count(b"\r"), source.count(b"\r\n"))

    def test_embedded_nul_is_not_eof(self):
        # For MATLAB a NUL byte starts a comment up to the line end; the code after it still runs.
        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))
        for source in (b"pwd\x00\n", b"x = 1;\x00\ny = 2;"):
            with self.subTest(source=source):
                root = parser.parse(source).root_node
                self.assertFalse(root.has_error)
                self.assertIn("comment", [child.type for child in root.children])
                self.assertEqual(root.end_byte, len(source))
        root = parser.parse(b"x = 1;\x00\ny = 2;").root_node
        self.assertEqual([child.type for child in root.named_children], ["assignment", "comment", "assignment"])

    def test_only_ascii_white_space_is_blank(self):
        # MATLAB takes only ASCII white space as blanks: `disp x<space>y` has one argument when the
        # space is another one. The result must not depend on the locale, which Python takes from
        # the environment, nor on the system.
        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))

        def check(spaces):
            for space in spaces:
                with self.subTest(space=space):
                    root = parser.parse(f"disp x{space}y\n".encode()).root_node
                    self.assertFalse(root.has_error)
                    self.assertEqual(
                        [child.type for child in root.named_children[0].named_children],
                        ["command_name", "command_argument"],
                    )

        # A no-break space is white space for the C library of Windows, and U+10020 becomes a
        # space there when it is cut to 16 bits: test them in any locale.
        check(("\u00a0", "\U00010020"))
        saved = locale.setlocale(locale.LC_CTYPE)
        try:
            for name in ("C.UTF-8", "C.utf8", "en_US.UTF-8", "en_US.utf8"):
                try:
                    locale.setlocale(locale.LC_CTYPE, name)
                    break
                except locale.Error:
                    pass
            else:
                self.skipTest("no UTF-8 locale (C.UTF-8 or en_US.UTF-8) to test with")
            check(("\u00a0", "\u2000", "\u3000", "\U00010020"))
        finally:
            locale.setlocale(locale.LC_CTYPE, saved)

    def test_crlf_comment_ranges(self):
        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))
        lines = [
            b"% leading one",
            b"    % leading two",
            b"",
            b"% separate",
            b"function f",
            b"% help one",
            b"    % help two",
            b"",
            b"% body comment",
            b"x = 1;",
            b"end",
            b"",
        ]
        comment_ranges = []
        for newline in (b"\n", b"\r\n"):
            with self.subTest(newline=newline):
                source = newline.join(lines)
                root = parser.parse(source).root_node
                self.assertFalse(root.has_error)
                pending = [root]
                comments = []
                while pending:
                    node = pending.pop()
                    if node.type == "comment":
                        comments.append(node)
                    pending.extend(reversed(node.children))
                self.assertEqual(len(comments), 4)
                self.assertEqual(comments[0].text, newline.join(lines[:2]))
                self.assertEqual(comments[1].text, lines[3])
                self.assertEqual(comments[2].text, newline.join(lines[5:7]))
                self.assertEqual(comments[3].text, lines[8])
                for comment in comments:
                    self.assertEqual(
                        source[comment.start_byte : comment.end_byte], comment.text
                    )
                comment_ranges.append(
                    [(comment.start_point, comment.end_point) for comment in comments]
                )
        self.assertEqual(comment_ranges[0], comment_ranges[1])
        self.assertEqual(
            comment_ranges[0],
            [
                ((0, 0), (1, 17)),
                ((3, 0), (3, 10)),
                ((5, 0), (6, 14)),
                ((8, 0), (8, 14)),
            ],
        )

    def test_lf_cr_after_a_line_continuation(self):
        # MATLAB R2024b to R2026b read a \n\r as one line end: one row, and one command.
        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))
        for source, kind, count in (
            (b"x = [1 ...\n\r 2];", "row", 1),
            (b"foo a...\n\r b\n", "command", 1),
            (b"foo a ...\n%{\nb\n%}\n\r c\n", "command", 1),
        ):
            with self.subTest(source=source):
                root = parser.parse(source).root_node
                self.assertFalse(root.has_error)
                pending, found = [root], 0
                while pending:
                    node = pending.pop()
                    found += node.type == kind
                    pending.extend(node.children)
                self.assertEqual(found, count)

    def test_edit_before_a_block_comment(self):
        def point(source, offset):
            before = source[:offset]
            return before.count(b"\n"), offset - (before.rfind(b"\n") + 1)

        def nodes(node):
            yield node.type, node.start_byte, node.end_byte
            for child in node.children:
                yield from nodes(child)

        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))
        block = b"%{\nb\n%}\n"
        # Source, start and end of the deleted text, inserted text.
        edits = [
            (b"y = 1;\na\n" + block, 6, 9, b""),
            (b"y = 1;\r\na\r\n  " + block, 6, 11, b""),
            (b"a\ny = 1 ...\n" + block, 1, 12, b""),
            (b"y = 1; " + block, 6, 7, b"\n"),
            # A block comment after a line continuation and a lone CR.
            (b"x = [1 ...\r%{\nb\n%}\n 2", 19, 19, b"\n]"),
            # The range of a line continuation in a matrix.
            (b"x = [1 ...\n  + a];", 15, 16, b"b"),
            # A command that ends after a block comment and a `...`.
            (b"foo a...\n%{\nblk\n%}\n  ...\n\nx = 1;", 26, 26, b"\n"),
        ]
        for source, start, end, text in edits:
            with self.subTest(source=source, start=start, end=end, text=text):
                edited = source[:start] + text + source[end:]
                tree = parser.parse(source)
                tree.edit(
                    start,
                    end,
                    start + len(text),
                    point(source, start),
                    point(source, end),
                    point(edited, start + len(text)),
                )
                self.assertEqual(
                    list(nodes(parser.parse(edited, tree).root_node)),
                    list(nodes(parser.parse(edited).root_node)),
                )

    def test_a_block_ends_at_its_end(self):
        parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_matlab.language()))
        lines = [
            b"classdef c",
            b"    methods",
            b"        function f(obj)",
            b"        end; % f",
            b"        function g(obj)",
            b"            arguments",
            b"                obj",
            b"            end; % a",
            b"        end, % g",
            b"    end",
            b"end",
            b"",
        ]
        for newline in (b"\n", b"\r\n"):
            with self.subTest(newline=newline):
                root = parser.parse(newline.join(lines)).root_node
                self.assertFalse(root.has_error)
                ends = []
                pending = [root]
                while pending:
                    node = pending.pop()
                    if node.type in ("function_definition", "arguments_statement"):
                        ends.append((node.type, node.end_point))
                    pending.extend(reversed(node.children))
                self.assertEqual(
                    ends,
                    [
                        ("function_definition", (3, 11)),
                        ("function_definition", (8, 11)),
                        ("arguments_statement", (7, 15)),
                    ],
                )
