// C4: rsx::net (TcpEndpoint, TcpServerEndpoint, Endpoint) against the fake executive's TC: model.  Host and PDP-11 (simh).
#include "support.h"
#include "fake_exec.h"
#include <rsx/net.h>
#include <rsx/resolver.h>

using namespace rsx;
using namespace rsx::net;

static const short LUN = 7, LUN2 = 8;

struct Rig {
    LunPool luns;
    EventFlagPool flags;
    Result<LunLease> l, l2;
    Result<EventFlagLease> c, c2;
    Rig() : luns(LUN, 2), flags(5, 4), l(luns.reserve()), l2(luns.reserve()), c(flags.reserve()), c2(flags.reserve()) {}
    bool ok() const { return l.ok() && l2.ok() && c.ok() && c2.ok(); }
};

static int t_endpoint()
{
    Endpoint e(10, 0, 1, 77, 0x1234);
    if (e.b[0] != 10 || e.b[3] != 77 || e.b[4] != 0x34 || e.b[5] != 0x12) return 1;     // the port word low byte first, whatever the machine
    if (e.port() != 0x1234 || e.octet(2) != 1) return 2;
    if (!(e == Endpoint(10, 0, 1, 77, 0x1234)) || e == Endpoint(10, 0, 1, 77, 0x1235)) return 3;
    Endpoint z;
    if (!z.any() || z.port() != 0) return 4;
    Endpoint hi(255, 254, 253, 252, 65535);
    if (hi.port() != 65535 || hi.b[5] != 0xff) return 5;
    return 0;
}

static int t_connect_and_talk()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 10;
    fake::netPort = 4321;
    TcpEndpoint s(r.l.value().ref(), r.c.value().ref());
    Endpoint to(192, 168, 1, 10, 8080);
    if (s.connect(to).ok()) return 11;                                  // not created yet
    if (!s.create().ok() || !s.isOpen() || s.port() != 4321) return 12;
    if (s.create().ok()) return 13;                                     // one endpoint per socket
    if (fake::netFn[0] != fn::CEP || fake::netLun[0] != LUN || fake::netP(0, 0) != 0) return 14;
    fake::netPort = 5000;
    if (!s.connect(to, opt::NVT | opt::KAF, 30, 600).ok()) return 15;
    if (fake::netFn[1] != fn::CON || fake::netP(1, 1) != (opt::NVT | opt::KAF) || fake::netP(1, 2) != 30 || fake::netP(1, 3) != 600) return 16;
    if (s.port() != 5000) return 17;
    const char msg[] = "hello";
    Size wrote = 0;
    if (!s.write(msg, 5, true, &wrote).ok() || wrote != 5 || fake::netWriteLen != 5 || fake::netWrite[0] != 'h' || fake::netWrite[4] != 'o') return 18;
    if (fake::netFn[2] != fn::WAL || fake::netP(2, 2) != (short)0100000) return 19;     // push in VFC bit 15
    fake::netRead[0] = 'o'; fake::netRead[1] = 'k'; fake::netReadLen = 2;
    unsigned char in[8];
    Received got;
    if (!s.read(in, 8, got).ok() || got.count != 2 || got.eof || got.flags != 0 || in[0] != 'o' || in[1] != 'k') return 20;
    fake::netRead[0] = 'z'; fake::netReadLen = 1; fake::netReadStatus = 0401;          // the last bytes and the remote close
    if (!s.read(in, 8, got).ok() || got.count != 1 || got.eof || got.flags != 1) return 21;
    unsigned char info[32];
    if (!s.connectionInfo(info).ok() || fake::netFn[fake::netCalls - 1] != fn::GCO) return 22;
    fake::netReadLen = 0; fake::netReadStatus = (short)0xf6;           // IE.EOF with no data: a close is a success with EOF
    fake::cfg.completeOnSubmit = true; fake::cfg.doneStatus = (short)0xf6; fake::cfg.doneCount = 0;
    if (!s.read(in, 8, got).ok() || got.count != 0 || !got.eof) return 26;
    fake::cfg.completeOnSubmit = false;
    if (!s.close().ok() || s.isOpen() || fake::closes != 1) return 23;
    if (!s.close().ok() || fake::closes != 1) return 24;                // closed once
    if (s.write(msg, 5).ok()) return 25;
    return 0;
}

