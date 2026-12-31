# bru_reader: DEC BRU backups on the host

`tools/bru_reader.py` reads the tapes and tape images written by BRU, the RSX-11 Backup and Restore Utility, in its file-oriented mode, and extracts
the Files-11 files in them without a PDP-11.  RSX distribution kits, DECUS tapes and the backups of a running system are in this format.  The Files-11
structure inside a saveset is read with `ods1_reader` ([ods1_tools.md](ods1_tools.md)).

<!-- toc -->

- [1. Use](#1-use)
- [2. What it reads](#2-what-it-reads)
- [3. Limits](#3-limits)
- [4. Relation to BRUREAD](#4-relation-to-bruread)
- [References](#references)

<!-- /toc -->

## 1. Use

    bru_reader.py [--backup-set PATTERN] IMAGE COMMAND [ARG...]

`IMAGE` is a SIMH `.tap`, a classic `.tpc`, either gzip-compressed (`.gz`), or a raw capture of fixed 512-byte blocks without tape framing.  A tape
can hold several savesets; they are told apart and their file identifiers never mix.  `--backup-set` selects one by name (`*` and `%` are wildcards).

| command | what it does |
|---|---|
| `info` | the container type, the ANSI volume and file labels, the savesets, and how many files and blocks were recovered completely |
| `catalog` | the files of the selected saveset: file ID, name and version, size, UIC, protection, creation date and how much of each file was recovered |
| `extract DESTDIR [DB]` | write the files below `DESTDIR` (text records become lines; binary files byte for byte); optionally update the SQLite catalogue |
| `get FID` | write one file to standard output |
| `grep PATTERN` | regular expression search through the text files |
| `sqlcatalog DB` | build the SQLite catalogue without extracting |

    bru_reader.py rsxv32src.tap info
    bru_reader.py rsxv32src.tap catalog | head
    bru_reader.py --backup-set 'PIDP*' rsxv32src.tap extract /tmp/rsx

## 2. What it reads

- The ANSI tape labels (`VOL1`, `HDR1`, `HDR2`, `EOF1`...) and the BRU saveset: the directory pass, the file header and the data pass, with the
  record markers of the tape format.
- Fixed-block images, and tapes that hold several savesets (the savesets are kept apart).

The format was worked out from sample tapes and the recovered BRU sources; the findings, the open items and the validation against the real BRU are
kept with the private working notes, not in this repository.

## 3. Limits

- File-oriented savesets only; image-mode backups (`BRU /IMAGE`) are disk copies, mount them with SIMH or read them with `ods1_reader`.
- Read only: there is no writer.

## 4. Relation to BRUREAD

The format reference is the DECUS program BRUREAD: a VAX Pascal program for VMS written by Adrian Weiler (1986/87), extended by G. Kums (1990: tape
labels, `IO$_SKIPFILE`, `/NOREWIND` as in RSX BRU) and by T. R. Wyant (1991: `/ZERO`, `/OCTAL` file versions, `/BACKUP_SET`, a destination directory).
It reads a BRU tape on VMS, maps the RSX file header (`RsxHeader`: file number, sequence, UIC, protection, record attributes, retrieval pointers) and
writes the files out.  `bru_reader` follows the same on-tape structure (file header, directory and data records) on any host and offers the same basic
choices: select a backup set and put the files under a directory.  BRUREAD is not part of this repository; it
is on the DECUS RSX SIG tape listed below.

## References

- DECUS BRUREAD, a BRU tape reader for VMS: written by Adrian Weiler, extended by G. Kums and T. R. Wyant, submitted by Tom Wyant; on the RSX SIG
  Symposium tape 11S116 (Fall 1991): <https://www.ibiblio.org/pub/academic/computer-science/history/pdp-11/decus/11s116.html>.  Non-commercial use of
  BRUREAD is allowed by its author; `bru_reader` is an independent implementation.
- RSX-11M-PLUS Utilities Manual, the BRU chapter, and the BRU sources of the RSX-11M-PLUS kit.
- Files-11 ODS-1 specification: <http://mim.softjar.se/manuals/RSX/ods11.txt>.
- [n1be's RSX-11M V3.2 source tape page](https://n1be.github.io/pdp11/RSXMv3.2_source_tape.html), the reference catalogue of one of the sample tapes.
