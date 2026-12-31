// QIOPRB: the C2 resource classes on the real executive (rsx/exec.h -> exec_rsx.cpp).  One line per check; "info" lines record
// what the executive does where the manuals leave it open (CANMT after the mark fired, the status of a killed read), FAIL lines
// are contract violations.  Ends with "QIOPRB done bad=N".
#include <stdio.h>
#include <rsx/marktimer.h>
#include <rsx/qio.h>

using namespace rsx;

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }

int main()
{
    LunPool luns(9, 2);
    EventFlagPool flags(5, 4);
    Result<LunLease> lr = luns.reserve();
    Result<EventFlagLease> e1 = flags.reserve(), e2 = flags.reserve(), e3 = flags.reserve();
    check("pools hand out", lr.ok() && e1.ok() && e2.ok() && e3.ok());
    if (bad) return 1;
    LunLease &lun = lr.value();

    // the clock
    short tps = exec::ticksPerSecond();
    printf("info tps=%d\n", tps);
    check("clock rate", tps > 0);
    {
        MarkTimer t(e3.value().ref());
        check("timer open", t.open().ok());
        check("timer arm 100 ms", t.arm(100).ok());
        short w = exec::waitFor(e3.value().efn());
        check("timer wait", w >= 0 && t.fired());
        Status s = t.stop();
        printf("info stop after fire: ok=%d domain=%d raw=%d\n", s.ok(), s.domain(), s.raw());
        Status a = t.arm(1000000UL);
        printf("info arm of 1000000 ms: raw=%d (2 = does not fit)\n", a.raw());
        check("long timer refused", !a.ok() && a.raw() == 2);
    }

    // a device, a write, a cancelled read
    check("assign TI:", lun.assign("TI", 0).ok());
    QioSync io(lun.ref(), e1.value().ref());
    AttachedDevice dev;
    check("attach", dev.attach(io).ok());
    {
        QioRequest<32> w(lun.ref(), e1.value().ref(), e3.value().ref());
        const char *msg = "QIOPRB write ok\r\n";
        unsigned n = 0;
        while (msg[n]) { w.buffer()[n] = (unsigned char)msg[n]; n++; }
        check("write submit", w.submit(io::WAL, (Size)n).ok());
        Status s = w.wait();
        Size count = 0;
        Status r = w.reap(&count);
        printf("info write: wait raw=%d reap raw=%d count=%d\n", s.raw(), r.raw(), count);
        check("write completes", r.ok() && count == n);
    }
    {
        QioRequest<4> rd(lun.ref(), e2.value().ref(), e3.value().ref());
        // nothing is printed while the read is out: on a terminal that is not full duplex the write queues behind the read
        bool submitted = rd.submit(io::RAL | io::TF_RNE, 1).ok();
        bool pending = rd.poll().pending();
        Status c = rd.cancel();
        Status s = rd.wait();
        Status r = rd.reap();
        check("read submit", submitted);
        check("read pending", pending);
        printf("info cancel raw=%d wait domain=%d raw=%d reap raw=%d\n", c.raw(), s.domain(), s.raw(), r.raw());
        check("cancel accepted, request ends", c.ok() && !s.pending());
    }
    {
        TerminalModeGuard g(io);
        unsigned char before = 0, during = 0;
        check("get TC.FDX", g.get(52, &before).ok());
        check("set TC.FDX", g.set(52, before ? 0 : 1).ok());
        g.get(52, &during);
        check("mode changed", during != before);
        check("restore", g.restore().ok());
        unsigned char after = 99;
        g.get(52, &after);
        check("mode back", after == before);
    }
    check("detach", dev.detach().ok());
    printf("QIOPRB done bad=%d\n", bad);
    return bad;
}
