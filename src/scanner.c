#include "tree_sitter/parser.h"

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <wctype.h>

// Custom punctuation check for WASM compatibility
// ispunct() is not in tree-sitter's WASM allowed functions list
// https://github.com/tree-sitter/tree-sitter/blob/master/lib/src/wasm/stdlib-symbols.txt
static inline bool is_punct_char(const uint32_t chr)
{
    if (chr >= 0x80) {
        return false;
    }

    return (chr >= 33 && chr <= 47) || // !"#$%&'()*+,-./
           (chr >= 58 && chr <= 64) || // :;<=>?@
           (chr >= 91 && chr <= 96) || // [\]^_`
           (chr >= 123 && chr <= 126); // {|}~
}

enum TokenType {
    COMMENT,
    LINE_CONTINUATION,
    COMMAND_NAME,
    COMMAND_ARGUMENT,
    SINGLE_QUOTE_STRING_START,
    SINGLE_QUOTE_STRING_END,
    DOUBLE_QUOTE_STRING_START,
    DOUBLE_QUOTE_STRING_END,
    FORMATTING_SEQUENCE,
    ESCAPE_SEQUENCE,
    STRING_CONTENT,
    ENTRY_DELIMITER,
    MULTIOUTPUT_VARIABLE_START,
    IDENTIFIER,
    CATCH_IDENTIFIER,
    TRANSPOSE,
    CTRANSPOSE,
    EOF_TOKEN,
    UNCLOSED_BLOCK_COMMENT,
    BLOCK_COMMENT_END,
    BEFORE_BLOCK_COMMENT,
    NUMBER_POINT,
    ERROR_SENTINEL,
};

typedef struct
{
    bool is_inside_command;
    bool line_continuation;
    bool is_shell_scape;
    char string_delimiter;
    bool generate_entry_delimiter;
    bool is_line_start;
    // A comment starts the line after a `...`: a block comment there does not end the statement.
    bool is_after_continuation;
} Scanner;

static const char* const keywords[] = {
    "arguments", "break",       "case",       "catch",  "classdef", "continue", "else", "elseif",
    "end",       "enumeration", "events",     "for",    "function", "global",   "if",   "methods",
    "otherwise", "parfor",      "persistent", "return", "spmd",     "switch",   "try",  "while",
};
static const size_t keywords_size = sizeof(keywords) / sizeof(keywords[0]);

static inline void advance(TSLexer* lexer)
{
    lexer->advance(lexer, false);
}

static inline void skip(TSLexer* lexer)
{
    lexer->advance(lexer, true);
}

static inline bool consume_char(char chr, TSLexer* lexer)
{
    if (lexer->lookahead != chr) {
        return false;
    }
    advance(lexer);
    return true;
}

static inline bool is_eol(const uint32_t chr)
{
    return chr == '\n' || chr == '\r' || chr == ',' || chr == ';';
}

static inline bool is_shell_arg_terminator(TSLexer* lexer)
{
    return lexer->lookahead == ' ' || lexer->lookahead == '\n' || lexer->lookahead == '\r'
           || lexer->eof(lexer);
}

static inline bool iswspace_matlab(const uint32_t chr)
{
    return iswspace(chr) && chr != '\n' && chr != '\r';
}

static inline bool is_blank(const uint32_t chr)
{
    return chr == ' ' || chr == '\t';
}

static inline bool is_identifier(const uint32_t chr, const bool start)
{
    // isalpha or isdigit is SIGSEGVing os some UTF-8 chars, like U+10C6BD
    // (0xF48C9ABD), a file with just those bytes shows the problem.
    if (chr >= 0x80) {
        return false;
    }

    const bool alpha = iswalpha(chr);
    const bool numeric = !start && iswdigit(chr);
    const bool special = chr == '_';

    return alpha || numeric || special;
}

static inline void consume_identifier(TSLexer* lexer, char* buffer)
{
    size_t size = 0;
    if (is_identifier(lexer->lookahead, true)) {
        buffer[size] = (char) lexer->lookahead;
        advance(lexer);
        while (is_identifier(lexer->lookahead, false)) {
            if (size == 255) {
                buffer[0] = 0;
                return;
            }
            buffer[++size] = (char) lexer->lookahead;
            advance(lexer);
        }
        return;
    }
    buffer[0] = 0;
}

static inline int skip_whitespaces(TSLexer* lexer, uint32_t* count)
{
    // 0b001 -> something skipped
    // 0b010 -> newline skipped
    // 0b100 -> newline was at the end of skipped sequence
    int skipped = 0;
    while (!lexer->eof(lexer) && iswspace(lexer->lookahead)) {
        skipped &= 0b011;
        if (lexer->lookahead == '\n' || lexer->lookahead == '\r') {
            if ((skipped & 2) == 0) {
                // The place of a BEFORE_BLOCK_COMMENT. All other tokens mark their own end.
                lexer->mark_end(lexer);
            }
            skipped |= 0b111;
        } else {
            skipped |= 0b001;
        }
        (*count)++;
        skip(lexer);
    }
    return skipped;
}

static inline int consume_whitespaces(TSLexer* lexer)
{
    int skipped = 0;
    while (iswspace(lexer->lookahead)) {
        skipped &= 0b011;
        if (lexer->lookahead == '\n' || lexer->lookahead == '\r') {
            skipped |= 0b111;
        } else {
            skipped |= 0b001;
        }
        advance(lexer);
    }
    return skipped;
}

// Returns whether it took a line end. MATLAB also ends a line at a lone \r.
static inline bool consume_whitespaces_once(TSLexer* lexer)
{
    while (!lexer->eof(lexer) && iswspace(lexer->lookahead)) {
        if (lexer->lookahead == '\r') {
            advance(lexer);
            consume_char('\n', lexer);
            return true;
        }
        // Released MATLAB also takes a \n\r as one line end.
        if (lexer->lookahead == '\n') {
            advance(lexer);
            consume_char('\r', lexer);
            return true;
        }
        advance(lexer);
    }
    return false;
}

void* tree_sitter_matlab_external_scanner_create()
{
    Scanner* scanner = calloc(1, sizeof(Scanner));
    return scanner;
}

void tree_sitter_matlab_external_scanner_destroy(void* payload)
{
    if (payload != NULL) {
        free(payload);
    }
}

unsigned tree_sitter_matlab_external_scanner_serialize(void* payload, char* buffer)
{
    Scanner* scanner = (Scanner*) payload;
    buffer[0] = (char) scanner->is_inside_command;
    buffer[1] = (char) scanner->line_continuation;
    buffer[2] = (char) scanner->is_shell_scape;
    buffer[3] = scanner->string_delimiter;
    buffer[4] = (char) scanner->generate_entry_delimiter;
    buffer[5] = (char) scanner->is_line_start;
    buffer[6] = (char) scanner->is_after_continuation;
    return 7;
}

void tree_sitter_matlab_external_scanner_deserialize(
    void* payload,
    const char* buffer,
    unsigned length)
{
    Scanner* scanner = (Scanner*) payload;
    if (length == 7) {
        scanner->is_inside_command = buffer[0];
        scanner->line_continuation = buffer[1];
        scanner->is_shell_scape = buffer[2];
        scanner->string_delimiter = buffer[3];
        scanner->generate_entry_delimiter = buffer[4];
        scanner->is_line_start = buffer[5];
        scanner->is_after_continuation = buffer[6];
    }
}

