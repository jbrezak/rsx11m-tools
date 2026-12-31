/* Structured exception handling for RSX (design: doc/RSXTL-design.md, section 15).
 *
 *     RsxFrame f;
 *     RSX_TRY(f, filter)
 *         ...protected code...
 *     RSX_EXCEPT(f)
 *         ...runs after the stack has been unwound to here; rsx_ex() describes the exception...
 *     RSX_END
 *
 * A hardware fault (an SST: odd address, reserved instruction, IOT, BPT, EMT, TRAP, memory protection) or rsx_rs()
 * builds an RsxExc and walks the frame chain newest first, calling each frame's filter:
 *     RSX_CONTINUE_SEARCH      not mine, ask the next frame
 *     RSX_EXECUTE_HANDLER      unwind to this frame (cleanups of the frames passed run, newest first) and run its handler
 *     RSX_CONTINUE_EXECUTION   resume at the faulting point (the filter may have changed the saved registers or PC)
 * No frame wants it: rsx_fatal(RSX_FATAL_NOHANDLER).  Leaving a protected block by return, goto or break skips the pop:
 * use RSX_LEAVE(f) first.  A cleanup (the "finally" of this design) is a frame made by rsx_pc and ended by rsx_fn.
 */
#ifndef _RSX_SEH_H
#define _RSX_SEH_H

#include <rsx/frame.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {                                  /* RsxExc.kind: the SST vector table order, then software */
    RSX_X_ADDR = 0,                     /* S.COAD odd or nonexistent memory (some processors: illegal instruction) */
    RSX_X_SEGV = 1,                     /* S.CSGF memory protection */
    RSX_X_BPT  = 2,                     /* S.CBPT */
    RSX_X_IOT  = 3,                     /* S.CIOT */
    RSX_X_ILL  = 4,                     /* S.CILI reserved instruction */
    RSX_X_EMT  = 5,                     /* S.CEMT */
    RSX_X_TRAP = 6,                     /* S.CTRP */
    RSX_X_FLT  = 7,                     /* S.CFLT */
    RSX_X_SOFT = 8,                     /* raised by rsx_rs */
    RSX_X_CPP  = 9                      /* a C++ throw: info is the exception object; the filter asks, rsx_ce() ends it */
};

enum { RSX_CONTINUE_EXECUTION = -1, RSX_CONTINUE_SEARCH = 0, RSX_EXECUTE_HANDLER = 1 };
/* RSX_FATAL_* 5 to 8: frame.h */
enum { RSX_FATAL_NOHANDLER = 2, RSX_FATAL_NESTED = 3, RSX_FATAL_INAST = 4 };

/* The six registers as the SST found them are RSX_REG(e, n); a filter that resumes may change them. */
typedef struct RsxRaw {
    int kind;
    unsigned r5, r4, r3, r2, r1, r0;
    unsigned x[5];                      /* what the executive pushed: see rsx_ss */
} RsxRaw;

typedef struct RsxExc {
    int kind;                           /* RSX_X_* */
    unsigned pc, ps;                    /* where it happened (after the instruction for a trap) */
    unsigned sp;                        /* the task's SP at that point */
    int operand;                        /* EMT or TRAP number; the software code for RSX_X_SOFT */
    unsigned sr0, sr1, sr2;             /* memory management registers, RSX_X_SEGV only */
    void *info;                         /* RSX_X_SOFT: the pointer given to rsx_rs */
    unsigned *ppc;                      /* the saved PC (a filter that resumes can change it); 0 for software */
    RsxRaw *raw;                        /* the saved registers; 0 for software */
} RsxExc;

#define RSX_REG(e, n) ((&(e)->raw->r0)[-(n)])      /* r0 is the lowest-numbered word of the saved registers: r0 at +0 ... r5 at -5 */

extern int rsx_ia;                      /* nonzero while an AST routine runs (set by the AST trampoline) */

void rsx_di_reset(void);			/* clears the "dispatching" state after a fatal was caught (tests only) */
int  rsx_rs(int code, void *info);      /* raise in software; returns if a filter resumed */
void rsx_ce(void);                      /* a handler that caught RSX_X_CPP is done with the exception: destroys it */
void rsx_hs(const RsxExc *e);           /* the runtime remembers E as what rsx_ex() reports */
const RsxExc *rsx_ex(void);             /* the exception that unwound to the running handler */
void rsx_tr(RsxFrame *f, int (*filter)(RsxExc *));      /* push a catching frame */
void rsx_fn(RsxFrame *f);               /* pop a cleanup frame and run its cleanup (the normal-path finally) */
void rsx_ss(RsxRaw *raw);               /* the SST entry (rsxsst.mac) calls this */
extern int rsx_vt[8];                   /* the SST vector table: pass to SVTK$ */

#define RSX_TRY(f, flt)   rsx_tr(&(f), (flt)); if (RSX_SJ(&(f)) == 0) {
#define RSX_LEAVE(f)      rsx_pp(&(f))
#define RSX_EXCEPT(f)     rsx_pp(&(f)); } else {
#define RSX_END           }

#ifdef __cplusplus
}
#endif
#endif
