#!/usr/bin/env python3
"""Compare the object code in two MACRO-11 .LST listings.

A whole-listing diff is useless here.  DEC's listing carries a page
header with the assembler version and the date it ran, the statement
numbers restart whenever an .INCLUDE is interleaved differently, the
addresses restart at every .PSECT, and the two listings do not cover
the same ground at all: DEC prints the address of every statement but
lists none of the words a macro expansion produces, while macro11
prints the address only on the lines that emit code and lists every
expansion word, and DEC appends a symbol table and section summary
macro11 does not generate.

The one thing both listings state faithfully is the source text of each
line, so that is what this keys on.  For every source line in the
reference it looks for the same line in the actual listing and checks
that macro11 assembled the same words at the same address.  Lines only
macro11 has -- the body of an expanded macro -- are not errors and are
not compared; the direction that matters is reference -> actual, since
the question is whether macro11 produces what DEC produced.

DEC marks a relocated operand with an apostrophe and an external one
with G.  Both are stripped: they describe the relocation, not the word.

Usage:
    katcmp.py ACTUAL.LST REFERENCE.LST [-n CONTEXT]

Exit status is 0 when every reference line agrees and 1 otherwise.
"""

import collections
import re
import sys

# One listing line.  DEC separates the columns with tabs and macro11
# with spaces.  macro11 also has source-only lines that carry no
# address at all, because it prints the address only on the line that
# emitted something.
LINE = (
    re.compile(r'^\s*(?P<num>\d+)\t(?P<addr>\d{6})\t(?P<rest>.*)$'),
    re.compile(r'^\s*(?P<num>\d+)\s+(?P<addr>\d{6})\s+(?P<rest>.*)$'),
    re.compile(r'^\s+(?P<addr>\d{6})\s+(?P<rest>.*)$'),
    re.compile(r'^\s*(?P<num>\d+)[\t ]+(?P<addr>)(?P<rest>.*)$'),
)

WORD = re.compile(r"\d{1,6}(?:[A-Z]|')?")

# DEC prefixes a flagged statement with its error code, in the margin
# where the statement number goes:
#
#     A    62<TAB>000114<TAB>103777 ...  BCS  F10$
#
# Nothing in LINE below matches that, so every flagged line used to be
# dropped from the reference -- and with it the words on it.  TSTRMSCF
# has 31 such lines and was scoring a clean sheet, including nine BCS
# whose out-of-range filler macro11 was getting wrong.
#
# Only strip it when the rest of the line is a listing line anyway, so
# a symbol-table entry or prose that happens to open with two capitals
# is left alone.
ERRFLAG = re.compile(r'^[A-Z]{1,2}[ \t]+(?=\d)')

# DEC's tail matter, which is not object code: the section summary
# prints one line per PSECT as "<name> <addr> <len> (flags)", and the
# symbol table and statistics follow it.
SECTION_SUMMARY = re.compile(r'^[.\w$][\w.$]*\s+\d{6}\s+\d{6}\s+\(')
STOP = re.compile(r'^\s*(Symbol table|Errors detected|\*\*\* Assembler)')

# DEC puts the repeat count, in octal, in the word column of a .REPT
# line.  "BLK64:  .REPT   64." lists 000100 and ".REPT 16." lists 20:
# five counts across TSTPBK2, TSTAPERF, TSTHMSH1 and TSTHS256 all
# came out as the octal of the count, never as code.  It is metadata
# about the loop, not something the .REPT line assembles.
#
# macro11 prints no word there at all -- it lists every line of the
# expansion instead -- so comparing the two columns reads as a
# disagreement on 22 lines spread over seven listings.  Dropping the
# column on both sides makes the comparison one-sided, like .EVEN
# padding, and the bytes the loop emits are still checked, on the
# expansion's own lines.
REPT = re.compile(r'^(?:[\w.$]+\s*:\s*)?\.REPT\b', re.IGNORECASE)

# DEC's listing page is 132 columns and the echoed source text is cut
# at it: a long line simply stops, mid token, and the rest is never
# printed.  SSHDKEY has four such lines, all of them .MSG calls carrying
# eight %P conversions and eight operands, and every one of them is
# exactly 132 characters with seven tabs.  macro11 echoes the whole
# line -- up to 168 characters in that listing -- so the reference text
# is a prefix of the actual rather than equal to it.
#
# That is a difference in the listing, not in the object code: the
# words on those four lines are identical.  So a reference line that
# ran off the edge of the page is matched against an actual line whose
# text begins with it, rather than reported as missing.  The flag is
# what keeps this from widening into a general prefix match -- a
# reference that fit on the page is compared exactly, because for one
# that did DEC printed all of it and there is nothing to excuse.
DEC_LINE = 132


def split_words(rest):
    """Object words and source text out of the text after the address."""
    toks = re.split(r'[\t ]+', rest.strip())
    words = []
    for tok in toks:
        if not WORD.fullmatch(tok):
            break
        words.append(tok.strip("'").lstrip('0') or '0')
    return words, ' '.join(toks[len(words):])


def match_line(s):
    """The first LINE pattern that fits, allowing a DEC error flag.

    The flag is tried second rather than first so that an unflagged
    line is parsed exactly as before.
    """
    for rx in LINE:
        m = rx.match(s)
        if m:
            return m
    unf = ERRFLAG.match(s)
    if unf is None:
        return None
    for rx in LINE:
        m = rx.match(s[unf.end():])
        if m:
            return m
    return None


