import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import mkegen


def test_rpm_bundle_gets_a_packages_makefile(tmp_path):
    (tmp_path / "x.rpm").write_text("-NAME\nXPKG\nA package\n-VERSION\nV1.0\n-DESCR\n; d\n-DEP\n-FILES\n"
                                    "LB:[XPKG]X.TSK=SY:[X]X.TSK(XTSK)\n-PREI\n-BOOT\n")
    target = {"name": "pkgs", "type": "bundle", "remoteRoot": "SY:[X]", "sources": ["x.rpm"]}
    text = mkegen.generate_packages_mke([target], str(tmp_path))
    assert "all: XPKG.PKG" in text
    assert "XPKG.PKG: X.RPM X.TSK" in text and "\tMKRPM X" in text
    assert mkegen.generate_packages_mke([{"name": "t", "type": "task"}], str(tmp_path)) is None