static inline void consume_comment_line(TSLexer* lexer)
{
    while (lexer->lookahead != '\n' && lexer->lookahead != '\r' && !lexer->eof(lexer)) {
        advance(lexer);
    }
}

// Inside of a block comment, MATLAB also ends a line at a form feed or a vertical tab.
static inline bool is_block_line_end(const uint32_t chr)
{
    return chr == '\n' || chr == '\r' || chr == '\f' || chr == '\v';
}

static inline void consume_block_line(TSLexer* lexer)
{
    while (!is_block_line_end(lexer->lookahead) && !lexer->eof(lexer)) {
        advance(lexer);
    }
}

// Returns whether a line ended.
static inline bool consume_block_whitespaces(TSLexer* lexer)
{
    bool ended = false;
    while (iswspace_matlab(lexer->lookahead) || is_block_line_end(lexer->lookahead)) {
        ended = ended || is_block_line_end(lexer->lookahead);
        advance(lexer);
    }
    return ended;
}

// With the lexer on a `+` or `-` after a blank in a matrix or cell: whether the sign is binary,
// as in `[a + b]`. MATLAB takes it so when a space, a tab or `...` follows it.
static bool is_binary_sign(TSLexer* lexer)
{
    advance(lexer);
    if (lexer->lookahead == '.') {
        return consume_char('.', lexer) && consume_char('.', lexer) && consume_char('.', lexer);
    }
    return is_blank(lexer->lookahead);
}

// With the lexer at the first character after the indentation of the line after a `...` in a
// command: whether MATLAB ends the command there. A blank line or a line with only a line comment
// ends it, and so does a `,` or a `;` there. A block comment or any other text does not.
static bool is_end_of_continued_command(TSLexer* lexer)
{
    if (lexer->eof(lexer) || is_eol(lexer->lookahead)) {
        return true;
    }
    if (!consume_char('%', lexer)) {
        return false;
    }
    if (!consume_char('{', lexer)) {
        return true;
    }
    while (is_blank(lexer->lookahead)) {
        advance(lexer);
    }
    return !lexer->eof(lexer) && lexer->lookahead != '\n' && lexer->lookahead != '\r';
}

// A line continuation outside of a matrix takes its line end too.
static void take_line_end_of_continuation(Scanner* scanner, TSLexer* lexer)
{
    const bool is_new_line = consume_whitespaces_once(lexer);
    lexer->mark_end(lexer);
    // As in a matrix, note in the state that a comment, or in a command the `.` of an argument,
    // starts its line. After a lone \r, the column does not say so.
    while (is_blank(lexer->lookahead)) {
        advance(lexer);
    }
    scanner->is_line_start = is_new_line
                             && (lexer->lookahead == '%'
                                 || (scanner->is_inside_command && lexer->lookahead == '.'));
    scanner->is_after_continuation = is_new_line && lexer->lookahead == '%';
    if (scanner->is_inside_command && is_new_line && is_end_of_continued_command(lexer)) {
        scanner->is_inside_command = false;
        scanner->line_continuation = false;
    }
}

// Takes the white space up to the end of the line and that line end. Returns whether there was one.
static inline bool consume_rest_of_block_line(TSLexer* lexer)
{
    while (iswspace_matlab(lexer->lookahead) && !is_block_line_end(lexer->lookahead)) {
        advance(lexer);
    }
    if (consume_char('\r', lexer)) {
        consume_char('\n', lexer);
        return true;
    }
    // Released MATLAB also takes a \n\r as one line end.
    if (consume_char('\n', lexer)) {
        consume_char('\r', lexer);
        return true;
    }
    if (is_block_line_end(lexer->lookahead)) {
        advance(lexer);
        return true;
    }
    return false;
}

// With the lexer at the start of the next line of a row, after a `...` or a block comment that
// took the line end: whether an entry delimiter comes first. After the indentation of the line,
// the scan of an entry delimiter decides. A comment there still starts its line. Right after a
// `~`, what starts the line is its operand, as on one line, so no element ends.
static void go_on_with_row(Scanner* scanner, TSLexer* lexer, bool is_after_tilde)
{
    const bool is_indented = is_blank(lexer->lookahead);
    while (is_blank(lexer->lookahead)) {
        advance(lexer);
    }
    scanner->is_line_start = lexer->lookahead == '%';
    scanner->is_after_continuation = lexer->lookahead == '%';
    if (is_indented || is_after_tilde) {
        return;
    }

    const bool is_alpha = iswalpha(lexer->lookahead);
    const bool is_digit = iswdigit(lexer->lookahead);
    const bool is_meta = lexer->lookahead == '?' || lexer->lookahead == '@';
    const bool is_quote = lexer->lookahead == '\'' || lexer->lookahead == '"';
    const bool is_container = lexer->lookahead == '{' || lexer->lookahead == '['
                              || lexer->lookahead == '(';

    if (lexer->lookahead == '~') {
        advance(lexer);
        scanner->generate_entry_delimiter = lexer->lookahead != '=';
    } else if (lexer->lookahead == '+' || lexer->lookahead == '-') {
        scanner->generate_entry_delimiter = !is_binary_sign(lexer);
    } else if (is_alpha || is_digit || is_quote || is_container || is_meta) {
        scanner->generate_entry_delimiter = true;
    }
}

// With the lexer on a `%` after the indentation of a line: if a block comment starts there, takes
// it with the line end after its `%}` and returns true. Otherwise returns false.
static bool skip_block_comment(TSLexer* lexer)
{
    if (!consume_char('%', lexer) || !consume_char('{', lexer)
        || !consume_rest_of_block_line(lexer)) {
        return false;
    }
    int level = 1;
    while (level > 0 && !lexer->eof(lexer)) {
        consume_block_whitespaces(lexer);
        if (consume_char('%', lexer)) {
            if (consume_char('{', lexer)) {
                if (consume_block_whitespaces(lexer) || lexer->eof(lexer)) {
                    level++;
                    continue;
                }
            } else if (consume_char('}', lexer)) {
                if (level == 1 ? consume_rest_of_block_line(lexer)
                               : consume_block_whitespaces(lexer)) {
                    level--;
                    continue;
                }
            }
        }
        consume_block_line(lexer);
    }
    return level == 0;
}

