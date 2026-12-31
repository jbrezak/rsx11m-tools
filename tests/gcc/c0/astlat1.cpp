// ASTLAT1: what an AST costs on the real executive (RSXTL, rsx/ast.h, rsx/reactor.h).  Clock ticks are too coarse for one event, so each
// figure is a run of N cycles timed with GTIM$ and divided: a QIO to NL: that completes at once (a) with only an event flag (the
// baseline), (b) with a completion AST that the registry routes to a routine that sets a flag, the task waiting on that flag, (c) the
// same through a Reactor<1>.  The differences are the cost of an AST delivered, and of the reactor on top.  Also the time of the
// registry's own dispatch with ASTs disabled (an AstGuard pair).  "info" lines are measurements.  Ends with "ASTLAT1 done bad=N".
#include <stdio.h>
#include <rsx/ast.h>
#include <rsx/qio.h>
#include <rsx/reactor.h>

using namespace rsx;

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "VIOLATION", what); if (!ok) bad++; }

static long ticksNow()
{
    short t[8];
    exec::getTime(t);                                         // year month day hour minute second tick tps
    return (((long)t[3] * 60 + t[4]) * 60 + t[5]) * t[7] + t[6];
}

struct Hits {
    unsigned n;
    EventFlagRef flag;
    void onQio(const void *) { n++; exec::setEf(flag.efn()); }
};

static const int N = 30000;

int main()
{
    EventFlagPool flags(5, 8);
    Result<EventFlagLease> a = flags.reserve(), b = flags.reserve();
    LunPool luns(9, 1);
    Result<LunLease> lr = luns.reserve();
    check("resources", a.ok() && b.ok() && lr.ok());
    if (bad) { printf("ASTLAT1 done bad=%d\n", bad); return 1; }
    check("assign NL:", lr.value().assign("NL", 0).ok());
    if (bad) { printf("ASTLAT1 done bad=%d\n", bad); return 1; }
    short tps = exec::ticksPerSecond();
    printf("info ticks per second %d, cycles per figure %d\n", tps, N);

    static char msg[] = "x";
    static short iosb[2];
    short efn = a.value().efn();

    // (a) baseline: QIO with a flag, wait for the flag
    long t0 = ticksNow();
    int okc = 0;
    for (int i = 0; i < N; i++) {
        exec::clearEf(efn);
        iosb[0] = 0;
        if (exec::qio(io::WAL, lr.value().lun(), efn, iosb, msg, 1, 0, 0, 0, 0) != 1) break;
        exec::waitFor(efn);
        if ((iosb[0] & 0xff) == 1) okc++;
    }
    long ta = ticksNow() - t0;
    printf("info (a) QIO + flag: %ld ticks for %d cycles (%d ok)\n", ta, N, okc);
    check("baseline cycles succeed", okc == N);

    // (b) a completion AST through the registry, the routine sets the flag, the task waits on it
    Hits h = {};
    h.flag = b.value().ref();
    AstRegistration reg;
    typedef AstRegistration::Routine R;
    check("arm qio", reg.arm(AstQio, iosb, R::method<&Hits::onQio>(&h)).ok());
    short efnb = b.value().efn();
    t0 = ticksNow();
    okc = 0;
    for (int i = 0; i < N; i++) {
        exec::clearEf(efnb);
        iosb[0] = 0;
        if (exec::qioAst(io::WAL, lr.value().lun(), efn, iosb, msg, 1, 0, 0, 0, 0) != 1) break;
        exec::waitFor(efnb);
        if ((iosb[0] & 0xff) == 1) okc++;
    }
    long tb = ticksNow() - t0;
    printf("info (b) QIO + AST + flag: %ld ticks for %d cycles (%d ok, %u ASTs)\n", tb, N, okc, h.n);
    check("every cycle had its AST", okc == N && h.n == (unsigned)N);

    // (c) the same, with a Reactor on the flag
    struct Seen { unsigned n; void on() { n++; } } seen = {};
    Reactor<1> rc;
    check("reactor add", rc.add(b.value().ref(), Reactor<1>::Callback::method<&Seen::on>(&seen)).ok());
    h.n = 0;
    t0 = ticksNow();
    okc = 0;
    for (int i = 0; i < N; i++) {
        exec::clearEf(efnb);
        iosb[0] = 0;
        if (exec::qioAst(io::WAL, lr.value().lun(), efn, iosb, msg, 1, 0, 0, 0, 0) != 1) break;
        rc.runOnce(true);
        if ((iosb[0] & 0xff) == 1) okc++;
    }
    long tc = ticksNow() - t0;
    printf("info (c) QIO + AST + reactor: %ld ticks for %d cycles (%d ok, %u ASTs, %u callbacks)\n", tc, N, okc, h.n, seen.n);
    check("every reactor cycle served", okc == N && seen.n == (unsigned)N);

    // (d) the guard: DSAR$/ENAR$ pairs
    t0 = ticksNow();
    for (int i = 0; i < N; i++) { AstGuard g; }
    long td = ticksNow() - t0;
    printf("info (d) AstGuard pair: %ld ticks for %d pairs\n", td, N);

    // per cycle, in microseconds (x1000 of a tick is a millisecond-scale integer: print hundredths of a millisecond)
    long usA = ta * 1000000L / tps / N, usB = tb * 1000000L / tps / N, usC = tc * 1000000L / tps / N, usD = td * 1000000L / tps / N;
    printf("info per cycle (microseconds): baseline %ld, with AST %ld, with AST and reactor %ld, guard pair %ld\n", usA, usB, usC, usD);
    printf("info AST delivery adds %ld us, the reactor %ld us\n", usB - usA, usC - usB);
    check("no orphan ASTs", rsx_ao() == 0);
    printf("ASTLAT1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
