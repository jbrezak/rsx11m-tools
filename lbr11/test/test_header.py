"""Phase A: the header invariants, against libraries DEC wrote.

Handoff section 4.  src/lbr.py's writer used to leave L$ES (offset 18)
and L$NX (offset 42) at zero.  A roundtrip test cannot see that: the
host reader substituted its own constants when it read back what it
wrote, so write-then-read agreed with itself about fields it never
wrote.

So the invariants are established here against native libraries first --
if they do not hold on DEC's own output they are not invariants -- and
only then applied to what the host writes, which is test_write.py.
"""

import os
import unittest

import decodelib
import fixtures


def native_object_libraries():
    out = []
    if not os.path.isdir(fixtures.NATIVE_OLB_DIR):
        return out
    for name in sorted(os.listdir(fixtures.NATIVE_OLB_DIR)):
        if not name.lower().endswith(".olb"):
            continue
        path = os.path.join(fixtures.NATIVE_OLB_DIR, name)
        with open(path, "rb") as fp:
            data = fp.read()
        if decodelib.library_type(decodelib.header(data)) == "object":
            out.append((name, data))
    return out


class NativeInvariants(unittest.TestCase):
    """The decoder's expectations, checked against libraries DEC wrote."""

    def test_every_native_object_library_has_a_valid_header(self):
        libs = native_object_libraries()
        if not libs:        # DEC's libraries are not in the repository: a checkout without them (CI) skips
            self.skipTest("no native OLB fixtures under %s" % fixtures.NATIVE_OLB_DIR)
        for name, data in libs:
            h = decodelib.header(data)
            self.assertEqual(h["L_ID"], decodelib.HEADER_ID, name)
            self.assertEqual(h["L_TYP"], decodelib.TYPE_OBJECT, name)
            self.assertEqual(h["L_ES"], decodelib.EPT_ENTRY,
                             "L$ES in " + name)
            self.assertEqual(h["L_MS"], decodelib.MNT_ENTRY,
                             "L$MS in " + name)

    def test_every_native_library_points_l_nx_into_the_module_area(self):
        """L$NX is never zero, and never past the data it claims is free."""
        for name, data in native_object_libraries():
            h = decodelib.header(data)
            vbn, byte = h["L_NX"]
            self.assertNotEqual((vbn, byte), (0, 0),
                                "L$NX is zero in " + name)
            self.assertLess(byte, decodelib.BLOCK, "byte offset in " + name)
            pos = decodelib.nx_position(h)
            self.assertIsNotNone(pos, name)
            mnt_end = ((h["L_MT"] - 1) * decodelib.BLOCK
                       + h["L_MI"] * decodelib.MNT_ENTRY)
            self.assertGreaterEqual(
                pos, mnt_end,
                "%s: L$NX at %d is inside the MNT, which ends at %d"
                % (name, pos, mnt_end))
            self.assertLessEqual(
                pos, len(data),
                "%s: L$NX at %d is past the end of the file" % (name, pos))

    def test_syslib_enumerates(self):
        data = fixtures.read("syslib.olb")
        if data is None:
            self.skipTest("syslib.olb is not on this host")
        mods = decodelib.mnt_entries(data)
        self.assertEqual(len(mods), 313)
        names = [m[0] for m in mods]
        self.assertEqual(len(set(names)), len(names), "duplicate module names")

    def test_tkb_enumerates(self):
        data = fixtures.read("tkb.olb")
        if data is None:
            self.skipTest("tkb.olb is not on this host")
        mods = decodelib.mnt_entries(data)
        self.assertEqual(len(mods), 101)

    def test_tkb_allocates_no_ept_and_that_is_not_a_missing_stride(self):
        data = fixtures.read("tkb.olb")
        if data is None:
            self.skipTest("tkb.olb is not on this host")
        h = decodelib.header(data)
        self.assertEqual(h["L_ES"], decodelib.EPT_ENTRY,
                         "TKB declares an EPT stride even with no EPT")
        self.assertEqual(h["L_EI"], 0, "TKB allocates no EPT slots")
        self.assertEqual(decodelib.ept_entries(data), [])


if __name__ == "__main__":
    unittest.main()