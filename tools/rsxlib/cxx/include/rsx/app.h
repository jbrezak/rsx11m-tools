// The application services: a frame with handlers, and one dispatcher that runs it (design: doc/rsxtl-review.md "WTL application shape").
//
// An application describes what it does with what happens to it in a Frame: one handler per kind of event.  An EventSource (a terminal, a
// window, a test script) waits for the device and reports whole events; run() calls the frame's handlers at task level, in one fixed order,
// and never lets a handler near the device.  Nothing here waits in an AST, and nothing allocates.
//
//   onStart    once, first: the first picture, the first tick.
//   onClose    the window was closed: normally Quit.
//   onCommand  a decoded command, once per command, in arrival order.
//   onRedraw   the screen is not what was drawn (CTRL-L, an expose): the next paint draws everything.
//   onTick     the one-shot clock expired.
//   onPaint    once after a batch in which a handler said Changed.
//
// One wait can report several things; they are handled in the order above.  A close ends the run first, whatever else is ready.  A command that
// armed or cancelled the clock supersedes the tick that was ready with it, which is dropped.  Several redraws are one.  Paint happens once per batch.
// Every handler has a default (nothing happens; a close quits; a redraw asks for a paint), so a frame names only what it uses.
//
// A frame is written by template, as WTL does it (FrameImpl<Self>): run<Self> is compiled for the one frame, the handlers are direct calls, there
// is no vtable and nothing is stored.  The device is the one virtual interface, EventSource, because a task picks it when it runs.
#ifndef _RSX_APP_H
#define _RSX_APP_H
#include <rsx/status.h>

