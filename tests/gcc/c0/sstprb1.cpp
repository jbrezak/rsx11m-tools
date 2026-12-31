// SSTPRB1 (E3): hardware faults as C++ exceptions through the real executive's SST table (SVTK$): rsx::eh::trapped() converts what the frame
// chain reports into rsx::Fault.  One line per check; a line that starts with FAIL is a failure; "SSTPRB1 done bad=N" at the end.
#include <stdio.h>
#include <rsx/seh.h>
#include <rsx/sst_throw.h>

extern "C" int rsx_si(void);
extern "C" int flt_tr(void), flt_od(void), flt_il(void), flt_io(void), flt_em(void);

static int nlog;
static char logv[16];
struct G { char c; G(char c_) : c(c_) { logv[nlog++] = '+'; logv[nlog++] = c; logv[nlog] = 0; } ~G() { logv[nlog++] = '-'; logv[nlog++] = c; logv[nlog] = 0; } };
struct Other { int v; };

static void faulty(int (*fn)(void)) __attribute__((noinline));
static void faulty(int (*fn)(void)) { G a('a'); G b('b'); fn(); }

static int check(const char *what, int (*fn)(void), int kind, int operand)
{
    int ok = 0, k = -1, op = -1;
    nlog = 0; logv[0] = 0;
    try { rsx::eh::trapped([&] { faulty(fn); }); }
    catch (rsx::Fault &f) { k = f.kind; op = f.operand; ok = k == kind && op == operand; }
    ok = ok && logv[0] == '+' && logv[1] == 'a' && logv[2] == '+' && logv[3] == 'b' && logv[4] == '-' && logv[5] == 'b' && logv[6] == '-' && logv[7] == 'a';
    printf("%s %s kind=%d operand=%d trace=%s\n", ok ? "ok  " : "FAIL", what, k, op, logv);
    return !ok;
}

int main()
{
    int bad = 0;
    void *const top0 = (void *)rsx_top;               // main may hold a frame of its own
    int st = rsx_si();
    printf("SVTK dsw=%d\n", st);
    if (st != 1) { printf("FAIL SVTK\n"); return 1; }
    bad += check("trap", flt_tr, RSX_X_TRAP, 5);
    bad += check("odd address", flt_od, RSX_X_ADDR, 0);
    bad += check("reserved instruction", flt_il, RSX_X_ILL, 0);
    bad += check("iot", flt_io, RSX_X_IOT, 0);
    bad += check("emt 6", flt_em, RSX_X_EMT, 6);
    {   // a C++ exception passes the frame; a throw from the handler of a fault is an ordinary one
        int ok = 0;
        try { rsx::eh::trapped([&] { G a('c'); throw Other{5}; }); } catch (Other &o) { ok = o.v == 5; }
        printf("%s c++ exception passes trapped\n", ok ? "ok  " : "FAIL"); bad += !ok;
        ok = 0;
        try {
            try { rsx::eh::trapped([&] { G a('i'); flt_od(); }); } catch (rsx::Fault &) { throw Other{9}; }
        } catch (Other &o) { ok = o.v == 9; }
        printf("%s throw from a fault handler\n", ok ? "ok  " : "FAIL"); bad += !ok;
    }
    {   // the pool and the frame chain survive many rounds
        int n = 0;
        for (int i = 0; i < 40; i++) {
            nlog = 0;
            try { rsx::eh::trapped([&] { G a('r'); flt_tr(); }); } catch (rsx::Fault &f) { n += f.kind == RSX_X_TRAP; }
        }
        printf("%s 40 rounds n=%d chain=%d\n", (n == 40 && (void *)rsx_top == top0) ? "ok  " : "FAIL", n, (void *)rsx_top != top0);
        bad += !(n == 40 && (void *)rsx_top == top0);
    }
    printf("SSTPRB1 done bad=%d\n", bad);
    return bad;
}