static int t_failures()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 30;
    TcpEndpoint s(r.l.value().ref(), r.c.value().ref());
    fake::cfg.failFn = fn::CEP; fake::cfg.failStatus = (short)0xf0 /* IE.ABO-ish negative */;
    if (s.create().ok() || s.isOpen()) return 31;                       // a failed create leaves it closed
    fake::cfg.failFn = 0;
    if (!s.create().ok()) return 32;
    fake::cfg.failFn = fn::CON; fake::cfg.failStatus = (short)0xfb;
    Status st = s.connect(Endpoint(1, 2, 3, 4, 5));
    if (st.ok() || !s.isOpen()) return 33;                              // still open: the caller closes or retries
    fake::cfg.failFn = fn::CLN; fake::cfg.failStatus = (short)0xfb;
    if (s.close().ok() || !s.isOpen()) return 34;                       // a failed close can be tried again
    fake::cfg.failFn = 0;
    if (!s.close().ok() || s.isOpen()) return 35;
    fake::cfg.rejectDsw = -1;                                           // the executive refuses the QIO itself
    Status d = s.create();
    if (d.ok() || d.domain() != Status::Dsw) return 36;
    return 0;
}

static int t_destructor_and_move()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 40;
    {
        TcpEndpoint a(r.l.value().ref(), r.c.value().ref());
        fake::netPort = 80;
        if (!a.create(80).ok()) return 41;
        if (fake::netP(0, 0) != 80) return 42;
        TcpEndpoint b(move(a));
        if (a.isOpen() || !b.isOpen()) return 43;
        if (fake::closes != 0) return 44;
        TcpEndpoint c2(r.l2.value().ref(), r.c.value().ref());
        fake::netPort = 0;
        if (!c2.create().ok()) return 45;
        c2 = move(b);                                                   // the endpoint c2 owned is closed, b's is taken over
        if (fake::closes != 1 || !c2.isOpen() || c2.port() != 80) return 46;
    }
    if (fake::closes != 2) return 47;                                   // the destructor closes the one that is left
    return 0;
}

static int t_listener()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 50;
    TcpServerEndpoint lis(r.l.value().ref(), r.c.value().ref());
    fake::netPort = 2323;
    if (!lis.open(2323, 4).ok() || !lis.isOpen()) return 51;
    if (fake::netFn[0] != fn::CEP || fake::netFn[1] != fn::LSN || fake::netP(0, 0) != 2323 || fake::netP(1, 1) != 4) return 52;
    Endpoint from;
    unsigned char req[6] = {10, 1, 2, 3, 0x39, 0x30};
    for (int i = 0; i < 6; i++) fake::netRead[i] = req[i];
    fake::netReadLen = 6;
    if (!lis.nextRequest(from).ok() || from != Endpoint(10, 1, 2, 3, 12345)) return 53;
    TcpEndpoint conn(r.l2.value().ref(), r.c2.value().ref());
    Endpoint peer;
    if (!lis.accept(conn, &peer, opt::TXT, 15).ok() || !conn.isOpen()) return 54;
    int n = fake::netCalls;
    if (fake::netFn[n - 2] != fn::SCR || fake::netLun[n - 2] != LUN2 || fake::netFn[n - 1] != fn::ACC || fake::netLun[n - 1] != LUN2) return 55;
    if (fake::netP(n - 1, 1) != opt::TXT || fake::netP(n - 1, 2) != 15) return 56;
    if (!lis.reject().ok() || fake::netFn[fake::netCalls - 1] != fn::REJ || fake::netLun[fake::netCalls - 1] != LUN) return 57;
    if (!lis.isOpen()) return 58;                                       // the listener stays open
    fake::cfg.failFn = fn::ACC; fake::cfg.failStatus = (short)0xfb;     // an accept that fails gives the LUN back
    TcpEndpoint bad(r.l2.value().ref(), r.c2.value().ref());
    if (bad.isOpen()) return 59;
    conn.close();
    int closes = fake::closes;
    if (lis.accept(bad).ok() || bad.isOpen() || fake::closes != closes + 1) return 60;
    fake::cfg.failFn = 0;
    if (!lis.close().ok() || lis.isOpen()) return 61;
    fake::cfg.failFn = fn::LSN; fake::cfg.failStatus = (short)0xfb;     // listen fails: the half-made endpoint is closed
    closes = fake::closes;
    TcpServerEndpoint l2(r.l.value().ref(), r.c.value().ref());
    if (l2.open(99).ok() || l2.isOpen() || fake::closes != closes + 1) return 62;
    return 0;
}

