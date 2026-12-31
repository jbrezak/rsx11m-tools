/* Structured exception handling: SST dispatch and the filter walk.  See include/rsx/seh.h. */
#include <rsx/seh.h>

extern int rsx_ia;                     /* set while an AST routine runs: rsxia.c */
static int dispatching;                 /* a filter is running: a fault now is fatal */
extern RsxExc rsx_last;                 /* the exception handed to the handler (sehx.c) */
#define last rsx_last



void rsx_di_reset(void) { dispatching = 0; rsx_ia = 0; }

void rsx_tr(RsxFrame *f, int (*filter)(RsxExc *))
{
    f->cleanup = 0;
    f->arg = 0;
    f->filter = filter;
    rsx_ph(f);
}

void rsx_fn(RsxFrame *f)
{
    rsx_pp(f);
    if (f->cleanup)
        f->cleanup(f->arg);
}

/* Walk the chain, newest first, asking each filter.  Returns when one says continue execution; unwinds (no return) when
 * one says execute handler. */
static void dispatch(RsxExc *e)
{
    RsxFrame *f;

    if (rsx_ia)
        rsx_fatal(RSX_FATAL_INAST);     /* an AST cannot be left except through its exit */
    if (dispatching)
        rsx_fatal(RSX_FATAL_NESTED);
    dispatching = 1;
    for (f = rsx_top; f; f = f->prev) {
        int r;
        if (f->personality != &rsx_sp || !f->filter)
            continue;           /* a compiler frame is only the head of the structure: nothing of ours behind it */
        r = f->filter(e);
        if (r == RSX_CONTINUE_EXECUTION) {
            dispatching = 0;
            return;
        }
        if (r == RSX_EXECUTE_HANDLER) {
            last = *e;
            last.raw = 0;
            last.ppc = 0;
            dispatching = 0;
            rsx_uw(f, e->kind + 1);
        }
    }
    dispatching = 0;
    rsx_fatal(RSX_FATAL_NOHANDLER);
}

int rsx_rs(int code, void *info)
{
    RsxExc e;
    e.kind = RSX_X_SOFT;
    e.pc = e.ps = e.sp = 0;
    e.operand = code;
    e.sr0 = e.sr1 = e.sr2 = 0;
    e.info = info;
    e.ppc = 0;
    e.raw = 0;
    dispatch(&e);
    return 0;
}

void rsx_ss(RsxRaw *raw)
{
    RsxExc e;
    unsigned *x = raw->x;

    e.kind = raw->kind;
    e.operand = 0;
    e.sr0 = e.sr1 = e.sr2 = 0;
    e.info = 0;
    e.raw = raw;
    switch (raw->kind) {
    case RSX_X_TRAP:
    case RSX_X_EMT:
        e.operand = (int)(x[0] >> 1);
        e.pc = x[1]; e.ps = x[2]; e.ppc = &x[1]; e.sp = (unsigned)&x[3];
        break;
    case RSX_X_SEGV:
        e.sr1 = x[0]; e.sr2 = x[1]; e.sr0 = x[2];
        e.pc = x[3]; e.ps = x[4]; e.ppc = &x[3]; e.sp = (unsigned)&x[5];
        break;
    default:
        e.pc = x[0]; e.ps = x[1]; e.ppc = &x[0]; e.sp = (unsigned)&x[2];
        break;
    }
    dispatch(&e);
}
