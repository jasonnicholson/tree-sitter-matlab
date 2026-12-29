/**
 * @file Matlab grammar for tree-sitter
 * @author Álan Crístoffer <acristoffers@startmail.com>
 * @author Amaan Qureshi <amaanq12@gmail.com>
 * @license MIT
 */

/* eslint-disable arrow-parens */
/* eslint-disable camelcase */
/* eslint-disable-next-line spaced-comment */
/// <reference types="tree-sitter-cli/dsl" />
// @ts-check

const PREC = {
  parenthesis: -1,
  or: 10,
  and: 11,
  not: 12,
  bitwise_or: 13,
  bitwise_and: 14,
  compare: 15,
  xor: 16,
  shift: 17,
  plus: 18,
  times: 19,
  unary: 20,
  postfix: 21,
  power: 22,
  call: 23,
  member: 24,
};

// The binary operators but `&` and `|`. These bind more tightly than `:` and the comparisons.
const ARITHMETIC = [
  [prec.left, '+', PREC.plus],
  [prec.left, '.+', PREC.plus],
  [prec.left, '-', PREC.plus],
  [prec.left, '.-', PREC.plus],
  [prec.left, '*', PREC.times],
  [prec.left, '.*', PREC.times],
  [prec.left, '/', PREC.times],
  [prec.left, './', PREC.times],
  [prec.left, '\\', PREC.times],
  [prec.left, '.\\', PREC.times],
  [prec.left, '^', PREC.power],
  [prec.left, '.^', PREC.power],
];
// `&` and `|` bind less tightly than the comparisons.
const BITWISE = [
  [prec.left, '|', PREC.bitwise_or],
  [prec.left, '&', PREC.bitwise_and],
];