static int t_options_and_async()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 70;
    TcpEndpoint s(r.l.value().ref(), r.c.value().ref());
    if (!s.create().ok()) return 71;
    fake::netPort = 0x0401;
    short old = 0, now = 0;
    if (!s.setOptions(opt::RXP | opt::TXP, 100, &old).ok() || old != 0x0401) return 72;
    if (fake::netFn[fake::netCalls - 1] != fn::OPS || fake::netP(fake::netCalls - 1, 0) != (opt::RXP | opt::TXP) || fake::netP(fake::netCalls - 1, 1) != 100) return 73;
    // OPS and OPG return the options in IOSB+2: the fake gives netPort for the functions that return a port, not these; the call shapes are what is checked here.
    if (!s.options(now).ok() || fake::netFn[fake::netCalls - 1] != fn::OPG) return 74;
    // An asynchronous connect: the endpoint in the buffer, the flags as the second word
    TcpEndpoint cn(r.l2.value().ref(), r.c.value().ref());
    if (!cn.create().ok()) return 80;
    {
        QioRequest<6> con(cn.lun(), r.c2.value().ref(), r.c.value().ref());
        Endpoint to(10, 0, 0, 9, 22);
        for (int i = 0; i < 6; i++) con.buffer()[i] = to.b[i];
        fake::cfg.completeOnSubmit = true; fake::cfg.doneStatus = 1; fake::cfg.doneCount = 0;
        if (!con.submitWords(fn::CON, opt::RXP | opt::TXP | opt::KAF | opt::ACK, 10, 60).ok()) return 81;
        fake::cfg.completeOnSubmit = false;
        int k = fake::netCalls - 1;
        if (fake::netFn[k] != fn::CON || fake::netP(k, 1) != (opt::RXP | opt::TXP | opt::KAF | opt::ACK) || fake::netP(k, 2) != 10 || fake::netP(k, 3) != 60) return 82;
        if (!con.reap().ok()) return 83;
    }
    // An asynchronous read is a QioRequest on the socket's LUN: it pends, completes with the bytes, and a close with it pending cancels it.
    TcpRequest<16> rd(s.lun(), r.c2.value().ref(), r.c.value().ref());
    if (!rd.read(16).ok() || rd.state() != QioRequest<16>::Pending) return 75;
    unsigned char data[3] = {'a', 'b', 'c'};
    fake::completeData(LUN, data, 3);
    Size n = 0;
    if (!rd.wait().ok() || !rd.reap(&n).ok() || n != 3 || rd.buffer()[2] != 'c') return 76;
    if (!rd.read(16).ok()) return 77;
    if (!s.dropInput().ok() || !s.flushOutput().ok()) return 78;
    if (!s.cancelPending().ok() || fake::netFn[fake::netCalls - 1] != fn::CAN) return 79;
    return 0;                                                           // rd cancels in its destructor, then s closes
}

// IO.KIL does not end a read pending on TC: (measured on The target); IO.CAN does.  A TcpRequest cancels with IO.CAN, a plain QioRequest with IO.KIL.
static int t_cancel_function()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 100;
    TcpEndpoint s(r.l.value().ref(), r.c.value().ref());
    if (!s.create().ok()) return 101;
    {
        TcpRequest<16> rd(s.lun(), r.c2.value().ref(), r.c.value().ref());
        if (!rd.read(16).ok() || rd.state() != QioRequest<16>::Pending) return 102;
        if (!rd.cancel().ok() || rd.state() != QioRequest<16>::Completed) return 103;           // IO.CAN finished it
        if (fake::cans != 1 || fake::kills != 0 || rd.reap().raw() != (signed char)0xf1) return 104;
        // the destructor of a request in flight cancels the same way
        if (!rd.read(16).ok()) return 105;
    }
    if (fake::cans != 2 || fake::kills != 0) return 106;
    {
        QioRequest<16> plain(s.lun(), r.c2.value().ref(), r.c.value().ref());                  // IO.KIL: accepted, nothing ends
        plain.submit(fn::RLB, 16);
        if (!plain.cancel().ok() || plain.state() != QioRequest<16>::CancelRequested || fake::kills != 1) return 107;
        fake::complete(s.lun().lun(), (short)0xf1, 0);                                          // let it end so the destructor is safe
        plain.wait();
    }
    {
        TcpRequest<16> wr(s.lun(), r.c2.value().ref(), r.c.value().ref());
        if (!wr.write("hi", 2, true).ok() || fake::netFn[fake::netCalls - 1] != fn::WAL || fake::netP(fake::netCalls - 1, 2) != (short)0100000) return 108;
        wr.reap();
    }
    return 0;
}

