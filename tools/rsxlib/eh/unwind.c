/* The entry points a function compiled with -fexceptions (SJLJ) calls: they put its context on the same chain as the SEH
 * frames.  Build this file with the SJLJ compiler.  No C++ exception is thrown or caught yet (no __cxa_*): destructors
 * run when an SEH unwind (a fault or rsx_rs handled by a frame) leaves their scope. */
#include <rsx/frame.h>

extern void rsx_ux(void) __attribute__((noreturn));
void (*rsx_crh)(void *exc);             /* set by cxxeh.cpp: puts the unwind state of a C++ exception back */

void _Unwind_SjLj_Register(RsxFrame *fc)
{
    fc->prev = rsx_top;
    rsx_top = fc;
}

void _Unwind_SjLj_Unregister(RsxFrame *fc)
{
    rsx_top = fc->prev;
}

/* The end of a landing pad that did not catch: leave the frame whose pad just ran and go on unwinding. */
void _Unwind_SjLj_Resume(void *exc) __attribute__((noreturn));
void _Unwind_SjLj_Resume(void *exc)
{
    if (exc && rsx_crh)
        rsx_crh(exc);
    rsx_top = rsx_top->prev;
    rsx_ux();
}

/* The compiler stores its address in every context; the unwinder here does not call it (rsx_lp reads the data). */
int __gxx_personality_sj0(void)
{
    return 0;
}

/* Generated landing pads end in abort() where the selector cannot happen. */
void abort(void) __attribute__((noreturn));
void abort(void)
{
    rsx_fatal(RSX_FATAL_ABORT);
}
