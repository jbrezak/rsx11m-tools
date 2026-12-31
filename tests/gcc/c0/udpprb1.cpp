// UDPPRB1: rsx::net::UdpEndpoint on the real UD: driver, one task against its own address.  Settles what the manual leaves open (the function
// codes of IO.XMT and IO.RCV, the status of a poll and of a timeout, what IO.KIL and IO.CAN do to a pending receive).  "info" lines are
// measurements; FAIL lines are contract violations.  Ends with "UDPPRB1 done bad=N".
#include <stdio.h>
#include <rsx/net.h>
#include <rsx/exec.h>

using namespace rsx;
using namespace rsx::net;

#ifndef NET_A0
#define NET_A0 127
#define NET_A1 0
#define NET_A2 0
#define NET_A3 1
#endif

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }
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

int main()
{
    LunPool luns(5, 5);
    EventFlagPool flags(5, 8);
    Result<LunLease> la = luns.reserve(), lb = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve(), c4 = flags.reserve();
    check("resources", la.ok() && lb.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok() && c4.ok());
    if (bad) { printf("UDPPRB1 done bad=%d\n", bad); return 1; }
    check("assign LUN a", la.value().assign("UD", 0).ok());
    check("assign LUN b", lb.value().assign("UD", 0).ok());
    if (bad) { printf("UDPPRB1 done bad=%d\n", bad); return 1; }

    UdpEndpoint a(la.value().ref(), c0.value().ref()), b(lb.value().ref(), c1.value().ref());
    Status s = a.create(0);
    info("a create (port 0)", s);
    check("a create", s.ok() && a.port() != 0);
    s = b.create(0);
    info("b create (port 0)", s);
    check("b create", s.ok() && b.port() != 0 && b.port() != a.port());
    printf("info ports a %u b %u\n", (unsigned)a.port(), (unsigned)b.port());
    if (bad) { printf("UDPPRB1 done bad=%d\n", bad); return 1; }

    unsigned char buf[64];
    Datagram d;
    Endpoint toA(NET_A0, NET_A1, NET_A2, NET_A3, a.port()), from;
    s = a.poll(buf, sizeof buf, d);
    info("poll of an empty endpoint", s);
    check("a poll with nothing queued is empty, not an error", s.ok() && d.empty);

    Size sent = 0;
    s = b.send("hello", 5, &toA, 0, &sent);
    info("send to a (IO.XMT)", s);
    check("send", s.ok() && sent == 5);
    s = a.receive(buf, sizeof buf, d, &from, 5);
    info("receive (IO.RCV, timeout 5)", s);
    printf("info got %u bytes from %d.%d.%d.%d port %u; broadcast %d noReply %d\n", (unsigned)d.count, from.octet(0), from.octet(1), from.octet(2), from.octet(3), (unsigned)from.port(), (int)d.broadcast, (int)d.noReply);
    check("receive", s.ok() && !d.empty && d.count == 5 && buf[0] == 'h' && buf[4] == 'o');
    check("the source is b's port", from.port() == b.port());
    check("not a broadcast", !d.broadcast && !d.noReply);

    // a connected endpoint sends without a destination
    s = b.connect(toA);
    info("b connect to a (IO.CON on a created endpoint)", s);
    check("connect", s.ok());
    s = b.send("again", 5, 0, 0, &sent);
    info("send to the connected peer", s);
    check("send without a destination", s.ok() && sent == 5);
    s = a.receive(buf, sizeof buf, d, 0, 5);
    check("receive it", s.ok() && d.count == 5 && buf[0] == 'a');

    // one packet per read: the excess is lost
    static const char twenty[] = "0123456789ABCDEFGHIJ";
    check("send 20 bytes", b.send(twenty, 20).ok());
    unsigned char small[8];
    s = a.receive(small, 8, d, 0, 5);
    info("receive of 20 bytes into 8", s);
    printf("info count %u\n", (unsigned)d.count);
    check("a short buffer gets the head of the packet", s.ok() && d.count > 0 && d.count <= 8 && small[0] == '0');
    check("and says so (IS.TNC)", d.truncated);
    s = a.poll(buf, sizeof buf, d);
    check("and the excess is not delivered later", s.ok() && d.empty);

    // a receive that nothing answers
    s = a.receive(buf, sizeof buf, d, 0, 1);
    info("receive with nothing coming (timeout 1 s)", s);
    check("a timed-out receive is an error status, not a hang", !s.ok());

    // cancelling a pending receive: IO.KIL against IO.CAN
    {
        static char kStore[sizeof(QioRequest<16>)] __attribute__((aligned(2)));
        QioRequest<16> &k = *new (detail::Here(), kStore) QioRequest<16>(a.lun(), c2.value().ref(), c3.value().ref());
        s = k.submit(fn::RCV, 16, 0, 60);
        info("pending receive submitted (60 s)", s);
        check("receive submitted", s.ok() && k.state() == QioRequest<16>::Pending);
        s = k.cancel();
        info("IO.KIL accepted", s);
        bool ended = waitFor(k, c2.value().efn(), c4.value().efn(), 3);
        printf("info IO.KIL on a pending UD: receive %s\n", ended ? "ENDED" : "still pending after 3 s");
        check("IO.KIL does end a receive pending on UD: (it does not on TC:)", ended);
        if (!ended) {
            Status cs = a.cancelPending();
            info("IO.CAN", cs);
            check("IO.CAN ends the receive that IO.KIL did not", cs.ok() && waitFor(k, c2.value().efn(), c4.value().efn(), 3));
        }
        info("the receive's own status", k.reap());
    }
    {
        TcpRequest<16> r(a.lun(), c2.value().ref(), c3.value().ref());
        check("receive submitted (TcpRequest)", r.submit(fn::RCV, 16, 0, 60).ok());
        s = r.cancel();
        info("TcpRequest cancel (IO.CAN)", s);
        check("cancel accepted", s.ok());
        check("a TcpRequest receive ends at the cancel", waitFor(r, c2.value().efn(), c4.value().efn(), 3));
        info("its status", r.reap());
    }

    // 127.0.0.1: the retry of the loopback question (the TCP connect to it answers -96)
    Endpoint lo(127, 0, 0, 1, a.port());
    s = b.send("loop", 4, &lo);
    info("send to 127.0.0.1", s);
    Status r = a.receive(buf, sizeof buf, d, 0, 2);
    info("receive of it", r);
    printf("info loopback 127.0.0.1: send %s, receive %s\n", s.ok() ? "accepted" : "refused", r.ok() && !d.empty ? "delivered" : "nothing");

    info("close b", b.close());
    info("close a", a.close());
    printf("UDPPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
