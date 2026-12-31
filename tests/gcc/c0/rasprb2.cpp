// RASPRB2: rsx::net::DataNotice (IO.RAS) on the real TC: and UD: drivers, with a Reactor on the READY flag: the notification arrives
// for a TCP connection's data and for a datagram, the task reads after it, and one notice serves every later packet.  "info" lines are
// measurements; VIOLATION lines are contract violations.  Ends with "RASPRB2 done bad=N".
#include <stdio.h>
#include <rsx/net.h>
#include <rsx/exec.h>
#include <rsx/reactor.h>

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

struct Seen { int n; void on() { n++; } };

// run the reactor until SEEN reaches WANT or SECONDS pass (a mark on TMO)
template <Size N> static bool pump(Reactor<N> &rc, Seen &seen, int want, EventFlagRef tmo, short seconds)
{
    exec::clearEf(tmo.efn());
    exec::mark(tmo.efn(), (short)(seconds * exec::ticksPerSecond()));
    while (seen.n < want) {
        if (exec::readEf(tmo.efn()) == exec::IS_SET) return false;
        rc.runOnce(true);
    }
    exec::cancelMark(tmo.efn());
    return true;
}

int main()
{
    LunPool luns(5, 6);
    EventFlagPool flags(5, 12);
    Result<LunLease> l0 = luns.reserve(), l1 = luns.reserve(), l2 = luns.reserve(), l3 = luns.reserve(), l4 = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve(), c4 = flags.reserve(),
                           c5 = flags.reserve(), c6 = flags.reserve(), c7 = flags.reserve(), c8 = flags.reserve();
    check("resources", l0.ok() && l1.ok() && l2.ok() && l3.ok() && l4.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok() && c4.ok()
                       && c5.ok() && c6.ok() && c7.ok() && c8.ok());
    if (bad) { printf("RASPRB2 done bad=%d\n", bad); return 1; }
    check("assign listener", l0.value().assign("TC", 0).ok());
    check("assign client", l1.value().assign("TC", 0).ok());
    check("assign accepted", l2.value().assign("TC", 0).ok());
    check("assign UD a", l3.value().assign("UD", 0).ok());
    check("assign UD b", l4.value().assign("UD", 0).ok());
    if (bad) { printf("RASPRB2 done bad=%d\n", bad); return 1; }

    // ---- TCP: the notice on the accepted socket
    TcpServerEndpoint lis(l0.value().ref(), c0.value().ref());
    check("listener open", lis.open(0, 2).ok());
    TcpEndpoint cl(l1.value().ref(), c1.value().ref());
    check("client create", cl.create().ok());
    QioRequest<6> con(cl.lun(), c2.value().ref(), c3.value().ref());
    Endpoint to(NET_A0, NET_A1, NET_A2, NET_A3, lis.port());
    for (int i = 0; i < 6; i++) con.buffer()[i] = to.b[i];
    check("connect submitted", con.submitWords(fn::CON, opt::RXP | opt::TXP | opt::KAF | opt::ACK, 15, 0).ok());
    static char lrStore[sizeof(QioRequest<6>)] __attribute__((aligned(2)));
    QioRequest<6> &lr = *new (detail::Here(), lrStore) QioRequest<6>(lis.socket().lun(), c4.value().ref(), c5.value().ref());
    check("listener read submitted", lr.submit(fn::RLB, 6).ok());
    check("the request reaches the listener", waitFor(lr, c4.value().efn(), c5.value().efn(), 10));
    lr.reap();
    TcpEndpoint srv(l2.value().ref(), c6.value().ref());
    Endpoint peer;
    check("accept", lis.accept(srv, &peer, opt::TXP | opt::KAF | opt::RXP, 30, 60).ok() && srv.isOpen());
    check("connect completes", con.wait().ok());
    con.reap();
    if (bad) { printf("RASPRB2 done bad=%d\n", bad); return 1; }

    DataNotice tcn(srv.lun(), c7.value().ref(), c8.value().ref());
    Reactor<2> rc;
    Seen tseen = {};
    check("reactor add", rc.add(c8.value().ref(), Reactor<2>::Callback::method<&Seen::on>(&tseen)).ok());
    exec::clearEf(c8.value().efn());
    Status s = tcn.arm();
    info("DataNotice arm on the TCP socket", s);
    check("arm", s.ok() && tcn.armed());
    check("nothing yet", tcn.calls() == 0 && !tcn.take());

    Size n = 0;
    check("client writes 5 bytes", cl.write("hello", 5, true, &n).ok() && n == 5);
    check("the reactor serves the notification", pump(rc, tseen, 1, c5.value().ref(), 10));
    printf("info TCP notifications %u\n", tcn.calls());
    check("one notification for one write", tcn.calls() >= 1);
    char buf[64];
    Received r;
    s = srv.read(buf, sizeof buf, r);
    info("read after the notification", s);
    check("the read returns the data", s.ok() && r.count == 5 && buf[0] == 'h');
    unsigned callsAfterFirst = tcn.calls();
    check("client writes 3 bytes", cl.write("abc", 3, true, &n).ok());
    check("a second notification without re-arming", pump(rc, tseen, 2, c5.value().ref(), 10));
    printf("info TCP notifications %u (was %u)\n", tcn.calls(), callsAfterFirst);
    check("the count grew", tcn.calls() > callsAfterFirst);
    s = srv.read(buf, sizeof buf, r);
    check("the second read returns the data", s.ok() && r.count == 3);
    tcn.disarm();

    // ---- UDP: the same on a datagram endpoint
    UdpEndpoint a(l3.value().ref(), c0.value().ref()), b(l4.value().ref(), c1.value().ref());
    check("UD a create", a.create(0).ok() && a.port() != 0);
    check("UD b create", b.create(0).ok());
    Endpoint toA(NET_A0, NET_A1, NET_A2, NET_A3, a.port());
    DataNotice un(a.lun(), c2.value().ref(), c3.value().ref());
    Seen useen = {};
    Reactor<2> rc2;
    check("reactor add (UD)", rc2.add(c3.value().ref(), Reactor<2>::Callback::method<&Seen::on>(&useen)).ok());
    exec::clearEf(c3.value().efn());
    check("DataNotice arm on the UD endpoint", un.arm().ok());
    Size sent = 0;
    check("b sends", b.send("ping", 4, &toA, 0, &sent).ok());
    check("the reactor serves the datagram notification", pump(rc2, useen, 1, c5.value().ref(), 10));
    Datagram d;
    unsigned char ub[32];
    s = a.receive(ub, sizeof ub, d, 0, 2);
    check("the datagram is there", s.ok() && d.count == 4 && ub[0] == 'p');
    un.disarm();

    info("close b", b.close());
    info("close a", a.close());
    info("close client", cl.close());
    info("close server socket", srv.close());
    info("close listener", lis.close());
    printf("RASPRB2 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
