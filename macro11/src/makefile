CFLAGS ?= -O -g

MACRO11_SRCS = macro11.c \
	assemble.c assemble_globals.c assemble_aux.c	\
	extree.c listing.c macros.c parse.c rept_irpc.c symbols.c \
	mlb.c object.c stream2.c util.c rad50.c

MACRO11_OBJS = $(MACRO11_SRCS:.c=.o)

DUMPOBJ_SRCS = dumpobj.c rad50.c

DUMPOBJ_OBJS = $(DUMPOBJ_SRCS:.c=.o)

ALL_SRCS = $(MACRO11_SRCS) $(DUMPOBJ_SRCS)

all: macro11 dumpobj

tags: macro11 dumpobj
	ctags *.c *.h

macro11: $(MACRO11_OBJS) makefile
	$(CC) $(CFLAGS) -o macro11 $(MACRO11_OBJS) -lm

dumpobj: $(DUMPOBJ_OBJS) makefile
	$(CC) $(CFLAGS) -o dumpobj $(DUMPOBJ_OBJS)

MACRO11_OBJS: makefile
DUMPOBJ_OBJS: makefile

# make's implicit rule compiles a .c without knowing which .h it
# includes, and only the handful of explicit rules below name any.  So
# a change to symbols.h left assemble.o and friends stale: the link
# still succeeds, and what it produces is an assembler comparing
# op->value against enum constants that have since moved.  The result
# looks like a bug in whatever source the stale objects were first
# blamed for, which is a poor trade for two lines.

MACRO11_HDRS = $(wildcard *.h)

$(MACRO11_OBJS) $(DUMPOBJ_OBJS): $(MACRO11_HDRS)

clean:
	-rm -f $(MACRO11_OBJS) $(DUMPOBJ_OBJS) macro11 dumpobj

macro11.o: macro11.c macro11.h rad50.h object.h  stream2.h \
 mlb.h util.h
mlb.o: mlb.c  rad50.h stream2.h mlb.h macro11.h util.h
object.o: object.c rad50.h object.h
stream2.o: stream2.c macro11.h  stream2.h
util.o: util.c util.h
rad50.o: rad50.c rad50.h
dumpobj.o: dumpobj.c rad50.h util.h
rad50.o: rad50.c rad50.h

# Since the only tests we have so far are for crashes,
# just try to assemble. Later, we will need expected/actual tests.

# Test that all options requiring a value bail out if it's not present.
argtests: macro11
	@ for OPT in -e -d -m -p -o -l -ysl ; do \
	  ./macro11 foo.mac $$OPT     2> /dev/null; \
    if (( $$? == 1 )); then echo PASS; else echo FAIL; fi; \
    echo "  $$OPT missing value"; \
	  ./macro11 foo.mac $$OPT -v  2> /dev/null; \
    if (( $$? == 1 )); then echo PASS; else echo FAIL; fi; \
    echo "  $$OPT fol. by option"; \
	done
	@ ./macro11 foo.mac $$OPT -x -v 2> /dev/null; \
    if (( $$? == 1 )); then echo PASS; else echo FAIL; fi; \
    echo "  -x must be the last option"

tests: macro11 argtests nestedtests formtests rsxtests
	@ ACTUAL=`./macro11 tests/test-undef.mac 2>&1`; \
	if [ -z "$$ACTUAL" ]; then echo PASS; else echo FAIL; fi; \
	echo "  test-undef.mac (.MCALL of a name in no library is not an error)"

nestedtests: macro11
	python3 -I tests/test-nested-labels.py
	python3 -I tests/test-stacked-labels.py

rsxtests: macro11
	python3 -I tests/test-rsx-sources.py

formtests: macro11
	python3 -I tests/test-smb-forms.py

# Real MACRO-11 sources live outside the repository. Point TESTDIR at a
# tree laid out as
#
#   <TESTDIR>/ssh/*.mac   the sources
#   <TESTDIR>/mlb/*       the RSX macro libraries they .MCALL from
#   <TESTDIR>/kat/*.LST   listings from DEC's MACRO V05.05, one per source
#
# Two targets. sshtests is the crash-and-hang guard: it only checks that
# macro11 gets through every source, since these files legitimately report
# errors macro11 does not yet handle. katcmp is the expected-output test:
# it assembles with the libraries loaded, writes a listing, and compares
# the object code against the DEC listing with ../tools/katcmp.py. A
# source with no <TESTDIR>/kat counterpart is skipped.

TESTDIR ?= ../../macro11-tests
KATCMP  ?= ../tools/katcmp.py

