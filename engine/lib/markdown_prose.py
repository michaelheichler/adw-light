import re
from collections.abc import Iterator
from typing import NamedTuple


QUOTED_PROSE_RE = re.compile(
    r"„[^“\n]*“|»[^«\n]*«|›[^‹\n]*‹|‚[^‘\n]*‘|"
    "\"[^\"\n]*\"|“[^”\n]*”|(?<!\\w)'[^'\n]*'(?!\\w)|(?<!\\w)‘[^’\n]*’(?!\\w)"
)


def _blank_quoted_inside(found: re.Match[str]) -> str:
    text = found.group(0)
    return text[0] + " " * (len(text) - 2) + text[-1]


QUOTE_MENTION_CONTEXT_RE = re.compile(
    r"\b(?:called|named|says?|said|wrote|reads?|phrase|term|words?|expression|label)[ \t]*$",
    re.IGNORECASE,
)


def _blank_quoted_mention(found: re.Match[str]) -> str:
    inner = found[0][1:-1]
    line_start = found.string.rfind("\n", 0, found.start()) + 1
    context = found.string[line_start:found.start()]
    if re.search(r"[.!?]", inner) or len(inner.split()) > 8:
        return found[0]
    if QUOTE_MENTION_CONTEXT_RE.search(context) is None:
        return found[0]
    return _blank_quoted_inside(found)


def mask_phrase_mentions(text: str) -> str:
    return QUOTED_PROSE_RE.sub(_blank_quoted_mention, text)


def mask_quoted(text: str) -> str:
    return QUOTED_PROSE_RE.sub(_blank_quoted_inside, text)


CODE_CELL = r"`+[^`]+`+"
PATH_CELL = r"(?>[\w.~/-]*/[\w./-]+)"
LOCATION_CELL = r"[\w.-]+:\d+"
TABLE_SOURCE_CELL = re.compile(rf"(?:{CODE_CELL}|(?:{PATH_CELL}|{LOCATION_CELL})(?::\d+)?)")
BACKTICK = "`"
CELL_SEPARATOR = "|"
ESCAPE = "\\"
UNESCAPABLE = ("", "\n")
BACKTICK_RUN_RE = re.compile(r"`+")
CELL_SPECIAL_RE = re.compile(r"[`\\|]")


class BacktickRuns(NamedTuple):
    starts: tuple[int, ...]
    ends: tuple[int, ...]
    longest_later: tuple[int, ...]


def backtick_runs(line: str) -> BacktickRuns:
    spans = [found.span() for found in BACKTICK_RUN_RE.finditer(line)]
    longest_later: list[int] = []
    longest = 0
    for start, end in reversed(spans):
        longest_later.append(longest)
        longest = max(longest, end - start)
    starts = tuple(start for start, _end in spans)
    ends = tuple(end for _start, end in spans)
    return BacktickRuns(starts, ends, tuple(reversed(longest_later)))


def _run_holding(runs: BacktickRuns, run_index: int, cursor: int) -> int:
    while runs.ends[run_index] <= cursor:
        run_index += 1
    return run_index


def _code_span_end(runs: BacktickRuns, run_index: int, cursor: int) -> int:
    remaining = runs.ends[run_index] - cursor
    width = max(min(remaining, runs.longest_later[run_index]), remaining // 2)
    if width == 0:
        return cursor + 1
    if 2 * width <= remaining:
        return cursor + 2 * width
    later = range(run_index + 1, len(runs.starts))
    closer = next(index for index in later if runs.ends[index] - runs.starts[index] >= width)
    return runs.starts[closer] + width


def _plain_width(line: str, cursor: int) -> int:
    is_escape = line[cursor] == ESCAPE and line[cursor + 1:cursor + 2] not in UNESCAPABLE
    return 2 if is_escape else 1


def cell_separators(line: str) -> Iterator[int]:
    runs = backtick_runs(line)
    run_index = 0
    special = CELL_SPECIAL_RE.search(line)
    while special is not None:
        cursor = special.start()
        if line[cursor] == CELL_SEPARATOR:
            yield cursor
        if line[cursor] == BACKTICK:
            run_index = _run_holding(runs, run_index, cursor)
            cursor = _code_span_end(runs, run_index, cursor)
        else:
            cursor += _plain_width(line, cursor)
        special = CELL_SPECIAL_RE.search(line, cursor)


def table_cells(line: str) -> Iterator[str]:
    start = 0
    for separator in cell_separators(line):
        yield line[start:separator].strip()
        start = separator + 1
    yield line[start:].strip()


def reply_location(row: dict, numbers: list[int]) -> dict:
    mapped = dict(row, path="reply", line=numbers[row["line"] - 1])
    if "end_line" in row:
        mapped["end_line"] = numbers[row["end_line"] - 1]
    return mapped


def reply_lines(blocks) -> tuple[str, list[int]]:
    lines: list[str] = []
    numbers: list[int] = []
    in_table = False
    for block in blocks:
        line = block.content
        candidate = not block.hidden and not line.lstrip().startswith(">") and "|" in line
        row = candidate and (line.lstrip().startswith("|") or in_table)
        in_table = candidate and (block.punctuation_separator or in_table)
        cells = list(table_cells(line)) if row and not block.punctuation_separator else [line]
        if row and not block.punctuation_separator:
            cells = [part for cell in cells if cell for part in ("", "" if TABLE_SOURCE_CELL.fullmatch(cell) else cell, "")]
        lines.extend(cells or [""])
        numbers.extend([block.number] * max(1, len(cells)))
    return "\n".join(lines), numbers
