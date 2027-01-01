"""Phase A fixture registry.

Every fixture lives outside this repository, under ~/Source.  They are
recorded here by absolute path and by SHA-256 so a run can tell a real
regression from a fixture that moved or was re-harvested -- the SMB
transfers these came off have corrupted files before, and a silently
different reference library would turn a green run into a lie.

A fixture that is missing is skipped, not failed: the corpus is not all
on every machine.  A fixture that is present but hashes differently is
an error.
"""

import hashlib
import os

ROOT = os.path.expanduser("~")

TOOLS = ROOT + "/Source/rsx11m-tools"
CATALOG = os.path.dirname(os.environ.get("EXTERNAL_TEST_FIXTURES", ROOT + "/ocr-catalogue/extracted"))
LIBSRC = CATALOG + "/extracted.rsxv32/042010"

# label -> (path, sha256, bytes).  Verified 2026-12-19.
FIXTURES = {
    "syslib.olb": (
        TOOLS + "/olb/syslib.olb",
        "1b08fdc3f2b17e43ecdaee595b2040b8eef7587daccc2f5698502477dcf845ed",
        143254),
    "tkb.olb": (
        CATALOG + "/extracted/001024/tkb.olb;3",
        "309ab30be95fbb0dfe2766751af93c4ca24e97f25f843ea2ea53aba0e704cf9d",
        172876),
    "lbr.olb": (
        CATALOG + "/extracted/001024/lbr.olb;3",
        "33947a18c9d3999632f1dab6bfc81a621e928bb475779975a47fbe3cef169ebe",
        36674),
    "iplib.olb": (
        TOOLS + "/olb/iplib.olb",
        "468fc3d74362c775c37d7b5f59b8525006c5bdd9e91c9f7ab1310541adee1404",
        15566),
    "rmslib.olb": (
        TOOLS + "/olb/rmslib.olb",
        "10f1211ba9152a47cadd34dec03a72536a28eac7cb2c661ae3c5c7bf84de8eec",
        113568),
    "lbr.tsk": (
        CATALOG + "/extracted/003054/lbr.tsk;3",
        "958859d205e3d6bf4fbe22d4c700b62224de8af523fa87d676f4bba1391a5235",
        42496),
    "tkb.tsk": (
        CATALOG + "/extracted/003054/tkb.tsk;3",
        "095a9cb035d1729ac4237975c41b553fe0f72295a59401ea95446360bbe21149",
        103936),
    "LBRDF.MAC": (
        LIBSRC + "/LBRDF.MAC;1",
        "46808a9bc797af3417b0f278a8122e49d1689b2de9bf8fd4a5b19d535d0fc9aa",
        17787),
    "LBRCR.MAC": (
        LIBSRC + "/LBRCR.MAC;1",
        "c52841e7240b88540d0d85a77241a129dba89a72df93318ee2f032c4c15633ac",
        4448),
    "LBRIN.MAC": (
        LIBSRC + "/LBRIN.MAC;1",
        "e50309c82d6d5499464890517310f867ba50f9bc07d0a6f4d4d7e4dead75a413",
        25922),
    "LBRRLH.MAC": (
        LIBSRC + "/LBRRLH.MAC;1",
        "2205fda3b55d9ebc9863372edc5e4dbc12be556f80730f74524ac59f3997b28d",
        3582),
    "LBRASM.CMD": (
        CATALOG + "/extracted.rsxv32/042020/LBRASM.CMD;1",
        "86339599e2145826c923b72b21c0f850ce7c312359c0dbd89cde73d3bc0992fd",
        1203),
}

# Every library harvested off the native system, for the enumeration
# tests in Phase D.  Hashes are not pinned for these: they are read-only
# inputs and re-harvesting them is expected.
NATIVE_OLB_DIR = TOOLS + "/olb"

# L$LA -- free bytes, 32 bits, HIGH word at 38 and low word at 40.
# Recorded as the (hi, lo) pair native LBR wrote, with the length each
# one has, so the rule can be checked rather than assumed:
#
#     L$LA = (allocated_blocks - L$NX_vbn + 1) * 512 - L$NX_byte
#
# Four of these allocate exactly the blocks their content needs, so
# L$LA is just the unused tail of the last block.  bp2ots.olb does not:
# it holds four blocks of slack because it was grown by insertion, and
# that is the one case the rule does not cover.
NATIVE_L_LA_SAMPLES = (
    (TOOLS + "/mlb/deuna.mlb", (0, 492)),
    (TOOLS + "/mlb/rsxmac.sml", (0, 156)),
    (NATIVE_OLB_DIR + "/bqtbp2.olb", (0, 340)),
    (NATIVE_OLB_DIR + "/fdvlrm.olb", (0, 394)),
    (NATIVE_OLB_DIR + "/bp2ots.olb", (0, 2150)),
)

# The assembler, for the one test that checks a library MACRO-11 can
# actually read.  Not a fixture -- nothing is compared against it -- so
# it is a path, not a hash.  Tests skip when it is absent.
MACRO11 = next((p for p in (
    os.path.expanduser("~/bin/macro11"),
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "..", "MACRO11", "src", "macro11"))
    if os.path.exists(p)), None)


class FixtureChanged(Exception):
    pass


def read(label):
    """Bytes for one fixture, or None if the fixture is not on this host."""
    path, digest, size = FIXTURES[label]
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fp:
        data = fp.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != digest or len(data) != size:
        raise FixtureChanged(
            "%s is not the recorded fixture\n  expected %d bytes, sha256 %s\n"
            "  found    %d bytes, sha256 %s\n  %s"
            % (label, size, digest, len(data), actual, path))
    return data


def available(label):
    return os.path.exists(FIXTURES[label][0])