"""tools/doctoc.py: the tables of contents in doc/*.md are current, and the generator's rules."""
import glob, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import doctoc  # noqa: E402


def test_every_document_has_a_current_table_of_contents():
    docs = sorted(glob.glob(os.path.join(ROOT, "doc", "*.md")))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "doctoc.py"), "--check"] + docs, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + "\nrun: python3 tools/doctoc.py doc/*.md"


def test_the_table_is_written_after_the_first_paragraph_and_is_stable():
    text = "# Title\n\nIntro line.\n\n## One\n\n### One A\n\n#### too deep\n\n## Two\n"
    once = doctoc.refresh(text)
    assert once.startswith("# Title\n\nIntro line.\n\n<!-- toc -->\n\n- [One](#one)\n  - [One A](#one-a)\n- [Two](#two)\n\n<!-- /toc -->\n\n## One")
    assert doctoc.refresh(once) == once


def test_a_heading_in_a_code_fence_is_not_a_heading():
    text = "# T\n\nIntro.\n\n```\n## not a heading\n```\n\n## Real\n\n## Also\n"
    out = doctoc.refresh(text)
    assert "not-a-heading" not in out and "[Real](#real)" in out


def test_a_repeated_heading_gets_a_numbered_anchor():
    out = doctoc.refresh("# T\n\nIntro.\n\n## Same\n\n## Same\n")
    assert "(#same)" in out and "(#same-1)" in out


def test_a_hand_written_table_of_contents_is_left_alone():
    text = "# T\n\nIntro.\n\n## Table of Contents\n\n1. [A](#a)\n\n## A\n"
    assert doctoc.refresh(text) == text


def test_an_intro_that_ends_in_a_colon_keeps_its_list():
    out = doctoc.refresh("# T\n\nIt has:\n\n- a\n- b\n\n## One\n\n## Two\n")
    assert out.index("- b") < out.index("<!-- toc -->")
