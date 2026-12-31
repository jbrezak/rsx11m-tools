// UDPPRB2: rsx::net::UdpRequest<N> on the real UD: driver.  An asynchronous receive that carries the sender in the request (P3 = a member
// buffer, so it is still there when the request finishes), an asynchronous send, the poll form (timeout -1), a short buffer, a receive that
// times out, and the destructor of a request that is still pending.  "info" lines are measurements; "bad" lines are contract violations.
// Ends with "UDPPRB2 done bad=N".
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

int main()
{
    LunPool luns(5, 5);
    EventFlagPool flags(5, 8);
    Result<LunLease> la = luns.reserve(), lb = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve(), c4 = flags.reserve();
    check("resources", la.ok() && lb.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok() && c4.ok());
    if (bad) { printf("UDPPRB2 done bad=%d\n", bad); return 1; }
    check("assign LUN a", la.value().assign("UD", 0).ok());
    check("assign LUN b", lb.value().assign("UD", 0).ok());
    if (bad) { printf("UDPPRB2 done bad=%d\n", bad); return 1; }

    UdpEndpoint a(la.value().ref(), c0.value().ref()), b(lb.value().ref(), c1.value().ref());
    check("a create", a.create(0).ok() && a.port() != 0);
    check("b create", b.create(0).ok() && b.port() != 0 && b.port() != a.port());
    if (bad) { printf("UDPPRB2 done bad=%d\n", bad); return 1; }
    Endpoint toA(NET_A0, NET_A1, NET_A2, NET_A3, a.port());

    static char rStore[sizeof(UdpRequest<64>)] __attribute__((aligned(2)));
    UdpRequest<64> &rx = *new (detail::Here(), rStore) UdpRequest<64>(a.lun(), c2.value().ref(), c3.value().ref());
    Datagram d;

    // 1. a receive started first, the packet sent afterwards
    Status s = rx.receive(64, 10);
    info("receive started (10 s)", s);
    check("receive pending", s.ok() && rx.state() == UdpRequest<64>::Pending);
    check("nothing yet", rx.poll().pending());
    Size sent = 0;
    check("send from b", b.send("hello", 5, &toA, 0, &sent).ok() && sent == 5);
    check("the receive finishes", waitFor(rx, c2.value().efn(), c4.value().efn(), 5));
    s = rx.take(d);
    info("take", s);
    printf("info got %u bytes from %d.%d.%d.%d port %u (b is %u)\n", (unsigned)d.count, rx.source().octet(0), rx.source().octet(1),
           rx.source().octet(2), rx.source().octet(3), (unsigned)rx.source().port(), (unsigned)b.port());
    check("count and data", s.ok() && !d.empty && d.count == 5 && rx.buffer()[0] == 'h' && rx.buffer()[4] == 'o');
    check("source() is b's port", rx.source().port() == b.port());
    check("the request is idle again", rx.state() == UdpRequest<64>::Idle);

    // 2. an asynchronous send through a request on b, received synchronously by a
    static char tStore[sizeof(UdpRequest<64>)] __attribute__((aligned(2)));
    UdpRequest<64> &tx = *new (detail::Here(), tStore) UdpRequest<64>(b.lun(), c3.value().ref(), c4.value().ref());
    unsigned char buf[64];
    s = tx.send("async", 5, &toA);
    info("send submitted", s);
    check("send submitted", s.ok());
    check("the send finishes", waitFor(tx, c3.value().efn(), c4.value().efn(), 5));
    info("send status", tx.reap());
    s = a.receive(buf, sizeof buf, d, 0, 5);
    check("a gets it", s.ok() && d.count == 5 && buf[0] == 'a');

    // 3. the poll form: finishes at once, empty when nothing is queued
    s = rx.receive(64, -1);
    info("receive (poll form)", s);
    s = waitFor(rx, c2.value().efn(), c4.value().efn(), 3) ? rx.take(d) : Status(Status::Lib, 99);
    info("take of the poll", s);
    check("poll with nothing queued is empty, not an error", s.ok() && d.empty);

    // 4. a short buffer: the head of the packet, flagged
    check("send 20 bytes", b.send("0123456789ABCDEFGHIJ", 20, &toA).ok());
    s = rx.receive(8, 5);
    check("short receive submitted", s.ok());
    check("it finishes", waitFor(rx, c2.value().efn(), c4.value().efn(), 5));
    s = rx.take(d);
    printf("info count %u truncated %d\n", (unsigned)d.count, (int)d.truncated);
    check("the head of the packet", s.ok() && d.count > 0 && d.count <= 8 && rx.buffer()[0] == '0');
    check("truncated is flagged", d.truncated);

    // 5. a receive that nothing answers
    s = rx.receive(64, 1);
    check("timeout receive submitted", s.ok());
    check("it finishes by itself", waitFor(rx, c2.value().efn(), c4.value().efn(), 5));
    s = rx.take(d);
    info("take after the timeout", s);
    check("a timed-out receive is an error status", !s.ok());

    // 6. the destructor of a request that is still pending cancels it (IO.CAN) and waits
    {
        static char kStore[sizeof(UdpRequest<16>)] __attribute__((aligned(2)));
        UdpRequest<16> *k = new (detail::Here(), kStore) UdpRequest<16>(a.lun(), c2.value().ref(), c3.value().ref());
        check("a long receive pending", k->receive(16, 60).ok() && k->state() == UdpRequest<16>::Pending);
        k->~UdpRequest<16>();
        check("the destructor returned (cancelled and drained)", true);
        // the LUN and flag are usable again
        Status r = a.receive(buf, sizeof buf, d, 0, 1);
        info("a receive after it", r);
        check("a is usable afterwards (times out, does not hang)", !r.ok());
    }
    info("close b", b.close());
    info("close a", a.close());
    printf("UDPPRB2 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
