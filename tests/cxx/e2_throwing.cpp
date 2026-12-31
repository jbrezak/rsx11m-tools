// E2: the throwing facade (rsx/throwing.h) over the status API, on the fake executive with the real exception runtime.  main returns 0 or the
// failing check.  What counts: the status survives the throw unchanged (domain and raw), a refused submit leaves nothing in flight, a throw that
// crosses a pending request cancels it and gives the LUN and the flags back (in that order), and status-mode calls still work beside it.
#include "support.h"
#include "fake_exec.h"
#include <rsx/seh.h>
#include <rsx/throwing.h>
#include <rsx/marktimer.h>

using namespace rsx;

extern "C" void rsx_fatal(int c) { HALT_WITH(c + 100); for (;;) {} }
void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

static int t_check()
{
    int r = 0;
    try { eh::check(Status::success(), "ok"); r |= 1; } catch (Error &) { return 101; }
    try { eh::check(Status(Status::Dsw, -5), "qio"); return 102; }
    catch (Error &e) { if (e.status.domain() == Status::Dsw && e.status.raw() == -5 && e.what[0] == 'q') r |= 2; }
    try { eh::check(Status(Status::Pending, 0), "p"); return 103; }               // not done yet is not success
    catch (Error &e) { if (e.status.pending()) r |= 4; }
    try { eh::raise(Status(Status::Net, 7), "net"); }
    catch (Error &e) { if (e.status.domain() == Status::Net && e.status.raw() == 7) r |= 8; }
    return r == 15 ? 0 : 104;
}

static int t_value()
{
    fake::reset();
    LunPool lp(9, 1);
    { LunLease a = eh::value(lp.reserve(), "LUN"); if (a.lun() != 9) return 201; }
    if (lp.available() != 1) return 202;
    LunLease held = eh::value(lp.reserve(), "LUN");
    try { LunLease b = eh::value(lp.reserve(), "LUN"); (void)b; return 203; }       // exhausted: a Lib status 10, as the pool says
    catch (Error &e) { if (e.status.domain() != Status::Lib || e.status.raw() != 10 || e.what[0] != 'L') return 204; }
    return 0;
}

static int t_submit()
{
    fake::reset();
    LunPool lp(9, 2);
    EventFlagPool ep(1, 4);
    LunLease lun = eh::value(lp.reserve());
    EventFlagLease ef = eh::value(ep.reserve()), ctl = eh::value(ep.reserve());
    {   // a refused submit: DSW -5, nothing in flight, the request Idle
        QioRequest<16> q(lun.ref(), ef.ref(), ctl.ref());
        fake::cfg.rejectDsw = -5;
        try { eh::submit(q, io::RAL, 4, "read"); return 301; }
        catch (Error &e) { if (e.status.domain() != Status::Dsw || e.status.raw() != -5) return 302; }
        if (q.state() != QioRequest<16>::Idle || fake::pending() != 0) return 303;
        fake::cfg.rejectDsw = 0;
    }
    {   // finish: the count of a good completion
        QioRequest<16> q(lun.ref(), ef.ref(), ctl.ref());
        eh::submit(q, io::RAL, 8, "read");
        fake::complete(lun.lun(), 1, 6);
        if (eh::finish(q, "read") != 6) return 304;
    }
    {   // finish: an I/O error is thrown with its own domain
        QioRequest<16> q(lun.ref(), ef.ref(), ctl.ref());
        eh::submit(q, io::RAL, 8, "read");
        fake::complete(lun.lun(), (short)0xfffa, 0);
        try { eh::finish(q, "read"); return 305; }
        catch (Error &e) { if (e.status.domain() != Status::Iosb || e.status.raw() != -6) return 306; }
    }
    return 0;
}

// A throw that crosses a pending request: the QioRequest cancels it and waits, then the leases give back the flags and the LUN.
static int thrower(LunPool &lp, EventFlagPool &ep) __attribute__((noinline));
static int thrower(LunPool &lp, EventFlagPool &ep)
{
    LunLease lun = eh::value(lp.reserve());
    EventFlagLease ef = eh::value(ep.reserve()), ctl = eh::value(ep.reserve());
    QioRequest<16> q(lun.ref(), ef.ref(), ctl.ref());
    eh::submit(q, io::RAL, 8, "read");
    if (fake::pending() != 1) return 1;
    eh::raise(Status(Status::App, 77), "later");                            // the operation is still in flight
    return 0;
}

static int t_unwind_pending()
{
    fake::reset();
    LunPool lp(9, 2);
    EventFlagPool ep(1, 4);
    for (int round = 0; round < 3; round++) {                               // repeatable: nothing is left behind
        try { thrower(lp, ep); return 401; }
        catch (Error &e) { if (e.status.domain() != Status::App || e.status.raw() != 77) return 402; }
        if (fake::pending() != 0) return 403;                               // cancelled and handed back
        if (lp.available() != 2 || ep.available() != 4) return 404;         // the leases are back
        if (fake::kills != round + 1) return 405;                           // exactly one cancel per round
    }
    return 0;
}

// The timer is an owner too: a throw while a mark is pending cancels it.
static int t_unwind_timer()
{
    fake::reset();
    EventFlagPool ep(1, 4);
    try {
        EventFlagLease ef = eh::value(ep.reserve());
        MarkTimer t(ef.ref());
        eh::check(t.arm(100), "arm");
        if (!t.armed() || !fake::markPending[ef.efn()]) return 501;
        eh::raise(Status(Status::App, 1), "x");
    } catch (Error &) {}
    if (fake::markPending[1] || ep.available() != 4) return 502;
    return 0;
}

// Status mode beside the throwing one, in the same task: the same calls, no exception, the same results.
static int t_status_mode()
{
    fake::reset();
    LunPool lp(9, 1);
    EventFlagPool ep(1, 4);
    LunLease lun = eh::value(lp.reserve());
    EventFlagLease ef = eh::value(ep.reserve()), ctl = eh::value(ep.reserve());
    QioRequest<16> q(lun.ref(), ef.ref(), ctl.ref());
    fake::cfg.rejectDsw = -5;
    Status s = q.submit(io::RAL, 4);
    if (s.ok() || s.raw() != -5) return 601;
    fake::cfg.rejectDsw = 0;
    if (!q.submit(io::RAL, 4).ok()) return 602;
    fake::complete(lun.lun(), 1, 2);
    if (!q.wait().ok()) return 603;
    return 0;
}

int main()
{
    int r;
    void *const top0 = (void *)rsx_top;                  // main may hold a frame of its own (the optimizer inlines cleanups into it)
    if ((r = t_check())) return r;
    if ((r = t_value())) return r;
    if ((r = t_submit())) return r;
    if ((r = t_unwind_pending())) return r;
    if ((r = t_unwind_timer())) return r;
    if ((r = t_status_mode())) return r;
    if ((void *)rsx_top != top0) return 700;              // nothing stale is left on the frame chain
    return 0;
}
