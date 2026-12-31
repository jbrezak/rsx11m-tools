"""SOURCE_DATE_EPOCH fixes the date link11 stamps in a task image (header words L$BDAT) and in the map: the same input gives the same image."""
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILT = ROOT / "link11" / "build" / "link11"
LINK11 = str(BUILT) if BUILT.exists() else (shutil.which("link11") or str(BUILT))
MACRO11 = ROOT / "macro11" / "src" / "macro11"
pytestmark = pytest.mark.skipif(not (Path(LINK11).exists() and MACRO11.exists()), reason="macro11 and link11 not built")


def link(tmp_path, epoch, tz):
    for f in ("hello.mac", "hello.tkb"):
        shutil.copy(ROOT / "ci" / "verify" / f, tmp_path / f)
    env = dict(os.environ, TZ=tz)
    env.pop("SOURCE_DATE_EPOCH", None)
    if epoch is not None:
        env["SOURCE_DATE_EPOCH"] = str(epoch)
    subprocess.run([str(MACRO11), "-yus", "-o", "HELLO.OBJ", "hello.mac"], cwd=tmp_path, check=True, capture_output=True, env=env)
    subprocess.run([LINK11, "--tkb", "hello.tkb"], cwd=tmp_path, check=True, capture_output=True, env=env)
    tsk = next(f for f in tmp_path.iterdir() if f.name.lower() == "hello.tsk")
    return tsk.read_bytes()


def test_the_image_date_is_the_epoch_in_utc_whatever_the_time_zone(tmp_path):
    a = link(tmp_path / "a", 1000000000, "Pacific/Auckland") if (tmp_path / "a").mkdir() is None else None   # 2001-09-09 01:46:40 UTC
    b = link(tmp_path / "b", 1000000000, "America/Los_Angeles") if (tmp_path / "b").mkdir() is None else None
    assert a == b
    year, month, day = struct.unpack_from("<3H", a, 0o32)           # L$BDAT of the label block, which starts at the first block
    assert (year, month, day) == (101, 9, 9)


def test_without_the_epoch_the_clock_is_used(tmp_path):
    (tmp_path / "a").mkdir()
    img = link(tmp_path / "a", None, "UTC")
    year = struct.unpack_from("<H", img, 0o32)[0]
    assert year >= 126
