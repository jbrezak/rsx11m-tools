#!/usr/bin/env python3
"""Compare the ODS-1 builder classifier against legacy heuristics and catalog.db."""

from __future__ import annotations

import argparse
import os
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1] / "tools"
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ods1_create as create


def _files(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path


def _load_catalog(db_path: Path) -> Dict[str, sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows: Dict[str, sqlite3.Row] = {}
    try:
        for row in conn.execute("select * from files"):
            rows[str(Path(row["extracted_path"]).resolve())] = row
    finally:
        conn.close()
    return rows


def _legacy_text(path: Path) -> bool:
    name, ext, version = create.split_files11_name(path.name)
    spec = create.FileSpec(path=path, name=name, ext=ext, version=version)
    return create.legacy_is_varcr_text(spec)


def _classify(path: Path, root: Path,
              patterns: Sequence[str]) -> create.SourceClassification:
    return create.classify_source_file(path, root, raw_mode=False,
                                       var_cr_patterns=patterns)


def _print_examples(title: str, rows: List[Tuple[str, str]], limit: int = 12) -> None:
    if not rows:
        return
    print(title)
    for rel, detail in rows[:limit]:
        print(f"  {rel}: {detail}")
    if len(rows) > limit:
        print(f"  ... {len(rows) - limit} more")


def analyze_release(root: Path, patterns: Sequence[str]) -> None:
    total = 0
    legacy_text = 0
    magic_text = 0
    forced = 0
    mismatches: List[Tuple[str, str]] = []

    for path in _files(root):
        total += 1
        cls = _classify(path, root, patterns)
        legacy = _legacy_text(path)
        if legacy:
            legacy_text += 1
        if cls.is_text:
            magic_text += 1
        if cls.reason.startswith("var-cr:"):
            forced += 1
        if legacy != cls.is_text:
            detail = f"legacy={legacy} magic={cls.is_text} reason={cls.reason}"
            if cls.magic_mime:
                detail += f" mime={cls.magic_mime}"
            mismatches.append((str(path.relative_to(root)), detail))

    print(f"release root: {root}")
    print(f"  files={total} legacy_text={legacy_text} magic_text={magic_text} forced={forced}")
    print(f"  legacy_vs_magic_mismatches={len(mismatches)}")
    _print_examples("  examples:", mismatches)


def analyze_extracted(root: Path, db_path: Path, patterns: Sequence[str]) -> None:
    catalog = _load_catalog(db_path)
    total = 0
    matched = 0
    directories = 0
    text_mismatches: List[Tuple[str, str]] = []
    attr_mismatches: List[Tuple[str, str]] = []
    header_hits = 0

    for path in _files(root):
        total += 1
        key = str(path.resolve())
        row = catalog.get(key)
        if row is None:
            continue
        matched += 1
        if str(row["fext"] or "").upper() == "DIR":
            directories += 1
            continue
        cls = _classify(path, root, patterns)
        db_is_var = int(row["f_rtyp"] or 0) == 2
        if cls.is_text != db_is_var:
            text_mismatches.append((
                str(path.relative_to(root)),
                f"magic={cls.is_text} db_rtyp={int(row['f_rtyp'] or 0)} reason={cls.reason} mime={cls.magic_mime}",
            ))
        if cls.header_attrs is not None:
            header_hits += 1
            ha = cls.header_attrs
            expected = (
                int(row["f_rtyp"] or 0),
                int(row["f_ratt"] or 0),
                int(row["f_rsiz"] or 0),
                int(row["eof_vbn"] or 0),
                int(row["eof_byte"] or 0),
            )
            got = (ha.rtyp, ha.ratt, ha.rsiz, ha.efblk, ha.ffbyt)
            if got != expected:
                attr_mismatches.append((
                    str(path.relative_to(root)),
                    f"got={got} expected={expected}",
                ))

    print(f"extracted root: {root}")
    print(f"  files={total} catalog_rows_matched={matched} directories={directories} header_hits={header_hits}")
    print(f"  text_mismatches={len(text_mismatches)} header_attr_mismatches={len(attr_mismatches)}")
    _print_examples("  text mismatch examples:", text_mismatches)
    _print_examples("  header mismatch examples:", attr_mismatches)


def main() -> None:
    ap = argparse.ArgumentParser(description="Compare magic-based ODS-1 classification")
    ap.add_argument("--release-root",
                    default="",
                    help="Tree to compare against the legacy extension heuristic")
    ap.add_argument("--extracted-root",
                    default=os.environ.get("EXTERNAL_TEST_FIXTURES", ""),
                    help="Extracted tree to compare against catalog.db")
    ap.add_argument("--catalog-db",
                    default="catalog.db",
                    help="SQLite catalog generated by ods1_reader")
    ap.add_argument("--var-cr", action="append", default=[],
                    help="Comma-separated glob patterns that force VAR+CR text")
    args = ap.parse_args()

    patterns: List[str] = []
    for entry in args.var_cr:
        patterns.extend(p.strip() for p in entry.split(",") if p.strip())

    release_root = Path(args.release_root)
    extracted_root = Path(args.extracted_root)
    catalog_db = Path(args.catalog_db)

    if args.release_root and release_root.is_dir():
        analyze_release(release_root, patterns)
    else:
        print(f"release root missing: {release_root}")

    if extracted_root.is_dir() and catalog_db.is_file():
        analyze_extracted(extracted_root, catalog_db, patterns)
    else:
        print(f"extracted/catalog missing: {extracted_root} / {catalog_db}")


if __name__ == "__main__":
    main()