# -m is repeatable, one library per option.
SSHMLBS = $(wildcard $(TESTDIR)/mlb/*.mlb) $(wildcard $(TESTDIR)/mlb/*.sml)

sshmlibflags = $(foreach l,$(SSHMLBS),-m $(l))

sshtests: macro11
	@if [ ! -d "$(TESTDIR)/ssh" ]; then \
	  echo "SKIP no sources in $(TESTDIR)/ssh"; exit 0; \
	fi; \
	fail=0; \
	for f in $(TESTDIR)/ssh/*.mac; do \
	  ./macro11 $$f -o /dev/null -l /dev/null $(call sshmlibflags) \
	    > /dev/null 2>&1; rc=$$?; \
	  if [ $$rc -gt 1 ]; then \
	    echo "FAIL $$f (exit $$rc)"; fail=1; \
	  else \
	    echo "PASS $$f"; \
	  fi; \
	done; \
	exit $$fail

# Conditional assembly, LR 6.9.  Two files, and neither is a crash
# guard: each is compared against an expectation written out from the
# manual rather than captured from a run, so a disagreement is a
# finding about macro11 and not a new baseline.
#
#   test-if.mac      every condition in Table 6-6, its complement, the
#                    LR 6.9.2 subconditionals, the LR 6.9.3 immediate
#                    conditional, the LR 6.9.4 PAL-11R spellings,
#                    nesting, & and ! in DF/NDF, and a condition
#                    inside a macro -- the shapes the RSX sources
#                    actually use.  Each block that should be
#                    assembled emits one .WORD, each control that
#                    should not emits one too, so the word column is
#                    the whole test.  It must also assemble cleanly:
#                    a file that reports nothing and exits 0.
#   test-if-err.mac  the lines LR 6.9.1 says must be flagged, and the
#                    exit status that says they were.
#
# What is NOT covered: .IFGE, which LR 6.9.4 does not list, and an
# unrecognised directive in general.  macro11 turns the latter into an
# implied .WORD rather than flagging it, which is a gap of its own and
# not one this pair of files can close.

iftests: macro11
	@ tmp=`mktemp -d`; \
	./macro11 tests/test-if.mac -o $$tmp/if.obj -l $$tmp/if.lst \
	  > $$tmp/if.err 2>&1; rc=$$?; \
	awk '$$2 ~ /^[0-9][0-9][0-9][0-9][0-9][0-9]$$/ \
	     && $$3 ~ /^[0-9]+$$/ \
	     {printf "%s %s\n", $$2, $$3}' $$tmp/if.lst > $$tmp/if.got; \
	grep -v '^;' tests/test-if.exp | grep -v '^[[:space:]]*$$' \
	  > $$tmp/if.want; \
	if [ $$rc -eq 0 ] && [ ! -s $$tmp/if.err ] \
	   && diff -u $$tmp/if.want $$tmp/if.got > $$tmp/if.diff; then \
	  echo "PASS test-if.mac (`wc -l < $$tmp/if.want | tr -d ' '` words)"; \
	else \
	  echo "FAIL test-if.mac (exit $$rc)"; cat $$tmp/if.err $$tmp/if.diff; \
	fi; \
	./macro11 tests/test-if-err.mac -o $$tmp/ie.obj 2>&1 >/dev/null \
	  | grep '^tests/test-if-err\.mac:[0-9][0-9]*: ' \
	  | sed 's|^tests/test-if-err\.mac:\([0-9][0-9]*\): \*\*\*ERROR |\1 |' \
	  | sort > $$tmp/ie.got; \
	./macro11 tests/test-if-err.mac -o /dev/null > /dev/null 2>&1; \
	  erc=$$?; \
	grep -v '^;' tests/test-if-err.exp | grep -v '^[[:space:]]*$$' \
	  | sort > $$tmp/ie.want; \
	if [ $$erc -eq 0 ]; then \
	  echo "FAIL test-if-err.mac exited $$erc with errors to report"; \
	elif diff -u $$tmp/ie.want $$tmp/ie.got > $$tmp/ie.diff; then \
	  echo "PASS test-if-err.mac (`wc -l < $$tmp/ie.want | tr -d ' '` lines flagged)"; \
	else \
	  echo "FAIL test-if-err.mac"; cat $$tmp/ie.diff; \
	fi; \
	rm -rf $$tmp

katcmp: macro11
	@if [ ! -d "$(TESTDIR)/ssh" ]; then \
	  echo "SKIP no sources in $(TESTDIR)/ssh"; exit 0; \
	fi; \
	mkdir -p $(TESTDIR)/out; \
	fail=0; \
	for f in $(TESTDIR)/ssh/*.mac; do \
	  b=`basename $$f .mac | tr a-z A-Z`; \
	  ./macro11 $$f -o $(TESTDIR)/out/$$b.obj -d ME \
	    -l $(TESTDIR)/out/$$b.lst $(call sshmlibflags) > /dev/null 2>&1; \
	  if [ ! -f "$(TESTDIR)/kat/$$b.LST" ]; then \
	    echo "SKIP $$f (no reference)"; continue; \
	  fi; \
	  python3 -I $(KATCMP) $(TESTDIR)/out/$$b.lst \
	    $(TESTDIR)/kat/$$b.LST || fail=1; \
	done; \
	exit $$fail
