"""What the writers produce, checked from the outside.

test_header.py proves the invariants on libraries DEC wrote.  These
apply them to libraries src/lbr.py wrote, and they are the only place
that can: reading back what was written agrees with the writer about
everything the writer got wrong, so every assertion here is against a
constant taken from LBRDF or from a native library, never from the
writer's own constants.

The synthetic fixtures in data/ are three tiny object modules -- one
that defines a global and jumps to another, one that references it, one
with no globals at all -- assembled with MACRO-11 rather than hand-built,
so the formatted-binary framing is real.
"""

import contextlib
import hashlib
import importlib.util
import io
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

import decodelib
import fixtures

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
LBR_PY = HERE.parent / "src" / "lbr.py"

_spec = importlib.util.spec_from_file_location("lbr", str(LBR_PY))
lbr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lbr)

OBJECTS = [str(DATA / n) for n in ("lead.obj", "trail.obj", "data.obj")]


def _w(data, off):
    return struct.unpack_from("<H", data, off)[0]


def digest(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def run(argv):
    """lbr.main with its own progress output kept out of the test log."""
    with contextlib.redirect_stdout(io.StringIO()):
        return lbr.main(argv)


def build_olb(directory):
    out = os.path.join(directory, "SYN.OLB")
    rc = run(["lbr.py", "create-olb", out] + OBJECTS)
    if rc:
        raise AssertionError("create-olb returned %d" % rc)
    with open(out, "rb") as fp:
        return fp.read()


def build_mlb(directory, name="DOITLIB"):
    """A one-macro library, split per .MACRO so .MCALL DOIT resolves.

    Written into the test's own directory rather than checked in, so
    the module name and the .MCALL below cannot drift apart.
    """
    src = os.path.join(directory, "mymac.mac")
    with open(src, "wb") as fp:
        fp.write(b"\t.TITLE\tDOITLIB\r\n"
                 b"\t.MACRO\tDOIT\tA,B\r\n"
                 b"\tMOV\tA,R0\r\n"
                 b"\tADD\tB,R0\r\n"
                 b"\t.ENDM\r\n"
                 b"\t.END\r\n")
    out = os.path.join(directory, name + ".MLB")
    rc = run(["lbr.py", "create", "-P", out, src])
    if rc:
        raise AssertionError("create returned %d" % rc)
    with open(out, "rb") as fp:
        return fp.read()


class HeaderFields(unittest.TestCase):
    """The two fields the writer used to leave at zero."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_object_library_writes_l_es(self):
        h = decodelib.header(build_olb(self.tmp.name))
        self.assertEqual(h["L_ES"], decodelib.EPT_ENTRY)
        self.assertEqual(h["L_MS"], decodelib.MNT_ENTRY)

    def test_object_library_writes_l_nx_at_the_end_of_the_data(self):
        data = build_olb(self.tmp.name)
        h = decodelib.header(data)
        self.assertEqual(h["L_NX"], (len(data) // 512 + 1, len(data) % 512))
        self.assertLess(h["L_NX"][1], 512)

    def test_nx_of_an_exact_block_boundary(self):
        """An image that ends on a block boundary gets offset 0.

        Not the next block's offset 0: L$NX is (block, byte), and a
        length that is a whole number of blocks is the *last* byte of
        the previous one, so the position after it is block n+1 byte 0
        only when n is the count of whole blocks the image occupies.
        """
        self.assertEqual(lbr.nx_of(0), (1, 0))
        self.assertEqual(lbr.nx_of(511), (1, 511))
        self.assertEqual(lbr.nx_of(512), (2, 0))
        self.assertEqual(lbr.nx_of(513), (2, 1))
        self.assertEqual(lbr.nx_of(1024), (3, 0))
        for length in range(0, 4096):
            vbn, byte = lbr.nx_of(length)
            self.assertLess(byte, 512)
            self.assertEqual((vbn - 1) * 512 + byte, length)

    def test_macro_library_declares_no_ept_stride(self):
        h = decodelib.header(build_mlb(self.tmp.name))
        self.assertEqual(h["L_TYP"], decodelib.TYPE_MACRO)
        self.assertEqual(h["L_ES"], 0, "a macro library has no EPT")
        self.assertEqual(h["L_EI"], 0)
        self.assertEqual(h["L_MS"], decodelib.MNT_ENTRY)

    def test_macro_library_writes_l_nx(self):
        data = build_mlb(self.tmp.name)
        h = decodelib.header(data)
        self.assertEqual(h["L_NX"], (len(data) // 512 + 1, len(data) % 512))

    def test_both_writers_lay_l_la_out_high_word_first(self):
        """L$LA is high-word-first; L$NX is low-first.

        $FIXLA in LBRFLA.MAC builds the value across R4:R5 and stores R4
        at L$LA and R5 at L$LA+2.  A writer that copies L$NX's habit
        lands the value in the wrong half, and both halves still read as
        ordinary numbers, so this checks the offsets explicitly rather
        than through a decoder that might share the same mistake.
        """
        for build in (build_olb, build_mlb):
            data = build(self.tmp.name)
            end = len(data)
            free = -end % 512
            with self.subTest(build=build.__name__):
                self.assertEqual(struct.unpack_from("<H", data, 38)[0],
                                 free // 512)
                self.assertEqual(struct.unpack_from("<H", data, 40)[0],
                                 free % 512)

    def test_l_la_is_the_unused_tail_and_never_a_whole_block(self):
        for length in range(0, 4096):
            hi, lo = lbr.la_of(length)
            self.assertEqual(hi * 512 + lo, -length % 512)
            self.assertLess(lo, 512)
            if length % 512 == 0:
                self.assertEqual((hi, lo), (0, 0))

    def test_l_la_matches_a_native_library_of_the_same_shape(self):
        """The rule, checked against bytes DEC's own LBR wrote.

        Four of the five native libraries checked allocate exactly the
        blocks their content needs, so L$LA is the unused tail of the
        last one.  bp2ots.olb is the exception -- it reports 2150 where
        the rule gives 102, because it was grown by insertion and holds
        four blocks of slack -- so it is asserted as the exception
        rather than folded into the rule.
        """
        if not all(os.path.exists(path) for path, _ in fixtures.NATIVE_L_LA_SAMPLES):
            self.skipTest("the native libraries are not here")
        for path, expected in fixtures.NATIVE_L_LA_SAMPLES:
            with open(path, "rb") as fp:
                data = fp.read()
            hi = struct.unpack_from("<H", data, 38)[0]
            lo = struct.unpack_from("<H", data, 40)[0]
            self.assertEqual((hi, lo), expected, path)
            if expected[0] == 0 and expected[1] != -len(data) % 512:
                self.assertGreater(expected[1], -len(data) % 512)


class ContainerValidity(unittest.TestCase):
    """validate() on what we wrote, and on what it used to get wrong."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_object_library_is_sound(self):
        self.assertEqual(lbr.validate(build_olb(self.tmp.name)), [])

    def test_macro_library_is_sound(self):
        self.assertEqual(lbr.validate(build_mlb(self.tmp.name)), [])

    def test_free_mnt_slots_are_really_free(self):
        """The slot is eight bytes; the sentinel has to fill it.

        create() used to write a four-byte sentinel into an eight-byte
        slot, so the table was half written and every slot past the
        halfway point read as zero -- not the sentinel, so counted as
        used.  A one-module library claimed 32 of 64.
        """
        data = build_mlb(self.tmp.name)
        allocated, used = lbr._slot_count(data, lbr.O_MT, lbr.O_MI,
                                          lbr.O_MNT_ENTRY_SIZE)
        self.assertEqual(used, 1)
        self.assertEqual(allocated, 64)

    def test_validate_catches_a_zeroed_l_es(self):
        data = bytearray(build_olb(self.tmp.name))
        data[18] = 0
        self.assertTrue(any("L$ES" in p for p in lbr.validate(bytes(data))))

    def test_validate_catches_a_zeroed_l_nx(self):
        import struct
        data = bytearray(build_olb(self.tmp.name))
        struct.pack_into("<HH", data, 42, 0, 0)
        self.assertTrue(any("L$NX" in p for p in lbr.validate(bytes(data))))

    def test_validate_catches_overlapping_modules(self):
        import struct
        data = bytearray(build_olb(self.tmp.name))
        # Point the second MNT entry at the first module's start, so two
        # modules claim the same bytes.
        mods = lbr.entries(bytes(data))
        mnt = (_w(bytes(data), lbr.O_MT) - 1) * 512
        slot = mnt + 1 * lbr.ENT + 4        # the second entry, vbn/byte
        struct.pack_into("<HH", data, slot, mods[0][2], mods[0][3])
        self.assertTrue(any("overlaps" in p for p in lbr.validate(bytes(data))))


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_object_modules_come_back_byte_identical(self):
        import glob
        olb = os.path.join(self.tmp.name, "SYN.OLB")
        self.assertEqual(run(["lbr.py", "create-olb", olb] + OBJECTS), 0)
        outdir = os.path.join(self.tmp.name, "out")
        self.assertEqual(run(["lbr.py", "extract", "-o", outdir, olb]), 0)
        got = sorted(digest(p) for p in glob.glob(os.path.join(outdir, "*.OBJ")))
        want = sorted(digest(p) for p in OBJECTS)
        self.assertEqual(got, want)

    def test_write_atomic_leaves_nothing_behind(self):
        out = os.path.join(self.tmp.name, "SYN.OLB")
        self.assertEqual(run(["lbr.py", "create-olb", out] + OBJECTS), 0)
        left = [n for n in os.listdir(self.tmp.name) if n.startswith(".lbr-")]
        self.assertEqual(left, [])

    @unittest.skipUnless(fixtures.MACRO11, "MACRO-11 is not on this host")
    def test_macro11_reads_a_library_we_created(self):
        """The workflow this whole tool exists for has to keep working.

        create -P splits a source into one module per .MACRO, because
        .MCALL resolves by module name.  If MACRO-11 cannot then expand
        the macro, the library is worthless however good its header is.
        """
        directory = self.tmp.name
        mlb = build_mlb(directory)
        self.assertEqual(lbr.validate(mlb), [])
        src = os.path.join(directory, "use.mac")
        with open(src, "wb") as fp:
            fp.write(b"\t.TITLE\tUSE\r\n\t.MCALL\tDOIT\r\n"
                     b"\t.PSECT\tCODE,RO\r\n\tDOIT\t#1,#2\r\n\t.END\r\n")
        obj = os.path.join(directory, "use.obj")
        lst = os.path.join(directory, "use.lst")
        proc = subprocess.run(
            [fixtures.MACRO11, src, "-m", os.path.join(directory, "DOITLIB.MLB"),
             "-o", obj, "-l", lst],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("***ERROR", proc.stdout + proc.stderr)
        words = []
        with open(lst) as fp:
            for line in fp:
                parts = line.split()
                if len(parts) >= 4 and parts[2] in ("012700", "062700"):
                    words.append((parts[2], parts[3]))
        self.assertEqual(words, [("012700", "000001"), ("062700", "000002")])


if __name__ == "__main__":
    unittest.main()