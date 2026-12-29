"""DokuWiki source as Markdown, for wiki pages read from their edit history
(docs/design/0017-php-page-history.md).

Covers the syntax RFC pages use: headings, emphasis, monospace, links, images,
lists, tables, code blocks, quotes, footnotes and vote tables. Anything else
is kept as written.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_DOODLE = re.compile(r"<doodle\b([^>]*)>(.*?)</doodle>", flags=re.DOTALL | re.IGNORECASE)
_BLOCK = re.compile(r"<(code|file|PHP|HTML)\b([^>\n]*)>(.*?)</\1>", flags=re.DOTALL)
_INLINE_RAW = re.compile(r"''%%(.*?)%%''|%%(.*?)%%|<(nowiki|php|html)>(.*?)</\3>", flags=re.DOTALL)
_MONO = re.compile(r"''(.+?)''", flags=re.DOTALL)
_LINK = re.compile(r"\[\[([^\]|]+?)(?:\|(.*?))?\]\]", flags=re.DOTALL)
_MEDIA = re.compile(r"\{\{([^}|]+?)(?:\|([^}]*))?\}\}")
_HEADING = re.compile(r"^[ \t]?(={2,6})\s*(.+?)\s*={2,}[ \t]*$")
_ITEM = re.compile(r"^((?: {2}|\t)+) ?([*-])\s*(.*)$")
_ITALIC = re.compile(r"(?<![:/])//(?=\S)(.+?)(?<=[^\s:])//(?!/)")
_MACRO = re.compile(r"^~~[^~\n]+~~[ \t]*$", flags=re.MULTILINE)
_HELD = re.compile("\x00(\\d+)\x00")
WIKI = "https://wiki.php.net"


def _doodle(m: re.Match) -> tuple[str, list[str]]:
    title = re.search(r'\btitle="([^"]*)"', m.group(1))
    options = [line.strip()[1:].strip() for line in m.group(2).splitlines() if line.strip().startswith("*")]
    return (title.group(1).strip() if title else ""), options


def _code_span(text: str) -> str:
    fence = "``" if "`" in text else "`"
    pad = " " if "`" in text else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _target(target: str) -> str:
    target = target.strip()
    if re.match(r"^(?:[a-z][a-z0-9+.-]*://|mailto:|#)", target, flags=re.IGNORECASE):
        return target
    if re.match(r"^[^\s@/:]+@[^\s@]+$", target):
        return f"mailto:{target}"
    return f"{WIKI}/" + target.strip(":").replace(":", "/")


def to_markdown(source: str, poll: Callable[[str, list[str]], str]) -> str:
    """`source` as Markdown; `poll` renders a vote table from its caption and options."""
    held: list[str] = []

    def hold(text: str) -> str:
        held.append(text)
        return f"\x00{len(held) - 1}\x00"

    def block(m: re.Match) -> str:
        words = m.group(2).split()
        lang = "php" if m.group(1) == "PHP" else (words[0] if words and m.group(1) == "code" else "")
        body = m.group(3).strip("\n")
        fence = "````" if "```" in body else "```"
        return "\n\n" + hold(f"{fence}{lang.strip('-')}\n{body}\n{fence}") + "\n\n"

    def raw(m: re.Match) -> str:
        if m.group(1) is not None:
            return hold(_code_span(m.group(1)))
        return hold(m.group(2) if m.group(2) is not None else m.group(4))

    text = source.replace("\r\n", "\n").replace("\x00", "")
    text = _BLOCK.sub(block, text)
    text = _DOODLE.sub(lambda m: "\n\n" + hold(poll(*_doodle(m))) + "\n\n", text)
    text = _MACRO.sub("", text)
    text = _INLINE_RAW.sub(raw, text)
    text = _MONO.sub(lambda m: hold(_code_span(m.group(1))), text)
    text = _LINK.sub(lambda m: _link(m, hold), text)
    text = _MEDIA.sub(lambda m: f"![{(m.group(2) or '').strip()}]({hold(_target(m.group(1).split('?')[0]))})", text)
    text = "\n".join(_lines(text.split("\n")))
    while _HELD.search(text):
        text = _HELD.sub(lambda m: held[int(m.group(1))], text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def _link(m: re.Match, hold: Callable[[str], str]) -> str:
    target = _target(m.group(1))
    label = (m.group(2) or "").strip()
    if not label:
        return hold(f"<{target}>") if "://" in target else f"[{m.group(1).strip()}]({hold(target)})"
    return f"[{label}]({hold(target)})"


def _inline(line: str) -> str:
    line = _ITALIC.sub(r"*\1*", line)
    line = re.sub(r"__(.+?)__", r"<u>\1</u>", line)
    line = re.sub(r"\(\((.+?)\)\)", r" (\1)", line)
    return re.sub(r"\\\\(?:\s|$)", "  \n", line)


def _lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    table = False
    for line in lines:
        is_row = line.startswith(("|", "^")) and line.rstrip().endswith(("|", "^"))
        if is_row:
            cells = [_inline(c.strip()) for c in _cells(line)]
            if not table:
                head = line.startswith("^")
                if out and out[-1].strip():
                    out.append("")
                out.append("| " + " | ".join(cells if head else [""] * len(cells)) + " |")
                out.append("|" + " --- |" * len(cells))
                table = True
                if head:
                    continue
            out.append("| " + " | ".join(cells) + " |")
            continue
        table = False
        if h := _HEADING.match(line):
            out += ["", "#" * (7 - len(h.group(1))) + " " + _inline(h.group(2)), ""]
        elif item := _ITEM.match(line):
            depth = len(item.group(1).replace("\t", "  ")) // 2 - 1
            if out and out[-1].strip() and not re.match(r"^\s*(?:[*]|1\.) ", out[-1]):
                out.append("")
            out.append("   " * depth + ("* " if item.group(2) == "*" else "1. ") + _inline(item.group(3)))
        else:
            out.append(_inline(line))
    return out


def _cells(row: str) -> list[str]:
    """A table row's cells; a `|` or `^` inside a held span is already out of the way."""
    return re.split(r"[|^]", row.strip()[1:-1])
