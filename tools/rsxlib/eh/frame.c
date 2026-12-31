/* Frame chain and unwinding: see include/rsx/frame.h. */
#include <rsx/frame.h>

char rsx_sp;                            /* the address marks a frame made here: SEH, catching or cleanup */
RsxFrame *rsx_top;

extern int rsx_lp(RsxFrame *f);         /* lsda.c: does a compiler frame have a cleanup to run at its current call? */

static RsxFrame *uw_target;             /* the unwind in progress */
static int uw_code;                     /* SEH target: the value rsx_sj returns there */
static int uw_pad;                      /* compiler target (a C++ catch): its landing pad number plus one ... */
static void *uw_exc;                    /* ... the exception for the pad ... */
static int uw_sel;                      /* ... and the selector */

void rsx_ph(RsxFrame *f)
{
    f->personality = &rsx_sp;
    f->lsda = 0;
    f->call_site = -1;
    f->prev = rsx_top;
    rsx_top = f;
}

void rsx_pp(RsxFrame *f)
{
    rsx_top = f->prev;
}

void rsx_pc(RsxFrame *f, void (*fn)(void *), void *arg)
{
    f->cleanup = fn;
    f->arg = arg;
    f->filter = 0;
    rsx_ph(f);
}

/* Leave the frames above the target one at a time, newest first.  A frame of ours is popped before its cleanup runs.  A
 * compiler frame with a cleanup at its current call gets control at its landing pad (the destructors run there) and
 * the pad ends in _Unwind_SjLj_Resume, which calls this again; a compiler frame without one is just left. */
void rsx_ux(void) __attribute__((noreturn));
void rsx_ux(void)
{
    while (rsx_top != uw_target) {
        RsxFrame *f = rsx_top;
        int pad;
        if (f->personality == &rsx_sp) {
            rsx_top = f->prev;
            if (f->cleanup)
                f->cleanup(f->arg);
        } else if ((pad = rsx_lp(f)) != 0) {
            f->call_site = pad - 1;     /* the landing pad dispatches on this */
            f->data[0] = 0;             /* exception pointer: none, this is a forced unwind */
            f->data[1] = 0;             /* selector 0: a cleanup, not a catch clause */
            __builtin_longjmp(f->jbuf, 1);
        } else {
            rsx_top = f->prev;
        }
    }
    if (uw_target->personality != &rsx_sp) {    /* a C++ handler: its own landing pad runs the catch clause */
        uw_target->call_site = uw_pad - 1;
        uw_target->data[0] = (int)uw_exc;
        uw_target->data[1] = uw_sel;
        __builtin_longjmp(uw_target->jbuf, 1);
    }
    rsx_top = uw_target->prev;          /* the catching frame is left too */
    rsx_lj(uw_target->jb, uw_code);
}

void rsx_uh(RsxFrame *target, int pad, void *exc, int sel)
{
    uw_target = target;
    uw_pad = pad;
    uw_exc = exc;
    uw_sel = sel;
    rsx_ux();
}

/* A landing pad of the exception EXC ran and ended in _Unwind_SjLj_Resume: the unwind it belongs to may have been
 * overwritten by one inside a destructor, so the caller (cxxeh.cpp) hands the state back. */
void rsx_us(void *exc, RsxFrame *target, int pad, int sel)
{
    uw_target = target;
    uw_pad = pad;
    uw_exc = exc;
    uw_sel = sel;
}

int rsx_uw(RsxFrame *target, int code)
{
    RsxFrame *p = rsx_top;
    while (p && p != target)            /* a target that is not on the chain is a bug: nothing has run yet */
        p = p->prev;
    if (!p)
        rsx_fatal(RSX_FATAL_NOTARGET);
    uw_target = target;
    uw_code = code;
    rsx_ux();
}
