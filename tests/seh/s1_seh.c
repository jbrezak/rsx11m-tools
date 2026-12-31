/* S1: SST dispatch and structured handlers, under simh with vectors that imitate the executive (bare.mac).
 * main returns 0 when everything passes, else the number of the first failing check. */
#include <rsx/seh.h>

extern int flt_tr(void), flt_od(void), flt_il(void), flt_io(void), flt_bp(void), flt_em(void), flt_r5(void), flt_r0(void);

static int logv[16], nlog;
static void note(void *arg) { logv[nlog++] = (int)arg; }

static int all(RsxExc *e) { (void)e; return RSX_EXECUTE_HANDLER; }
static int never(RsxExc *e) { (void)e; return RSX_CONTINUE_SEARCH; }
static int resume(RsxExc *e) { (void)e; return RSX_CONTINUE_EXECUTION; }
static int want_trap(RsxExc *e) { return e->kind == RSX_X_TRAP ? RSX_EXECUTE_HANDLER : RSX_CONTINUE_SEARCH; }
static int seen_kind, seen_op;
static int record(RsxExc *e) { seen_kind = e->kind; seen_op = e->operand; return RSX_EXECUTE_HANDLER; }
static int bump_r0(RsxExc *e) { RSX_REG(e, 0) = 4321; return RSX_CONTINUE_EXECUTION; }
static int faulting_filter(RsxExc *e) { (void)e; flt_il(); return RSX_EXECUTE_HANDLER; }   /* a fault inside a filter */

static RsxFrame *fatal_frame;
static int fatal_code;
void rsx_fatal(int code) { fatal_code = code; rsx_lj(fatal_frame->jb, 99); }

/* runs F in a protected block that catches everything; the handler returns the kind it saw plus 100 */
static int caught(int (*fn)(void), int *kind)
{
    RsxFrame f;
    int r = 0;
    RSX_TRY(f, record)
        r = fn();
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        r = -1;
        *kind = seen_kind;
    RSX_END
    return r;
}

static int deep(void)
{
    RsxFrame c;
    rsx_pc(&c, note, (void *)5);
    flt_tr();
    rsx_fn(&c);
    return 0;
}

static int deeper(void)
{
    RsxFrame c;
    rsx_pc(&c, note, (void *)6);
    deep();
    rsx_fn(&c);
    return 0;
}

