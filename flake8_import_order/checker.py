import ast
import re
import tokenize
from bisect import bisect_right
from itertools import chain
from itertools import groupby

import pycodestyle

from flake8_import_order import ImportVisitor
from flake8_import_order import NewLine
from flake8_import_order.styles import lookup_entry_point

DEFAULT_IMPORT_ORDER_STYLE = "cryptography"
NOQA_INLINE_REGEXP = re.compile(
    # We're looking for items that look like this:
    # ``# noqa``
    # ``# noqa: E123``
    # ``# noqa: E123,W451,F921``
    # ``# NoQA: E123,W451,F921``
    # ``# NOQA: E123,W451,F921``
    # We do not care about the ``: `` that follows ``noqa``
    # We do not care about the casing of ``noqa``
    # We want a comma-separated list of errors
    r"# noqa(?:: (?P<codes>([A-Z][0-9]+(?:[,\s]+)?)+))?",
    re.IGNORECASE,
)
COMMA_SEPARATED_LIST_RE = re.compile(r"[,\s]")
BLANK_LINE_RE = re.compile(r"\s*\n")
CHECKS_OFF = "# flake8-import-order: off"
CHECKS_ON = "# flake8-import-order: on"


def _enabled_sections(lines, nodes):
    if not any(line.strip() == CHECKS_OFF for line in lines):
        yield nodes
        return

    # Only standalone comments count, not text in multiline strings.
    boundaries = []
    expected = CHECKS_OFF
    for token in tokenize.generate_tokens(iter(lines).__next__):
        if token.type == tokenize.COMMENT and token.line.strip() == expected:
            boundaries.append(token.start[0])
            expected = CHECKS_ON if expected == CHECKS_OFF else CHECKS_OFF

    def section(node):
        return bisect_right(boundaries, node.lineno)

    # Each off/on pair starts a fresh group of imports to compare.
    for index, group in groupby(nodes, section):
        if index % 2 == 0:
            yield list(group)


class ImportOrderChecker:
    visitor_class = ImportVisitor
    options = None

    def __init__(self, filename, tree):
        self.tree = tree
        self.filename = filename
        self.lines = None

    def load_file(self):
        if self.filename in ("stdin", "-", None):
            self.filename = "stdin"
            self.lines = pycodestyle.stdin_get_value().splitlines(True)
        else:
            self.lines = pycodestyle.readlines(self.filename)

        if self.tree is None:
            self.tree = ast.parse("".join(self.lines))

    def error(self, error):
        return error

    def check_order(self):
        if not self.tree or not self.lines:
            self.load_file()

        try:
            style_entry_point = self.options["import_order_style"]
        except KeyError:
            style_entry_point = lookup_entry_point(DEFAULT_IMPORT_ORDER_STYLE)
        style_cls = style_entry_point.load()

        if style_cls.accepts_application_package_names:
            visitor = self.visitor_class(
                self.options.get("application_import_names", []),
                self.options.get("application_package_names", []),
            )
        else:
            visitor = self.visitor_class(
                self.options.get("application_import_names", []),
                [],
            )
        visitor.visit(self.tree)

        newlines = [
            NewLine(lineno)  # Lines are ordinal, no zero line
            for lineno, line in enumerate(self.lines, start=1)
            if BLANK_LINE_RE.match(line)
        ]
        # Replace the below with heapq merge, when Python2 is dropped.
        combined = sorted(
            chain(newlines, visitor.imports),
            key=lambda element: element.lineno,
        )

        for section in _enabled_sections(self.lines, combined):
            for error in style_cls(section).check():
                if not self.error_is_ignored(error):
                    yield self.error(error)

    def error_is_ignored(self, error):
        noqa_match = NOQA_INLINE_REGEXP.search(self.lines[error.lineno - 1])
        if noqa_match is None:
            return False

        codes_str = noqa_match.group("codes")
        if codes_str is None:
            return True

        codes = parse_comma_separated_list(codes_str)
        if error.code in codes:
            return True

        return False


def parse_comma_separated_list(value):
    value = COMMA_SEPARATED_LIST_RE.split(value)
    item_gen = (item.strip() for item in value)
    return {item for item in item_gen if item}