// NOLINTNEXTLINE(*misc-no-recursion)
static bool scan_comment(
    Scanner* scanner,
    TSLexer* lexer,
    bool entry_delimiter,
    bool ctranspose,
    int skipped,
    bool line_start,
    bool is_error,
    bool is_after_continuation,
    bool is_after_tilde)
{
    const bool percent = lexer->lookahead == '%';
    if (!percent) {
        lexer->mark_end(lexer);
    }
    const bool line_continuation = lexer->lookahead == '.' && consume_char('.', lexer)
                                   && consume_char('.', lexer) && consume_char('.', lexer);
    const bool block = percent && consume_char('%', lexer) && consume_char('{', lexer);

    // Since we cannot look multiple chars ahead in the main function, this
    // ended up being handled here. It allows the correct detection of numbers
    // like .5 inside matrices/cells: [0 .5]. Right after a `~`, the number is its operand.
    if (entry_delimiter && !percent && !line_continuation) {
        if (iswdigit(lexer->lookahead) && !is_after_tilde) {
            lexer->result_symbol = ENTRY_DELIMITER;
            return true;
        }
        if (ctranspose && lexer->lookahead == '\'') {
            advance(lexer);
            lexer->result_symbol = CTRANSPOSE;
            lexer->mark_end(lexer);
            return true;
        }
        return false;
    }

    // We are inside a matrix/cell row and there is a line continuation, like this:
    // a = { 1 ...
    //       2 ...
    // }
    if (entry_delimiter && line_continuation) {
        // Up to the line end only: a blank line after it still ends the row.
        consume_comment_line(lexer);
        consume_whitespaces_once(lexer);

        lexer->mark_end(lexer);
        lexer->result_symbol = LINE_CONTINUATION;

        go_on_with_row(scanner, lexer, is_after_tilde);
        return true;
    }

    if (block) {
        // If it has things on the same line, before or after it, it's not a block, just a comment
        while (!lexer->eof(lexer) && iswspace_matlab(lexer->lookahead)) {
            advance(lexer);
        }

        if (skipped & 2) {
            // The line end is a token of its own and comes first. An empty token before it notes in
            // the state that the `%{` starts its line. If an edit takes the line end away, the
            // empty token goes too, the state is another one, and the parser does not use the old
            // comment again. During error recovery, an empty token would only be in the way.
            const bool alone = lexer->lookahead == '\n' || lexer->lookahead == '\r';
            if (line_start || !alone || is_error) {
                return false;
            }
            scanner->is_line_start = true;
            lexer->result_symbol = BEFORE_BLOCK_COMMENT;
            return true;
        }

        if (!line_start || (!consume_char('\n', lexer) && !consume_char('\r', lexer))) {
            consume_comment_line(lexer);
            lexer->result_symbol = COMMENT;
            lexer->mark_end(lexer);
            return true;
        }

        // The token is never empty, even if the file ends right after `%{`.
        lexer->mark_end(lexer);

        // Otherwise, find the matching closing block. A delimiter must be alone on its
        // line, and the end of the file also ends a line.
        int level = 1;
        // Whether the block ended with a line end, so that the lexer is at the next line.
        bool is_at_next_line = false;
        while (level > 0 && !lexer->eof(lexer)) {
            consume_block_whitespaces(lexer);
            if (consume_char('%', lexer)) {
                if (consume_char('{', lexer)) {
                    // The token ends here if the block is still open at the end of the file.
                    lexer->mark_end(lexer);
                    if (consume_block_whitespaces(lexer) || lexer->eof(lexer)) {
                        level++;
                        continue;
                    }
                } else if (consume_char('}', lexer)) {
                    lexer->mark_end(lexer);
                    if (level == 1) {
                        is_at_next_line = consume_rest_of_block_line(lexer);
                        if (is_at_next_line || lexer->eof(lexer)) {
                            level--;
                            continue;
                        }
                    } else if (consume_block_whitespaces(lexer) || lexer->eof(lexer)) {
                        level--;
                        continue;
                    }
                }
            }
            // Not a delimiter: the rest of the line is text, even if it ends in one, as in `% %}`.
            consume_block_line(lexer);
            lexer->mark_end(lexer);
        }

        // A block on the line after a `...`, outside of a command: the statement or the row goes
        // on after it, so the token takes its line end, as the `...` does. A blank line or a line
        // comment after it still ends the statement with its own line end.
        if (level == 0 && is_at_next_line && is_after_continuation && !scanner->is_inside_command) {
            lexer->mark_end(lexer);
            if (entry_delimiter) {
                go_on_with_row(scanner, lexer, is_after_tilde);
            } else {
                while (is_blank(lexer->lookahead)) {
                    advance(lexer);
                }
                scanner->is_line_start = lexer->lookahead == '%';
                scanner->is_after_continuation = lexer->lookahead == '%';
            }
        }

        // A block on the line after `...` in a command: the line after the block decides, as
        // after the `...`, whether the command goes on.
        if (level == 0 && (is_at_next_line || lexer->eof(lexer)) && scanner->is_inside_command) {
            while (is_blank(lexer->lookahead)) {
                advance(lexer);
            }
            scanner->is_line_start = lexer->lookahead == '%' || lexer->lookahead == '.';
            if (is_end_of_continued_command(lexer)) {
                scanner->is_inside_command = false;
                scanner->line_continuation = false;
            }
        }

        // If the file ended with a block still open, the grammar expects a closing
        // delimiter that never comes, so the tree gets a missing `%}`.
        lexer->result_symbol = level == 0 ? COMMENT : UNCLOSED_BLOCK_COMMENT;
        return true;
    }

    if (percent || line_continuation) {
        consume_comment_line(lexer);
        lexer->mark_end(lexer);

        if (!line_continuation) {
            lexer->result_symbol = COMMENT;
            if (consume_char('\r', lexer)) {
                consume_char('\n', lexer);
            } else {
                advance(lexer);
            }
        } else {
            lexer->result_symbol = LINE_CONTINUATION;
            take_line_end_of_continuation(scanner, lexer);
            return true;
        }

        // Merges consecutive comments into one token, unless they are
        // separated by a newline.
        while (!lexer->eof(lexer) && (lexer->lookahead == ' ' || lexer->lookahead == '\t')) {
            advance(lexer);
        }

        if (lexer->lookahead == '%') {
            return scan_comment(scanner, lexer, false, false, 0, true, false, false, false);
        }

        return true;
    }

    if (ctranspose && lexer->lookahead == '\'') {
        advance(lexer);
        lexer->mark_end(lexer);
        lexer->result_symbol = CTRANSPOSE;
        return true;
    }

    return false;
}

/// Whether `name.seg.seg word` is what follows, with the lexer right after the first `.`.
/// MATLAB rejects such a statement (a dotted name cannot be a command), but it reports the
/// error on that line only and goes on: reading it as a command keeps the error on its line
/// instead of fusing it with the next one.
static bool is_dotted_command(TSLexer* lexer)
{
    for (;;) {
        char segment[256] = {0};
        consume_identifier(lexer, segment);
        if (segment[0] == 0) {
            return false;
        }
        if (lexer->lookahead != '.') {
            break;
        }
        advance(lexer);
    }
    if (!iswspace_matlab(lexer->lookahead)) {
        return false;
    }
    while (iswspace_matlab(lexer->lookahead)) {
        advance(lexer);
    }
    char word[256] = {0};
    consume_identifier(lexer, word);
    if (word[0] == 0) {
        return false;
    }
    // A keyword closes or continues a one-line block: `if x, a.b end`.
    for (size_t i = 0; i < keywords_size; i++) {
        if (strcmp(keywords[i], word) == 0) {
            return false;
        }
    }
    return true;
}

// With the lexer after the `{` or the `.` of `c {2} = 5` or `s .a = 5`: whether MATLAB reads an
// assignment or an expression there, and no command. That is so when a `=` comes outside of
// brackets and quotes before anything that makes a command: a `;` or a `...` anywhere, also in
// quotes, a comment, a `,` or a closing bracket outside of brackets, or a `=` inside of them. Each
// `'` and `"` starts or ends a quote. The scan ends at the first `;`, so a line takes linear time.
static bool has_equals_on_line(TSLexer* lexer, int depth)
{
    char quote = 0;
    int dots = 0;
    while (!lexer->eof(lexer) && lexer->lookahead != '\n' && lexer->lookahead != '\r') {
        const uint32_t chr = lexer->lookahead;
        dots = chr == '.' ? dots + 1 : 0;
        if (dots == 3 || chr == ';') {
            return false;
        }
        if (quote != 0) {
            if (chr == (uint32_t) quote) {
                quote = 0;
            }
        } else if (chr == '"' || chr == '\'') {
            quote = (char) chr;
        } else if (chr == '(' || chr == '[' || chr == '{') {
            depth++;
        } else if (chr == ')' || chr == ']' || chr == '}') {
            if (depth == 0) {
                return false;
            }
            depth--;
        } else if (chr == '%' || chr == 0 || (depth == 0 && chr == ',')) {
            // A NUL byte starts a comment, as `%` does.
            return false;
        } else if (chr == '=') {
            return depth == 0;
        }
        advance(lexer);
    }
    return false;
}

