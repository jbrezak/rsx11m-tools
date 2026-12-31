// LAMPRB1: the inline AST routines of RSXTL on the real executive: AstTimer (a MARK TIME AST that runs a lambda), AstLambda on a QIO
// completion (NL:), and AstLambda on an asynchronous read of a TCP socket (the example of the programmers guide).  "info" lines are
// measurements; VIOLATION lines are contract violations.  Ends with "LAMPRB1 done bad=N".
#include <stdio.h>
#include <rsx/net.h>
#include <rsx/exec.h>
#include <rsx/asttimer.h>

using namespace rsx;
using namespace rsx::net;

#ifndef NET_A0
#define NET_A0 127
#define NET_A1 0
#define NET_A2 0
#define NET_A3 1
#endif

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "VIOLATION", what); if (!ok) bad++; }
static void info(const char *what, const Status &s) { printf("info %s: domain %d raw %d\n", what, (int)s.domain(), (int)s.raw()); }

template <Size N> static bool waitFor(QioRequest<N> &req, short efn, short tmo, short seconds)
{
    if (!req.poll().pending()) return true;
    exec::clearEf(tmo);
    exec::mark(tmo, (short)(seconds * exec::ticksPerSecond()));
    for (;;) {
        if (!req.poll().pending()) { exec::cancelMark(tmo); return true; }
        if (exec::readEf(tmo) == exec::IS_SET) return false;
        exec::waitForAny(efn, tmo);
    }
}

// wait for FLAG at most SECONDS (a mark on TMO); false when it timed out
static bool waitFlag(short flag, short tmo, short seconds)
{
    if (exec::readEf(flag) == exec::IS_SET) return true;
    exec::clearEf(tmo);
    exec::mark(tmo, (short)(seconds * exec::ticksPerSecond()));
    for (;;) {
        if (exec::readEf(flag) == exec::IS_SET) { exec::cancelMark(tmo); return true; }
        if (exec::readEf(tmo) == exec::IS_SET) return false;
        exec::waitForAny(flag, tmo);
    }
}

