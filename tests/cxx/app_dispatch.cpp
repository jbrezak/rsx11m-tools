// Host test driver for rsx::run (rsx/app.h, cxx/app.cpp): a scripted EventSource and a template frame that records what it is called with.
#include <stdio.h>
#include <string.h>
#include <string>
#include <vector>
#include <rsx/app.h>

using namespace rsx;

enum { LEFT = 1, TURN = 2, RIGHT = 3, DROP = 5, PAUSE = 6, RESTART = 7, QUIT = 9 };

// One wait(): the event bits it returns and the commands queued behind its Commands bit.
struct Step { int events; std::vector<Command> commands; };

// The source returns the scripted steps in order; wait() fails (-1) when the script ends.
struct Script : EventSource {
    std::vector<Step> steps;
    size_t at = 0, next = 0;
    std::string log;
    int wait() { if (at >= steps.size()) return -1; next = 0; return steps[at++].events; }
    bool command(Command &a) { const Step &s = steps[at - 1]; if (next >= s.commands.size()) return false; a = s.commands[next++]; return true; }
    bool arm(int ms) { char t[24]; snprintf(t, sizeof t, "arm%d;", ms); log += t; return true; }
    bool stop() { log += "stop;"; return true; }
};

// What each handler does is chosen by the command: PAUSE cancels the clock, QUIT quits, RESTART fails, the others change something.
struct Rec : FrameImpl<Rec> {
    std::string log;
    bool paintFails = false, closeIgnored = false, startFails = false;
    bool onStart(Clock &c) { log += "start;"; return !startFails && c.after(500); }
    Outcome onClose(Clock &) { log += "close;"; return closeIgnored ? Unchanged : Quit; }
    Outcome onCommand(Command a, Clock &c)
    {
        char t[24]; snprintf(t, sizeof t, "cmd%d;", a); log += t;
        switch (a) {
        case QUIT: return Quit;
        case PAUSE: return c.cancel() ? Changed : Failed;
        case RESTART: return Failed;
        default: return Changed;
        }
    }
    Outcome onRedraw() { log += "redraw;"; return Changed; }
    Outcome onTick(Clock &c) { log += "tick;"; return c.after(500) ? Changed : Failed; }
    bool onPaint() { log += "paint;"; return !paintFails; }
};

// A frame that names nothing: the defaults.
struct Bare : FrameImpl<Bare> {};

// A template frame with a command map: PAUSE and QUIT by id, a range, and a default.
struct MapRec : FrameImpl<MapRec> {
    std::string log;
    Outcome onQuit(Clock &) { log += "quit;"; return Quit; }
    Outcome onPause(Command, Clock &c) { log += "pause;"; return c.cancel() ? Changed : Failed; }
    Outcome onMove(Command id, Clock &) { log += "move" + std::to_string(id) + ";"; return Changed; }
    Outcome onAny(Command id, Clock &) { log += "any" + std::to_string(id) + ";"; return Unchanged; }
    RSX_BEGIN_COMMAND_MAP()
        RSX_COMMAND_HANDLER(QUIT, onQuit)
        RSX_COMMAND_HANDLER_ID(PAUSE, onPause)
        RSX_COMMAND_RANGE_HANDLER(LEFT, RIGHT, onMove)
        RSX_COMMAND_DEFAULT(onAny)
    RSX_END_COMMAND_MAP()
};
struct MapNoDefault : FrameImpl<MapNoDefault> {
    std::string log;
    Outcome onQuit(Clock &) { return Quit; }
    RSX_BEGIN_COMMAND_MAP()
        RSX_COMMAND_HANDLER(QUIT, onQuit)
    RSX_END_COMMAND_MAP()
    bool onPaint() { log += "paint;"; return true; }
};

static std::string show(Status s) { char t[24]; snprintf(t, sizeof t, "ok=%d dom=%d raw=%d", s.ok(), (int)s.domain(), s.raw()); return t; }

static std::string run1(std::vector<Step> steps, bool paintFails = false, bool closeIgnored = false, bool startFails = false)
{
    Script s; s.steps = steps;
    Rec r; r.paintFails = paintFails; r.closeIgnored = closeIgnored; r.startFails = startFails;
    Status st = run(s, r);
    return r.log + " | " + s.log + " | " + show(st);
}

int main(int argc, char **argv)
{
    std::string what = argc > 1 ? argv[1] : "";
    const int C = EventSource::Commands, T = EventSource::Tick, R = EventSource::Redraw, X = EventSource::Close;
    std::vector<Command> quit = {QUIT};
    if (what == "command-and-tick") puts(run1({{C | T, {LEFT}}, {C, quit}}).c_str());                       // both handled, the command first, one paint
    else if (what == "pause-drops-tick") puts(run1({{C | T, {PAUSE}}, {C, quit}}).c_str());                 // the command cancelled the clock: the tick is stale
    else if (what == "tick-only") puts(run1({{T, {}}, {T, {}}, {C, quit}}).c_str());                        // a paint after each tick
    else if (what == "burst") puts(run1({{C, {LEFT, TURN, RIGHT, DROP}}, {C, quit}}).c_str());             // every queued command, in order, one paint
    else if (what == "redraw") puts(run1({{R, {}}, {R | T, {}}, {C, quit}}).c_str());                       // a redraw is a handler call of its own
    else if (what == "close-first") puts(run1({{X | C | T, {LEFT, RIGHT}}}).c_str());                       // close wins over everything that is ready
    else if (what == "close-ignored") puts(run1({{X | C, {LEFT}}, {C, quit}}, false, true).c_str());       // a frame that does not quit on close goes on
    else if (what == "quit-stops-the-batch") puts(run1({{C | T, {LEFT, QUIT, RIGHT}}}).c_str());           // nothing after the quit runs, no paint
    else if (what == "handler-fails") puts(run1({{C, {RESTART}}}).c_str());                                // a failing handler: Lib 55
    else if (what == "start-fails") puts(run1({{C, quit}}, false, false, true).c_str());                    // onStart false: Lib 55
    else if (what == "paint-fails") puts(run1({{T, {}}}, true).c_str());                                   // a refused paint: Lib 56
    else if (what == "device-fails") puts(run1({}).c_str());                                               // wait() < 0: Lib 54
    else if (what == "defaults") {                                                                          // a frame with no handlers: a close quits, nothing else happens
        Script s; s.steps = {{C | T, {LEFT}}, {R, {}}, {X, {}}};
        Bare b;
        Status st = run(s, b);
        puts((s.log + " | " + show(st)).c_str());
    }
    else if (what == "map") {                                                                                // ids 1..3 are the range, PAUSE by id, DROP the default
        Script s; s.steps = {{C, {LEFT, TURN, RIGHT, PAUSE, DROP}}, {C, {QUIT}}};
        MapRec r;
        Status st = run(s, r);
        puts((r.log + " | " + s.log + " | " + show(st)).c_str());
    }
    else if (what == "map-no-default") {                                                                      // an unmatched command changes nothing: no paint
        Script s; s.steps = {{C, {DROP, PAUSE}}, {C, {QUIT}}};
        MapNoDefault r;
        Status st = run(s, r);
        puts((r.log + "| " + show(st)).c_str());
    }
    return 0;
}
