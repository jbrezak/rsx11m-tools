#!/usr/bin/env python3
"""doctoc.py: keep a table of contents in each Markdown document.

    doctoc.py FILE...            write or refresh the table of contents in each FILE
    doctoc.py --check FILE...    change nothing; exit 1 and name the files whose table is missing or stale

The table sits between the markers `<!-- toc -->` and `<!-- /toc -->`.  A document without markers gets them, after the paragraph that follows its
first heading (the title).  A document that already has a hand-written "Table of Contents" or "Contents" section is left alone.  The table lists
every heading after the title down to two levels below it; headings inside code fences are not headings.  Anchors follow GitHub's rules
(lower case, punctuation dropped, spaces to hyphens, a repeated heading gets -1, -2).
"""
import re
import sys

BEGIN = "<!-- toc -->"
END = "<!-- /toc -->"
HAND = re.compile(r"^#{1,6}\s+(table of contents|contents)\s*$", re.I)


def headings(lines):
    """(depth, text, line number) of every ATX heading outside a code fence."""
    out, fence = [], None
    for n, line in enumerate(lines):
        m = re.match(r"^\s*(```+|~~~+)", line)
        if m:
            mark = m.group(1)[0]
            if fence is None:
                fence = mark
            elif fence == mark:
                fence = None
            continue
        if fence:
            continue
        h = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if h:
            out.append((len(h.group(1)), h.group(2), n))
    return out


def plain(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # a link is its text
    return re.sub(r"[`*]|<[^>]+>", "", text).strip()


def slug(text, seen):
    s = plain(text).lower()
    s = re.sub(r"[^\w\- ]", "", s, flags=re.UNICODE).replace(" ", "-")
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else "%s-%d" % (s, n)


def table(lines):
    hs = headings(lines)
    if len(hs) < 2:
        return None
    title = hs[0][0]
    seen, items = {}, []
    for depth, text, n in hs:
        a = slug(text, seen)                  # every heading takes its number, listed or not
        if n == hs[0][2] or depth > title + 2:
            continue
        items.append("%s- [%s](#%s)" % ("  " * max(0, depth - title - 1), plain(text), a))
    return items or None


def refresh(text):
    """The text with its table of contents written (or None when the document has no use for one)."""
    lines = text.split("\n")
    if any(HAND.match(l) for l in lines):
        return text
    if BEGIN in lines and END in lines:
        a, b = lines.index(BEGIN), lines.index(END)
        rest = lines[:a] + lines[b + 1:]
        # the table is computed without its own lines
        items = table(rest)
        if items is None:
            return text
        return "\n".join(lines[:a + 1] + [""] + items + [""] + lines[b:])
    items = table(lines)
    if items is None:
        return text
    hs = headings(lines)
    i = hs[0][2] + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    while True:                                         # the first block after the title (and the block it introduces, when it ends in a colon)
        start = i
        while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
            i += 1
        if i == start or not lines[i - 1].rstrip().endswith(":"):
            break
        while i < len(lines) and not lines[i].strip():
            i += 1
    block = ([] if i > 0 and not lines[i - 1].strip() else [""]) + [BEGIN, ""] + items + ["", END]
    return "\n".join(lines[:i] + block + lines[i:])


def main(argv):
    check = "--check" in argv
    files = [a for a in argv if not a.startswith("--")]
    stale = []
    for f in files:
        old = open(f, encoding="utf-8").read()
        new = refresh(old)
        if new != old:
            if check:
                stale.append(f)
            else:
                open(f, "w", encoding="utf-8").write(new)
                print("doctoc: " + f)
    if stale:
        print("doctoc: table of contents missing or stale in: " + " ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