static bool scan_command(
    Scanner* scanner,
    TSLexer* lexer,
    const bool* valid_symbols,
    const bool is_catch_identifier)
{
    // Special case: shell escape
    if (lexer->lookahead == '!') {
        advance(lexer);
        while (iswspace_matlab(lexer->lookahead)) {
            advance(lexer);
        }
        while (!is_shell_arg_terminator(lexer)) {
            advance(lexer);
        }
        lexer->result_symbol = COMMAND_NAME;
        lexer->mark_end(lexer);
        while (iswspace_matlab(lexer->lookahead)) {
            advance(lexer);
        }
        scanner->is_inside_command = lexer->lookahead != '\n' && lexer->lookahead != '\r'
                                     && !lexer->eof(lexer);
        scanner->is_shell_scape = scanner->is_inside_command;
        return true;
    }

    if (!is_identifier(lexer->lookahead, true)) {
        return false;
    }

    char buffer[256] = {0};
    consume_identifier(lexer, buffer);
    lexer->mark_end(lexer);
    const char* allowed_commands[] = {"methods", "arguments", "enumeration", "events"};
    if (buffer[0] != 0) {
        if (lexer->lookahead == '.') {
            // Since it is not followed by a space, it cannot be a command.
            if ((strcmp("get", buffer) == 0 || strcmp("set", buffer) == 0)) {
                return false;
            }
            // so it is ok to consume to identify a line continuation
            const bool first_dot = consume_char('.', lexer);
            const bool second_dot = first_dot && consume_char('.', lexer);
            if (second_dot && consume_char('.', lexer)) {
                // If it is a keyword, yield to the internal scanner
                for (size_t i = 0; i < keywords_size; i++) {
                    if (strcmp(keywords[i], buffer) == 0) {
                        if (strcmp("enumeration", buffer) == 0) {
                            goto check_enumeration;
                        }
                        return false;
                    }
                }
            }
            if (first_dot && !second_dot && is_dotted_command(lexer)) {
                // The token is the first name only: the arguments follow as command
                // arguments, the first of them the rest of the dotted name.
                lexer->result_symbol = COMMAND_NAME;
                scanner->is_inside_command = true;
                return true;
            }
            lexer->result_symbol = IDENTIFIER;
            return true;
        }
        // The following keywords are allowed as commands if they get 1 argument
        for (unsigned i = 0; i < sizeof(allowed_commands) / sizeof(allowed_commands[0]); i++) {
            if (strcmp(allowed_commands[i], buffer) == 0) {
                goto check_command_for_argument;
            }
        }
        for (unsigned i = 0; i < keywords_size; i++) {
            if (strcmp(keywords[i], buffer) == 0) {
                return false;
            }
        }
    }
    goto skip_command_check;

check_enumeration: {
    const int skipped = consume_whitespaces(lexer);
    if (skipped & 2) {
        // enumeration can be a function
        if (lexer->lookahead == '(') {
            lexer->result_symbol = IDENTIFIER;
            return true;
        }
    }
    return false;
}

check_command_for_argument:
    // If this is a keyword-command, check if it has an argument.
    // If it has no arguments, this is a keyword, not a command.
    lexer->result_symbol = COMMAND_NAME;
    while (!lexer->eof(lexer) && iswspace_matlab(lexer->lookahead)) {
        advance(lexer);
    }
    if (is_identifier(lexer->lookahead, true)) {
        scanner->is_inside_command = true;
        return true;
    }
    return false;

skip_command_check:
    // First case: found an end-of-line already, so this is a command for sure.
    // example:
    // pwd
    // pwd;
    // pwd,
    if (is_eol(lexer->lookahead) || lexer->eof(lexer)) {
        lexer->result_symbol = is_catch_identifier ? CATCH_IDENTIFIER : COMMAND_NAME;
        return true;
    }

    // `catch err%comment`: the comment does not change the caught name. A NUL starts one too.
    if (is_catch_identifier
        && (lexer->lookahead == '%' || (lexer->lookahead == 0 && !lexer->eof(lexer)))) {
        lexer->result_symbol = CATCH_IDENTIFIER;
        return true;
    }

    // If it's not followed by a space or a tab, it may be something else, like A'
    // for example. Or A+2.
    if (!is_blank(lexer->lookahead)) {
        lexer->result_symbol = IDENTIFIER;
        return true;
    }

    // If followed by a line continuation, look after it
    const int skipped = consume_whitespaces(lexer);
    if (skipped & 2) {
        // `catch e `
        if (is_catch_identifier) {
            lexer->result_symbol = CATCH_IDENTIFIER;
            return true;
        }
        // Command followed by spaces then newline
        scanner->is_inside_command = false;
        lexer->result_symbol = COMMAND_NAME;
        return true;
    }
    // A line continuation before the first argument: skip it and decide on what
    // follows it on the next line. The token still ends after the name, so the
    // continuation is left for the parser.
    const bool is_dot = consume_char('.', lexer);
    const bool is_dot_parenthesis = is_dot && lexer->lookahead == '(';
    // `s .a = 5` is an assignment, `s .a` a command.
    if (is_dot && is_identifier(lexer->lookahead, true)) {
        lexer->result_symbol = has_equals_on_line(lexer, 0) ? IDENTIFIER : COMMAND_NAME;
        scanner->is_inside_command = lexer->result_symbol == COMMAND_NAME;
        return true;
    }
    if (is_dot && consume_char('.', lexer) && consume_char('.', lexer)) {
        bool is_line_comment = false;
        for (;;) {
            consume_comment_line(lexer);
            consume_whitespaces_once(lexer);
            while (!lexer->eof(lexer) && iswspace_matlab(lexer->lookahead)) {
                advance(lexer);
            }
            // A block comment does not end the statement, a line comment does.
            while (lexer->lookahead == '%' && !is_line_comment) {
                is_line_comment = !skip_block_comment(lexer);
                while (!lexer->eof(lexer) && iswspace_matlab(lexer->lookahead)) {
                    advance(lexer);
                }
            }
            if (is_line_comment || !consume_char('.', lexer)) {
                break;
            }
            // Another `...`, or a `.` that is never the start of an argument for MATLAB: `q ...`
            // and `.first(1)` on the next line are `q.first(1)`, and `./b` divides.
            if (!consume_char('.', lexer) || !consume_char('.', lexer)) {
                lexer->result_symbol = IDENTIFIER;
                return true;
            }
        }

        // Nothing follows: a command without arguments. A NUL byte starts a comment.
        if (is_line_comment || is_eol(lexer->lookahead) || lexer->eof(lexer)
            || lexer->lookahead == '%' || lexer->lookahead == 0) {
            scanner->is_inside_command = false;
            lexer->result_symbol = COMMAND_NAME;
            return true;
        }

        // Anything else goes on with the statement: after `name ...`, MATLAB never reads a
        // command, so `q ...` and `-1` on the next line are `q - 1`.
        if (!is_catch_identifier) {
            lexer->result_symbol = IDENTIFIER;
            return true;
        }
    }

    // If it is followed by a space, it doesn't mean it's a command yet.
    // It could be A + 2 or A = 2. Let's check what is the first char after
    // all whitespaces. We mark it already as this is the right place, and we
    // only need to make sure this is a command and not something else from
    // this point on.
    lexer->result_symbol = COMMAND_NAME;
    while (!lexer->eof(lexer) && iswspace_matlab(lexer->lookahead)) {
        advance(lexer);
    }

    // Check for end-of-line again, since it may be that the user just put a
    // space at the end, like `pwd ;`. A NUL byte starts a comment, as `%` does.
    if (is_eol(lexer->lookahead) || lexer->eof(lexer) || lexer->lookahead == '%'
        || lexer->lookahead == 0) {
        if (is_catch_identifier && (skipped & 4) == 0) {
            lexer->result_symbol = CATCH_IDENTIFIER;
            return true;
        }
        // `drawnow ;` is the name alone: the `;` or `,` ends the statement.
        // After `cd .` or `cd ..` the dots are an argument that the line continuation test took.
        scanner->is_inside_command = is_dot
                                     || (!lexer->eof(lexer) && lexer->lookahead != ';'
                                         && lexer->lookahead != ',');
        return true;
    }

    // `s .(n) = 1` is a command for MATLAB, whatever follows, but with a blank after the
    // parenthesis, `s .( n) = 1` is an assignment.
    if (is_dot_parenthesis) {
        advance(lexer);
        if (is_blank(lexer->lookahead)) {
            lexer->result_symbol = IDENTIFIER;
            return true;
        }
        scanner->is_inside_command = true;
        return true;
    }

    // The first char of the first argument cannot be /=()/
    if (lexer->lookahead == '=' || lexer->lookahead == '(' || lexer->lookahead == ')') {
        lexer->result_symbol = IDENTIFIER;
        return true;
    }

    // If it is a single quote or a Ctrl-Z, it is a command.
    if (lexer->lookahead == '\'' || lexer->lookahead == 0x1A) {
        scanner->is_inside_command = true;
        return true;
    }

    // If it is an identifier char, then it's a command
    if (is_identifier(lexer->lookahead, false)) {
        scanner->is_inside_command = true;
        return true;
    }

    // If it is a char greater than 0xC0, then assume it's a valid UTF-8
    // char, and that this is a command.
    if (lexer->lookahead >= 0xC0) {
        scanner->is_inside_command = true;
        return true;
    }

    // Let's now consider punctuation marks.
    if (is_punct_char(lexer->lookahead)) {
        // In this case, we advance and look at what comes next too.
        const uint32_t first = lexer->lookahead;
        advance(lexer);
        const uint32_t second = lexer->lookahead;

        // If it's the end-of-line, then it's a command.
        // `first` is past mark_end, so an argument is still pending even at EOF.
        if (is_eol(second) || lexer->eof(lexer)) {
            scanner->is_inside_command = true;
            return true;
        }

        // `c {2} = 5` is an assignment, `c {2}` a command.
        if (first == '{' && !is_dot) {
            if (has_equals_on_line(lexer, 1)) {
                lexer->result_symbol = IDENTIFIER;
                return true;
            }
            scanner->is_inside_command = true;
            return true;
        }

        if (iswspace_matlab(second)) {
            // If it is a space, then it depends on what we have, since
            // `disp + ;` is a valid command but `disp + 2;` isn't.
            const char operators[] = {
                '!',
                '&',
                '*',
                '+',
                '-',
                '/',
                ':',
                '<',
                '>',
                '@',
                '\\',
                '^',
                '|',
            };
            bool is_invalid = false;
            for (size_t i = 0; i < sizeof(operators); i++) {
                if (first == (uint32_t) operators[i]) {
                    is_invalid = true;
                    break;
                }
            }
            // If it is an operator, this can only be a command if there
            // are no further arguments.
            if (is_invalid) {
                advance(lexer);
                while (iswspace_matlab(lexer->lookahead)) {
                    advance(lexer);
                }
                // `first` is past mark_end, so an argument is still pending even at EOF.
                scanner->is_inside_command = is_eol(lexer->lookahead) || lexer->eof(lexer);
                lexer->result_symbol = scanner->is_inside_command ? COMMAND_NAME : IDENTIFIER;
                return true;
            }

            // If it's not an operator, then this is a command.
            scanner->is_inside_command = true;
            return true;
        }

        // Now we check for the rest of the operators.
        // Since they have 2 digits, it matters if the next is a space or a tab.
        advance(lexer);

        if (!is_blank(lexer->lookahead)) {
            scanner->is_inside_command = true;
            return true;
        }

        const char operators[][2] = {
            {'&', '&'},
            {'|', '|'},
            {'=', '='},
            {'~', '='},
            {'<', '='},
            {'>', '='},
            {'.', '+'},
            {'.', '-'},
            {'.', '*'},
            {'.', '/'},
            {'.', '\\'},
            {'.', '^'},
        };

        for (int i = 0; i < 12; i++) {
            if ((uint32_t) operators[i][0] == first && (uint32_t) operators[i][1] == second) {
                lexer->result_symbol = IDENTIFIER;
                return true;
            }
        }

        scanner->is_inside_command = true;
        return true;
    }

    return false;
}

