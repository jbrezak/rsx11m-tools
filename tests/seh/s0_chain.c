/* S0: frame chain, rsx_sj/rsx_lj and unwinding, run under simh.  main returns 0 when every check passes, else the
 * number of the first failing check. */
#include <rsx/frame.h>

static int logv[16];
static int nlog;
static void note(void *arg) { logv[nlog++] = (int)arg; }

static void raise3(RsxFrame *target)
{
    RsxFrame c1, c2, c3;
    rsx_pc(&c1, note, (void *)1);
    rsx_pc(&c2, note, (void *)2);
    rsx_pc(&c3, note, (void *)3);
    rsx_uw(target, 7);
}

static int level2(RsxFrame *target)
{
    RsxFrame c;
    rsx_pc(&c, note, (void *)9);
    raise3(target);
    return -1;                          /* not reached */
}

/* the test's own fatal: records the code and unwinds to the frame the test set up, so the fatal path can be observed */
static RsxFrame *fatal_frame;
static int fatal_code;
void rsx_fatal(int code) { fatal_code = code; rsx_lj(fatal_frame->jb, 99); }

int main(void)
{
    RsxFrame f;
    volatile int local = 11;
    int r;

    if (rsx_top != 0) return 1;

    /* 1: setjmp is 0 first; longjmp returns the value; chain returns to the state before the frame */
    rsx_ph(&f);
    f.cleanup = 0;
    r = RSX_SJ(&f);
    if (r == 0) {
        local = 12;
        if (rsx_top != &f) return 2;
        rsx_uw(&f, 5);
        return 3;
    }
    if (r != 5) return 4;
    if (local != 12) return 5;          /* locals are as they were at the unwind */
    if (rsx_top != 0) return 6;         /* the catching frame is gone */

    /* 2: value 0 reads as 1 */
    rsx_ph(&f);
    f.cleanup = 0;
    r = RSX_SJ(&f);
    if (r == 0) rsx_uw(&f, 0);
    if (r != 1) return 7;

    /* 3: cleanups run newest first, once each; the catching frame is the target */
    nlog = 0;
    rsx_ph(&f);
    f.cleanup = 0;
    r = RSX_SJ(&f);
    if (r == 0) {
        level2(&f);
        return 8;
    }
    if (r != 7) return 9;
    if (nlog != 4) return 10;
    if (logv[0] != 3 || logv[1] != 2 || logv[2] != 1 || logv[3] != 9) return 11;
    if (rsx_top != 0) return 12;

    /* 4: a frame below the target is not touched */
    {
        RsxFrame outer, inner;
        nlog = 0;
        rsx_pc(&outer, note, (void *)20);
        rsx_ph(&inner);
        inner.cleanup = 0;
        r = RSX_SJ(&inner);
        if (r == 0) rsx_uw(&inner, 2);
        if (r != 2) return 13;
        if (nlog != 0) return 14;
        if (rsx_top != &outer) return 15;
        rsx_pp(&outer);
        if (rsx_top != 0) return 16;
    }

    /* 5: an unwind to a frame that is not on the chain is fatal and runs no cleanup */
    {
        RsxFrame lost, c, g;
        nlog = 0;
        rsx_ph(&g);                     /* g catches the fatal, outside the chain being tested */
        g.cleanup = 0;
        fatal_frame = &g;
        r = RSX_SJ(&g);
        if (r == 0) {
            rsx_pc(&c, note, (void *)30);
            rsx_uw(&lost, 4);           /* lost was never pushed */
            return 17;
        }
        if (r != 99) return 18;
        if (fatal_code != RSX_FATAL_NOTARGET) return 19;
        if (nlog != 0) return 20;
        rsx_top = 0;
    }
    return 0;
}
