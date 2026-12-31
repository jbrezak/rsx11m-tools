/* Reading GCC's SJLJ language-specific data (except.cc output_function_exception_table) for one question: does the
 * function have a cleanup (a destructor) to run at the call it is making?  Catch clauses are not run by a forced unwind.
 * Returns 0 for none, else the landing pad number plus one; the pad dispatches on the context's call_site field, which
 * the caller sets to that number minus one (what _Unwind_SetIP does in libgcc). */
#include <rsx/frame.h>

typedef unsigned char uchar;

static const uchar *uleb(const uchar *p, unsigned *v)
{
    unsigned r = 0;
    int shift = 0;
    uchar b;
    do {
        b = *p++;
        r |= (unsigned)(b & 0x7f) << shift;
        shift += 7;
    } while (b & 0x80);
    *v = r;
    return p;
}

static const uchar *sleb(const uchar *p, int *v)
{
    int r = 0;
    int shift = 0;
    uchar b;
    do {
        b = *p++;
        r |= (int)(b & 0x7f) << shift;
        shift += 7;
    } while (b & 0x80);
    if (shift < 16 && (b & 0x40))
        r |= -(1 << shift);
    *v = r;
    return p;
}

int rsx_lk(RsxFrame *f, int (*match)(const void *, void *), void *ctx, int *padp, int *selp)
{
    const uchar *p = (const uchar *)f->lsda;
    const uchar *actions, *ar, *ttend = 0;
    int ip = f->call_site, fmt;
    unsigned lp, action, len, skip;
    int cleanup = 0;

    if (!p || ip <= 0)                  /* -1: no action at this call; 0: terminate */
        return 0;
    if (*p++ != 0xff)                   /* @LPStart present: GCC always omits it */
        return 0;
    fmt = *p++;
    if (fmt != 0xff) {                  /* a @TType base offset follows when there is a type table */
        p = uleb(p, &skip);
        ttend = p + skip;
    }
    p++;                                /* call-site format; the SJLJ records are ULEB128 pairs whatever it says */
    p = uleb(p, &len);
    actions = p + len;
    for (; ip > 1; ip--) {              /* skip to record ip-1 (the call site is a 1-based index) */
        p = uleb(p, &lp);
        p = uleb(p, &action);
    }
    p = uleb(p, &lp);
    p = uleb(p, &action);
    *padp = (int)lp + 1;
    if (action == 0)
        return 1;                       /* a plain cleanup */
    ar = actions + action - 1;
    for (;;) {                          /* the action chain: filter 0 is a cleanup, >0 a catch, <0 an exception spec */
        int filter, next;
        const uchar *at_next;
        ar = sleb(ar, &filter);
        at_next = ar;
        ar = sleb(ar, &next);
        if (filter == 0)
            cleanup = 1;
        else if (match && fmt == 0 && filter > 0) {     /* absolute 2-byte pointers: the only format GCC emits here */
            const void *t = ((const void *const *)ttend)[-filter];
            if (match(t, ctx)) {
                *selp = filter;
                return 2;
            }
        } else if (match && filter < 0) {               /* an exception specification: its handler decides (terminates) */
            *selp = filter;
            return 2;
        }
        if (next == 0)
            break;
        ar = at_next + next;
    }
    return cleanup;
}

/* Cleanup only (a forced unwind): 0 or the landing pad number plus one. */
int rsx_lp(RsxFrame *f)
{
    int pad, sel;
    return rsx_lk(f, 0, 0, &pad, &sel) == 1 ? pad : 0;
}
