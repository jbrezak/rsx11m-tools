// SRVPRB1: rsx::net::TcpServer<2> on the real TC: driver against its own address: two connections are accepted, a third request is
// refused (IO.REJ) and counted, a freed slot takes the next one, data crosses, the server gives every LUN and flag back.  Ends with
// "SRVPRB1 done bad=N".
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

// One client: an endpoint of its own and an asynchronous connect in flight.
struct Client {
    TcpEndpoint ep;
    QioRequest<6> con;
    Client(LunRef lun, EventFlagRef ctl, EventFlagRef efn) : ep(lun, ctl), con(lun, efn, ctl, fn::CAN) {}
};

static const short CLIENT_OPTS = opt::RXP | opt::TXP | opt::KAF | opt::ACK;

static bool start(Client &c, unsigned short port)
{
    if (!c.ep.create().ok()) return false;
    Endpoint to(NET_A0, NET_A1, NET_A2, NET_A3, port);
    for (int i = 0; i < 6; i++) c.con.buffer()[i] = to.b[i];
    return c.con.submitWords(fn::CON, CLIENT_OPTS, 15, 0).ok();
}

int main()
{
    LunPool luns(5, 8);
    EventFlagPool flags(5, 12);
    Result<LunLease> l1 = luns.reserve(), l2 = luns.reserve(), l3 = luns.reserve(), l4 = luns.reserve();
    Result<EventFlagLease> sh = flags.reserve(), e1 = flags.reserve(), e2 = flags.reserve(), e3 = flags.reserve(), e4 = flags.reserve();
    check("resources", l1.ok() && l2.ok() && l3.ok() && l4.ok() && sh.ok() && e1.ok() && e2.ok() && e3.ok() && e4.ok());
    if (bad) { printf("SRVPRB1 done bad=%d\n", bad); return 1; }
    check("assign the client LUNs", l1.value().assign("TC", 0).ok() && l2.value().assign("TC", 0).ok() && l3.value().assign("TC", 0).ok() && l4.value().assign("TC", 0).ok());

    TcpServer<2> srv(luns, flags);
    Status s = srv.open(0, 4);
    info("server open (queue 4)", s);
    check("server open", s.ok() && srv.isOpen() && srv.port() != 0);
    printf("info server port %u\n", (unsigned)srv.port());
    if (bad) { printf("SRVPRB1 done bad=%d\n", bad); return 1; }

    Client c1(l1.value().ref(), sh.value().ref(), e1.value().ref()), c2(l2.value().ref(), sh.value().ref(), e2.value().ref());
    Client c3(l3.value().ref(), sh.value().ref(), e3.value().ref()), c4(l4.value().ref(), sh.value().ref(), e4.value().ref());
    check("three clients ask", start(c1, srv.port()) && start(c2, srv.port()) && start(c3, srv.port()));

    Endpoint who;
    const short ACCEPT_OPTS = opt::RXP | opt::TXP | opt::KAF | opt::ACK;
    Result<Connection *> a1 = srv.accept(&who, ACCEPT_OPTS, 30, 60);
    info("accept 1", a1.status());
    check("first connection", a1.ok() && srv.active() == 1);
    printf("info first from %d.%d.%d.%d port %u (client 1 is %u, client 2 %u, client 3 %u)\n", who.octet(0), who.octet(1), who.octet(2), who.octet(3),
           (unsigned)who.port(), (unsigned)c1.ep.port(), (unsigned)c2.ep.port(), (unsigned)c3.ep.port());
    Result<Connection *> a2 = srv.accept(&who, ACCEPT_OPTS, 30, 60);
    info("accept 2", a2.status());
    check("second connection", a2.ok() && srv.active() == 2);
    Result<Connection *> a3 = srv.accept(&who, ACCEPT_OPTS, 30, 60);
    info("accept 3 (every slot is in use)", a3.status());
    check("the third request is refused and counted", !a3.ok() && a3.status().raw() == 60 && srv.rejected() == 1 && srv.active() == 2);

    // which two clients were taken: the ones whose connect completed OK; the refused one fails
    int okc = 0, failc = 0;
    Client *cl[3] = {&c1, &c2, &c3};
    Client *taken[2] = {0, 0};
    for (int i = 0; i < 3; i++) {
        Status cs = cl[i]->con.wait();
        printf("info client %d connect: domain %d raw %d\n", i + 1, (int)cs.domain(), (int)cs.raw());
        if (cs.ok()) { if (okc < 2) taken[okc] = cl[i]; okc++; } else failc++;
        cl[i]->con.reap();
    }
    check("two connects completed, one was refused", okc == 2 && failc == 1);

    // data crosses a pooled connection
    if (a1.ok() && taken[0]) {
        Size n = 0;
        check("client writes", taken[0]->ep.write("ping", 4, true, &n).ok() && n == 4);
        char buf[16];
        Received r;
        s = a1.value()->socket().read(buf, sizeof buf, r);
        info("server reads", s);
        check("server reads what the client wrote", s.ok() && r.count == 4 && buf[0] == 'p' && buf[3] == 'g');
        check("server answers", a1.value()->socket().write("pong", 4, true, &n).ok());
        s = taken[0]->ep.read(buf, sizeof buf, r);
        check("client reads the answer", s.ok() && r.count == 4 && buf[0] == 'p' && buf[1] == 'o');
    }

    // a slot comes free: the next request is taken
    LunRef firstLun = a1.ok() ? a1.value()->lun() : LunRef();
    if (a1.ok()) srv.release(a1.value());
    check("released: one active", srv.active() == 1);
    check("a fourth client asks", start(c4, srv.port()));
    Result<Connection *> a4 = srv.accept(&who, ACCEPT_OPTS, 30, 60);
    info("accept 4", a4.status());
    check("the freed slot takes it", a4.ok() && srv.active() == 2 && srv.accepted() == 3);
    if (a4.ok()) check("its LUN is the one that came back", a4.value()->lun().lun() == firstLun.lun());
    check("the fourth connect completes", c4.con.wait().ok());
    c4.con.reap();

    if (a2.ok()) srv.release(a2.value());
    if (a4.ok()) srv.release(a4.value());
    check("all released", srv.active() == 0);
    info("server close", srv.close());
    printf("SRVPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