def rows(path):
    """(address or None, words, source text, ran off the page) per line.

    The flag is DEC_LINE above: whether this line was long enough that
    DEC may have cut the echoed source text short.  It is only ever
    read off the reference, since only DEC truncates.
    """
    out = []
    with open(path, 'r', encoding='latin-1') as fp:
        for line in fp:
            s = line.rstrip('\r\n')
            if STOP.match(s):
                break
            m = match_line(s)
            if m is None:
                continue
            addr = m.group('addr')
            if SECTION_SUMMARY.match(s):
                continue
            words, text = split_words(m.group('rest'))
            if text and REPT.match(text):
                words = []
            if text:
                out.append((int(addr, 8) if addr else None, words, text,
                            len(s) >= DEC_LINE))
    return out


def index(rows_):
    """Source text -> list of rows, in listing order."""
    bytext = collections.OrderedDict()
    for row in rows_:
        bytext.setdefault(row[2], []).append(row)
    return bytext


def actual_for(a, arows, text, truncated):
    """The actual rows a reference line's text corresponds to.

    An exact hit first.  A reference that DEC cut off the edge of its
    page has a prefix of macro11's text rather than an equal one, so
    it is looked for as a prefix -- but only then, and scanned out of
    the ordered row list rather than out of the index, because the
    subsequence test below needs them in listing order and the index
    groups by text.
    """
    got = a.get(text)
    if got is not None:
        return got
    if not truncated:
        return None
    got = [row for row in arows if row[2].startswith(text)]
    return got or None


def agrees(actual_row, ref_row):
    """Whether one listing line confirms the reference's.

    Neither listing shows everything, so the comparison is
    deliberately one-sided:

      words    DEC never lists the words a macro expansion produces
               and never lists .EVEN padding, so it can omit words
               macro11 shows.  Where DEC does show words, macro11 has
               to show the same ones -- that is the encoding check.

      address  DEC prints the address of every statement line,
               including a label and a macro call; macro11 prints one
               only where it emitted something.  An address can
               therefore only be compared when both listings have
               one, which is the case for every line that assembles.
    """
    raddr, rwords = ref_row[0], ref_row[1]
    aaddr, awords = actual_row[0], actual_row[1]

    if rwords and awords != rwords:
        return False
    if raddr is not None and aaddr is not None and raddr != aaddr:
        return False
    return True


def compare(actual, reference):
    arows = rows(actual)
    a = index(arows)
    r = index(rows(reference))

    missing = []
    mismatched = []
    for text, refrows in r.items():
        truncated = any(row[3] for row in refrows)
        actual_rows = actual_for(a, arows, text, truncated)
        if actual_rows is None:
            missing.append((text, refrows))
            continue
        # macro11 interleaves the body of every macro it expands, so
        # its list for a piece of source text can be longer than DEC's.
        # What has to hold is that DEC's entries appear in it, in
        # order.  That makes this a subsequence test.  The count of
        # matches is kept separately from the scan position: they walk
        # different lists and comparing one against the length of the
        # other reports every longer list as a mismatch.
        i = 0
        found = 0
        for want in refrows:
            while i < len(actual_rows) and not agrees(actual_rows[i], want):
                i += 1
            if i >= len(actual_rows):
                break
            i += 1
            found += 1
        if found != len(refrows):
            mismatched.append((text, refrows, actual_rows))
    return missing, mismatched


def summarize(actual, reference, context=6):
    """(rc, mismatched, missing, lines) for one pairing.

    crosskat imports this rather than running katcmp as a subprocess for
    every candidate, because it has to rank candidates against each other
    and that needs the counts, not just the exit status.
    """
    missing, mismatched = compare(actual, reference)

    if not missing and not mismatched:
        return 0, 0, 0, ['%s: MATCH' % actual]

    lines = []
    if missing:
        lines.append('%s: %d reference lines macro11 did not produce'
                     % (actual, len(missing)))
        for text, refrows in missing[:context]:
            lines.append('    %-44s %s' % (text[:44], _fmt(refrows)))
    if mismatched:
        lines.append('%s: %d lines assembled differently'
                     % (actual, len(mismatched)))
        for text, refrows, actual_rows in mismatched[:context]:
            lines.append('    %-40s' % text[:40])
            lines.append('        reference %s' % _fmt(refrows))
            lines.append('        actual    %s' % _fmt(actual_rows))
    return 1, len(mismatched), len(missing), lines


def main(argv):
    if len(argv) < 3:
        sys.stderr.write(__doc__)
        return 2

    context = 6
    args = argv[1:]
    if '-n' in args:
        i = args.index('-n')
        context = int(args[i + 1])
        del args[i:i + 2]

    rc, _, _, lines = summarize(args[0], args[1], context)
    for line in lines:
        print(line)
    return rc


def _fmt(refrows):
    out = []
    for row in refrows:
        addr, words = row[0], row[1]
        out.append('%s:%s' % ('%06o' % addr if addr is not None else '??????',
                              ','.join(words) if words else '-'))
    return ' '.join(out)


if __name__ == '__main__':
    sys.exit(main(sys.argv))