int main(void)
{
    int kind, r;
    RsxFrame g;

    /* 1: each fault kind reaches a filter with the right kind; the handler runs after the unwind */
    kind = -1; r = caught(flt_tr, &kind); if (r != -1 || kind != RSX_X_TRAP || seen_op != 5) return 1;
    kind = -1; r = caught(flt_od, &kind); if (r != -1 || kind != RSX_X_ADDR) return 2;
    kind = -1; r = caught(flt_il, &kind); if (r != -1 || kind != RSX_X_ILL) return 3;
    kind = -1; r = caught(flt_io, &kind); if (r != -1 || kind != RSX_X_IOT) return 4;
    kind = -1; r = caught(flt_bp, &kind); if (r != -1 || kind != RSX_X_BPT) return 5;
    kind = -1; r = caught(flt_em, &kind); if (r != -1 || kind != RSX_X_EMT || seen_op != 6) return 6;
    if (rsx_top != 0) return 7;

    /* 2: no fault: the body's value, the chain is clean */
    {
        RsxFrame f; int v = 0;
        RSX_TRY(f, all)
            v = 31;
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        if (v != 31 || rsx_top != 0) return 8;
    }

    /* 3: cleanups between the fault and the handler run newest first; rsx_ex describes the exception */
    {
        RsxFrame f; int v = 0;
        nlog = 0;
        RSX_TRY(f, want_trap)
            deeper();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = rsx_ex()->kind == RSX_X_TRAP ? 1 : 2;
        RSX_END
        if (v != 1) return 9;
        if (nlog != 2 || logv[0] != 5 || logv[1] != 6) return 10;
        if (rsx_top != 0) return 11;
    }

    /* 4: a filter that says no sends the search outward */
    {
        RsxFrame outer, inner; int v = 0;
        RSX_TRY(outer, all)
            RSX_TRY(inner, never)
                flt_tr();
                RSX_LEAVE(inner);
            RSX_EXCEPT(inner)
                v = 1;
            RSX_END
            RSX_LEAVE(outer);
        RSX_EXCEPT(outer)
            v = 2;
        RSX_END
        if (v != 2 || rsx_top != 0) return 12;
    }

    /* 5: continue execution: the faulting function carries on after the TRAP and returns 77 */
    {
        RsxFrame f; int v = 0;
        RSX_TRY(f, resume)
            v = flt_tr();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        if (v != 77) return 13;
    }

    /* 6: a filter that changes the saved R0 and resumes: the code after the fault sees it */
    {
        RsxFrame f; int v = 0;
        RSX_TRY(f, bump_r0)
            v = flt_r0();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        if (v != 4321) return 14;
    }

    /* 7: callee-saved registers survive a fault that is resumed */
    {
        RsxFrame f; int v = 0;
        RSX_TRY(f, resume)
            v = flt_r5();
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        if (v != 5555) return 15;
    }

    /* 8: nothing wants it: fatal, with no cleanup run before the report */
    rsx_ph(&g); g.cleanup = 0; g.filter = 0; fatal_frame = &g;
    r = RSX_SJ(&g);
    if (r == 0) { RsxFrame c; nlog = 0; rsx_pc(&c, note, (void *)9); flt_tr(); return 16; }
    if (r != 99 || fatal_code != RSX_FATAL_NOHANDLER || nlog != 0) return 17;
    rsx_top = 0; rsx_di_reset();

    /* 9: software raise: reaches the filter with the code and the info pointer; resume returns to the raiser */
    {
        RsxFrame f; int v = 0, dummy = 3;
        RSX_TRY(f, record)
            rsx_rs(41, &dummy);
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = rsx_ex()->kind == RSX_X_SOFT && rsx_ex()->operand == 41 && rsx_ex()->info == &dummy;
        RSX_END
        if (v != 1) return 18;
        RSX_TRY(f, resume)
            v = rsx_rs(5, 0) + 1000;
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            v = -1;
        RSX_END
        if (v != 1000) return 19;
    }

    /* 10: a fault while a filter runs is fatal (NESTED) */
    rsx_ph(&g); g.cleanup = 0; g.filter = 0; fatal_frame = &g;
    r = RSX_SJ(&g);
    if (r == 0) { RsxFrame f; RSX_TRY(f, faulting_filter) flt_tr(); RSX_LEAVE(f); RSX_EXCEPT(f) RSX_END return 20; }
    if (r != 99 || fatal_code != RSX_FATAL_NESTED) return 21;
    rsx_top = 0; rsx_di_reset();

    /* 11: a fault inside an AST routine is fatal (INAST) */
    rsx_ph(&g); g.cleanup = 0; g.filter = 0; fatal_frame = &g;
    r = RSX_SJ(&g);
    if (r == 0) { RsxFrame f; rsx_ia = 1; RSX_TRY(f, all) flt_tr(); RSX_LEAVE(f); RSX_EXCEPT(f) RSX_END return 22; }
    if (r != 99 || fatal_code != RSX_FATAL_INAST) return 23;
    rsx_top = 0; rsx_ia = 0; rsx_di_reset();

    /* 12: the memory-protection frame is decoded as the manual lays it out (SR1, SR2, SR0, PC, PS); no MMU here, so
     * the raw frame is built by hand and handed to the SST entry */
    {
        RsxFrame f; int v = 0;
        RsxRaw raw;
        raw.kind = RSX_X_SEGV;
        raw.x[0] = 01; raw.x[1] = 02; raw.x[2] = 03; raw.x[3] = 01234; raw.x[4] = 0170000;
        RSX_TRY(f, record)
            rsx_ss(&raw);
            RSX_LEAVE(f);
        RSX_EXCEPT(f)
            {
                const RsxExc *e = rsx_ex();
                v = e->kind == RSX_X_SEGV && e->sr1 == 01 && e->sr2 == 02 && e->sr0 == 03 && e->pc == 01234
                    && e->ps == 0170000;
            }
        RSX_END
        if (v != 1) return 24;
    }

    return 0;
}