static int t_udp()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 110;
    UdpEndpoint u(r.l.value().ref(), r.c.value().ref());
    Datagram d;
    unsigned char buf[16];
    if (u.send("x", 1).ok() || u.receive(buf, 16, d).ok()) return 111;                           // not created
    fake::netPort = 7777;
    if (!u.create(0, true).ok() || !u.isOpen() || u.port() != 7777 || fake::netFn[0] != fn::CEP || fake::netP(0, 1) != 1) return 112;
    if (u.create().ok()) return 113;
    Endpoint peer(10, 0, 0, 2, 5000);
    unsigned char srv[6] = {10, 0, 0, 2, 0x88, 0x13};
    (void)srv;
    if (!u.connect(peer, false, 5).ok()) return 114;
    int k = fake::netCalls - 1;
    if (fake::netFn[k] != fn::CON || fake::netP(k, 1) != 0 || fake::netP(k, 2) != 5) return 115;
    Size sent = 0;
    if (!u.send("ping", 4, 0, 0, &sent).ok() || sent != 4 || fake::netWriteLen != 4 || fake::netWrite[0] != 'p') return 116;
    k = fake::netCalls - 1;
    if (fake::netFn[k] != fn::XMT || fake::netP(k, 1) != 4 || fake::netP(k, 2) != 0) return 117;   // no destination: the connected peer
    Endpoint to(192, 168, 0, 7, 9);
    if (!u.send("abc", 3, &to, 32).ok() || fake::netP(fake::netCalls - 1, 2) == 0 || fake::netP(fake::netCalls - 1, 3) != 32) return 118;
#if __SIZEOF_POINTER__ == 2
    if (!fake::netToSeen || fake::netTo[0] != 192 || fake::netTo[3] != 7 || fake::netTo[4] != 9) return 119;
#endif
    for (int i = 0; i < 3; i++) fake::netRead[i] = (unsigned char)('a' + i);
    fake::netReadLen = 3;
    fake::netReadStatus = 0x0101;                                  // success; the packet was a broadcast
    Endpoint from;
    fake::netFrom[0] = 10; fake::netFrom[1] = 9; fake::netFrom[2] = 8; fake::netFrom[3] = 7; fake::netFrom[4] = 0x34; fake::netFrom[5] = 0x12;
    if (!u.receive(buf, 16, d, &from, 3).ok() || d.count != 3 || d.empty || !d.broadcast || d.noReply || buf[2] != 'c') return 120;
    if (fake::netFn[fake::netCalls - 1] != fn::RCV || fake::netP(fake::netCalls - 1, 3) != 3) return 121;
#if __SIZEOF_POINTER__ == 2
    if (from != Endpoint(10, 9, 8, 7, 0x1234)) return 122;
#endif
    if (!u.poll(buf, 16, d).ok() || !d.empty || d.count != 0 || fake::netP(fake::netCalls - 1, 3) != -1) return 123;      // IE.NDA is no error in a poll
    fake::netReadLen = 1; fake::netRead[0] = 'z'; fake::netReadStatus = 0x0201;
    if (!u.receive(buf, 16, d).ok() || !d.noReply || d.broadcast) return 124;
    fake::netReadLen = 1; fake::netRead[0] = 'y'; fake::netReadStatus = 2;                     // IS.TNC: the packet was longer than the buffer
    if (!u.receive(buf, 1, d).ok() || !d.truncated || d.count != 1 || d.broadcast) return 129;
    if (!u.cancelPending().ok() || fake::netFn[fake::netCalls - 1] != fn::CAN) return 125;
    UdpEndpoint v(move(u));
    if (u.isOpen() || !v.isOpen()) return 126;
    if (!v.close().ok() || v.isOpen() || fake::closes != 1) return 127;
    UdpEndpoint w(r.l2.value().ref(), r.c2.value().ref());
    if (!w.connect(peer).ok() || !w.isOpen()) return 128;                                          // a connect creates the endpoint
    return 0;                                                                                      // w closes in its destructor
}