module.exports = grammar({
  name: 'matlab',

  conflicts: ($) => [
    [$._expression, $._range_element],
    [$.range],
    [$.block],
    [$._index_arguments],
    [$.block, $._functionless_block],
    [$.function_definition, $._function_definition_with_end],
  ],

  externals: ($) => [
    $.comment,
    $.line_continuation,
    $.command_name,
    $.command_argument,
    $._single_quote_string_start,
    $._single_quote_string_end,
    $._double_quote_string_start,
    $._double_quote_string_end,
    $.formatting_sequence,
    $.escape_sequence,
    $.string_content,
    $._entry_delimiter,
    $._multioutput_variable_start,
    $._external_identifier,
    $._catch_identifier,
    $._transpose,
    $._ctranspose,
    $._eof,
    $._unclosed_block_comment,
    $._block_comment_end,
    $._before_block_comment,
    $._number_point,
    $.error_sentinel,
  ],

  extras: ($) => [
    /\s/,
    $.comment,
    $.line_continuation,
    $._unclosed_comment,
    $._before_block_comment,
  ],

  rules: {
    source_file: ($) =>
      seq(
        repeat($._end_of_line),
        choice(
          optional(seq($._block, repeat($.function_definition))),
          repeat1($.function_definition),
        ),
      ),

    _block: ($) =>
      repeat1(
        choice(
          seq(choice($._statement, $._expression), choice(repeat1($._end_of_line), $._eof)),
          // A statement can follow the `end` of a function on the same line.
          seq(
            alias($._function_definition_with_end, $.function_definition),
            choice(repeat($._end_of_line), $._eof),
          ),
        ),
      ),
    _functionless_block: ($) =>
      prec(1, repeat1(
        seq(
          choice($._statement, $._expression),
          choice(repeat1($._end_of_line), $._eof),
        ),
      )),
    block: ($) => $._block,

    identifier: ($) => choice($._external_identifier, $._keywords),

    _statement: ($) =>
      choice(
        $.assignment,
        $.break_statement,
        $.class_definition,
        $.command,
        $.continue_statement,
        $.for_statement,
        $.global_operator,
        $.if_statement,
        $.persistent_operator,
        $.return_statement,
        $.spmd_statement,
        $.switch_statement,
        $.try_statement,
        $.while_statement,
      ),

    _expression: ($) =>
      choice(
        $.binary_operator,
        alias($._bitwise_operator, $.binary_operator),
        $.boolean_operator,
        $.cell,
        $.comparison_operator,
        $.function_call,
        $.handle_operator,
        $.identifier,
        $.lambda,
        $.matrix,
        $.metaclass_operator,
        $.not_operator,
        $.number,
        $.parenthesis,
        $.postfix_operator,
        $.range,
        $.string,
        $.unary_operator,
        $.field_expression,
      ),

    parenthesis: ($) => prec(PREC.parenthesis, seq('(', choice($._expression, $.end_keyword), ')')),

    _binary_expression: ($) =>
      prec(
        1,
        choice(
          $.binary_operator,
          alias($._bitwise_operator, $.binary_operator),
          $.boolean_operator,
          $.cell,
          $.comparison_operator,
          $.function_call,
          $.identifier,
          $.matrix,
          $.not_operator,
          $.number,
          $.parenthesis,
          $.postfix_operator,
          $.string,
          $.field_expression,
          $.unary_operator,
        ),
      ),

    // An operand of an arithmetic operator is no comparison and no `&` or `|`, also where the
    // parser tries more than one reading: `2-1:2 == 1:2` is `((2-1):2) == (1:2)`.
    binary_operator: ($) =>
      binaryOperator(
        ARITHMETIC,
        choice($._arithmetic_operand, $.end_keyword),
        $._arithmetic_operand,
        $._power_operand,
      ),
    // The operand after a power is no binary operator, so that the rank of the power decides
    // against a transpose after it: `a^b'` is `(a^b)'`.
    _power_operand: ($) =>
      choice(
        $.cell,
        $.field_expression,
        $.function_call,
        $.handle_operator,
        $.metaclass_operator,
        $.identifier,
        $.matrix,
        alias($._power_not_operator, $.not_operator),
        $.number,
        $.parenthesis,
        $.string,
        alias($._power_unary_operator, $.unary_operator),
      ),
    // An operand of an arithmetic operator wins where an expression can also end: in
    // `if a < b - 1`, `- 1` is no statement.
    _arithmetic_operand: ($) =>
      prec(
        2,
        choice(
          $.binary_operator,
          $.cell,
          $.function_call,
          $.handle_operator,
          $.identifier,
          $.matrix,
          $.metaclass_operator,
          $.not_operator,
          $.number,
          $.parenthesis,
          $.postfix_operator,
          $.string,
          $.field_expression,
          $.unary_operator,
        ),
      ),
    // A range is an operand of `&` and `|`: `1:n & b` is `(1:n) & b`.
    _bitwise_operator: ($) =>
      binaryOperator(
        BITWISE,
        choice($._binary_expression, $.range, $.end_keyword),
        choice($._binary_expression, $.range),
      ),
    // A sign binds less tightly than a power: `-x^2` is `-(x^2)`.
    unary_operator: ($) =>
      prec(PREC.unary, seq(choice('+', '-'), field('operand', $._arithmetic_operand))),
    // After a power, a sign takes no power: `2^-a^2` is `(2^(-a))^2`.
    _power_unary_operator: ($) =>
      prec(PREC.unary, seq(choice('+', '-'), field('operand', $._power_unary_operand))),
    _power_not_operator: ($) => prec(PREC.unary, seq('~', $._power_unary_operand)),
    // A second sign or `~` takes a power again: `a^-~b^c` is `a^(-(~(b^c)))`.
    _power_unary_operand: ($) =>
      choice(
        $.cell,
        $.field_expression,
        $.function_call,
        $.handle_operator,
        $.metaclass_operator,
        $.identifier,
        $.matrix,
        $.not_operator,
        $.number,
        $.parenthesis,
        alias($._power_postfix_operator, $.postfix_operator),
        $.string,
        $.unary_operator,
      ),
    // `a^-b'` is `a^(-(b'))`.
    _power_postfix_operator: ($) =>
      prec(
        PREC.postfix,
        seq(
          field(
            'operand',
            choice(
              $.cell,
              $.field_expression,
              $.function_call,
              $.identifier,
              $.matrix,
              $.number,
              $.parenthesis,
              alias($._power_postfix_operator, $.postfix_operator),
              $.string,
            ),
          ),
          choice(alias($._transpose, "'"), alias($._ctranspose, ".'")),
        ),
      ),

    indirect_access: ($) =>
      prec(
        -2,
        seq(
          '(',
          choice(
            $.number,
            $.binary_operator,
            alias($._bitwise_operator, $.binary_operator),
            $.field_expression,
            $.function_call,
            $.identifier,
            $.matrix,
            $.parenthesis,
            $.postfix_operator,
            $.string,
            $.unary_operator,
            $.not_operator,
          ),
          ')',
        ),
      ),
    field_expression: ($) =>
      prec.dynamic(
        PREC.member,
        seq(
          field('object', choice($.identifier, $.function_call)),
          repeat1(
            seq(
              '.',
              field(
                'field',
                choice(
                  $.identifier,
                  alias($._extended_keywords, $.identifier),
                  alias($._function_call_with_keywords, $.function_call),
                  $.indirect_access
                ),
              ),
            ),
          ),
        ),
      ),

    // `~` binds less tightly than a power: `~a^2` is `~(a^2)`.
    not_operator: ($) =>
      prec(
        PREC.unary,
        seq('~', choice($._arithmetic_operand, $.range)),
      ),

    metaclass_operator: ($) => prec.left(seq('?', seq($.identifier, repeat(seq('.', $.identifier))))),

    handle_operator: ($) =>
      seq('@', seq($.identifier, repeat(seq('.', $.identifier)))),

    comparison_operator: ($) =>
      prec.left(
        PREC.compare,
        seq(
          choice(
            $._binary_expression,
            $.range,
            $.handle_operator,
            $.lambda,
            $.metaclass_operator,
            $.end_keyword,
          ),
          choice('<', '<=', '==', '~=', '>=', '>'),
          choice($._binary_expression, $.range, $.handle_operator, $.lambda, $.metaclass_operator),
        ),
      ),

    boolean_operator: ($) =>
      choice(
        prec.left(
          PREC.and,
          seq(field('left', $._expression), '&&', field('right', $._expression)),
        ),
        prec.left(
          PREC.or,
          seq(field('left', $._expression), '||', field('right', $._expression)),
        ),
      ),

    postfix_operator: ($) =>
      prec(
        PREC.postfix,
        seq(
          field(
            'operand',
            choice(
              $.binary_operator,
              $.cell,
              $.function_call,
              $.identifier,
              $.matrix,
              $.number,
              $.parenthesis,
              $.postfix_operator,
              $.string,
              $.field_expression,
              $.unary_operator,
              $.end_keyword,
            ),
          ),
          choice(alias($._transpose, "'"), alias($._ctranspose, ".'")),
        ),
      ),

    string: ($) =>
      choice(
        seq(
          alias($._double_quote_string_start, '"'),
          repeat(
            choice($.string_content, $.escape_sequence, $.formatting_sequence),
          ),
          alias($._double_quote_string_end, '"'),
        ),
        seq(
          alias($._single_quote_string_start, '\''),
          repeat(
            choice($.string_content, $.escape_sequence, $.formatting_sequence),
          ),
          alias($._single_quote_string_end, '\''),
        ),
      ),

    row: ($) =>
      seq(
        optional(','),
        choice($._expression, $.ignored_argument),
        repeat(
          seq(alias($._entry_delimiter, ','), choice($._expression, $.ignored_argument)),
        ),
        optional(alias($._entry_delimiter, ',')),
      ),
    matrix: ($) =>
      seq(
        '[',
        repeat(choice(/[,]*;[ ,;]*/, /[\r\n\f\v]/)),
        optional(seq($.row, repeat(seq(choice(/[,]*;[ ,;]*/, /[\r\n\f\v]/), optional($.row))))),
        ']',
      ),
    cell: ($) =>
      seq(
        '{',
        repeat(choice(/[,]*;[ ,;]*/, /[\r\n\f\v]/)),
        optional(seq($.row, repeat(seq(choice(/[,]*;[ ,;]*/, /[\r\n\f\v]/), optional($.row))))),
        '}',
      ),

    ignored_argument: (_) => prec(PREC.not + 1, '~'),

    // A = B
    // A(1) = B
    // A{1} = B
    // A.b = B
    // [A, B, C] = D
    assignment: ($) =>
      seq(
        field(
          'left',
          choice(
            $.identifier,
            $.field_expression,
            $.ignored_argument,
            $.function_call,
            $.multioutput_variable,
          ),
        ),
        '=',
        field('right', choice($._expression, $.end_keyword)),
      ),

    multioutput_variable: ($) =>
      seq(
        alias($._multioutput_variable_start, '['),
        repeat(choice("\n", /[\r\f\v]/)),
        optionalCommaSep(
          choice(
            $.identifier,
            $.field_expression,
            $.ignored_argument,
            $.function_call,
            $.ignored_argument,
          ),
        ),
        ']',
      ),

    spread_operator: (_) => ':',

    _index_boolean_operator: ($) =>
      choice(
        prec.left(
          PREC.and + 1,
          seq(field('left', alias($._index_expression, $._expression)), '&&', field('right', alias($._index_expression, $._expression))),
        ),
        prec.left(
          PREC.or + 1,
          seq(field('left', alias($._index_expression, $._expression)), '||', field('right', alias($._index_expression, $._expression))),
        ),
      ),
    _index_comparison_operator: ($) =>
      prec.left(
        PREC.compare + 1,
        seq(
          choice(
            $._index_binary_expression,
            alias($._index_range, $.range),
            $.handle_operator,
            $.lambda,
            $.metaclass_operator,
          ),
          choice('<', '<=', '==', '~=', '>=', '>'),
          choice(
            $._index_binary_expression,
            alias($._index_range, $.range),
            $.handle_operator,
            $.lambda,
            $.metaclass_operator,
          ),
        ),
      ),
    // `~` binds more tightly than all binary operators but the powers: `~a & b` is `(~a) & b`.
    _index_not_operator: ($) =>
      prec(
        PREC.unary + 1,
        seq(
          '~',
          choice(
            alias($._index_arithmetic_operand, $._expression),
            alias($._index_not_operand, $._expression),
          ),
        ),
      ),
    // Beside the arithmetic operands, `~` in an argument also takes a lambda, which goes to the end
    // of the argument: `f(~@() x)`.
    _index_not_operand: ($) =>
      prec(1, $.lambda),
    _index_unary_operator: ($) =>
      prec(PREC.unary + 1, seq(choice('+', '-'), field('operand', $._index_arithmetic_operand))),
    _index_power_unary_operator: ($) =>
      prec(PREC.unary + 1, seq(choice('+', '-'), field('operand', $._index_power_unary_operand))),
    _index_postfix_operator: ($) =>
      prec(
        PREC.postfix + 1,
        seq(
          field(
            'operand',
            choice(
              alias($._index_binary_operator, $.binary_operator),
              $.cell,
              $.function_call,
              $.identifier,
              alias($._index_matrix, $.matrix),
              $.number,
              alias($._index_parenthesis, $.parenthesis),
              alias($._index_postfix_operator, $.postfix_operator),
              $.string,
              $.field_expression,
              alias($._index_unary_operator, $.unary_operator),
              $.end_keyword,
            ),
          ),
          choice(alias($._transpose, "'"), alias($._ctranspose, ".'")),
        ),
      ),
    _index_row: ($) =>
      seq(
        optional(','),
        choice($._index_expression, $.ignored_argument),
        repeat(
          seq(alias($._entry_delimiter, ','), choice($._index_expression, $.ignored_argument)),
        ),
        optional(alias($._entry_delimiter, ',')),
      ),
    _index_matrix: ($) =>
      seq(
        '[',
        repeat(choice("\n", /[\r\f\v]/)),
        optional(
          seq(
            alias($._index_row, $.row),
            repeat(seq(choice(';', /[\r\n\f\v]/), optional(alias($._index_row, $.row)))),
          ),
        ),
        ']',
      ),
    _index_range_element: ($) =>
      prec(1, choice(
        $.cell,
        $.field_expression,
        $.function_call,
        $.identifier,
        alias($._index_matrix, $.matrix),
        alias($._index_not_operator, $.not_operator),
        $.number,
        alias($._index_parenthesis, $.parenthesis),
        alias($._index_postfix_operator, $.postfix_operator),
        $.string,
        prec.dynamic(-1, alias($._index_unary_operator, $.unary_operator)),
        prec.dynamic(1, alias($._index_binary_operator, $.binary_operator)),
        $.end_keyword,
      )),
    _index_range: ($) =>
      seq(
        $._index_range_element,
        ':',
        $._index_range_element,
        repeat(seq(':', $._index_range_element)),
      ),
    _index_parenthesis: ($) => prec(PREC.parenthesis, seq('(', $._index_expression, ')')),
    // _index_expression is intentionally a superset of _expression to avoid
    // conflicts like obj([1;end]) where the parser would otherwise reduce to
    // a non-index matrix/row too early.
    _index_expression: ($) =>
      choice(
        alias($._index_boolean_operator, $.boolean_operator),
        $.field_expression,
        $.function_call,
        $.handle_operator,
        $.identifier,
        $.cell,
        $.lambda,
        alias($._index_matrix, $.matrix),
        $.metaclass_operator,
        alias($._index_not_operator, $.not_operator),
        $.number,
        alias($._index_comparison_operator, $.comparison_operator),
        alias($._index_parenthesis, $.parenthesis),
        alias($._index_range, $.range),
        alias($._index_binary_operator, $.binary_operator),
        alias($._index_bitwise_operator, $.binary_operator),
        alias($._index_postfix_operator, $.postfix_operator),
        $.string,
        alias($._index_unary_operator, $.unary_operator),
        $.end_keyword,
      ),
    _index_binary_expression: ($) =>
      prec(
        2,
        choice(
          alias($._index_binary_operator, $.binary_operator),
          alias($._index_bitwise_operator, $.binary_operator),
          alias($._index_boolean_operator, $.boolean_operator),
          $.cell,
          alias($._index_comparison_operator, $.comparison_operator),
          $.function_call,
          $.identifier,
          alias($._index_matrix, $.matrix),
          alias($._index_not_operator, $.not_operator),
          $.number,
          alias($._index_parenthesis, $.parenthesis),
          alias($._index_postfix_operator, $.postfix_operator),
          $.string,
          $.field_expression,
          alias($._index_unary_operator, $.unary_operator),
          $.end_keyword,
        ),
      ),
    _index_binary_operator: ($) =>
      binaryOperator(
        ARITHMETIC,
        $._index_arithmetic_operand,
        $._index_arithmetic_operand,
        $._index_power_operand,
      ),
    _index_power_operand: ($) =>
      choice(
        $.cell,
        $.end_keyword,
        $.field_expression,
        $.function_call,
        $.handle_operator,
        $.metaclass_operator,
        $.identifier,
        alias($._index_matrix, $.matrix),
        alias($._index_power_not_operator, $.not_operator),
        $.number,
        alias($._index_parenthesis, $.parenthesis),
        $.string,
        alias($._index_power_unary_operator, $.unary_operator),
      ),
    // After a power, `~` takes no power either: `a^~b^c` is `(a^(~b))^c`.
    _index_power_not_operator: ($) =>
      prec(PREC.unary + 1, seq('~', alias($._index_power_unary_operand, $._expression))),
    // A second sign or `~` takes a power again, as in MATLAB: `a^~~b^c` is `a^(~(~(b^c)))`.
    _index_power_unary_operand: ($) =>
      choice(
        $.cell,
        $.end_keyword,
        $.field_expression,
        $.function_call,
        $.handle_operator,
        $.metaclass_operator,
        $.identifier,
        alias($._index_matrix, $.matrix),
        alias($._index_not_operator, $.not_operator),
        $.number,
        alias($._index_parenthesis, $.parenthesis),
        $.string,
        alias($._index_unary_operator, $.unary_operator),
        alias($._index_power_postfix_operator, $.postfix_operator),
      ),
    // `a^~b'` is `a^(~(b'))`.
    _index_power_postfix_operator: ($) =>
      prec(
        PREC.postfix + 1,
        seq(
          field(
            'operand',
            choice(
              $.cell,
              $.end_keyword,
              $.field_expression,
              $.function_call,
              $.identifier,
              alias($._index_matrix, $.matrix),
              $.number,
              alias($._index_parenthesis, $.parenthesis),
              alias($._index_power_postfix_operator, $.postfix_operator),
              $.string,
            ),
          ),
          choice(alias($._transpose, "'"), alias($._ctranspose, ".'")),
        ),
      ),
    _index_arithmetic_operand: ($) =>
      prec(
        3,
        choice(
          alias($._index_binary_operator, $.binary_operator),
          $.cell,
          $.end_keyword,
          $.field_expression,
          $.function_call,
          $.handle_operator,
          $.identifier,
          alias($._index_matrix, $.matrix),
          $.metaclass_operator,
          alias($._index_not_operator, $.not_operator),
          $.number,
          alias($._index_parenthesis, $.parenthesis),
          alias($._index_postfix_operator, $.postfix_operator),
          $.string,
          alias($._index_unary_operator, $.unary_operator),
        ),
      ),
    _index_bitwise_operator: ($) =>
      binaryOperator(
        BITWISE,
        choice($._index_binary_expression, alias($._index_range, $.range)),
        choice($._index_binary_expression, alias($._index_range, $.range)),
      ),
    _index_argument: ($) => choice($.spread_operator, $._index_expression),
    _index_arguments: ($) => commaSep1(field('argument', $._index_argument)),

    arguments: ($) =>
      choice(
        seq(
          $._index_arguments,
          optional(seq(',', commaSep1(seq($.identifier, '=', $._expression)))),
        ),
        commaSep1(seq($.identifier, '=', $._expression)),
      ),
    _args: ($) =>
      choice(
        seq('(', optional($.arguments), ')'),
        seq('{', optional($.arguments), '}'),
      ),
    function_call: ($) =>
      choice(
        prec.right(
          PREC.call,
          seq(
            field(
              'name',
              choice(
                alias($.end_keyword, $.identifier),
                $.identifier,
                $.function_call,
                $.field_expression,
              ),
            ),
            optional(seq('@', alias($.property_name, $.superclass))),
            $._args,
          ),
        ),
        prec.right(
          PREC.call,
          seq(
            field(
              'name',
              choice(
                $.identifier,
                $.function_call,
                $.field_expression,
              ),
            ),
            seq('@', alias($.property_name, $.superclass)),
            optional($._args),
          ),
        ),),
    // A call that is a field. Its name is a name only: the points belong to the field_expression
    // around it, and a call of the call is a call of the whole field_expression. So
    // `{a.b.c(1) {2}}` has two elements.
    _function_call_with_keywords: ($) =>
      choice(
        prec.right(
          PREC.call,
          seq(
            field(
              'name',
              choice(
                alias($.end_keyword, $.identifier),
                alias($._extended_keywords, $.identifier),
                $.identifier,
              ),
            ),
            optional(seq('@', alias($.property_name, $.superclass))),
            $._args,
          ),
        ),
        prec.right(
          PREC.call,
          seq(
            field(
              'name',
              choice(
                $.identifier,
              ),
            ),
            seq('@', alias($.property_name, $.superclass)),
            optional($._args),
          ),
        ),),

    command: ($) => prec.right(seq($.command_name, repeat($.command_argument))),

    // Unary operators cannot bind stronger in this case_clause, lest the world falls apart.
    _range_element: ($) =>
      choice(
        $.cell,
        $.field_expression,
        $.function_call,
        $.identifier,
        $.matrix,
        $.not_operator,
        $.number,
        $.parenthesis,
        $.postfix_operator,
        $.string,
        prec.dynamic(-1, $.unary_operator),
        prec.dynamic(1, $.binary_operator),
      ),
    range: ($) =>
      seq(
        $._range_element,
        ':',
        $._range_element,
        repeat(seq(':', $._range_element)),
      ),

    return_statement: (_) => 'return',
    continue_statement: (_) => 'continue',
    break_statement: (_) => 'break',

    elseif_clause: ($) => prec.left(
      seq(
        'elseif',
        field('condition', $._expression),
        repeat($._end_of_line),
        optional($.block),
      )),
    else_clause: ($) => prec.left(seq('else', repeat($._end_of_line), optional($.block))),
    if_statement: ($) =>
      seq(
        'if',
        field('condition', $._expression),
        repeat($._end_of_line),
        optional($.block),
        repeat($.elseif_clause),
        optional($.else_clause),
        'end',
      ),

    iterator: ($) => seq($.identifier, '=', $._expression),
    // MATLAB takes any expression here: `parfor (i = 1:n, 2 * p)`.
    parfor_options: ($) => $._expression,
    for_statement: ($) =>
      choice(
        seq(
          choice('for', 'parfor'),
          choice($.iterator, seq("(", $.iterator, ")")),
          repeat($._end_of_line),
          optional($.block),
          'end',
        ),
        seq(
          'parfor',
          '(',
          $.iterator,
          ',',
          $.parfor_options,
          ')',
          repeat($._end_of_line),
          optional($.block),
          'end',
        ),
      ),

    while_statement: ($) =>
      seq(
        'while',
        field('condition', $._expression),
        repeat($._end_of_line),
        optional($.block),
        'end',
      ),

    case_clause: ($) => prec.left(
      seq(
        'case',
        // MATLAB says it should be a `switch_expr`, but then accepts any expression
        field('condition', $._expression),
        repeat1($._end_of_line),
        optional($.block),
      )),
    otherwise_clause: ($) => prec.left(seq('otherwise', repeat($._end_of_line), optional($.block))),
    switch_statement: ($) =>
      seq(
        'switch',
        field('condition', $._expression),
        repeat($._end_of_line),
        repeat($.case_clause),
        optional($.otherwise_clause),
        'end',
      ),

    _lambda_arguments: ($) =>
      commaSep1(choice($.ignored_argument, $.identifier)),
    lambda: ($) =>
      prec.right(
        seq(
          '@',
          '(',
          alias(optional($._lambda_arguments), $.arguments),
          ')',
          field('expression', $._expression),
        ),
      ),

    global_operator: ($) => seq('global', repeat($.identifier)),

    persistent_operator: ($) => seq('persistent', repeat($.identifier)),

    // Like `attribute`, but a bare name stays an identifier (keeps the trees of
    // `arguments (Input)` unchanged); only valued or negated attributes get the
    // `attribute` / `not_operator` nodes.
    _valued_attribute: ($) => seq($.identifier, '=', $._expression),
    _argument_attribute: ($) =>
      choice(
        field('argument', $.identifier),
        alias($._negated_attribute, $.not_operator),
        alias($._valued_attribute, $.attribute),
      ),
    _argument_attributes: ($) =>
      seq(
        '(',
        $._argument_attribute,
        repeat(seq(',', $._argument_attribute)),
        ')',
      ),
    class_property: ($) =>
      seq(
        $.identifier,
        '.?',
        $.identifier,
        repeat(seq('.', $.identifier)),
        optional($.dimensions),
        optional($.validation_functions),
        optional($.default_value),
      ),
    arguments_statement: ($) =>
      prec.right(1, seq(
        'arguments',
        optional(alias($._argument_attributes, $.attributes)),
        repeat1($._end_of_line),
        repeat(seq(choice($.property, $.class_property), repeat1($._end_of_line))),
        'end',
        // The line end after `end`, but not a `;` or `,`: `end;` ends at `end`.
        optional(choice('\n', '\r')),
      )),

    function_output: ($) =>
      seq(choice($.identifier, $.multioutput_variable), '='),
    function_arguments: ($) =>
      seq('(', field('arguments', optional($._lambda_arguments)), ')'),
    function_definition: ($) =>
      prec.dynamic(0, seq(
        'function',
        optional($.function_output),
        optional(choice('get.', 'set.')),
        field('name', choice($.identifier, $.property_name, alias($.end_keyword, $.identifier))),
        optional($.function_arguments),
        choice($._end_of_line, $._eof),
        repeat(seq(repeat(choice($.comment, $._end_of_line)), $.arguments_statement)),
        repeat(choice($.comment, $._end_of_line)),
        optional(alias($._functionless_block, $.block)),
        optional(seq(choice('end', 'endfunction'), optional(';'))),
      )),
    _function_definition_with_end: ($) =>
      prec.dynamic(1, seq(
        'function',
        optional($.function_output),
        optional(choice('get.', 'set.')),
        field('name', choice($.identifier, $.property_name, alias($.end_keyword, $.identifier))),
        optional($.function_arguments),
        optional(
          seq(
            $._end_of_line,
            repeat(seq(repeat(choice($.comment, $._end_of_line)), $.arguments_statement)),
            repeat(choice($.comment, $._end_of_line)),
            optional($.block),
          )
        ),
        choice('end', 'endfunction'),
      )),

    _negated_attribute: ($) => seq("~", $.identifier),
    attribute: ($) => choice(alias($._negated_attribute, $.not_operator), seq($.identifier, optional(seq('=', $._expression)))),
    attributes: ($) =>
      seq('(', $.attribute, repeat(seq(',', $.attribute)), ')'),
    superclasses: ($) =>
      seq('<', $.property_name, repeat(seq('&', $.property_name))),
    dimensions: ($) =>
      seq('(', commaSep1(choice($.number, $.spread_operator)), ')'),
    validation_functions: ($) =>
      seq(
        '{',
        optional(
          seq(
            choice($.function_call, $.identifier, $.field_expression),
            repeat(
              seq(
                optional(','),
                choice($.function_call, $.identifier, $.field_expression),
              ),
            ),
          ),
        ),
        '}',
      ),
    default_value: ($) => seq('=', $._expression),
    property_name: ($) =>
      prec.right(
        -1,
        seq(
          $.identifier,
          repeat(seq('.', $.identifier)),
          optional(seq('.', '*')),
        ),
      ),
    property: ($) =>
      prec.right(
        choice(
          seq(
            field(
              'name',
              choice($.identifier, $.property_name, $.ignored_argument),
            ),
            optional($.dimensions),
            optional(choice($.identifier, $.property_name)),
            optional($.validation_functions),
            optional($.default_value),
          ),
          seq(
            field(
              'name',
              choice($.identifier, $.property_name, $.ignored_argument),
            ),
            '@',
            $.identifier,
            alias(optional(choice('vector', 'matrix', 'scalar')), $.identifier),
            optional($.default_value),
          )
        ),
      ),
    properties: ($) =>
      seq(
        'properties',
        optional($.attributes),
        $._end_of_line,
        repeat(choice(seq($.property, $._end_of_line), $._end_of_line, $.comment)),
        'end',
      ),
    function_signature: ($) =>
      seq(
        optional($.function_output),
        optional(choice('get.', 'set.')),
        field(
          'name',
          choice(
            alias(choice($._external_identifier, 'get', 'set', 'arguments'), $.identifier),
            alias($._dotted_name, $.property_name),
          ),
        ),
        optional($.function_arguments),
      ),
    // A method named `end`, declared without a body: `n = end(obj, k)`. A rule of its own, so that
    // the alias names the whole signature and not each of its parts.
    _end_function_signature: ($) =>
      seq($.function_output, field('name', alias('end', $.identifier)), $.function_arguments),
    _dotted_name: ($) => seq($.identifier, repeat1(seq('.', $.identifier))),
    methods: ($) =>
      seq(
        'methods',
        optional($.attributes),
        repeat($._end_of_line),
        repeat(
          seq(
            choice(
              $.comment,
              alias($._end_function_signature, $.function_signature),
              $.function_signature,
              alias($._function_definition_with_end, $.function_definition)),
            repeat($._end_of_line)),
        ),
        'end',
      ),
    events: ($) =>
      seq(
        'events',
        optional($.attributes),
        $._end_of_line,
        repeat(choice(seq($.identifier, $._end_of_line), $._end_of_line, $.comment)),
        'end',
      ),
    enum: ($) =>
      seq($.identifier, optional(seq('(', optional(commaSep1($._expression)), ')'))),
    enumeration: ($) =>
      seq(
        'enumeration',
        optional($.attributes),
        $._end_of_line,
        repeat(choice(seq($.enum, $._end_of_line), $._end_of_line, $.comment)),
        'end',
      ),
    class_definition: ($) =>
      seq(
        'classdef',
        optional($.attributes),
        field('name', $.identifier),
        optional($.superclasses),
        $._end_of_line,
        repeat(choice($.properties, $.methods, $.events, $.enumeration, $._end_of_line, $.comment)),
        'end',
      ),

    catch_clause: ($) => prec.left(
      seq(
        'catch',
        optional(seq(alias($._catch_identifier, $.identifier), $._end_of_line)),
        repeat($._end_of_line),
        optional($.block),
      )),
    try_statement: ($) =>
      seq(
        'try',
        repeat($._end_of_line),
        optional($.block),
        optional($.catch_clause),
        'end',
      ),

    spmd_statement: ($) =>
      seq(
        'spmd',
        optional(seq('(', optional(choice($._expression, seq($._expression, ',', $._expression))), ')')),
        repeat($._end_of_line),
        optional($.block),
        'end',
      ),

    number: ($) => choice(
      // Digits and a point that MATLAB gives to the number, as in `1.` and `1.+2`. The scanner
      // gives them, and no point before an element-wise operator: `1./x` is `1` and `./`.
      $._number_point,
      /\d+/,
      /\d+\.?([eEdD][+-]?\d+[ij]?|[ij])/,
      /\d*\.\d+([eEdD][+-]?\d+)?[ij]?/,
      /0[xX][\dA-Fa-f]+([suSU](8|16|32|64))?/,
      /0[bB][01]+([suSU](8|16|32|64))?/
    ),

    // The precedence makes the `end` of `end (1)` close a function, not name a call.
    end_keyword: ($) => prec(-1, 'end'),

    _keywords: ($) => choice("get", "set", "properties", "arguments", "enumeration", "events", "methods"),

    _extended_keywords: ($) => prec(100, choice(
      "break", "case", "catch", "classdef", "continue", "else", "elseif", "end", "for", "function",
      "global", "if", "otherwise", "parfor", "persistent", "return", "spmd", "switch", "try",
      "while",
    )),

    // MATLAB also ends a line at a form feed and at a vertical tab.
    _end_of_line: ($) => choice(';', '\n', '\r', /[\f\v]/, ','),

    // A block comment still open at the end of the file. The scanner never yields
    // the closing token, so the tree gets a missing `%}` after the comment.
    _unclosed_comment: ($) =>
      seq(alias($._unclosed_block_comment, $.comment), alias($._block_comment_end, '%}')),
  },
});

/**
 * Binary operators of a table, with their ranks.
 *
 * @param {any[]} table
 * @param {RuleOrLiteral} left
 * @param {RuleOrLiteral} right
 * @param {RuleOrLiteral} power the operand after a power
 * @returns {ChoiceRule}
 */
function binaryOperator(table, left, right, power = right) {
  return choice(
    ...table.map(([fn, operator, precedence]) =>
      fn(
        precedence,
        seq(
          field('left', left),
          operator,
          field('right', precedence === PREC.power ? power : right),
        ),
      ),
    ),
  );
}

/**
 * Creates a rule to match one or more of the rules separated by a comma
 *
 * @param {Rule} rule
 *
 * @return {SeqRule}
 *
 */
function commaSep1(rule) {
  return seq(rule, repeat(seq(',', rule)));
}

/**
 * Creates a rule to match zero or more of the rules optionally separated by a comma
 *
 * @param {Rule} rule
 *
 * @return {ChoiceRule}
 *
 */
function optionalCommaSep(rule) {
  return optional(seq(rule, repeat(seq(optional(','), rule)), optional(',')));
}
