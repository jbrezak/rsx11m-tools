# ods1_reader and ods1_create: Files-11 ODS-1 disk images on the host

Two Python tools work on disk images in the format of the RSX-11M and RSX-11M-PLUS file system, Files-11 On-Disk Structure level 1 (ODS-1).  They need
no target: `ods1_reader` lists and extracts files from an image, `ods1_create` builds an image from a directory tree (an image that SIMH can boot or
mount, or that a real disk can be written from).  `bru_reader` ([bru_tools.md](bru_tools.md)) uses `ods1_reader` for the file structure of a BRU saveset.

<!-- toc -->

- [1. ods1_reader](#1-ods1_reader)
- [2. ods1_create](#2-ods1_create)
- [3. Limits](#3-limits)
- [References](#references)

<!-- /toc -->

The specification of the format is the Files-11 ODS-1 specification: <http://mim.softjar.se/manuals/RSX/ods11.txt> (1986 revision, ODS-1.1) and
<http://mim.softjar.se/manuals/RSX/ods1.txt> (1977 revision).  The tools follow it; where a real volume differs from the text, the volume wins (the
checksums of the home block and of the file headers are checked and reported).

## 1. ods1_reader

    ods1_reader.py [--versions] [--max-mb N] IMAGE COMMAND [ARG...]

`IMAGE` is a raw `.dsk` or a gzip-compressed `.dsk.gz`.  The reader also recognises ODS-2 volumes (RSX-11M-PLUS and VMS) and reads them.

| command | what it does |
|---|---|
| `info` | the home block: structure level, volume name, owner, protection, cluster size, index file position |
| `catalog` | every file with its UIC directory, name, version, size, record format and attributes |
| `extract DESTDIR [DB]` | write the newest version of every file below `DESTDIR` (all versions, with `;n` suffixes, with `--versions`); optionally update the SQLite catalogue `DB` |
| `get FID` | write one file to standard output, by file number |
| `grep PATTERN` | regular expression search through the text files |
| `sqlcatalog DB` | build the SQLite catalogue of the volume without extracting |

`info` reports the home block checksum (`Homeblock ck: OK`).  `extract` recreates the directories of the volume below `DESTDIR`, writes the system files
(`BITMAP.SYS`, `INDEXF.SYS`, ...) in `DESTDIR/_system/`, and leaves a SQLite catalogue `catalog.db` there; text files of variable-length records
become ordinary text files and binary files are written byte for byte.  `--max-mb` limits how much of a `.gz` image is read into memory (default 1200).

    ods1_reader.py rsx11mp.dsk info
    ods1_reader.py rsx11mp.dsk catalog | grep -i '\.tsk'
    ods1_reader.py rsx11mp.dsk extract /tmp/rsx

## 2. ods1_create

    ods1_create.py [--empty] [--size N] [--label L] [--owner UIC] [--volprot P] [--fileprot P]
                   [--cluster N] [--deep-dirs] [--raw] [--var-cr GLOBS] [INPUT_DIR] OUTPUT.dsk

- `--empty` writes an empty volume (the system files and directory only); without it `INPUT_DIR` is copied in.
- `--size` is the size in blocks, or `NNNk` or `NNNm` (default 20480 blocks, 10 MB).
- The layout is the one the RSX-11M `FORMAT` command makes: boot block, home block, free space, the index file bitmap and file headers, the master
  directory, `BITMAP.SYS` and `BADBLK.SYS` at the end.
- The subdirectories of the input tree become directories of the volume (`--deep-dirs` allows nested ones); file names are made upper case and get the
  version `;1` unless the input name has one (`a.txt` becomes `A.TXT;1`).
- Text files are stored as variable-length records with the carriage-return attribute and binary files as fixed-length blocks; the type is chosen from
  the content (the `puremagic` module must be installed) and the name.  `--var-cr` forces text for files that match the patterns, and `--raw` stores
  everything without record conversion.

    ods1_create.py --empty --label TEST --size 40m test.dsk
    ods1_create.py --label BUILD tree/ build.dsk
    ods1_reader.py build.dsk catalog

Round trip: the files extracted from an image made with `ods1_create` equal the input; `tests/test_ods1_scripts.py` runs that check.  `tests/ods1_diag.py`
prints what is known about a disk image of unknown format (container, home block, the first headers).

## 3. Limits

- ODS-1 only for writing, and only whole images: an existing image is not changed in place.
- `ods1_reader` reads what `ods1_create` writes (checked by the round trip).  Before using an image as a system disk, mount it on the target and check it
  with `VFY`.

## References

- Files-11 On-Disk Structure Specification, ODS-1: <http://mim.softjar.se/manuals/RSX/ods11.txt> (1986), <http://mim.softjar.se/manuals/RSX/ods1.txt> (1977); ODS-2 for the later structure: <http://mim.softjar.se/manuals/RSX/ods2.txt>.
- Files-11 (overview of ODS-1 and ODS-2): <https://en.wikipedia.org/wiki/Files-11>.
- RSX-11M-PLUS Utilities Manual (`INI`, `MOU`, `VFY`, `BRU`), I/O Operations Reference (file structure).