static int t_udp_request()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 150;
    UdpEndpoint u(r.l.value().ref(), r.c.value().ref());
    if (!u.create().ok()) return 151;
    UdpRequest<32> rq(u.lun(), r.c2.value().ref(), r.c.value().ref());
    Datagram d;
    // a read with nothing queued stays pending; the packet arrives later
    if (!rq.receive(32, 4).ok() || rq.state() != QioRequest<32>::Pending) return 152;
    int k = fake::netCalls - 1;
    if (fake::netFn[k] != fn::RCV || fake::netP(k, 1) != 32 || fake::netP(k, 2) == 0 || fake::netP(k, 3) != 4) return 153;   // buffer, size, source buffer, timeout
    if (rq.receive(32).ok()) return 154;                       // busy
    if (!rq.take(d).pending()) return 155;                                                         // not done yet
    unsigned char pkt[3] = { 'u', 'd', 'p' };
    fake::netFrom[0] = 10; fake::netFrom[1] = 1; fake::netFrom[2] = 2; fake::netFrom[3] = 3; fake::netFrom[4] = 0x34; fake::netFrom[5] = 0x12;
    fake::completeData(u.lun().lun(), pkt, 3);
    if (!rq.take(d).ok() || d.count != 3 || d.empty || d.broadcast || rq.buffer()[0] != 'u' || rq.state() != QioRequest<32>::Idle) return 156;
    // a poll with nothing queued is empty, not an error
    if (!rq.receive(32, -1).ok() || !rq.take(d).ok() || !d.empty || d.count != 0) return 157;
    // a send copies the data in and names the destination
    Endpoint to(192, 168, 0, 9, 53);
    if (!rq.send("ping", 4, &to, 16).ok()) return 158;
    k = fake::netCalls - 1;
    if (fake::netFn[k] != fn::XMT || fake::netP(k, 1) != 4 || fake::netP(k, 2) == 0 || fake::netP(k, 3) != 16 || fake::netWrite[0] != 'p') return 159;
    if (!rq.take(d).ok()) return 160;
    if (rq.send("0123456789012345678901234567890123", 34).ok()) return 161;                         // over the buffer
    // a request in flight is cancelled with IO.CAN by the destructor
    if (!rq.receive(32).ok()) return 162;
    return 0;
}

static int t_resolver()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 170;
    Resolver res(r.l.value().ref(), r.c.value().ref());
    Endpoint e;
    fake::resIp[0] = 192; fake::resIp[1] = 168; fake::resIp[2] = 0; fake::resIp[3] = 7;
    // a name without a port keeps the default one
    if (!res.lookup("relay.local", e, 80).ok() || e != Endpoint(192, 168, 0, 7, 80)) return 171;
    if (fake::resHostCalls != 1 || fake::resName[0] != 'r' || fake::resLun != r.l.value().lun() || fake::resEfn != r.c.value().efn()) return 172;
    // ":n" is the port
    if (!res.lookup("relay.local:8443", e, 80).ok() || e != Endpoint(192, 168, 0, 7, 8443) || fake::resName[11] != 0) return 173;
    // a failed lookup, an empty name, a name over 255 bytes
    fake::resFail = true;
    Status s = res.lookup("nowhere", e);
    if (s.ok() || s.domain() != Status::Lib || s.raw() != 60) return 174;
    fake::resFail = false;
    // an empty string literal must be one NUL (the compiler printed a bare .asciz for it: rsxcc.py repairs it)
    { const char *q = ""; if (q[0] != 0) return 190; }
    if (res.lookup("", e).ok()) return 181;
    if (res.lookup(0, e).ok()) return 182;
    if (fake::resHostCalls != 3) return 175;
    char longName[260];
    for (int i = 0; i < 259; i++) longName[i] = 'a';
    longName[259] = 0;
    if (res.lookup(longName, e).ok() || fake::resHostCalls != 3) return 176;
    // reverse
    char buf[32];
    Size n = 0;
    fake::resText[0] = 'h'; fake::resText[1] = 'o'; fake::resText[2] = 's'; fake::resText[3] = 't'; fake::resText[4] = 0;
    Endpoint a(10, 1, 2, 3, 99);
    if (!res.reverse(a, buf, sizeof buf, ResNoNameAddr | ResPort, &n).ok() || n != 4 || buf[0] != 'h' || fake::resFlags != 36) return 177;
    if (fake::resAddrSeen[0] != 10 || fake::resAddrSeen[3] != 3 || fake::resAddrSeen[4] != 99) return 178;     // the port word follows the address
    fake::resFail = true;
    s = res.reverse(a, buf, sizeof buf, 0);
    if (s.ok() || s.raw() != 61) return 179;
    if (res.reverse(a, 0, 0).ok() || res.reverse(a, buf, 0).ok()) return 180;
    return 0;
}

