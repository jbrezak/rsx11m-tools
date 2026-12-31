// A hardware fault as a C++ exception (E3).  The SST vector delivers the fault to the frame chain (rsx/seh.h); trapped() puts a catching frame
// around a call, and when a fault reaches it the stack is unwound to there (the destructors of the called code run, newest first) and the fault
// is thrown as an ordinary C++ exception, rsx::Fault.  The throw happens after the SST has returned through its own path: nothing is thrown
// from the trap handler or from an AST, and the executive's SST state is clean when the handler runs.
//
//     try { eh::trapped([&] { parse(buf); }); }                // parse() touches an odd address
//     catch (rsx::Fault &f) { /* f.kind == RSX_X_ADDR, f.pc the faulting PC */ }
//
// Only what the frame chain reports as a hardware or software fault is converted; a C++ exception passes through (the filter continues the
// search), and the fatal defaults stand: a fault in an AST, during unwinding or while another is being dispatched ends the task as before
// (RSX_FATAL_INAST / NESTED), and with no trapped() frame an unexpected EMT, IOT, trap or memory fault is still fatal.  BPT is passed on to
// a debugger first when the task is run under one.
//
// The protected code goes in a called function (here the callable): its locals are unwound by the chain; locals of trapped()'s caller are
// not, which is the same rule as RSX_TRY.
#ifndef _RSX_SST_THROW_H
#define _RSX_SST_THROW_H
#ifndef __cpp_exceptions
#error "rsx/sst_throw.h needs -fexceptions (the EH profile)"
#endif
#include <rsx/seh.h>

namespace rsx {

struct Fault {
    int kind;                // RSX_X_ADDR ... RSX_X_FLT, RSX_X_SOFT
    unsigned pc, ps;         // where it happened
    int operand;             // EMT or TRAP number, or the software code
};

namespace eh {
namespace detail {

inline Fault &fault() { static Fault f; return f; }

inline int convert(RsxExc *e)
{
    if (e->kind == RSX_X_CPP)
        return RSX_CONTINUE_SEARCH;            // a C++ throw is not ours
    Fault &f = fault();
    f.kind = e->kind; f.pc = e->pc; f.ps = e->ps; f.operand = e->operand;
    return RSX_EXECUTE_HANDLER;
}

// The protected code runs in a function of its own, never inlined into trapped(): a local of the function that holds the catching frame is
// not unwound to (rsx/seh.h), and the optimizer would put the callable's locals there.
template <class F> __attribute__((noinline)) void run(F &f) { f(); }

}   // namespace detail

template <class F> void trapped(F f)
{
    RsxFrame fr;
    volatile bool hit = false;
    RSX_TRY(fr, detail::convert)
        detail::run(f);
        RSX_LEAVE(fr);
    RSX_EXCEPT(fr)
        hit = true;
    RSX_END
    if (hit)
        throw detail::fault();                 // the SST path is done: an ordinary throw from here
}

}   // namespace eh
}   // namespace rsx
#endif