static bool scan_command_argument(Scanner* scanner, TSLexer* lexer)
{
    // If this is a shell escape command, we just break arguments in spaces
    // since we don't know what shell it is.
    if (scanner->is_shell_scape) {
        if (lexer->eof(lexer)) {
            return false;
        }

        while (!is_shell_arg_terminator(lexer)) {
            advance(lexer);
        }
        lexer->result_symbol = COMMAND_ARGUMENT;
        lexer->mark_end(lexer);
        while (iswspace_matlab(lexer->lookahead)) {
            advance(lexer);
        }
        if (lexer->lookahead == '\n' || lexer->lookahead == '\r' || lexer->eof(lexer)) {
            scanner->is_inside_command = false;
            scanner->is_shell_scape = false;
        }
        return true;
    }

    // Avoids infinite loop when the argument is right before the eof.
    if (lexer->eof(lexer)) {
        return false;
    }

    bool quote = false;
    int32_t parens = 0;
    bool consumed = false;

    while (!lexer->eof(lexer)) {
        // No matter what, found new line
        const bool cond1 = lexer->lookahead == '\n' || lexer->lookahead == '\r';
        // No quotes, no parens, found $._end_of_line or space
        const bool cond2 = !quote && parens == 0
                           && (is_eol(lexer->lookahead) || iswspace_matlab(lexer->lookahead));
        // Inside parens, no quotes, found ;
        const bool cond3 = !quote && parens != 0 && lexer->lookahead == ';';
        if (cond1 || cond2 || cond3) {
            lexer->result_symbol = COMMAND_ARGUMENT;
            lexer->mark_end(lexer);

            while (iswspace_matlab(lexer->lookahead)) {
                advance(lexer);
            }

            if (is_eol(lexer->lookahead) || lexer->eof(lexer) || cond1) {
                scanner->line_continuation = false;
                scanner->is_inside_command = false;
            }

            return true;
        }

        // Line comment, finish. A NUL byte also starts one.
        const bool is_nul = lexer->lookahead == 0 && !lexer->eof(lexer);
        if ((!quote || (quote && parens != 0)) && (lexer->lookahead == '%' || is_nul)) {
            scanner->is_inside_command = false;
            scanner->line_continuation = false;
            if (consumed) {
                lexer->result_symbol = COMMAND_ARGUMENT;
                lexer->mark_end(lexer);
                return true;
            }
            if (is_nul) {
                consume_comment_line(lexer);
                lexer->mark_end(lexer);
                lexer->result_symbol = COMMENT;
                return true;
            }
            return scan_comment(scanner, lexer, false, false, 0, false, false, false, false);
        }

        // Line continuation
        if ((!quote || (quote && parens != 0)) && lexer->lookahead == '.') {
            lexer->result_symbol = COMMAND_ARGUMENT;
            lexer->mark_end(lexer);
            advance(lexer);
            if (lexer->lookahead == '.') {
                advance(lexer);
                if (lexer->lookahead == '.') {
                    if (consumed) {
                        scanner->line_continuation = true;
                    } else {
                        consume_comment_line(lexer);
                        lexer->result_symbol = LINE_CONTINUATION;
                        lexer->mark_end(lexer);
                        // On the line after `a...`, as the first `...` did.
                        if (scanner->line_continuation) {
                            take_line_end_of_continuation(scanner, lexer);
                        } else if (consume_whitespaces_once(lexer)) {
                            while (is_blank(lexer->lookahead)) {
                                advance(lexer);
                            }
                            scanner->is_line_start = lexer->lookahead == '%';
                            scanner->is_inside_command = !is_end_of_continued_command(lexer);
                        }
                    }
                    return true;
                }
                consumed = true;
                continue;
            }
            consumed = true;
            continue;
        }

        if ((lexer->lookahead == '(' || lexer->lookahead == '[' || lexer->lookahead == '{')
            && (!quote || (quote && parens != 0))) {
            parens++;
        }

        if ((lexer->lookahead == ')' || lexer->lookahead == ']' || lexer->lookahead == '}')
            && (!quote || (quote && parens != 0))) {
            parens--;
        }

        if (lexer->lookahead == '\'') {
            quote = !quote;
        }

        advance(lexer);
        consumed = true;
    }

    // Mark as argument so the scanner doesnt get called again in an infinite
    // loop.
    if (lexer->eof(lexer)) {
        scanner->line_continuation = false;
        scanner->is_inside_command = false;
        lexer->result_symbol = COMMAND_ARGUMENT;
        lexer->mark_end(lexer);
        return true;
    }

    return false;
}

