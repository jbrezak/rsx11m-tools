"""Universal libraries (RPM .PKG files), against constants read out of a
package MKRPM built on the target (CRYPTO.PKG, 21 modules)."""

import datetime
import importlib.util
import os
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('lbr', os.path.join(HERE, '..', 'src', 'lbr.py'))
lbr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lbr)

WHEN = datetime.datetime(2026, 12, 22, 11, 34, 31)


def build(mods):
    return lbr.create_universal(mods, WHEN, 'CMD')


class UniversalTests(unittest.TestCase):
    def test_header_matches_a_native_package(self):
        data = build([dict(name='A', data=b'x' * 600, ext='OLB')])
        self.assertEqual(data[0:2], b'\x02\x02')                # L$TYP 2, L$ID 2
        w = struct.unpack_from('<24H', data, 0)
        self.assertEqual(w[3:9], (126, 12, 22, 11, 34, 31))     # years since 1900
        self.assertEqual((w[10], w[14], w[15]), (2, 2, 256))     # EPT/MNT blocks, MNT slots
        self.assertEqual(w[23], 0o12314)                         # default type CMD, RAD50
        self.assertEqual(data[26], 8)                            # MNT entry size

    def test_modules_start_on_block_boundaries_after_the_mnt(self):
        data = build([dict(name='A', data=b'x' * 600, ext='OLB'),
                      dict(name='B', data=b'y', ext='TMP')])
        mods = {m['name']: m for m in lbr.universal_modules(data)}
        self.assertEqual(mods['A']['vbn'], 6)                    # 256 slots * 8 = 4 blocks from 2
        self.assertEqual(mods['B']['vbn'], 6 + 1 + 2)            # header block + 2 data blocks
        self.assertEqual(len(data), (9 + 1 + 1 - 1) * 512)

    def test_eof_block_and_first_free_byte(self):
        for size, efbk, ffby in ((600, 2, 88), (1024, 3, 0), (0, 1, 0)):
            data = build([dict(name='A', data=b'\x01' * size, ext='TSK')])
            h = struct.unpack_from('<32H', data, 5 * 512)
            self.assertEqual((h[22], h[23]), (efbk, ffby), size)
            self.assertEqual(lbr.universal_modules(data)[0]['length'],
                             (efbk - 1) * 512 + ffby if ffby else (efbk - 1) * 512)

    def test_mnt_is_in_radix50_order_and_free_slots_are_ffff(self):
        data = build([dict(name=n, data=b'.', ext='TMP') for n in ('.MAIN.', 'ZED', 'BOOT')])
        names = [lbr.unrad50(a) + lbr.unrad50(b) for a, b in
                 (struct.unpack_from('<HH', data, 512 + 8 * i) for i in range(3))]
        self.assertEqual([n.strip() for n in names], ['BOOT', 'ZED', '.MAIN.'])
        self.assertEqual(data[512 + 3 * 8:512 + 4 * 8], b'\xff' * 8)

    def test_text_is_variable_length_records(self):
        image, longest = lbr.text_image([b'ab', b'abc', b''])
        self.assertEqual(image, b'\x02\x00ab\x03\x00abc\x00\x00\x00')
        self.assertEqual(longest, 3)
        self.assertEqual(lbr.host_lines(b'a\r\nb\n\nc'), [b'a', b'b', b'', b'c'])

    def test_extract_round_trips(self):
        payload = bytes(range(256)) * 3
        data = build([dict(name='P', data=payload, ext='TSK', contiguous=True)])
        self.assertEqual(lbr.universal_extract(data, 'P'), payload)
        self.assertTrue(lbr.universal_modules(data)[0]['contiguous'])

    def test_duplicate_module_names_are_refused(self):
        with self.assertRaises(ValueError):
            build([dict(name='A', data=b'', ext='X'), dict(name='a', data=b'', ext='X')])


if __name__ == '__main__':
    unittest.main()