namespace rsx {

typedef int Command;                     // the application's own ids, 0 and up
enum { NoCommand = -1, RedrawCommand = -2 };   // what a key decoder returns when the bytes so far are no command, or ask for a redraw

enum Outcome { Unchanged, Changed, Quit, Failed };

// Where events come from.  Commands queue in arrival order; Redraw and Close are flags of their own, so a burst of keys cannot hide them.
// The source is the one virtual interface: a task picks its device (terminal, ReGIS, X11) when it runs.
class EventSource {
public:
    enum Event { Commands = 1, Tick = 2, Redraw = 4, Close = 8 };
    virtual ~EventSource();              // key function (app.cpp)
    virtual int wait() = 0;              // blocks; Event bits, or -1 when the device failed
    virtual bool command(Command &out) = 0;   // the next queued command; false when none is left
    virtual bool arm(int ms) = 0;        // one tick after MS
    virtual bool stop() = 0;             // cancel the tick
};

// The one-shot clock lent to a handler: one tick after MS, or cancel the pending one.  It notes that a handler used it.
class Clock {
public:
    explicit Clock(EventSource &s) : source_(s), used_(false) {}
    bool after(int ms) { used_ = true; return source_.arm(ms); }
    bool cancel() { used_ = true; return source_.stop(); }
    void reset() { used_ = false; }
    bool used() const { return used_; }
private:
    EventSource &source_;
    bool used_;
};

// A frame by template (the WTL shape): derive from FrameImpl<Self> and write the handlers you use; the others are these inline defaults, so
// nothing is stored, nothing is virtual, and an unused handler costs no bytes.  run<Self> calls Self's handlers directly.
//     class Game : public rsx::FrameImpl<Game> {
//     public:
//         bool onStart(rsx::Clock &c) { return draw() && c.after(500); }
//         rsx::Outcome onCommand(rsx::Command id, rsx::Clock &c) { ... }
//         bool onPaint() { return draw(); }
//     };
template <class Derived> class FrameImpl {
public:
    bool onStart(Clock &) { return true; }               // false: the run fails
    Outcome onClose(Clock &) { return Quit; }
    // The default sends a command through Derived's command map (below); with no map, nothing happens.
    Outcome onCommand(Command id, Clock &clock)
    {
        Outcome out = Unchanged;
        static_cast<Derived *>(this)->processCommand(id, clock, out);
        return out;
    }
    bool processCommand(Command, Clock &, Outcome &) { return false; }
    Outcome onRedraw() { return Changed; }
    Outcome onTick(Clock &) { return Unchanged; }
    bool onPaint() { return true; }                      // false: the display failed
};

// The command map, the way ATL/WTL write a message map: one switch, compiled into the frame, no table and no registration.  A handler is a
// member returning an Outcome, named in the map:
//     RSX_BEGIN_COMMAND_MAP()
//         RSX_COMMAND_HANDLER(QUIT, onQuit)                      // Outcome onQuit(Clock &)
//         RSX_COMMAND_HANDLER_ID(PAUSE, onPause)                 // Outcome onPause(Command, Clock &)
//         RSX_COMMAND_RANGE_HANDLER(MOVE_FIRST, MOVE_LAST, onMove)   // Outcome onMove(Command, Clock &)
//         RSX_COMMAND_DEFAULT(onAny)                             // every other command: Outcome onAny(Command, Clock &)
//     RSX_END_COMMAND_MAP()
// The first entry that matches handles the command; with no DEFAULT an unmatched command leaves the outcome Unchanged.
#define RSX_BEGIN_COMMAND_MAP() \
    bool processCommand(rsx::Command rsxId_, rsx::Clock &rsxClock_, rsx::Outcome &rsxOut_) \
    { \
        (void)rsxId_; (void)rsxClock_; (void)rsxOut_;
#define RSX_COMMAND_HANDLER(id, fn) \
        if (rsxId_ == (id)) { rsxOut_ = fn(rsxClock_); return true; }
#define RSX_COMMAND_HANDLER_ID(id, fn) \
        if (rsxId_ == (id)) { rsxOut_ = fn(rsxId_, rsxClock_); return true; }
#define RSX_COMMAND_RANGE_HANDLER(first, last, fn) \
        if (rsxId_ >= (first) && rsxId_ <= (last)) { rsxOut_ = fn(rsxId_, rsxClock_); return true; }
#define RSX_COMMAND_DEFAULT(fn) \
        { rsxOut_ = fn(rsxId_, rsxClock_); return true; }
#define RSX_END_COMMAND_MAP() \
        return false; \
    }

// Library codes of run()'s failures (Status::Lib).
enum AppError { WaitFailed = 54, HandlerFailed = 55, PaintFailed = 56 };

namespace detail {
// One handler's outcome folded into the batch: false when the run ends (FAILED then says how).
inline bool step(Outcome out, bool &changed, bool &failed)
{
    if (out == Failed) { failed = true; return false; }
    if (out == Quit) return false;
    if (out == Changed) changed = true;
    return true;
}
inline Status ended(bool failed) { return failed ? Status(Status::Lib, HandlerFailed) : Status::success(); }
}   // namespace detail

// Runs FRAME on SOURCE until a handler says Quit (success) or the device or a handler fails (Status::Lib, an AppError).  FRAME is any type with
// the six handlers (a FrameImpl<Self>).  The order is fixed: close, then every queued command, redraw, tick, and one paint per batch.
template <class F> Status run(EventSource &source, F &frame)
{
    Clock clock(source);
    bool failed = false;

    if (!frame.onStart(clock)) return Status(Status::Lib, HandlerFailed);
    for (;;) {
        int events = source.wait();
        if (events < 0) return Status(Status::Lib, WaitFailed);
        bool changed = false;
        if ((events & EventSource::Close) && !detail::step(frame.onClose(clock), changed, failed)) return detail::ended(failed);
        if (events & EventSource::Commands) {
            Command command;
            clock.reset();
            while (source.command(command))
                if (!detail::step(frame.onCommand(command, clock), changed, failed)) return detail::ended(failed);
            if (clock.used()) events &= ~EventSource::Tick;       // a command rearmed or cancelled the clock: a tick ready with it is stale
        }
        if ((events & EventSource::Redraw) && !detail::step(frame.onRedraw(), changed, failed)) return detail::ended(failed);
        if (events & EventSource::Tick) {
            clock.reset();
            if (!detail::step(frame.onTick(clock), changed, failed)) return detail::ended(failed);
        }
        if (changed && !frame.onPaint()) return Status(Status::Lib, PaintFailed);
    }
}

}   // namespace rsx
#endif
