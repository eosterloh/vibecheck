"""Tests for documentation loading and chunking."""

from __future__ import annotations

import itertools
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from evalcore.generate.docs import SourceFile, _split_lines, chunk_files, load_docs
from evalcore.textutil import sentences

FIXTURES = Path(__file__).parent / "fixtures" / "docs"


def test_fixture_sentence_count() -> None:
    files = load_docs([FIXTURES], root=FIXTURES)
    count = 0
    for source in files:
        for sentence in sentences(source.text):
            words = len(sentence.split())
            if 8 <= words <= 40:
                count += 1
    assert count >= 60


def test_load_docs_sorts_and_kinds() -> None:
    files = load_docs([FIXTURES], root=FIXTURES)
    assert [source.path for source in files] == sorted(source.path for source in files)
    kinds = {source.kind for source in files}
    assert kinds == {"html", "md", "txt"}
    assert sum(source.kind == "md" for source in files) == 3
    html = next(source for source in files if source.kind == "html")
    assert "secret-token" not in html.text
    assert "secret-style" not in html.text
    assert "<p>" not in html.text
    assert "within 4 hours" in html.text
    assert "\n" in html.text


def test_chunk_line_ranges_are_exact() -> None:
    files = load_docs([FIXTURES], root=FIXTURES)
    by_path = {source.path: source for source in files}
    docs = chunk_files(files)
    assert docs
    for doc in docs:
        lines = _split_lines(by_path[doc.path].text)
        assert "\n".join(lines[doc.line_start - 1 : doc.line_end]).strip() == doc.text
        assert doc.line_start >= 1
        assert doc.line_end >= doc.line_start
        assert doc.title
        assert doc.id.startswith(f"{doc.path}#")


def test_chunk_overlap_when_file_exceeds_max_tokens() -> None:
    paragraphs = [
        f"Line {index} discusses cinderwick policy number {index} with extra words aplenty."
        for index in range(12)
    ]
    text = "\n\n".join(paragraphs)
    docs = chunk_files([SourceFile("long.md", text, "md")], max_tokens=30, overlap=12)
    assert len(docs) >= 2
    overlapped = False
    for left, right in itertools.pairwise(docs):
        left_lines = set(range(left.line_start, left.line_end + 1))
        right_lines = set(range(right.line_start, right.line_end + 1))
        if left_lines & right_lines:
            overlapped = True
            break
    assert overlapped
    lines = _split_lines(text)
    for doc in docs:
        assert "\n".join(lines[doc.line_start - 1 : doc.line_end]).strip() == doc.text


def test_heading_becomes_chunk_title() -> None:
    text = "# Pour rules\n\nSoy pillars can be shipped within 10 days after the cure ends.\n"
    docs = chunk_files([SourceFile("pour.md", text, "md")])
    assert len(docs) == 1
    assert docs[0].title == "Pour rules"
    assert docs[0].id == "pour.md#L1-L3"
    assert "Soy pillars" in docs[0].text


def test_mdx_blanks_imports_and_jsx_without_losing_lines(tmp_path: Path) -> None:
    raw = (
        'import Button from "./Button"\n'
        "\n"
        "# Cure\n"
        "\n"
        "The <Badge>atelier</Badge> supports 4 pour stations for weekend crews.\n"
    )
    path = tmp_path / "guide.mdx"
    path.write_text(raw, encoding="utf-8")
    source = load_docs([path], root=tmp_path)[0]
    assert source.kind == "mdx"
    assert source.path == "guide.mdx"
    lines = source.text.split("\n")
    assert lines[0] == ""
    assert lines[2] == "# Cure"
    assert "Button" not in source.text
    assert "<Badge>" not in source.text
    assert "atelier supports 4 pour stations" in source.text
    assert len(source.text.splitlines()) == len(raw.splitlines())


def test_mdx_multiline_import_is_blanked(tmp_path: Path) -> None:
    raw = 'import {\n  Badge\n} from "./ui"\n\nHello atelier crew members today.\n'
    path = tmp_path / "widget.mdx"
    path.write_text(raw, encoding="utf-8")
    source = load_docs([path], root=tmp_path)[0]
    assert "Badge" not in source.text
    assert "Hello atelier crew members today." in source.text


def test_skips_hidden_and_vendor_dirs(tmp_path: Path) -> None:
    (tmp_path / "b.md").write_text("Visible beta document for the studio team.\n", encoding="utf-8")
    (tmp_path / "a.md").write_text("Visible alpha document for the studio team.\n", encoding="utf-8")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "c.md").write_text("Visible nested document for the studio team.\n", encoding="utf-8")
    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    (hidden / "secret.md").write_text("nope\n", encoding="utf-8")
    vendor = tmp_path / "node_modules"
    vendor.mkdir()
    (vendor / "pkg.md").write_text("nope\n", encoding="utf-8")
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "lib.md").write_text("nope\n", encoding="utf-8")
    (tmp_path / ".ignore.md").write_text("nope\n", encoding="utf-8")
    files = load_docs([tmp_path], root=tmp_path)
    assert [source.path for source in files] == ["a.md", "b.md", "sub/c.md"]


def test_pdf_pages_are_form_feed_separated(tmp_path: Path) -> None:
    path = tmp_path / "manual.pdf"
    _write_pdf(
        path, ["Cinderwick cure window is 14 days.", "Wholesale buyers can be refunded within 30 days."]
    )
    source = load_docs([path], root=tmp_path)[0]
    assert source.kind == "pdf"
    assert source.path == "manual.pdf"
    assert "\f" in source.text
    assert "Cinderwick" in source.text
    assert "Wholesale" in source.text
    docs = chunk_files([source])
    assert {doc.id for doc in docs} == {"manual.pdf#p1", "manual.pdf#p2"}
    lines = _split_lines(source.text)
    for doc in docs:
        assert "\n".join(lines[doc.line_start - 1 : doc.line_end]).strip() == doc.text


def _write_pdf(path: Path, pages: list[str]) -> None:
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)
