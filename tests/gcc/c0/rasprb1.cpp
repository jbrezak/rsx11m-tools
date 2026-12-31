// RASPRB1: IO.RAS (receive AST notification, BQTCP 12.3.4.18) on the real UD: driver: what the AST frame holds (is the user parameter
// the only source word, or is the I/O status block address there too?), whether the notification is one-shot, whether it fires for data
// that is already queued, and what a read after it returns.  "info" lines are measurements; VIOLATION lines are contract violations.
// Ends with "RASPRB1 done bad=N".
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

extern "C" {
extern unsigned short ras_fr[8] __asm__("RAS.FR");
extern unsigned short ras_ct __asm__("RAS.CT");
extern unsigned short ras_ef __asm__("RAS.EF");
extern unsigned short ras_io __asm__("RAS.IO");
extern unsigned short ras_n __asm__("RAS.N");
void ras_as() __asm__("RAS.AS");
int rsx_qa(short fn, short lun, short efn, short *iosb, void (*ast)(), short *prm) __asm__("RSX.QA");
}

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "VIOLATION", what); if (!ok) bad++; }
static void info(const char *what, const Status &s) { printf("info %s: domain %d raw %d\n", what, (int)s.domain(), (int)s.raw()); }

// wait for the AST count to reach WANT: the flag is set by the AST; a mark time gives up after SECONDS
static bool waitCount(unsigned short want, short efn, short tmo, short seconds)
{
    if (ras_ct >= want) return true;
    exec::clearEf(tmo);
    exec::mark(tmo, (short)(seconds * exec::ticksPerSecond()));
    for (;;) {
        if (ras_ct >= want) { exec::cancelMark(tmo); return true; }
        if (exec::readEf(tmo) == exec::IS_SET) return false;
        exec::clearEf(efn);
        if (ras_ct >= want) { exec::cancelMark(tmo); return true; }
        exec::waitForAny(efn, tmo);
    }
}

int main()
{
    LunPool luns(5, 5);
    EventFlagPool flags(5, 8);
    Result<LunLease> la = luns.reserve(), lb = luns.reserve();
    Result<EventFlagLease> c0 = flags.reserve(), c1 = flags.reserve(), c2 = flags.reserve(), c3 = flags.reserve();
    check("resources", la.ok() && lb.ok() && c0.ok() && c1.ok() && c2.ok() && c3.ok());
    if (bad) { printf("RASPRB1 done bad=%d\n", bad); return 1; }
    check("assign LUN a", la.value().assign("UD", 0).ok());
    check("assign LUN b", lb.value().assign("UD", 0).ok());
    UdpEndpoint a(la.value().ref(), c0.value().ref()), b(lb.value().ref(), c1.value().ref());
    check("a create", a.create(0).ok() && a.port() != 0);
    check("b create", b.create(0).ok() && b.port() != 0);
    if (bad) { printf("RASPRB1 done bad=%d\n", bad); return 1; }
    Endpoint toA(NET_A0, NET_A1, NET_A2, NET_A3, a.port());
    unsigned char buf[64];
    Datagram d;

    static short iosb[2];
    static short prm[6];
    ras_ef = (unsigned short)c2.value().efn();
    ras_io = (unsigned short)(__UINTPTR_TYPE__)iosb;
    prm[0] = (short)(__UINTPTR_TYPE__)&ras_as;
    prm[1] = 0x1234;
    exec::clearEf(c2.value().efn());
    int rc = rsx_qa(fn::RAS, a.lun().lun(), c3.value().efn(), iosb, 0, prm);
    printf("info IO.RAS rc=%d\n", rc);
    check("IO.RAS accepted", rc == 1);
    exec::waitFor(c3.value().efn());
    printf("info IO.RAS iosb %d %d\n", iosb[0], iosb[1]);
    check("IO.RAS completes with success", (iosb[0] & 0xff) == 1);
    check("no AST yet (nothing queued)", ras_ct == 0);

    // 1. data arrives: the AST fires, with its frame
    Size sent = 0;
    check("send 5 bytes", b.send("hello", 5, &toA, 0, &sent).ok());
    check("the AST fires", waitCount(1, c2.value().efn(), c3.value().efn(), 5));
    printf("info frame at entry: %x %x %x %x %x %x %x %x\n", ras_fr[0], ras_fr[1], ras_fr[2], ras_fr[3], ras_fr[4], ras_fr[5], ras_fr[6], ras_fr[7]);
    printf("info iosb address %x, source words found %d\n", (unsigned)ras_io, (int)ras_n);
    check("the first word is the user parameter", ras_fr[0] == 0x1234);
    printf("info the task survived the AST exit\n");
    Status s = a.receive(buf, sizeof buf, d, 0, 2);
    info("read after the AST", s);
    check("the read returns the data", s.ok() && d.count == 5 && buf[0] == 'h');

    // 2. is it one-shot?
    check("send 3 bytes", b.send("abc", 3, &toA).ok());
    bool again = waitCount(2, c2.value().efn(), c3.value().efn(), 3);
    printf("info second packet without re-arming: AST %s (count %d)\n", again ? "FIRED" : "did not fire", (int)ras_ct);
    s = a.receive(buf, sizeof buf, d, 0, 2);
    check("the second packet is readable", s.ok() && d.count == 3);

    // 3. re-armed after the first one fired; is a registration made while data is queued answered at once?
    check("send 2 bytes before re-arming", b.send("xy", 2, &toA).ok());
    exec::mark(c3.value().efn(), 2 * exec::ticksPerSecond() / 10);        // let the packet queue
    exec::waitFor(c3.value().efn());
    unsigned short before = ras_ct;
    exec::clearEf(c3.value().efn());
    rc = rsx_qa(fn::RAS, a.lun().lun(), c3.value().efn(), iosb, 0, prm);
    exec::waitFor(c3.value().efn());
    printf("info re-arm with data queued: rc %d iosb %d\n", rc, iosb[0]);
    bool immediate = waitCount((unsigned short)(before + 1), c2.value().efn(), c3.value().efn(), 3);
    printf("info AST for data already queued: %s\n", immediate ? "FIRED" : "did not fire");
    s = a.receive(buf, sizeof buf, d, 0, 2);
    check("the queued packet is readable", s.ok() && d.count == 2);

    // 4. a second registration replaces or adds?
    unsigned short c = ras_ct;
    check("send 4 bytes", b.send("wxyz", 4, &toA).ok());
    waitCount((unsigned short)(c + 1), c2.value().efn(), c3.value().efn(), 3);
    printf("info AST calls for one packet after a re-arm: %d\n", (int)(ras_ct - c));
    a.receive(buf, sizeof buf, d, 0, 1);

    info("close b", b.close());
    info("close a", a.close());
    printf("RASPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