static bool scan_string_open(Scanner* scanner, TSLexer* lexer)
{
    switch (lexer->lookahead) {
    case '"':
        scanner->string_delimiter = '"';
        advance(lexer);
        lexer->result_symbol = DOUBLE_QUOTE_STRING_START;
        lexer->mark_end(lexer);
        return true;
    case '\'':
        scanner->string_delimiter = '\'';
        advance(lexer);
        lexer->result_symbol = SINGLE_QUOTE_STRING_START;
        lexer->mark_end(lexer);
        // A single quote string has to be ended in the same line.
        while (!lexer->eof(lexer) && lexer->lookahead != '\n') {
            if (lexer->lookahead == '\'') {
                return true;
            }
            advance(lexer);
        }
        return false;
    default:
        return false;
    }
}

static bool scan_string_close(Scanner* scanner, TSLexer* lexer)
{
    if (lexer->lookahead == scanner->string_delimiter) {
        advance(lexer);
        if (lexer->lookahead == scanner->string_delimiter) {
            advance(lexer);
            lexer->result_symbol = STRING_CONTENT;
            goto content;
        }
        lexer->result_symbol = scanner->string_delimiter == '"' ? DOUBLE_QUOTE_STRING_END
                                                                : SINGLE_QUOTE_STRING_END;
        lexer->mark_end(lexer);
        scanner->string_delimiter = 0;
        return true;
    }

    // This means this string is not properly terminated.
    if (lexer->lookahead == '\n' || lexer->lookahead == '\r' || lexer->eof(lexer)) {
        scanner->string_delimiter = 0;
        return false;
    }

    if (lexer->lookahead == '%') {
        advance(lexer);

        if (lexer->lookahead == '%') {
            advance(lexer);
            lexer->result_symbol = FORMATTING_SEQUENCE;
            lexer->mark_end(lexer);
            return true;
        }

        const char* valid_tokens = "1234567890.-+ #btcdeEfgGosuxX";
        const char* end_tokens = "cdeEfgGosuxX";
        while (!lexer->eof(lexer) && lexer->lookahead != '\n' && lexer->lookahead != '\r') {
            bool is_valid = false;
            for (size_t i = 0; i < strlen(valid_tokens); i++) {
                if ((int32_t) valid_tokens[i] == lexer->lookahead) {
                    is_valid = true;
                    break;
                }
            }

            if (!is_valid) {
                lexer->result_symbol = STRING_CONTENT;
                goto content;
            }

            for (int i = 0; i < 12; i++) {
                if (end_tokens[i] == lexer->lookahead) {
                    advance(lexer);
                    lexer->result_symbol = FORMATTING_SEQUENCE;
                    lexer->mark_end(lexer);
                    return true;
                }
            }

            advance(lexer);
        }

        scanner->string_delimiter = 0;
        return false;
    }

    if (lexer->lookahead == '\\') {
        advance(lexer);

        if (lexer->lookahead == 'x') {
            advance(lexer);
            while (!lexer->eof(lexer)) {
                const char* hexa_chars = "1234567890abcdefABCDEF";
                bool is_valid = false;
                for (int i = 0; i < 22; i++) {
                    if (hexa_chars[i] == lexer->lookahead) {
                        is_valid = true;
                        break;
                    }
                }

                if (!is_valid) {
                    lexer->result_symbol = ESCAPE_SEQUENCE;
                    lexer->mark_end(lexer);
                    return true;
                }

                advance(lexer);
            }
        }

        if (lexer->lookahead >= '0' && lexer->lookahead <= '7') {
            while (lexer->lookahead >= '0' && lexer->lookahead <= '7' && !lexer->eof(lexer)) {
                advance(lexer);
            }

            lexer->result_symbol = ESCAPE_SEQUENCE;
            lexer->mark_end(lexer);
            return true;
        }

        const char* escapes = "abfnrtv\\";
        bool is_valid = false;
        for (int i = 0; i < 8; i++) {
            if (escapes[i] == lexer->lookahead) {
                is_valid = true;
                break;
            }
        }

        if (is_valid) {
            advance(lexer);
            lexer->result_symbol = ESCAPE_SEQUENCE;
            lexer->mark_end(lexer);
            return true;
        }
    }

content:
    while (lexer->lookahead != '\n' && lexer->lookahead != '\r' && !lexer->eof(lexer)) {
        // In MATLAB '' and "" are valid inside their own kind: 'It''s ok' "He said ""it's ok"""
        if (lexer->lookahead == scanner->string_delimiter) {
            lexer->result_symbol = STRING_CONTENT;
            lexer->mark_end(lexer);
            advance(lexer);
            if (lexer->lookahead != scanner->string_delimiter) {
                return true;
            }
            advance(lexer);
            continue;
        }

        // The scanner will be called again, and this time we will match in the if
        // before this while.
        if (lexer->lookahead == '%' || lexer->lookahead == '\\') {
            lexer->result_symbol = STRING_CONTENT;
            lexer->mark_end(lexer);
            advance(lexer);
            if (lexer->lookahead == scanner->string_delimiter || iswspace_matlab(lexer->lookahead)) {
                goto content;
            }
            return true;
        }

        advance(lexer);
    }

    // Mark end of content here and end of string on next call. This is an
    // unterminated string and it's better to wrongly finish it here, otherwise
    // the error will appear god knows how many lines after this and it will be
    // hard for the user to understand what went wrong.
    if (lexer->lookahead == '\n' || lexer->lookahead == '\r' || lexer->eof(lexer)) {
        lexer->result_symbol = STRING_CONTENT;
        lexer->mark_end(lexer);
        return true;
    }

    scanner->string_delimiter = 0;
    return false;
}

