"""rsx::Terminal::probe maps the driver's terminal type (TC.TTP, the T.V* codes of the TT driver) to a class."""
import os, shutil, subprocess, pytest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "tools", "rsxlib", "cxx")
CXX = shutil.which("c++") or shutil.which("g++")
pytestmark = pytest.mark.skipif(not CXX, reason="needs c++")


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    exe = str(tmp_path_factory.mktemp("term") / "terminal_host")
    subprocess.check_call([CXX, "-std=c++17", "-I", os.path.join(LIB, "include"),
                           os.path.join(HERE, "host", "terminal_host.cpp"), os.path.join(LIB, "terminal.cpp"), "-o", exe])
    return lambda code, regis=0: subprocess.run([exe, code, str(regis)], capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("code,name", [("011", "VT52"), ("015", "VT100"), ("024", "VT100"), ("025", "VT100"), ("026", "VT100"),
                                       ("027", "VT125"), ("030", "VT131"), ("031", "VT132")])
def test_vt1xx_codes(probe, code, name):
    assert probe(code).startswith(name + " ansi=" + ("0" if name == "VT52" else "1"))


@pytest.mark.parametrize("code", ["036", "046", "047", "050"])      # T.V2XX, T.V3XX, T.V4XX, T.V5XX
def test_vt2xx_and_later_are_ansi(probe, code):
    assert probe(code) == "VT2XX ansi=1 regis=0 rows=45"


def test_regis_follows_the_characteristic(probe):
    assert probe("036", 1) == "VT2XX ansi=1 regis=1 rows=45"


def test_unknown_code_is_not_ansi(probe):
    assert probe("001").startswith("UNKNOWN ansi=0")
