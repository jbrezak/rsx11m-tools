"""Host unit tests of the stackpp display classes (rsx11m-powertoys/src/stackpp).

The classes only write bytes to a Sink, so they are compiled for the host with a recording sink and the output is
compared.  Skipped when the powertoys sources or a C++ compiler are missing."""
import os, shutil, subprocess, pytest

_ROOT_PT = os.path.join(os.environ.get("RSX_ROOT", os.path.expanduser("~/Source/build-root")), "src", "powertoys")
PT = os.environ.get("POWERTOYS") or (_ROOT_PT if os.path.isdir(_ROOT_PT) else os.path.expanduser("~/Source/rsx11m-powertoys"))
SRC = os.path.join(PT, "src", "stackpp")
C = os.path.join(PT, "src", "tetris")
HERE = os.path.dirname(os.path.abspath(__file__))
CXX = shutil.which("c++") or shutil.which("g++")

pytestmark = pytest.mark.skipif(not (CXX and os.path.isdir(SRC)), reason="needs c++ and the powertoys stackpp sources")


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    out = tmp_path_factory.mktemp("stackpp")
    objs = []
    for f, flags in ((os.path.join(C, "game.c"), ["-x", "c"]), (os.path.join(C, "regis.c"), ["-x", "c"]),
                     (os.path.join(C, "keys.c"), ["-x", "c"])):
        o = str(out / (os.path.basename(f) + ".o"))
        subprocess.check_call([CXX] + flags + ["-w", "-I", C, "-c", f, "-o", o])
        objs.append(o)
    exe = str(out / "stackpp_host")
    srcs = [os.path.join(SRC, n) for n in ("scene.cpp", "regisdisplay.cpp", "vt100display.cpp", "options.cpp", "x11display.cpp")]
    subprocess.check_call([CXX, "-std=c++17", "-I", SRC, "-I", C, os.path.join(HERE, "host", "stackpp_host.cpp")]
                          + srcs + objs + ["-o", exe])
    return lambda what: subprocess.run([exe, what], capture_output=True, text=True).stdout.strip()


def test_vt100_cell_is_two_coloured_blanks_at_the_board_position(host):
    # board cell (2,3) -> row 2+3, column 30+2*2; ReGIS color 1 -> ANSI background 41
    assert host("vt100-cell") == "<ESC>[5;34H<ESC>[41m  <ESC>[0m<ESC>[24;1H"


def test_vt100_reset_clears_the_screen_and_hides_the_cursor_before_drawing(host):
    out = host("vt100-reset")
    assert out.startswith("<ESC>[0m<ESC>[2J<ESC>[?25l")
    assert "<ESC>[6;4H1234" in out


def test_vt100_remembers_a_refused_write(host):
    assert host("vt100-refused") == "failed=1"


def test_regis_value_clears_its_box_and_writes_the_digits(host):
    out = host("regis-value")
    assert "T'42'" in out and out.startswith("<ESC>P1pW(R)") and out.endswith("<ESC>\\")


def test_scene_draws_the_frame_once_and_then_only_changes(host):
    assert host("scene") == "first-has-frame=1 second-empty=1 third-has-frame=0 third-nonempty=1 fourth-has-frame=1"


def test_scene_redraws_everything_after_a_refused_write(host):
    assert host("scene-failure") == "refused=0 retried=1 frame=1"


def test_switches_pick_the_backend_and_default_to_the_vt_class(host):
    lines = host("options").splitlines()
    got = {l.split("]")[0][1:]: l.split("] ")[1] for l in lines}
    assert got[""].startswith("backend=0 error=-")
    assert got["STACKPP"].startswith("backend=0")
    assert got["STACKPP /REGIS"].startswith("backend=1")
    assert got["stackpp /x11"].startswith("backend=2")
    assert got["STACKPP /V"].startswith("backend=0") and got["STACKPP /R"].startswith("backend=1")
    assert got["STACKPP /X"].startswith("backend=2")
    assert got["STACKPP /X11 /X11"] == "backend=2 error=-"


def test_a_bad_or_conflicting_switch_is_an_error_that_names_it(host):
    got = {l.split("]")[0][1:]: l.split("] ")[1] for l in host("options").splitlines()}
    assert got["STACKPP /BOGUS"] == "backend=0 error=unknown switch /BOGUS"
    assert got["STACKPP /REGIS/X11"].startswith("backend=2 error=only one of")


def test_a_vt_terminal_gets_vt_even_when_it_could_do_regis_and_regis_is_only_by_switch(host):
    # VT+ansi, VT+ansi+regis, VT no ansi (refused), REGIS+regis, REGIS without regis (refused), X11 anywhere
    assert host("choose") == "0 0 3! 1 3! 2"


def test_x11_cell_is_a_rectangle_at_board_origin_plus_16_per_cell(host):
    # (2,3): x 150+32, y 20+48; a color is 15x15 so the cells show a gap, an empty cell clears 16x16; the next piece box is at 330,60
    assert host("x11-cell") == "F182,68,15,15,1;F182,68,16,16,0;F346,92,15,15,6;S;"


def test_x11_value_clears_its_box_and_writes_the_digits(host):
    assert host("x11-value") == ("F10,74,130,22,0;T10,90,1234,8;F10,194,130,22,0;T10,210,0,8;"
                                 "F330,300,110,22,0;T330,316,FIELD FULL,8;")


def test_x11_reset_defines_the_ten_colors_and_clears_the_window_first(host):
    assert host("x11-reset") == "defines=10 firstfill=F0,0,450,360,0 title=1 board=1"


def test_x11_a_refused_call_marks_the_display_failed_until_the_next_reset(host):
    assert host("x11-failure") == "failed=1 cleared=0"