static inline bool scan_multioutput_var_start(TSLexer* lexer)
{
    advance(lexer);
    lexer->result_symbol = MULTIOUTPUT_VARIABLE_START;
    lexer->mark_end(lexer);

    // We can have arrays inside function calls inside the multi-output variable, so we have to keep
    // track.
    unsigned sb_count = 0;

    while (!lexer->eof(lexer)) {
        // NOLINTNEXTLINE(*misc-redundant-expression)
        if (consume_char('.', lexer) && consume_char('.', lexer) && consume_char('.', lexer)) {
            consume_comment_line(lexer);
            advance(lexer);
        }

        if (lexer->lookahead == '[') {
            sb_count++;
            advance(lexer);
        }

        if (lexer->lookahead != ']') {
            advance(lexer);
        } else if (sb_count > 0) {
            sb_count--;
            advance(lexer);
        } else {
            break;
        }
    }

    if (lexer->lookahead != ']') {
        return false;
    }

    advance(lexer);

    // Whether the lexer is on the line after a `...`, where a block comment can come.
    bool is_continued_line = false;
    while (!lexer->eof(lexer)) {
        // NOLINTNEXTLINE(*misc-redundant-expression)
        if (consume_char('.', lexer) && consume_char('.', lexer) && consume_char('.', lexer)) {
            consume_comment_line(lexer);
            // The whole line end, also a \r\n.
            if (consume_char('\r', lexer)) {
                consume_char('\n', lexer);
            } else {
                advance(lexer);
            }
            is_continued_line = true;
        } else if (is_continued_line && lexer->lookahead == '%') {
            if (!skip_block_comment(lexer)) {
                return false;
            }
        } else if (iswspace_matlab(lexer->lookahead)) {
            advance(lexer);
        } else {
            break;
        }
    }

    if (lexer->lookahead == '=') {
        advance(lexer);
        if (lexer->lookahead != '=') {
            return true;
        }
    }

    return false;
}

static bool scan_identifier(TSLexer* lexer);
static bool scan_entry_delimiter(TSLexer* lexer, int skipped)
{
    lexer->mark_end(lexer);
    lexer->result_symbol = ENTRY_DELIMITER;

    if (skipped & 2) {
        // A line with only commas, as after `...` and a blank line: MATLAB drops it, and the parser
        // cannot read a row of a `,` alone. The first `,` ends the row before it.
        if (lexer->lookahead == ',') {
            advance(lexer);
            lexer->mark_end(lexer);
            while (is_blank(lexer->lookahead) || lexer->lookahead == ',') {
                advance(lexer);
            }
            // A NUL byte starts a comment, as `%` does.
            return lexer->eof(lexer) || lexer->lookahead == '\n' || lexer->lookahead == '\r'
                   || lexer->lookahead == ']' || lexer->lookahead == '}' || lexer->lookahead == '%'
                   || lexer->lookahead == 0;
        }
        return false;
    }

    if (lexer->lookahead == ',') {
        advance(lexer);
        lexer->mark_end(lexer);
        lexer->result_symbol = ENTRY_DELIMITER;
        return true;
    }

    if (lexer->lookahead == '.') {
        advance(lexer);
        advance(lexer);
        return iswdigit(lexer->lookahead);
    }

    if (lexer->lookahead == '{' || lexer->lookahead == '(' || lexer->lookahead == '\'') {
        return skipped != 0;
    }

    if (lexer->lookahead == '[') {
        return true;
    }

    // These chars mean we cannot end the cell here, as the expression will
    // surely continue OR we need to just leave the char there and the internal
    // parser will do the rest.
    const char no_end[] = {']', '}', '&', '|', '=', '<', '>', '*', '/', '\\', '^', ';', ':'};
    for (size_t i = 0; i < sizeof(no_end); i++) {
        if ((int32_t) no_end[i] == lexer->lookahead) {
            return false;
        }
    }

    if (lexer->lookahead == '~') {
        advance(lexer);
        return lexer->lookahead != '=';
    }

    const char maybe_end[] = {'+', '-'};
    for (size_t i = 0; i < sizeof(maybe_end); i++) {
        if ((int32_t) maybe_end[i] == lexer->lookahead) {
            return !is_binary_sign(lexer) && skipped != 0;
        }
    }

    if (skipped != 0) {
        return true;
    }

    if (is_identifier(lexer->lookahead, true)) {
        return scan_identifier(lexer);
    }

    return false;
}

static bool scan_identifier(TSLexer* lexer)
{
    char buffer[256] = {0};
    consume_identifier(lexer, buffer);
    if (buffer[0] != 0) {
        if (lexer->lookahead == '.') {
            if ((strcmp("get", buffer) == 0 || strcmp("set", buffer) == 0)) {
                return false;
            }
            lexer->result_symbol = IDENTIFIER;
            lexer->mark_end(lexer);
            return true;
        }
        for (size_t i = 0; i < keywords_size; i++) {
            if (strcmp(keywords[i], buffer) == 0) {
                return false;
            }
        }
        lexer->result_symbol = IDENTIFIER;
        lexer->mark_end(lexer);
        return true;
    }
    return false;
}

// A digit of a MATLAB number: only 0 to 9, whatever else the C library takes for a digit.
static inline bool is_ascii_digit(const uint32_t chr)
{
    return chr >= '0' && chr <= '9';
}

// With the lexer on a digit: the digits and a point right after them, when MATLAB gives that
// point to the number, as in `1.`, `1.+2`, `1....` and `1..'`. It gives none before an
// element-wise operator, as in `1./x`, `1.*x`, `1.^x`, `1.\x` and `1.'`, nor when more of the
// number follows, as in `1.5`, `1.e3` and `1.i`: the grammar reads those numbers. `1...` is `1.`
// and `..`, an error for MATLAB too, and `[1..5]`, which MATLAB rejects, gets no point.
static bool scan_number_point(TSLexer* lexer)
{
    while (is_ascii_digit(lexer->lookahead)) {
        advance(lexer);
    }
    if (!consume_char('.', lexer)) {
        return false;
    }
    lexer->mark_end(lexer);
    lexer->result_symbol = NUMBER_POINT;
    const uint32_t next = lexer->lookahead;
    if (next == '.') {
        advance(lexer);
        return !is_ascii_digit(lexer->lookahead);
    }
    return !is_ascii_digit(next) && next != '/' && next != '*' && next != '^' && next != '\\'
           && next != '\'' && next != 'e' && next != 'E' && next != 'd' && next != 'D'
           && next != 'i' && next != 'j';
}

static bool scan_transpose(TSLexer* lexer)
{
    if (lexer->lookahead == '\'') {
        advance(lexer);
        lexer->mark_end(lexer);
        lexer->result_symbol = TRANSPOSE;
        return true;
    }
    if (lexer->lookahead == '.' && consume_char('\'', lexer)) {
        advance(lexer);
        lexer->mark_end(lexer);
        lexer->result_symbol = CTRANSPOSE;
        return true;
    }
    return false;
}

