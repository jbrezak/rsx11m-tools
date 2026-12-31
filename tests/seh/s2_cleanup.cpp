// S2: C++ destructors run when a fault, a software raise or an unwind leaves their scope (SJLJ landing pads on the
// same chain as the SEH frames).  Compiled with -fexceptions by the SJLJ compiler.  main returns 0, else the failing check.
#include <rsx/seh.h>

#define NOINLINE __attribute__((noinline))
extern "C" int flt_tr(void), flt_od(void);
extern "C" void rsx_fatal(int) { for (;;) {} }

static int logv[24], nlog;
static void put(int v) { logv[nlog++] = v; }
struct G {
    int id;
    G(int i) : id(i) { put(100 + i); }
    ~G() { put(200 + id); }
};

static int all(RsxExc *) { return RSX_EXECUTE_HANDLER; }
static int resume(RsxExc *) { return RSX_CONTINUE_EXECUTION; }

static int deep() NOINLINE;
static int deep()
{
    G a(1);
    G b(2);
    flt_tr();                           // faults: a and b are destroyed on the way out, b first
    return 5;
}

static int quiet() NOINLINE;
static int quiet()
{
    G a(3);
    return 7;
}

static int soft() NOINLINE;
static int soft()
{
    G a(4);
    rsx_rs(9, 0);
    return 8;
}

static void inner_body() NOINLINE;
static void inner_body()
{
    G inner(6);
    flt_od();
}

static int with_inner() NOINLINE;
static int with_inner()
{
    G outer(5);
    RsxFrame f;
    int v = 0;
    RSX_TRY(f, all)
        inner_body();                   // objects of a protected block live in a called function: see seh.h
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        v = 1;                          // inner is destroyed before this runs, outer is not
        put(50);
    RSX_END
    put(51);
    return v;
}

static int resumed() NOINLINE;
static int resumed()
{
    G a(7);
    int v = flt_tr();                   // a filter resumes: the call returns 77 and a lives on
    put(60);
    return v;
}

int main()
{
    RsxFrame f;
    int v;

    nlog = 0; v = 0;
    RSX_TRY(f, all)
        deep();
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        v = 1;
    RSX_END
    if (v != 1 || rsx_top != 0) return 1;
    if (nlog != 4 || logv[0] != 101 || logv[1] != 102 || logv[2] != 202 || logv[3] != 201) return 2;

    nlog = 0;
    if (quiet() != 7 || rsx_top != 0) return 3;
    if (nlog != 2 || logv[0] != 103 || logv[1] != 203) return 4;

    nlog = 0; v = 0;
    RSX_TRY(f, all)
        soft();
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        v = 1;
    RSX_END
    if (v != 1 || rsx_top != 0 || nlog != 2 || logv[0] != 104 || logv[1] != 204) return 5;

    nlog = 0;
    if (with_inner() != 1 || rsx_top != 0) return 6;
    // 105 outer built, 106 inner built, 206 inner destroyed on the unwind, 50 handler, 51 after, 205 outer at scope end
    if (nlog != 6 || logv[0] != 105 || logv[1] != 106 || logv[2] != 206 || logv[3] != 50 || logv[4] != 51
        || logv[5] != 205) return 7;

    nlog = 0; v = 0;
    RSX_TRY(f, resume)
        v = resumed();
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        v = -1;
    RSX_END
    if (v != 77 || rsx_top != 0) return 8;
    if (nlog != 3 || logv[0] != 107 || logv[1] != 60 || logv[2] != 207) return 9;
    return 0;
}