int main()
{
    LunPool luns(5, 6);
    EventFlagPool flags(5, 12);
    Result<LunLease> l0 = luns.reserve(), l1 = luns.reserve(), l2 = luns.reserve(), l3 = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve(), c4 = flags.reserve(),
                           c5 = flags.reserve(), c6 = flags.reserve(), c7 = flags.reserve(), c8 = flags.reserve();
    check("resources", l0.ok() && l1.ok() && l2.ok() && l3.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok() && c4.ok()
                       && c5.ok() && c6.ok() && c7.ok() && c8.ok());
    if (bad) { printf("LAMPRB1 done bad=%d\n", bad); return 1; }

    // ---- 1. AstTimer: the lambda runs once, in AST state, when the time is up
    volatile int ticks = 0, inAst = 0;
    short fire = c0.value().efn(), tmo = c1.value().efn();
    {
        AstTimer tick(c0.value().ref(), [&] { ticks = ticks + 1; inAst = rsx_ia; });
        check("AstTimer open", tick.open().ok());
        exec::clearEf(fire);
        check("start 500 ms", tick.start(500).ok() && tick.armed());
        check("a second start is refused", !tick.start(500).ok());
        check("not yet", ticks == 0);
        check("the lambda ran (the flag was set)", waitFlag(fire, tmo, 5));
        printf("info timer lambda ran %d time(s), in AST state %d\n", (int)ticks, (int)inAst);
        check("exactly once, in AST state", ticks == 1 && inAst == 1);
        tick.rearm();
        check("start again", tick.start(300).ok());
        check("the second time it ran", waitFlag(fire, tmo, 5) && ticks == 2);
        tick.rearm();
        exec::clearEf(fire);
        check("start and stop before it fires", tick.start(2000).ok() && tick.stop().ok() && !tick.armed());
        exec::clearEf(tmo);
        exec::mark(tmo, 3 * exec::ticksPerSecond());
        exec::waitFor(tmo);
        check("a stopped timer does not run the lambda", ticks == 2);
    }
    check("no orphan ASTs after the timer", rsx_ao() == 0);

    // ---- 2. AstLambda on a QIO completion (NL:)
    check("assign NL:", l3.value().assign("NL", 0).ok());
    {
        static short iosb[2];
        static char msg[] = "x";
        short efn = c2.value().efn();
        volatile int got = -1;
        exec::clearEf(efn);
        AstLambda onWrite(AstQio, iosb, [&](const void *) { got = iosb[0] & 0xff; exec::setEf(efn); });
        check("AstLambda armed", onWrite.status().ok());
        iosb[0] = iosb[1] = 0;
        check("QIO accepted", exec::qioAst(io::WAL, l3.value().lun(), c3.value().efn(), iosb, msg, 1, 0, 0, 0, 0) == 1);
        check("the completion lambda ran", waitFlag(efn, tmo, 5));
        printf("info completion status seen by the lambda: %d\n", (int)got);
        check("with the status block filled", got == 1);
    }
    check("no orphan ASTs after the QIO", rsx_ao() == 0);

    // ---- 3. AstLambda on an asynchronous read of a TCP socket
    check("assign listener", l0.value().assign("TC", 0).ok());
    check("assign client", l1.value().assign("TC", 0).ok());
    check("assign accepted", l2.value().assign("TC", 0).ok());
    if (bad) { printf("LAMPRB1 done bad=%d\n", bad); return 1; }
    TcpServerEndpoint lis(l0.value().ref(), c4.value().ref());
    check("listener open", lis.open(0, 2).ok());
    TcpEndpoint cl(l1.value().ref(), c5.value().ref());
    check("client create", cl.create().ok());
    QioRequest<6> con(cl.lun(), c6.value().ref(), c7.value().ref());
    Endpoint to(NET_A0, NET_A1, NET_A2, NET_A3, lis.port());
    for (int i = 0; i < 6; i++) con.buffer()[i] = to.b[i];
    check("connect submitted", con.submitWords(fn::CON, opt::RXP | opt::TXP | opt::KAF | opt::ACK, 15, 0).ok());
    TcpEndpoint srv(l2.value().ref(), c8.value().ref());
    Endpoint peer;
    check("accept", lis.accept(srv, &peer, opt::TXP | opt::KAF | opt::RXP, 30, 60).ok() && srv.isOpen());
    check("connect completes", con.wait().ok());
    con.reap();
    if (bad) { printf("LAMPRB1 done bad=%d\n", bad); return 1; }
    {
        static short iosb[2];
        static char buf[32];
        short done = c2.value().efn(), ctl = c3.value().efn();
        volatile int bytes = -1;
        exec::clearEf(done);
        AstLambda onRead(AstQio, iosb, [&](const void *) { bytes = iosb[1]; exec::setEf(done); });
        check("AstLambda armed (read)", onRead.status().ok());
        iosb[0] = iosb[1] = 0;
        check("read submitted", exec::qioAst(fn::RLB, srv.lun().lun(), ctl, iosb, buf, sizeof buf, 0, 0, 0, 0) == 1);
        check("nothing yet", bytes == -1);
        Size n = 0;
        check("client writes 5 bytes", cl.write("hello", 5, true, &n).ok() && n == 5);
        check("the read lambda ran", waitFlag(done, tmo, 10));
        printf("info bytes seen by the lambda: %d, first %c\n", (int)bytes, bytes > 0 ? buf[0] : '?');
        check("with the data", bytes == 5 && buf[0] == 'h');
    }
    check("no orphan ASTs after the read", rsx_ao() == 0);
    info("close client", cl.close());
    info("close server socket", srv.close());
    info("close listener", lis.close());
    printf("LAMPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