bool tree_sitter_matlab_external_scanner_scan(void* payload, TSLexer* lexer, const bool* valid_symbols)
{
    Scanner* scanner = (Scanner*) payload;

    if (scanner->generate_entry_delimiter) {
        scanner->generate_entry_delimiter = false;
        lexer->mark_end(lexer);
        lexer->result_symbol = ENTRY_DELIMITER;
        return true;
    }

    if (scanner->string_delimiter == 0) {
        const bool is_line_start = scanner->is_line_start;
        scanner->is_line_start = false;
        const bool is_after_continuation = scanner->is_after_continuation;
        scanner->is_after_continuation = false;

        uint32_t skipped_count = 0;
        int skipped = skip_whitespaces(lexer, &skipped_count);

        // For MATLAB a NUL byte starts a comment up to the line end, as `%` does. At the end of the
        // file the lookahead is 0 too.
        if (!scanner->is_inside_command && valid_symbols[COMMENT] && lexer->lookahead == 0
            && !lexer->eof(lexer)) {
            consume_comment_line(lexer);
            lexer->mark_end(lexer);
            lexer->result_symbol = COMMENT;
            return true;
        }

        // Outside of comments, strings and commands, a Ctrl-Z (0x1A) ends the file for MATLAB.
        if (!scanner->is_inside_command && valid_symbols[COMMENT] && lexer->lookahead == 0x1A) {
            while (!lexer->eof(lexer)) {
                advance(lexer);
            }
            lexer->mark_end(lexer);
            lexer->result_symbol = COMMENT;
            return true;
        }

        // On the line after an argument that ended at `...`, a `.` at the start can also start an
        // argument, as in `foo a...` and `.b` on the next line: the command argument decides.
        const bool dot_on_continued_line = scanner->is_inside_command && scanner->line_continuation
                                           && lexer->lookahead == '.' && (skipped & 2) == 0
                                           && (is_line_start
                                               || lexer->get_column(lexer) == skipped_count);

        const bool line_start = lexer->lookahead == '%'
                                && (is_line_start
                                    || ((skipped & 2) == 0
                                        && lexer->get_column(lexer) == skipped_count));
        // In a command, only a `%` at the start of a line after `...` is for the scan of a comment:
        // a block comment there does not end the command, and the line end before it is no
        // token. Any other `%` ends the command. A `.` there is a `...` only right after an
        // argument; elsewhere, the command argument decides.
        bool is_comment = false;
        if (!scanner->is_inside_command) {
            is_comment = lexer->lookahead == '%' || ((skipped & 2) == 0 && lexer->lookahead == '.');
        } else if (lexer->lookahead == '%') {
            is_comment = line_start && (scanner->line_continuation || is_line_start);
        } else {
            is_comment = scanner->line_continuation && skipped == 0 && lexer->lookahead == '.'
                         && !dot_on_continued_line;
        }
        // Right after a `~` an element can end or go on. Only there can both an element end and a
        // name start.
        const bool is_after_tilde = valid_symbols[ENTRY_DELIMITER] && valid_symbols[IDENTIFIER]
                                    && !valid_symbols[ERROR_SENTINEL];
        if (is_comment && valid_symbols[COMMENT]) {
            return scan_comment(
                scanner,
                lexer,
                valid_symbols[ENTRY_DELIMITER],
                valid_symbols[CTRANSPOSE],
                scanner->is_inside_command ? skipped & 1 : skipped,
                line_start,
                valid_symbols[ERROR_SENTINEL],
                is_after_continuation,
                is_after_tilde);
        }

        if (!scanner->is_inside_command) {
            if (valid_symbols[EOF_TOKEN] && !valid_symbols[ERROR_SENTINEL] && lexer->eof(lexer)
                && (skipped & 2) == 0) {
                lexer->mark_end(lexer);
                lexer->result_symbol = EOF_TOKEN;
                return true;
            }

            if (skipped == 0 && valid_symbols[TRANSPOSE]) {
                if (scan_transpose(lexer)) {
                    return true;
                }
            }

            if ((valid_symbols[SINGLE_QUOTE_STRING_START] && lexer->lookahead == '\'')
                || (valid_symbols[DOUBLE_QUOTE_STRING_START] && lexer->lookahead == '"')) {
                // In a matrix or cell, after `"a",`, a line end before the string ends the row:
                // it is a token of its own. Only a statement can start with a string after it.
                if ((skipped & 2) && !valid_symbols[COMMAND_NAME]
                    && !valid_symbols[ERROR_SENTINEL]) {
                    return false;
                }
                return scan_string_open(scanner, lexer);
            }

            // Not after a line end that was skipped as white space: there the line end can end a
            // row first, as in `[1., 2.,` and `3.]` on the next line.
            const bool is_number_start = valid_symbols[NUMBER_POINT]
                                         && !valid_symbols[ERROR_SENTINEL] && (skipped & 2) == 0
                                         && is_ascii_digit(lexer->lookahead);
            if (!scanner->line_continuation) {
                if (valid_symbols[MULTIOUTPUT_VARIABLE_START] && lexer->lookahead == '[') {
                    return scan_multioutput_var_start(lexer);
                }

                // A `~` with an operand after it, also after blanks, is never the bare `~` of
                // `[~, i]` for MATLAB, so no element ends there.
                const bool is_operand = !lexer->eof(lexer) && lexer->lookahead != ','
                                        && lexer->lookahead != ';' && lexer->lookahead != ']'
                                        && lexer->lookahead != '}' && lexer->lookahead != ')'
                                        && lexer->lookahead != '=' && lexer->lookahead != '%'
                                        && lexer->lookahead != '\n' && lexer->lookahead != '\r';
                if (valid_symbols[ENTRY_DELIMITER] && !(is_after_tilde && is_operand)
                    && !(is_number_start && skipped == 0)) {
                    return scan_entry_delimiter(lexer, skipped);
                }
            }

            if (is_number_start) {
                return scan_number_point(lexer);
            }

            if (valid_symbols[COMMAND_NAME]) {
                scanner->is_inside_command = false;
                scanner->is_shell_scape = false;
                // The name of the caught exception must be on the line of `catch`.
                const bool is_catch_identifier = valid_symbols[CATCH_IDENTIFIER]
                                                 && (skipped & 2) == 0;
                return scan_command(scanner, lexer, valid_symbols, is_catch_identifier);
            }

            if (valid_symbols[IDENTIFIER] && (skipped & 2) == 0) {
                scanner->is_inside_command = false;
                scanner->is_shell_scape = false;
                return scan_identifier(lexer);
            }
        } else {
            if (valid_symbols[COMMAND_ARGUMENT]) {
                return scan_command_argument(scanner, lexer);
            }
            // When the parser has already ended the command, as when it takes the command again
            // from the tree before an edit, a `...` after an argument is still a continuation.
            if (scanner->line_continuation && lexer->lookahead == '.' && valid_symbols[COMMENT]) {
                return scan_comment(
                    scanner,
                    lexer,
                    valid_symbols[ENTRY_DELIMITER],
                    valid_symbols[CTRANSPOSE],
                    skipped & 1,
                    false,
                    valid_symbols[ERROR_SENTINEL],
                    is_after_continuation,
                    false);
            }
        }
    } else {
        if (valid_symbols[DOUBLE_QUOTE_STRING_END] || valid_symbols[SINGLE_QUOTE_STRING_END]
            || valid_symbols[FORMATTING_SEQUENCE]) {
            return scan_string_close(scanner, lexer);
        }
    }

    return false;
}