static void request(const Endpoint &e) { for (int i = 0; i < 6; i++) fake::netRead[i] = e.b[i]; fake::netReadLen = 6; }

static int t_server_pool()
{
    fake::reset();
    LunPool luns(7, 6);
    EventFlagPool flags(5, 8);
    TcpServer<2> srv(luns, flags);
    if (srv.accept().ok()) return 130;                                                             // not open
    fake::netPort = 2323;
    if (!srv.open(2323, 4).ok() || !srv.isOpen() || srv.port() != 2323 || srv.capacity() != 2 || srv.active() != 0) return 131;
    if (srv.open(1).ok()) return 132;
    Endpoint a(10, 0, 0, 1, 1001), b(10, 0, 0, 2, 1002), c(10, 0, 0, 3, 1003), who;
    request(a);
    Result<Connection *> c1 = srv.accept(&who);
    if (!c1.ok() || who != a || srv.active() != 1 || !c1.value()->socket().isOpen()) return 133;
    request(b);
    Result<Connection *> c2 = srv.accept();
    if (!c2.ok() || srv.active() != 2 || c1.value()->lun().lun() == c2.value()->lun().lun()) return 134;
    request(c);                                                                                    // the third: every slot is in use
    int calls = fake::netCalls;
    Result<Connection *> c3 = srv.accept(&who);
    if (c3.ok() || c3.status().raw() != 60 || who != c || srv.rejected() != 1 || srv.active() != 2) return 135;
    if (fake::netFn[fake::netCalls - 1] != fn::REJ || fake::netCalls != calls + 2) return 136;      // the read of the request, then IO.REJ; nothing was adopted
    srv.release(c1.value());                                                                       // a slot comes free: closed, its LUN and flag back
    if (srv.active() != 1 || fake::closes != 1) return 137;
    request(c);
    Result<Connection *> c4 = srv.accept();
    if (!c4.ok() || srv.active() != 2 || srv.accepted() != 3) return 138;
    // a failed accept gives the slot back
    srv.release(c2.value());
    fake::cfg.failFn = fn::ACC; fake::cfg.failStatus = (short)0xfb;
    request(a);
    if (srv.accept().ok() || srv.active() != 1) return 139;
    fake::cfg.failFn = 0;
    // out of LUNs: the request is refused, the listener stays up
    srv.release(c4.value());
    if (!srv.isOpen()) return 140;
    srv.release(0);                                                                                // harmless
    return 0;                                                                                      // the server closes the listener and returns what it holds
}

int main()
{
    int r;
    if ((r = t_endpoint()) != 0) return r;
    if ((r = t_connect_and_talk()) != 0) return r;
    if ((r = t_failures()) != 0) return r;
    if ((r = t_destructor_and_move()) != 0) return r;
    if ((r = t_listener()) != 0) return r;
    if ((r = t_options_and_async()) != 0) return r;
    if ((r = t_cancel_function()) != 0) return r;
    if ((r = t_udp()) != 0) return r;
    if ((r = t_udp_request()) != 0) return r;
    if ((r = t_resolver()) != 0) return r;
    if ((r = t_server_pool()) != 0) return r;
    return 0;
}
