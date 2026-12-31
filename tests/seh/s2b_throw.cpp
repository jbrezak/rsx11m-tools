// S2b: C++ throw/catch on the SJLJ frame chain.  main returns 0, else the failing check.
#include <rsx/seh.h>

#define NOINLINE __attribute__((noinline))
extern "C" int flt_tr(void), flt_od(void);
static int fatal_code, stage;
static RsxFrame *fatal_frame;
extern "C" void rsx_fatal(int c) { fatal_code = c; __asm__ volatile("mov %0,r0\n\thalt" :: "r"(stage * 16 + (c & 15))); for (;;) {} }

void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

static int logv[32], nlog;
static void put(int v) { logv[nlog++] = v; }
struct G {
    int id;
    G(int i) : id(i) { put(100 + i); }
    ~G() { put(200 + id); }
};
struct B { int x; B(int v) : x(v) { put(300 + v); } B(const B &o) : x(o.x) { put(400 + x); } virtual ~B() { put(500 + x); } };
struct D : B { D(int v) : B(v) {} };
struct Other { int y; };

static int all(RsxExc *) { return RSX_EXECUTE_HANDLER; }
static int cppflt(RsxExc *e) { return e->kind == RSX_X_CPP ? RSX_EXECUTE_HANDLER : RSX_CONTINUE_SEARCH; }

static void thrower(int v) NOINLINE;
static void thrower(int v) { G g(1); throw v; }

static int catch_int() NOINLINE;
static int catch_int()
{
    G a(2);
    try { thrower(41); } catch (int e) { put(1); return e + 1; }
    return 0;
}

static void thrower_b() NOINLINE;
static void thrower_b() { throw D(7); }

static int catch_base() NOINLINE;
static int catch_base()
{
    try { thrower_b(); } catch (B &b) { put(2); return b.x; }
    return 0;
}

static int skip_nonmatching() NOINLINE;
static int skip_nonmatching()
{
    int r = 0;
    try {
        try { thrower(3); } catch (Other &) { r = 100; } catch (long) { r = 101; }
    } catch (int e) { r = e; }
    return r;
}

static int catch_all_rethrow() NOINLINE;
static int catch_all_rethrow()
{
    int r = 0;
    try {
        try { thrower(5); } catch (...) { put(3); throw; }
    } catch (int e) { r = e; put(4); }
    return r;
}

static int catch_all_class() NOINLINE;
static int catch_all_class()
{
    try { thrower_b(); } catch (...) { put(5); }
    return 1;
}

static void hw() NOINLINE;
static void hw() { G g(8); flt_od(); }

static int fault_passes_catch_all() NOINLINE;
static int fault_passes_catch_all()
{
    int r = 0;
    RsxFrame f;
    RSX_TRY(f, all)
        try { hw(); } catch (...) { r = 99; }
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        r += 1;
    RSX_END
    return r;
}

static int seh_catches_cpp() NOINLINE;
static int seh_catches_cpp()
{
    int r = 0;
    RsxFrame f;
    RSX_TRY(f, cppflt)
        thrower(6);
        RSX_LEAVE(f);
    RSX_EXCEPT(f)
        r = *(int *)rsx_ex()->info;
        rsx_ce();
    RSX_END
    return r;
}

static int many() NOINLINE;
static int many()
{
    int s = 0;
    for (int i = 0; i < 20; i++)
        { nlog = 0; try { thrower(i); } catch (int e) { s += e; } }
    return s;
}

int main()
{
    nlog = 0;
    stage = 1; if (catch_int() != 42) return 1;
    // a built, g built, g destroyed on the way, handler, a destroyed at return
    if (nlog != 5 || logv[0] != 102 || logv[1] != 101 || logv[2] != 201 || logv[3] != 1 || logv[4] != 202) return 2;
    if (rsx_top != 0) return 3;

    nlog = 0;
    stage = 4; if (catch_base() != 7) return 4;
    // the compiler may build the exception object in place (307, handler 2, 507 at the end of the catch) or copy a
    // temporary (307, 407, 507, 2, 507): either way the last thing is the exception object's destructor, run once
    if (nlog < 3 || logv[nlog - 1] != 507 || logv[nlog - 2] == 507 && nlog == 3) return 5;
    int dtors = 0;
    for (int i = 0; i < nlog; i++) if (logv[i] == 507) dtors++;
    if (dtors != (nlog == 3 ? 1 : 2)) return 6;
    if (rsx_top != 0) return 7;

    stage = 8; if (skip_nonmatching() != 3) return 8;
    nlog = 0;
    stage = 9; if (catch_all_rethrow() != 5) return 9;
    if (nlog != 4 || logv[0] != 101 || logv[1] != 201 || logv[2] != 3 || logv[3] != 4) return 10;
    if (rsx_top != 0) return 11;

    nlog = 0;
    stage = 12; if (catch_all_class() != 1) return 12;
    if (rsx_top != 0) return 13;

    nlog = 0;
    stage = 14; if (fault_passes_catch_all() != 1) return 14;   // the fault skips catch (...) and reaches the SEH frame
    if (nlog != 2 || logv[0] != 108 || logv[1] != 208) return 15;
    if (rsx_top != 0) return 16;

    stage = 17; if (seh_catches_cpp() != 6) return 17;
    if (rsx_top != 0) return 18;

    stage = 19; if (many() != 190) return 19;                   // 20 throws through a pool of fewer slots

    // an uncaught exception ends the task through rsx_fatal; the test's rsx_fatal records and halts, so check it last
    // by calling thrower from a frame that catches the fatal: not possible, so this is checked through the exit code
    return 0;
}
