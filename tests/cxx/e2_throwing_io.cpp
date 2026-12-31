// E2 (second slice): the facade over TerminalInput, the TCP endpoint and requests, and the reactor, on the fake executive.  RSX_CHECK names the
// failed expression; a throw with a read pending on a TC: endpoint cancels with IO.CAN and closes the endpoint; a throw with the terminal open and
// a read pending detaches it.  main returns 0 or the failing check.
#include "support.h"
#include "fake_exec.h"
#include <rsx/seh.h>
#include <rsx/throwing.h>
#include <rsx/net.h>

using namespace rsx;
using namespace rsx::net;

extern "C" void rsx_fatal(int c) { HALT_WITH(c + 100); for (;;) {} }
void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

static const short LUN = 9;

struct Rig {
    LunPool luns;
    EventFlagPool flags;
    Result<LunLease> l;
    Result<EventFlagLease> a, b, c, d;
    Rig() : luns(LUN, 1), flags(5, 6), l(luns.reserve()), a(flags.reserve()), b(flags.reserve()), c(flags.reserve()), d(flags.reserve()) {}
    bool ok() const { return l.ok() && a.ok() && b.ok() && c.ok() && d.ok(); }
};

static int t_macros()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 1;
    TcpEndpoint s(r.l.value().ref(), r.a.value().ref());
    try { RSX_CHECK(s.connect(Endpoint(10, 0, 0, 1, 80))); return 2; }            // not created yet: Lib 41
    catch (Error &e) {
        if (e.status.domain() != Status::Lib || e.status.raw() != 41) return 3;
        const char *w = e.what; const char *want = "s.connect(Endpoint(10, 0, 0, 1, 80))";
        while (*w && *w == *want) { w++; want++; }
        if (*w || *want) return 4;                                                // the text of the expression
    }
    RSX_CHECK(s.create());
    if (!s.isOpen()) return 5;
    try { RSX_CHECK(s.create()); return 6; } catch (Error &) {}                    // one endpoint per socket
    return 0;
}

static int t_bool_and_value()
{
    try { eh::check(true, "x"); } catch (Error &) { return 11; }
    try { eh::check(false, "tty"); return 12; }
    catch (Error &e) { if (e.status.domain() != Status::Lib || e.status.raw() != 50 || e.what[0] != 't') return 13; }
    return 0;
}

// A throw with a read pending on a TC: endpoint: the request cancels with IO.CAN (IO.KIL would not end it), then the endpoint closes.
static int pend_and_throw(Rig &r) __attribute__((noinline));
static int pend_and_throw(Rig &r)
{
    TcpEndpoint s(r.l.value().ref(), r.a.value().ref());
    RSX_CHECK(s.create());
    TcpRequest<16> rd(s.lun(), r.b.value().ref(), r.c.value().ref());
    RSX_CHECK(rd.read(16));
    if (fake::pending() != 1) return 1;
    eh::raise(Status(Status::App, 3), "later");
    return 0;
}

static int t_unwind_tcp()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 21;
    try { pend_and_throw(r); return 22; } catch (Error &e) { if (e.status.raw() != 3) return 23; }
    if (fake::cans != 1 || fake::kills != 0) return 24;                           // IO.CAN, not IO.KIL
    if (fake::pending() != 0) return 25;
    if (fake::netFn[fake::netCalls - 1] != fn::CLN) return 26;                    // the endpoint closed after the request ended
    return 0;
}

static int term_and_throw(Rig &r) __attribute__((noinline));
static int term_and_throw(Rig &r)
{
    r.l.value().assign("TI", 0);
    TerminalInput in(r.l.value(), r.a.value(), r.b.value(), r.c.value());
    RSX_CHECK(in.open());
    RSX_CHECK(in.post());
    if (fake::pending() != 1 || !fake::attached[LUN]) return 1;
    eh::raise(Status(Status::App, 4), "later");
    return 0;
}

static int t_unwind_terminal()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 31;
    try { term_and_throw(r); return 32; } catch (Error &e) { if (e.status.raw() != 4) return 33; }
    if (fake::pending() != 0 || fake::attached[LUN]) return 34;                 // the read is cancelled and the terminal detached
    return 0;
}

static int t_wait()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 41;
    r.l.value().assign("TI", 0);
    TerminalInput in(r.l.value(), r.a.value(), r.b.value(), r.c.value());
    RSX_CHECK(in.open());
    try { RSX_CHECK(in.open()); return 42; }                                      // already open: Lib 30
    catch (Error &e) { if (e.status.raw() != 30) return 43; }
    RSX_CHECK(in.post());
    static const unsigned char K[1] = {'k'};
    fake::completeData(LUN, K, 1);
    if (eh::wait(in) != TerminalInput::Key) return 44;
    return 0;
}

int main()
{
    int r;
    void *const top0 = (void *)rsx_top;
    if ((r = t_macros())) return r;
    if ((r = t_bool_and_value())) return r;
    if ((r = t_unwind_tcp())) return r;
    if ((r = t_unwind_terminal())) return r;
    if ((r = t_wait())) return r;
    if ((void *)rsx_top != top0) return 700;
    return 0;
}
