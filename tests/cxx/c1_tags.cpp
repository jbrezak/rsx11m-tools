// C1: new (rsx::bqt), new (rsx::decc) and new (rsx::static_heap) in one program, with the default heap bound to bqt: each call reaches
// its own backend (bqt and decc against fake_bqt/fake_decc, static against the real arena of heapstat.cpp, 512 bytes), destroy sends
// a block back to the heap it came from, nothrow forms return 0, plain forms report the lack of memory, a null delete reaches nothing.
// main returns 0 or the failing check.
#include <rsx/new.h>

extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
// volatile: the compiler assumes the replaceable global new/delete leave other globals alone and would fold the counter checks
extern volatile int bqInits, bqAllocs, bqFrees, bqBadFrees;
extern volatile int dcInit, dcMals, dcFrs, dcBad;
static int jb[6];
static bool armed;
namespace rsx {
[[noreturn]] void fail(const char *) { if (!armed) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(99)); for (;;) {} } armed = false; rsx_lj(jb, 1); }
}
static bool trips(void (*f)())
{
    armed = true;
    if (rsx_sj(jb) == 0) { f(); armed = false; return false; }
    return true;
}
static void *volatile sink;

static int dtors;
struct Obj { int v; Obj(int x = 5) : v(x) {} ~Obj() { dtors++; } };

int main()
{
    // each tag reaches its own heap, the default goes to bqt
    Obj *b = new (rsx::bqt) Obj(1);
    if (!b || b->v != 1 || bqAllocs != 1 || dcMals != 0) return 1;
    Obj *d = new (rsx::decc) Obj(2);
    if (!d || d->v != 2 || dcMals != 1 || dcInit != 1 || bqAllocs != 1) return 2;
    Obj *s = new (rsx::static_heap) Obj(3);
    if (!s || s->v != 3 || bqAllocs != 1 || dcMals != 1) return 3;        // neither fake saw it
    Obj *p = new Obj(4);                                                  // the default heap is bqt
    if (!p || bqAllocs != 2 || dcMals != 1) return 4;
    if (b == d || d == s || b == s) return 5;

    // destroy: the destructor runs and the block goes back to the heap it came from
    rsx::destroy(rsx::bqt, b);
    if (dtors != 1 || bqFrees != 1 || dcFrs != 0) return 6;
    rsx::destroy(rsx::decc, d);
    if (dtors != 2 || dcFrs != 1 || bqFrees != 1) return 7;
    rsx::destroy(rsx::static_heap, s);
    if (dtors != 3 || bqFrees != 1 || dcFrs != 1) return 8;
    delete p;                                                             // the default again
    if (dtors != 4 || bqFrees != 2) return 9;
    rsx::destroy(rsx::bqt, static_cast<Obj *>(0));                        // null: nothing
    operator delete(static_cast<void *>(0), rsx::decc);
    if (dtors != 4 || bqFrees != 2 || dcFrs != 1) return 10;
    if (bqBadFrees != 0 || dcBad != 0) return 11;                         // every address went back to the heap that gave it

    // the static arena is its own: the same address again after a free
    void *s1 = new (rsx::static_heap) char[16];
    unsigned a1 = (unsigned)s1;
    operator delete[](s1, rsx::static_heap);
    void *s2 = new (rsx::static_heap) char[16];
    if ((unsigned)s2 != a1) return 12;
    operator delete[](s2, rsx::static_heap);

    // arrays and the nothrow forms
    int *arr = new (rsx::bqt) int[10];
    if (!arr || bqAllocs != 3) return 13;
    arr[9] = 77;
    operator delete[](arr, rsx::bqt);
    if (bqFrees != 3) return 14;
    if (new (rsx::static_heap, rsx::nothrow) char[600] != 0) return 15;   // more than the 512-byte arena
    if (new (rsx::bqt, rsx::nothrow) char[600] != 0) return 16;           // more than the fake's 512 bytes
    if (new (rsx::decc, rsx::nothrow) char[600] != 0) return 17;
    void *ok = new (rsx::decc, rsx::nothrow) char[20];
    if (!ok) return 18;
    operator delete(ok, rsx::decc, rsx::nothrow);

    // plain forms report a lack of memory like plain new does
    if (!trips([] { sink = new (rsx::static_heap) char[600]; })) return 19;
    if (!trips([] { sink = new (rsx::bqt) char[600]; })) return 20;
    if (!trips([] { sink = new (rsx::decc) char[600]; })) return 21;
    if (trips([] { sink = new (rsx::static_heap) char[8]; operator delete(sink, rsx::static_heap); })) return 22;
    return 0;
}
