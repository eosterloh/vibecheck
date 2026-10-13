"""Load documentation files and split them into retrieval-sized chunks."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

_EXTS = {
    ".md": "md",
    ".mdx": "mdx",
    ".txt": "txt",
    ".html": "html",
    ".htm": "html",
    ".pdf": "pdf",
}
_SKIP_DIRS = frozenset({"node_modules", ".venv"})
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_IMPORT_START = re.compile(r"^\s*(import|export)\b")
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
)


@dataclass
class SourceFile:
    path: str
    text: str
    kind: str


@dataclass
class Doc:
    id: str
    path: str
    text: str
    line_start: int
    line_end: int
    title: str


def load_docs(paths: Sequence[str | Path], *, root: Path | None = None) -> list[SourceFile]:
    """Read markdown, text, HTML, and PDF inputs into source files.

    Directories are walked recursively. Hidden directories, ``node_modules``, and ``.venv`` are skipped.
    Paths are stored relative to ``root`` (default: the working directory) with posix separators.
    """
    root_path = (root or Path.cwd()).resolve()
    files: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        resolved = _resolve_input(raw, root_path)
        for found in _discover(resolved):
            if found not in seen:
                seen.add(found)
                files.append(found)
    return [_read_source(path, root_path) for path in files]


def chunk_files(files: Sequence[SourceFile], *, max_tokens: int = 800, overlap: int = 100) -> list[Doc]:
    """Pack each file into chunks of about ``max_tokens`` (words × 1.33) with line overlap.

    Splits on markdown headings and blank-line paragraphs. Line ranges are 1-based and inclusive:
    ``"\\n".join(lines[line_start-1:line_end]).strip() == doc.text``.
    """
    max_tokens = max(1, max_tokens)
    overlap = max(0, overlap)
    docs: list[Doc] = []
    for source in files:
        docs.extend(_chunk_file(source, max_tokens=max_tokens, overlap=overlap))
    return docs


def _is_page_break(line: str) -> bool:
    """True for a form-feed marker. ``str.strip`` eats ``\\f``, so compare before stripping."""
    return "\f" in line and not line.replace("\f", "").strip()


def _split_lines(text: str) -> list[str]:
    if text.endswith("\n"):
        text = text[:-1]
    if not text:
        return []
    return text.split("\n")


def _approx_tokens(text: str) -> int:
    count = len(text.split())
    if count == 0:
        return 0
    return math.ceil(count * 1.33)


def _resolve_input(raw: str | Path, root: Path) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _display_path(path: Path, root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _discover(path: Path) -> list[Path]:
    if path.is_file():
        return [path] if path.suffix.lower() in _EXTS else []
    if not path.is_dir():
        raise FileNotFoundError(path)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [name for name in dirnames if not name.startswith(".") and name not in _SKIP_DIRS]
        for name in filenames:
            if name.startswith("."):
                continue
            candidate = Path(dirpath) / name
            if candidate.suffix.lower() in _EXTS:
                found.append(candidate)
    found.sort(key=lambda item: item.relative_to(path).as_posix())
    return found


def _read_source(path: Path, root: Path) -> SourceFile:
    kind = _EXTS[path.suffix.lower()]
    if kind == "pdf":
        text = _read_pdf(path)
    else:
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        if kind == "mdx":
            text = _sanitize_mdx(text)
        elif kind == "html":
            text = _html_to_text(text)
    return SourceFile(path=_display_path(path, root), text=text, kind=kind)


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[str] = []
    for page in reader.pages:
        raw = page.extract_text() or ""
        if not isinstance(raw, str):
            raw = str(raw)
        cleaned = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n").strip()
        pages.append(cleaned)
    return "\n\f\n".join(pages)


def _sanitize_mdx(text: str) -> str:
    return _strip_jsx(_blank_import_export(text))


def _blank_import_export(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    skipping = False
    depth = 0
    for line in lines:
        if not skipping and _IMPORT_START.match(line):
            skipping = True
            depth = 0
        if skipping:
            depth += line.count("{") - line.count("}")
            depth += line.count("(") - line.count(")")
            out.append("")
            if depth <= 0:
                skipping = False
            continue
        out.append(line)
    return "\n".join(out)


def _strip_jsx(text: str) -> str:
    out: list[str] = []
    index = 0
    limit = len(text)
    while index < limit:
        char = text[index]
        nxt = text[index + 1] if index + 1 < limit else ""
        if char == "<" and (nxt.isalpha() or nxt in "/!"):
            index += 1
            quote: str | None = None
            while index < limit:
                current = text[index]
                if quote:
                    if current == quote:
                        quote = None
                    elif current == "\n":
                        out.append("\n")
                    index += 1
                    continue
                if current in "\"'":
                    quote = current
                    index += 1
                    continue
                if current == ">":
                    index += 1
                    break
                if current == "\n":
                    out.append("\n")
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style"}:
            self._skip += 1
        if lowered in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style"} and self._skip:
            self._skip -= 1
        if lowered in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.parts.append(data)


def _html_to_text(raw: str) -> str:
    parser = _HTMLText()
    parser.feed(raw)
    parser.close()
    lines: list[str] = []
    for line in "".join(parser.parts).split("\n"):
        collapsed = re.sub(r"[ \t]+", " ", line).strip()
        if collapsed:
            lines.append(collapsed)
    return "\n".join(lines)


def _range_tokens(lines: list[str], start: int, end: int) -> int:
    return _approx_tokens("\n".join(lines[start - 1 : end]))


def _chunk_has_body(lines: list[str], start: int | None, end: int | None) -> bool:
    if start is None or end is None:
        return False
    for line_no in range(start, end + 1):
        raw = lines[line_no - 1]
        stripped = raw.strip()
        if stripped and not _is_page_break(raw) and _HEADING_RE.match(stripped) is None:
            return True
    return False


def _split_oversized(
    lines: list[str], start: int, end: int, is_heading: bool, max_tokens: int
) -> list[tuple[int, int, bool]]:
    if is_heading or _range_tokens(lines, start, end) <= max_tokens:
        return [(start, end, is_heading)]
    parts: list[tuple[int, int, bool]] = []
    cursor = start
    line_no = start
    while line_no <= end:
        if line_no > cursor and _range_tokens(lines, cursor, line_no) > max_tokens:
            parts.append((cursor, line_no - 1, False))
            cursor = line_no
            continue
        line_no += 1
    if cursor <= end:
        parts.append((cursor, end, False))
    return parts


def _overlap_start(lines: list[str], start: int, end: int, overlap: int) -> int:
    if overlap <= 0:
        return end + 1
    tokens = 0
    chosen = end
    for line_no in range(end, start - 1, -1):
        raw = lines[line_no - 1]
        stripped = raw.strip()
        if not stripped or _is_page_break(raw):
            continue
        if tokens >= overlap:
            break
        chosen = line_no
        tokens += _approx_tokens(lines[line_no - 1])
        if tokens >= overlap:
            break
    return chosen


def _title_for(headings: list[tuple[int, str]], start: int, end: int, stem: str) -> str:
    inside = [title for line_no, title in headings if start <= line_no <= end]
    if inside:
        return inside[-1]
    before = [title for line_no, title in headings if line_no < start]
    if before:
        return before[-1]
    return stem


def _pretty_stem(path: str) -> str:
    stem = Path(path).stem.replace("-", " ").replace("_", " ")
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem or "documentation"


def _blocks(lines: list[str]) -> list[tuple[int, int, bool]]:
    blocks: list[tuple[int, int, bool]] = []
    index = 0
    limit = len(lines)
    while index < limit:
        if _is_page_break(lines[index]) or not lines[index].strip():
            index += 1
            continue
        stripped = lines[index].strip()
        if _HEADING_RE.match(stripped):
            blocks.append((index + 1, index + 1, True))
            index += 1
            continue
        start = index
        index += 1
        while index < limit:
            if (
                _is_page_break(lines[index])
                or not lines[index].strip()
                or _HEADING_RE.match(lines[index].strip())
            ):
                break
            index += 1
        blocks.append((start + 1, index, False))
    return blocks


def _page_numbers(lines: list[str]) -> list[int]:
    pages: list[int] = []
    page = 1
    for line in lines:
        pages.append(page)
        if _is_page_break(line):
            page += 1
    return pages


def _chunk_file(source: SourceFile, *, max_tokens: int, overlap: int) -> list[Doc]:
    lines = _split_lines(source.text)
    if not any(line.strip() and not _is_page_break(line) for line in lines):
        return []
    pages = _page_numbers(lines)
    headings: list[tuple[int, str]] = []
    for line_no, line in enumerate(lines, start=1):
        match = _HEADING_RE.match(line.strip())
        if match:
            headings.append((line_no, match.group(2).strip().strip("#").strip()))
    pieces: list[tuple[int, int, bool]] = []
    for start, end, is_heading in _blocks(lines):
        pieces.extend(_split_oversized(lines, start, end, is_heading, max_tokens))

    ranges: list[tuple[int, int]] = []
    cur_start: int | None = None
    cur_end: int | None = None
    cur_tokens = 0

    def close() -> None:
        nonlocal cur_start, cur_end, cur_tokens
        if cur_start is None or cur_end is None:
            return
        ranges.append((cur_start, cur_end))
        cur_start = None
        cur_end = None
        cur_tokens = 0

    def begin(start: int, end: int, tokens: int) -> None:
        nonlocal cur_start, cur_end, cur_tokens
        origin = start
        if ranges and overlap > 0:
            prev_start, prev_end = ranges[-1]
            origin = min(start, _overlap_start(lines, prev_start, prev_end, overlap))
            if source.kind == "pdf":
                target = pages[start - 1]
                while origin < start and (_is_page_break(lines[origin - 1]) or pages[origin - 1] != target):
                    origin += 1
            while origin < start and not lines[origin - 1].strip():
                origin += 1
        cur_start = origin
        cur_end = end
        cur_tokens = tokens

    for start, end, is_heading in pieces:
        tokens = _range_tokens(lines, start, end)
        if tokens <= 0 and not is_heading:
            continue
        page_break = source.kind == "pdf" and cur_end is not None and pages[start - 1] != pages[cur_end - 1]
        has_body = _chunk_has_body(lines, cur_start, cur_end)
        overflow = cur_end is not None and cur_tokens + tokens > max_tokens and has_body
        new_section = is_heading and cur_end is not None and has_body
        if page_break or overflow or new_section:
            close()
        if cur_start is None:
            begin(start, end, tokens)
        else:
            cur_end = end
            cur_tokens += tokens
    close()

    stem = _pretty_stem(source.path)
    docs: list[Doc] = []
    seen_ids: dict[str, int] = {}
    for start, end in ranges:
        while start < end and not lines[start - 1].strip():
            start += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        if start > end or not lines[start - 1].strip() or _is_page_break(lines[start - 1]):
            continue
        text = "\n".join(lines[start - 1 : end]).strip()
        if not text:
            continue
        title = _title_for(headings, start, end, stem)
        page = pages[start - 1]
        doc_id = f"{source.path}#p{page}" if source.kind == "pdf" else f"{source.path}#L{start}-L{end}"
        seen_ids[doc_id] = seen_ids.get(doc_id, 0) + 1
        if seen_ids[doc_id] > 1:
            doc_id = (
                f"{source.path}#p{page}#L{start}-L{end}"
                if source.kind == "pdf"
                else f"{doc_id}-{seen_ids[doc_id]}"
            )
        docs.append(Doc(id=doc_id, path=source.path, text=text, line_start=start, line_end=end, title=title))
    return docs
