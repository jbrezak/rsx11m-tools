#!/usr/bin/env python3
"""Regression test for ods1_create.py and ods1_reader.py round-trips."""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "tools"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ods1_create as create
import ods1_reader as reader


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _headers_by_name(headers):
    return {h.full_name.lower(): h for h in headers}


def _build_and_extract(src: Path, out_dsk: Path, dest: Path, raw_mode: bool) -> tuple:
    create.build_from_tree(
        src, out_dsk, total_blocks_arg=4096,
        label="ROUNDTRP", owner_uic=0o001001, volprot=0o160000,
        fileprot=0, cluster=1, deep=False, raw_mode=raw_mode,
    )
    disk = reader.DiskImage(str(out_dsk))
    hb = reader.parse_homeblock(disk)
    headers = reader.scan_volume(disk, hb)
    shutil.rmtree(dest, ignore_errors=True)
    reader.cmd_extract(disk, hb, headers, str(dest), conn=None, versions=True)
    return disk, hb, headers


def main() -> None:
    # a text file of the RSX11M system files when there is one, else a generated one
    sample_src = Path(os.environ.get("EXTERNAL_TEST_FIXTURES", "/nonexistent")) / "ftp" / "file.mac;294"
    sample_bytes = sample_src.read_bytes() if sample_src.is_file() else b"".join(
        b"        .WORD   %d\n" % i for i in range(400))

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        src = base / "src"
        ftp = src / "ftp"
        ftp.mkdir(parents=True)

        mixed_source = b"alpha\r\n\r\nbeta\n\rgamma\r\ndelta\n\repsilon\r"
        mixed_expected = b"alpha\n\nbeta\ngamma\ndelta\nepsilon\n"
        binary_source = bytes(range(256)) * 4  # 1024 bytes, exact block boundary

        (ftp / "mixed.mac").write_bytes(mixed_source)
        (ftp / "sample.mac").write_bytes(sample_bytes)
        (ftp / "blob.obj").write_bytes(binary_source)
        # more than 256 blocks: a format-1 retrieval pointer counts at most 256, so it needs two
        big_source = bytes((i * 7 + i // 512) & 0xFF for i in range(300 * 512))
        (ftp / "big.obj").write_bytes(big_source)

        normal_dsk = base / "normal.dsk"
        normal_out = base / "normal_out"
        disk, hb, headers = _build_and_extract(src, normal_dsk, normal_out, raw_mode=False)
        hdrs = _headers_by_name(headers)

        # Exercise malformed offsets inside the index and a header-shaped
        # data block immediately after the last mapped index slot.
        malformed = bytearray(b"\xff" * reader.BLOCK)
        malformed[0] = 252
        outside_fid = create.INDEXF_SLOTS + 1
        outside = bytearray(headers[0].raw)
        struct.pack_into("<H", outside, 2, outside_fid)
        struct.pack_into("<H", outside, reader.BLOCK - 2,
                         create.checksum16(outside[:-2]))
        with normal_dsk.open("r+b") as image:
            image.seek((hb.hdr_base + len(headers)) * reader.BLOCK)
            image.write(malformed)
            image.seek((hb.hdr_base + outside_fid - 1) * reader.BLOCK)
            image.write(outside)
        rescanned = reader.scan_volume(reader.DiskImage(str(normal_dsk)), hb)
        _assert([h.fid for h in rescanned] == [h.fid for h in headers],
                "scan should skip malformed headers and blocks outside INDEXF.SYS")

        mixed_hdr = hdrs["mixed.mac;1"]
        sample_hdr = hdrs["sample.mac;1"]
        blob_hdr = hdrs["blob.obj;1"]

        _assert(mixed_hdr.f_rtyp_name == "R.VAR", "mixed.mac should be R.VAR")
        _assert(mixed_hdr.f_ratt["fd_cr"], "mixed.mac should set FD.CR")
        _assert(mixed_hdr.f_rsiz == 7, "mixed.mac RSIZ should equal longest payload line")
        _assert(sample_hdr.f_rtyp_name == "R.VAR", "sample.mac should be R.VAR")
        _assert(sample_hdr.f_ratt["fd_cr"], "sample.mac should set FD.CR")
        _assert(blob_hdr.f_rtyp_name == "R.FIX", "blob.obj should be fixed-record")
        _assert(blob_hdr.f_rsiz == 512, "blob.obj RSIZ should be 512")

        mixed_raw = reader.read_file(disk, mixed_hdr)
        records = create.split_text_records(mixed_source)
        p = 0
        for record in records:
            rec_len = struct.unpack_from("<H", mixed_raw, p)[0]
            p += 2
            _assert(rec_len == len(record), "stored record length excludes terminators")
            _assert(mixed_raw[p:p + rec_len] == record, "stored record payload mismatch")
            p += rec_len
            if rec_len & 1:
                _assert(mixed_raw[p] == 0, "odd-length record should be padded")
                p += 1
        _assert(p == len(mixed_raw), "encoded record stream should be fully consumed")

        normal_mix = (normal_out / "ftp" / "mixed.mac;1").read_bytes()
        normal_sample = (normal_out / "ftp" / "sample.mac;1").read_bytes()
        normal_blob = (normal_out / "ftp" / "blob.obj;1").read_bytes()
        _assert(normal_mix == mixed_expected, "mixed endings should normalize to LF")
        _assert(normal_sample == sample_bytes, "sample.mac should round-trip without loss")
        _assert(normal_blob == binary_source, "binary file should round-trip without loss")
        _assert((normal_out / "ftp" / "big.obj;1").read_bytes() == big_source,
                "a file of more than 256 blocks should round-trip without loss")
        _assert(len(hdrs["big.obj;1"].retrieval) >= 2,
                "a run of more than 256 blocks should be split into several retrieval pointers")

        raw_dsk = base / "raw.dsk"
        raw_out = base / "raw_out"
        raw_disk, raw_hb, raw_headers = _build_and_extract(src, raw_dsk, raw_out, raw_mode=True)
        raw_hdrs = _headers_by_name(raw_headers)

        raw_mixed = raw_hdrs["mixed.mac;1"]
        raw_sample = raw_hdrs["sample.mac;1"]
        raw_blob = raw_hdrs["blob.obj;1"]

        _assert(raw_mixed.f_rtyp_name == "R.FIX", "raw mixed.mac should be fixed-record")
        _assert(raw_mixed.f_rsiz == 512, "raw mixed.mac RSIZ should be 512")
        _assert(not raw_mixed.f_ratt["fd_cr"], "raw mixed.mac should not set FD.CR")
        _assert((raw_out / "ftp" / "mixed.mac;1").read_bytes() == mixed_source,
                "--raw should preserve mixed text bytes exactly")
        _assert((raw_out / "ftp" / "sample.mac;1").read_bytes() == sample_bytes,
                "--raw should preserve sample.mac bytes exactly")
        _assert((raw_out / "ftp" / "blob.obj;1").read_bytes() == binary_source,
                "--raw should preserve binary bytes exactly")
        _assert((raw_out / "ftp" / "big.obj;1").read_bytes() == big_source,
                "--raw should preserve a file of more than 256 blocks")

        _ = raw_disk, raw_hb, disk, hb  # keep locals referenced for clarity

    print("ods1 round-trip regression passed")


if __name__ == "__main__":
    main()
