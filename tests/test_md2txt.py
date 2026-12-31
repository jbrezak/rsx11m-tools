"""Tests for tools/md2txt.py — Markdown to 7-bit ASCII text conversion.

md2txt.py backs "bundle" targets that ship a plain-text README (e.g. the
a project's readme.txt target), so the guarantees under test are: output is
pure 7-bit ASCII, markdown markup is stripped, and common Unicode symbols get
readable transliterations.
"""
from __future__ import annotations
import os, sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

import md2txt
from md2txt import convert, to_ascii


def assert_ascii(text: str) -> None:
    assert all(ord(c) < 0x80 for c in text)


def test_output_is_always_seven_bit_ascii():
    text = convert("# Héllo ⚠️ wörld — «quotes» ✅ 日本語\n")
    assert_ascii(text)


def test_common_transliterations():
    assert to_ascii("em—dash") == "em--dash"
    assert to_ascii("en–dash") == "en-dash"
    assert to_ascii("‘curly’ “quotes”") == "'curly' \"quotes\""
    assert to_ascii("©") == "(c)"
    assert to_ascii("✅") == "OK"
    assert to_ascii("⚠️") == "(!)"
    assert to_ascii("a → b") == "a -> b"
    assert to_ascii("café") == "cafe"


def test_unknown_characters_become_question_marks():
    assert to_ascii("日") == "?"


def test_h1_and_h2_headings_are_underlined():
    text = convert("# Title\n\n## Section\n")
    lines = text.splitlines()
    assert lines[0] == "TITLE"
    assert lines[1] == "====="
    assert "Section" in lines
    assert "-------" in lines


def test_emphasis_links_and_code_spans_are_stripped():
    text = convert("This is **bold**, *italic*, and `code` with a [link](src/md4.mac).\n")
    assert "This is bold, italic, and code with a link." in text
    assert "*" not in text and "`" not in text and "](" not in text


def test_external_urls_are_kept_visible():
    text = convert("See [the RFC](https://example.com/rfc).\n")
    assert "the RFC (https://example.com/rfc)" in text


def test_code_fences_are_indented_and_fence_lines_dropped():
    text = convert("```text\nMOV #1,R0\n```\n")
    assert "    MOV #1,R0" in text
    assert "```" not in text


def test_table_separator_rows_are_dropped_but_data_rows_kept():
    text = convert("| A | B |\n|---|---|\n| 1 | 2 |\n")
    assert "| A | B |" in text
    assert "| 1 | 2 |" in text
    assert "---" not in text


def test_long_paragraphs_wrap_to_width():
    text = convert(("word " * 60).strip() + "\n", width=40)
    for line in text.splitlines():
        assert len(line) <= 40


def test_bullet_markers_are_normalized():
    text = convert("* one\n+ two\n- three\n")
    assert "- one" in text and "- two" in text and "- three" in text


def test_cli_writes_output_file_and_creates_parent_dirs(tmp_path: Path):
    src = tmp_path / "README.md"
    src.write_text("# Hi — there\n", encoding="utf-8")
    dst = tmp_path / "build" / "host" / "readme.txt"

    assert md2txt.main([str(src), str(dst)]) == 0
    data = dst.read_bytes()
    assert all(b < 0x80 for b in data)
    assert data.startswith(b"HI -- THERE\n")
