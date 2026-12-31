// NETPRB1: rsx::net on the real TC: driver, one task against its own loopback (a listener, a client that connects to it, an
// accepted endpoint on a LUN of its own).  "info" lines record what the driver does where the manual leaves it open (endpoint byte
// order, status of a remote close, what a cancel does to a pending read); FAIL lines are contract violations.  Ends with
// "NETPRB1 done bad=N".
#include <stdio.h>
#include <rsx/net.h>
#include <rsx/exec.h>

using namespace rsx;
using namespace rsx::net;

// The address the target reaches itself at.  127.0.0.1 works on the test system now (it answered -96 on the first run); build.sh can still
// take another from the environment (NETPRB_ADDR=a.b.c.d); such an address is not kept in the repository.
#ifndef NET_A0
#define NET_A0 127
#define NET_A1 0
#define NET_A2 0
#define NET_A3 1
#endif

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }
static void info(const char *what, const Status &s) { printf("info %s: domain %d raw %d\n", what, (int)s.domain(), (int)s.raw()); }

// Wait for REQ (completion flag EFN) at most SECONDS: a MARK on TMO sets a second flag.  False when it timed out.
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
    Result<LunLease> l0 = luns.reserve(), l1 = luns.reserve(), l2 = luns.reserve(), l3 = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve(), c4 = flags.reserve(), c5 = flags.reserve();
    check("resources", l0.ok() && l1.ok() && l2.ok() && l3.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok() && c4.ok() && c5.ok());
    if (bad) { printf("NETPRB1 done bad=%d\n", bad); return 1; }
    check("assign listener LUN", l0.value().assign("TC", 0).ok());
    check("assign client LUN", l1.value().assign("TC", 0).ok());
    check("assign accepted LUN", l2.value().assign("TC", 0).ok());
    check("assign spare LUN", l3.value().assign("TC", 0).ok());
    if (bad) { printf("NETPRB1 done bad=%d\n", bad); return 1; }

    TcpServerEndpoint lis(l0.value().ref(), c0.value().ref());
    Status s = lis.open(0, 2);
    info("listener open (port 0, queue 2)", s);
    check("listener open", s.ok());
    printf("info listener port %u\n", (unsigned)lis.port());
    if (!s.ok()) { printf("NETPRB1 done bad=%d\n", bad); return 1; }

    TcpEndpoint cl(l1.value().ref(), c1.value().ref());
    check("client create", cl.create().ok());
    printf("info client local port %u\n", (unsigned)cl.port());

    // the connect has to be in flight while the listener is read: an asynchronous IO.CON
    QioRequest<6> con(cl.lun(), c2.value().ref(), c3.value().ref());
    Endpoint to(NET_A0, NET_A1, NET_A2, NET_A3, lis.port());
    for (int i = 0; i < 6; i++) con.buffer()[i] = to.b[i];
    // the flags ssh itself connects with: binary (no text, CR or NVT processing), push on transmit, keepalive, immediate ACK
    const short SSH_CLIENT = opt::RXP | opt::TXP | opt::KAF | opt::ACK;
    s = con.submitWords(fn::CON, SSH_CLIENT, 15, 0);
    info("connect submitted", s);
    check("connect submitted", s.ok());

    // the listener's read, asynchronous and bounded: it returns the remote endpoint of the first queued request
    Result<EventFlagLease> c6 = flags.reserve(), c7 = flags.reserve();
    check("flags for the bounded wait", c6.ok() && c7.ok());
    if (bad) { printf("NETPRB1 done bad=%d\n", bad); return 1; }
    // kept in static storage and never destroyed: if the read stays pending, a destructor would wait for it forever
    static char lrStore[sizeof(QioRequest<6>)] __attribute__((aligned(2)));
    QioRequest<6> &lr = *new (detail::Here(), lrStore) QioRequest<6>(lis.socket().lun(), c6.value().ref(), c7.value().ref());
    s = lr.submit(fn::RLB, 6);
    info("listener read submitted", s);
    check("listener read submitted", s.ok());
    bool seen = waitFor(lr, c6.value().efn(), c7.value().efn(), 10);
    printf("info listener read %s; connect %s\n", seen ? "completed" : "TIMED OUT", con.poll().pending() ? "pending" : "completed");
    if (!seen) {
        info("connect status at the timeout", con.poll());
        check("a connect reaches the listener", false);
        printf("NETPRB1 done bad=%d\n", bad);
        info("close of the listener with the read pending", lis.close());
        info("the read afterwards", lr.poll());
        return 1;
    }
    Endpoint from;
    s = lr.reap();
    for (int i = 0; i < 6; i++) from.b[i] = lr.buffer()[i];
    info("listener read (who is asking)", s);
    printf("info request from %d.%d.%d.%d port %u\n", from.octet(0), from.octet(1), from.octet(2), from.octet(3), (unsigned)from.port());
    check("listener sees the request", s.ok());
    check("the request is from the client's port (the port word, low byte first)", from.port() == cl.port());

    TcpEndpoint srv(l2.value().ref(), c4.value().ref());
    Endpoint peer;
    // sshd accepts in text mode (the identification lines), NVT, CR handling, no buffering, push on transmit, keepalive
    const short SSHD_ACCEPT = opt::TXT | opt::CR | opt::TXP | opt::NVT | opt::KAF | opt::BUF;
    s = lis.accept(srv, &peer, SSHD_ACCEPT, 30, 60);
    info("accept on its own LUN", s);
    check("accept", s.ok() && srv.isOpen());
    s = con.wait();
    info("connect completed", s);
    check("connect completes", s.ok());
    con.reap();

    // text phase, as ssh and sshd start: an identification line each way (written unformatted, read as a line)
    Size n = 0;
    static const char idc[] = "SSH-2.0-probe\r\n";
    check("client writes its identification line", cl.write(idc, 15, true, &n).ok() && n == 15);
    static char buf[1100];
    Received r;
    s = srv.read(buf, sizeof buf, r);
    info("server reads the line (text mode)", s);
    printf("info terminator %d; line: count %u first %d last %d %d\n", (int)r.flags, (unsigned)r.count, r.count ? buf[0] : -1, r.count ? buf[r.count - 1] : -1, r.count > 1 ? buf[r.count - 2] : -1);
    check("the text read ends at the line terminator (reported in the high byte)", r.flags == 13);
    check("server gets the identification line", s.ok() && r.count == 13 && buf[0] == 'S' && buf[1] == 'S' && buf[2] == 'H');
    static const char ids[] = "SSH-2.0-srv\r\n";
    check("server writes its identification line", srv.write(ids, 13, true, &n).ok() && n == 13);
    s = cl.read(buf, sizeof buf, r);
    info("client reads the line (binary RXP)", s);
    printf("info client got %u bytes, status %d\n", (unsigned)r.count, (int)s.raw());
    check("client gets the identification line (13 bytes, the CR LF is data in binary mode)", s.ok() && r.count == 13 && buf[0] == 'S' && buf[12] == '\n');
    check("a short read with partial receive says so in the high byte", r.flags == 1);

    // both ends switch to binary the way ssh and sshd do after the identification: high throughput latency mode, no buffering,
    // partial receive, keepalive 60
    const short SSH_BINARY = opt::HTR | opt::NDY | opt::KAF | opt::BUF | opt::RXP;
    short old = -1, now = -1;
    s = srv.setOptions(SSH_BINARY, 60, &old);
    info("server OPS to binary", s);
    printf("info options before %d\n", (int)old);
    check("server to binary", s.ok());
    check("client to binary", cl.setOptions(SSH_BINARY, 60).ok());
    check("OPG shows the binary options", srv.options(now).ok() && now == SSH_BINARY);
    printf("info options now %d (asked %d)\n", (int)now, (int)SSH_BINARY);

    // every byte value, both ways, in pieces of any size: nothing may be changed, dropped or added (CR, LF, NUL, 255 included)
    static unsigned char pat[1024], got[1100];
    for (int i = 0; i < 1024; i++) pat[i] = (unsigned char)((i * 7 + (i >> 8)) & 0xff);
    for (int i = 0; i < 256; i++) pat[i] = (unsigned char)i;
    pat[300] = '\r'; pat[301] = 0; pat[302] = '\r'; pat[303] = '\n'; pat[304] = 255; pat[305] = 255; pat[306] = 241;
    Size total = 0;
    int reads = 0, shorts = 0;
    check("client writes 1024 binary bytes", cl.write(pat, 1024, true, &n).ok() && n == 1024);
    while (total < 1024 && reads < 50) {
        s = srv.read(got + total, (Size)(1100 - total), r);
        reads++;
        if (!s.ok()) break;
        if (s.raw() & 0xff00) shorts++;
        total = (Size)(total + r.count);
    }
    printf("info server read %u bytes in %d reads (%d with the partial-receive flag)\n", (unsigned)total, reads, shorts);
    bool same = total == 1024;
    for (int i = 0; same && i < 1024; i++) same = got[i] == pat[i];
    check("the server received the bytes unchanged", same);
    check("server writes 1024 binary bytes back", srv.write(got, 1024, true, &n).ok() && n == 1024);
    total = 0; reads = 0;
    while (total < 1024 && reads < 50) {
        s = cl.read(got + total, (Size)(1100 - total), r);
        reads++;
        if (!s.ok()) break;
        total = (Size)(total + r.count);
    }
    printf("info client read %u bytes in %d reads\n", (unsigned)total, reads);
    same = total == 1024;
    for (int i = 0; same && i < 1024; i++) same = got[i] == pat[i];
    check("the client received the bytes unchanged", same);

    unsigned char gco[64];
    for (int i = 0; i < 64; i++) gco[i] = 0xee;
    s = srv.connectionInfo(gco);
    info("GCO on the accepted endpoint (64 bytes)", s);
    printf("info GCO bytes:");
    for (int i = 0; i < 32; i++) printf(" %d", gco[i]);
    printf("\n");


    // IO.KIL on a read that is pending on a connected endpoint, then IO.CLN on one (bounded waits: neither is known to end it)
    static char kStore[sizeof(QioRequest<8>)] __attribute__((aligned(2)));
    QioRequest<8> &kr = *new (detail::Here(), kStore) QioRequest<8>(srv.lun(), c6.value().ref(), c7.value().ref());
    s = kr.submit(fn::RLB, 8);
    info("read pending on the accepted endpoint", s);
    if (s.ok()) {
        info("IO.KIL", kr.cancel());
        bool ended = waitFor(kr, c6.value().efn(), c7.value().efn(), 5);
        printf("info a read killed with IO.KIL %s\n", ended ? "ended" : "is STILL PENDING");
        info("its status", kr.poll());
        if (!ended) {
            // the destructor of srv closes it; nothing may be waiting on kr then
            printf("info IO.KIL does not end a pending TC: read\n");
            info("IO.CAN", srv.cancelPending());
            ended = waitFor(kr, c6.value().efn(), c7.value().efn(), 5);
            printf("info a read killed with IO.CAN %s\n", ended ? "ended" : "is STILL PENDING");
            info("its status", kr.poll());
            check("IO.CAN ends a pending read", ended);
        }
    }

    // the remote closes: what the next read says
    s = cl.close();
    info("client close", s);
    check("client close", s.ok());
    s = srv.read(buf, 8, r);
    info("server read after the remote close", s);
    printf("info count %u eof %d flags %d\n", (unsigned)r.count, (int)r.eof, (int)r.flags);
    check("the close is seen as EOF", s.ok() && r.eof && r.count == 0);

    // cancel: a read nothing will answer, killed with IO.KIL
    TcpEndpoint spare(l3.value().ref(), c5.value().ref());
    check("spare create", spare.create().ok());
    QioRequest<8> rd(spare.lun(), c2.value().ref(), c3.value().ref());
    s = rd.submit(fn::RLB, 8);
    info("read on an unconnected endpoint submitted", s);
    if (s.ok()) {
        Status c = rd.cancel();
        info("cancel", c);
        Status w = rd.wait();
        info("read after cancel", w);
        rd.reap();
    }
    spare.close();

    check("accepted close", srv.close().ok());
    check("listener close", lis.close().ok());
    printf("NETPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
