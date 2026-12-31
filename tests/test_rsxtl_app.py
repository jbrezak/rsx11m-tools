"""Host tests of the RSXTL application services (rsx/app.h): rsx::run with a scripted event source and a recording frame."""
import os, shutil, subprocess, pytest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "tools", "rsxlib", "cxx")
CXX = shutil.which("c++") or shutil.which("g++")

pytestmark = pytest.mark.skipif(not CXX, reason="needs a C++ compiler")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    out = tmp_path_factory.mktemp("app")
    exe = str(out / "app_dispatch")
    subprocess.check_call([CXX, "-std=c++17", "-I", os.path.join(LIB, "include"), os.path.join(HERE, "cxx", "app_dispatch.cpp"),
                           os.path.join(LIB, "app.cpp"), "-o", exe])
    return lambda what: subprocess.run([exe, what], capture_output=True, text=True).stdout.strip()


OK = "ok=1 dom=0 raw=1"


def test_the_command_is_handled_before_the_tick_and_paint_happens_once(app):
    assert app("command-and-tick") == "start;cmd1;tick;paint;cmd9; | arm500;arm500; | " + OK


def test_a_pause_drops_the_tick_that_was_ready_with_it(app):
    assert app("pause-drops-tick") == "start;cmd6;paint;cmd9; | arm500;stop; | " + OK


def test_every_tick_batch_is_painted(app):
    assert app("tick-only") == "start;tick;paint;tick;paint;cmd9; | arm500;arm500;arm500; | " + OK


def test_every_queued_command_runs_in_order_with_one_paint(app):
    assert app("burst") == "start;cmd1;cmd2;cmd3;cmd5;paint;cmd9; | arm500; | " + OK


def test_a_redraw_has_its_own_handler_call(app):
    assert app("redraw") == "start;redraw;paint;redraw;tick;paint;cmd9; | arm500;arm500; | " + OK


def test_close_wins_over_everything_that_is_ready(app):
    assert app("close-first") == "start;close; | arm500; | " + OK


def test_a_frame_that_ignores_close_goes_on(app):
    assert app("close-ignored") == "start;close;cmd1;paint;cmd9; | arm500; | " + OK


def test_quit_stops_the_batch_without_a_paint(app):
    assert app("quit-stops-the-batch") == "start;cmd1;cmd9; | arm500; | " + OK


def test_a_failing_handler_ends_the_run_with_lib_55(app):
    assert app("handler-fails").endswith("ok=0 dom=5 raw=55")


def test_a_failing_start_ends_the_run_with_lib_55(app):
    assert app("start-fails").endswith("ok=0 dom=5 raw=55")


def test_a_refused_paint_ends_the_run_with_lib_56(app):
    assert app("paint-fails").endswith("ok=0 dom=5 raw=56")


def test_a_failed_wait_ends_the_run_with_lib_54(app):
    assert app("device-fails").endswith("ok=0 dom=5 raw=54")


def test_a_frame_without_handlers_quits_on_close_and_nothing_else_happens(app):
    # the defaults: a command and a tick are ignored, a redraw asks for a paint (which succeeds), a close quits
    assert app("defaults") == "| " + OK


def test_a_command_map_routes_by_id_range_and_default(app):
    assert app("map") == "move1;move2;move3;pause;any5;quit; | stop; | " + OK


def test_a_command_map_without_a_default_ignores_the_rest(app):
    assert app("map-no-default") == "| " + OK
