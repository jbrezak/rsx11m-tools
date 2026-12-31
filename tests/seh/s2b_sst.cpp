// E3: a hardware fault as a C++ exception (rsx/sst_throw.h): the fault is delivered by the SST vector, the stack unwinds to trapped(), and the
// fault is thrown as rsx::Fault.  Destructors in between run, a C++ exception passes the same frame untouched, a software raise is converted too,
// nesting works, the frame chain is clean afterwards.  main returns 0 or the failing check.
#include <rsx/seh.h>
#include <rsx/sst_throw.h>

#define NOINLINE __attribute__((noinline))
extern "C" int flt_tr(void), flt_od(void), flt_il(void), flt_io(void), flt_em(void);
extern "C" void rsx_fatal(int c) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(c + 100)); for (;;) {} }
void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

static char trace[32];
static int tn;
static void put(char c) { trace[tn++] = c; trace[tn] = 0; }
static bool is(const char *s) { const char *p = trace; while (*s && *p == *s) { p++; s++; } return !*s && !*p; }
struct G { char c; G(char c_) : c(c_) { put('+'); put(c); } ~G() { put('-'); put(c); } };
struct Other { int v; };

static void faulty(int (*fn)(void)) NOINLINE;
static void faulty(int (*fn)(void)) { G a('a'); G b('b'); fn(); put('!'); }      // never reaches the '!'

static int kind_of(int (*fn)(void)) NOINLINE;
static int kind_of(int (*fn)(void))
{
    tn = 0; trace[0] = 0;
    try { rsx::eh::trapped([&] { faulty(fn); }); }
    catch (rsx::Fault &f) { return f.kind; }
    return -1;
}

static int cxx_passes() NOINLINE;
static int cxx_passes()
{
    tn = 0; trace[0] = 0;
    try { rsx::eh::trapped([&] { G a('c'); throw Other{5}; }); }
    catch (Other &o) { return o.v == 5 && is("+c-c") ? 1 : 0; }
    catch (rsx::Fault &) { return 0; }
    return 0;
}

static int soft_raise() NOINLINE;
static int soft_raise()
{
    tn = 0; trace[0] = 0;
    try { rsx::eh::trapped([&] { G a('s'); rsx_rs(42, 0); }); }
    catch (rsx::Fault &f) { if (f.kind != RSX_X_SOFT) return 2; if (f.operand != 42) return 3; return is("+s-s") ? 1 : 4; }
    return 0;
}

static void inner_then_outer() NOINLINE;
static void inner_then_outer()
{
    try { rsx::eh::trapped([&] { G a('i'); flt_od(); }); }
    catch (rsx::Fault &) { put('x'); throw Other{9}; }            // a new, different exception out of the handler
}

static int nested() NOINLINE;
static int nested()
{
    tn = 0; trace[0] = 0;
    try { rsx::eh::trapped([&] { G o('o'); inner_then_outer(); }); }
    catch (Other &o) { return o.v == 9 && is("+o+i-ix-o"); }
    catch (rsx::Fault &) { return 0; }
    return 0;
}

static int repeated(int N) NOINLINE;
static int repeated(int N)
{
    int n = 0;
    for (int i = 0; i < N; i++) {
        tn = 0;                                          // the trace buffer is small
        try { rsx::eh::trapped([&] { G a('r'); flt_tr(); }); } catch (rsx::Fault &f) { n += f.kind == RSX_X_TRAP; }
    }
    return n;
}

int main()
{
    void *const top0 = (void *)rsx_top;
    if (kind_of(flt_tr) != RSX_X_TRAP || !is("+a+b-b-a")) return 1;
    if (kind_of(flt_od) != RSX_X_ADDR || !is("+a+b-b-a")) return 2;
    if (kind_of(flt_il) != RSX_X_ILL) return 3;
    if (kind_of(flt_io) != RSX_X_IOT) return 4;
    if (kind_of(flt_em) != RSX_X_EMT) return 5;
    if (!cxx_passes()) return 6;
    int sr = soft_raise();
    if (sr != 1) return 70 + sr;
    if (!nested()) return 8;
    if (repeated(12) != 12) return 9;
    if ((void *)rsx_top != top0) return 10;
    return 0;
}
