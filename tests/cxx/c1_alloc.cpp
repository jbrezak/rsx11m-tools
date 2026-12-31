// C1: cxxrt.cpp's operator new/delete on BQTLIB's dynamic memory (the fake of tests/cxx/fake_bqt.cpp stands in for MEMINI, ALLOC and
// FREE) and heapbqt.cpp.  What is checked is the wrapper and the backend: the heap is initialised once and before the first block, plain new is fatal when the
// memory is gone, nothrow new returns 0, delete hands the same address to FREE and never a null.  main returns 0 or the failing check.
#include <rsx/new.h>

extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
extern volatile int bqInits, bqAllocs, bqFrees, bqBadFrees;
extern unsigned short bqLastSize;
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

int main()
{
    if (bqInits != 0) return 1;                                     // nothing is initialised before the first allocation
    unsigned char *a = new unsigned char[10];
    if (!a || bqInits != 1 || bqAllocs != 1) return 2;              // MEMINI first, once
    unsigned char *b = new unsigned char[10];
    if (!b || a == b || bqInits != 1) return 3;
    for (int i = 0; i < 10; i++) { a[i] = 0x11; b[i] = 0x22; }
    for (int i = 0; i < 10; i++) if (a[i] != 0x11 || b[i] != 0x22) return 4;
    unsigned ia = (unsigned)a;
    delete[] a;
    if (bqFrees != 1) return 5;
    unsigned char *c = new unsigned char[10];
    if ((unsigned)c != ia) return 6;                                // the freed block is the system's to hand out again
    delete[] c; delete[] b;
    if (bqFrees != 3 || bqBadFrees != 0) return 7;                  // each address went back to FREE as it was

    delete (int *)0;                                                // a null delete is not passed on
    operator delete((void *)0, 4);
    if (bqFrees != 3) return 8;

    // nothing is asked for 0 bytes: a distinct object is still wanted
    void *z1 = operator new(0), *z2 = operator new(0);
    if (!z1 || !z2 || z1 == z2 || bqLastSize < 1) return 9;
    operator delete(z1, 2); operator delete(z2);

    // the memory runs out: nothrow says so, plain new is fatal, the sizes are passed through
    if (operator new(513, rsx::nothrow) != 0) return 10;
    int calls = bqAllocs;
    if (operator new(65535, rsx::nothrow) != 0 || operator new(32767, rsx::nothrow) != 0) return 11;
    if (bqAllocs != calls) return 12;                               // $RQCB reads n+2 as signed: above 32766 bytes: such requests never reach it
    void *edge = operator new(32766, rsx::nothrow);                 // the fake has 512 bytes: it says no, but the request itself goes through
    if (edge || bqAllocs != calls + 1 || bqLastSize != 32766) return 18;
    if (!trips([] { sink = operator new(600); })) return 13;
    if (trips([] { sink = operator new(8); operator delete(sink); })) return 14;

    void *held[64];
    int n = 0;
    while (n < 64 && (held[n] = operator new(20, rsx::nothrow)) != 0) n++;
    if (n < 8 || n == 64) return 15;
    for (int i = 0; i < n; i++) operator delete(held[i]);
    int m = 0;
    while (m < 64 && (held[m] = operator new[](20, rsx::nothrow)) != 0) m++;
    if (m != n) return 16;                                          // all of it came back
    for (int i = 0; i < m; i++) operator delete[](held[i], 20);
    if (bqInits != 1 || bqBadFrees != 0) return 17;
    return 0;
}
