/* SEHPRB1: structured exception handling through the real executive's SST table (SVTK$).  Prints one line per check
 * and "SEHPRB1 done" at the end; a line that starts with FAIL is a failure. */
#include <stdio.h>
#include <rsx/seh.h>

extern int rsx_si(void);
extern int flt_tr(void), flt_od(void), flt_il(void), flt_io(void), flt_em(void);

static int logv[8], nlog;
static void note(void *arg) { logv[nlog++] = (int)arg; }
static int seen_kind, seen_op;
static int catch_all(RsxExc *e) { seen_kind = e->kind; seen_op = e->operand; return RSX_EXECUTE_HANDLER; }
static int resume(RsxExc *e) { (void)e; return RSX_CONTINUE_EXECUTION; }

static int run(const char *what, int (*fn)(void), int expect_kind, int expect_op)
{
    RsxFrame f;
    int ok = 0;
    seen_kind = -1;
    RSX_TRY(f, catch_all)
        fn();
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        ok = seen_kind == expect_kind && seen_op == expect_op;
    RSX_END
    printf("%s %s kind=%d operand=%d\n", ok ? "ok  " : "FAIL", what, seen_kind, seen_op);
    return ok;
}

static int inner(void)
{
    RsxFrame c;
    rsx_pc(&c, note, (void *)1);
    flt_tr();
    rsx_fn(&c);
    return 0;
}

int main(void)
{
    int bad = 0, st;
    st = rsx_si();
    printf("SVTK dsw=%d\n", st);
    if (st != 1) { printf("FAIL SVTK\n"); return 1; }
    bad += !run("trap", flt_tr, RSX_X_TRAP, 5);
    bad += !run("odd address", flt_od, RSX_X_ADDR, 0);
    bad += !run("reserved instruction", flt_il, RSX_X_ILL, 0);
    bad += !run("iot", flt_io, RSX_X_IOT, 0);
    bad += !run("emt 6", flt_em, RSX_X_EMT, 6);
    {
        RsxFrame f;
        int v = 0;
        nlog = 0;
        RSX_TRY(f, catch_all)
            inner();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = 1;
        RSX_END
        printf("%s cleanup order n=%d first=%d chain=%d\n", (v == 1 && nlog == 1 && logv[0] == 1 && !rsx_top) ? "ok  " : "FAIL",
               nlog, logv[0], rsx_top != 0);
        bad += !(v == 1 && nlog == 1 && logv[0] == 1 && !rsx_top);
    }
    {
        RsxFrame f;
        int v = 0;
        RSX_TRY(f, resume)
            v = flt_tr();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        printf("%s resume v=%d\n", v == 77 ? "ok  " : "FAIL", v);
        bad += v != 77;
    }
    printf("SEHPRB1 done bad=%d\n", bad);
    return bad;
}
