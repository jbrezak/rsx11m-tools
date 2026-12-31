"""rsxlib/dec/vfmt.c: the argument translation under vsprintf/vfprintf/vprintf in DEC-runtime mode.

A va_list built by GCC holds a long high word first; DEC C's formatter reads it low word first.  dv_xlat copies the
argument words and swaps those a %l conversion reads.  Host test: the function is plain C on 16-bit words."""
import ctypes
import os
import shutil
import subprocess

import pytest

SRC = os.path.join(os.path.dirname(__file__), '..', 'tools', 'rsxlib', 'dec', 'vfmt.c')
CC = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
pytestmark = pytest.mark.skipif(CC is None or not os.path.isfile(SRC), reason='no host C compiler, or tools/rsxlib/dec is not in this tree')


@pytest.fixture(scope='module')
def xlat(tmp_path_factory):
    out = tmp_path_factory.mktemp('vfmt') / 'vfmt.so'
    subprocess.run([CC, '-shared', '-fPIC', '-DHOST_TEST', '-o', str(out), SRC], check=True)
    lib = ctypes.CDLL(str(out))
    lib.dv_xlat.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
    lib.dv_xlat.restype = ctypes.c_int

    def run(fmt, words):
        src = (ctypes.c_ushort * max(len(words), 1))(*words)
        count = lib.dv_xlat(fmt.encode(), src, None)
        dst = (ctypes.c_ushort * max(count, 1))()
        assert lib.dv_xlat(fmt.encode(), src, dst) == count
        return count, list(dst)[:count]
    return run


def test_int_and_string_words_are_copied(xlat):
    assert xlat('%d %s', [7, 0x1234]) == (2, [7, 0x1234])


def test_long_words_are_swapped(xlat):
    # 70000 = 0x11170: GCC pushes (1, 0x1170); DEC wants (0x1170, 1)
    assert xlat('<%ld>', [1, 0x1170]) == (2, [0x1170, 1])
    assert xlat('%lu %lx %lo', [1, 2, 3, 4, 5, 6]) == (6, [2, 1, 4, 3, 6, 5])


def test_mixed_arguments_keep_their_places(xlat):
    assert xlat('%d:%ld:%s', [9, 1, 2, 0x4000]) == (4, [9, 2, 1, 0x4000])


def test_star_width_and_precision_take_an_int(xlat):
    assert xlat('%*ld', [8, 1, 2]) == (3, [8, 2, 1])
    assert xlat('%.*d', [3, 5]) == (2, [3, 5])


def test_flags_width_and_percent(xlat):
    assert xlat('%%%-08ld|%5d|%%', [1, 2, 3]) == (3, [2, 1, 3])


def test_short_modifier_is_one_word(xlat):
    assert xlat('%hd %hu', [1, 2]) == (2, [1, 2])


def test_double_is_four_words_copied(xlat):
    assert xlat('%f %d', [1, 2, 3, 4, 5]) == (5, [1, 2, 3, 4, 5])


def test_unterminated_conversion_stops(xlat):
    assert xlat('abc %', [])[0] == 0
    assert xlat('abc %l', [])[0] == 0
