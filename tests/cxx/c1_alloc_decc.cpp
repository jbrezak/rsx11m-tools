// C1: the "decc" heap backend (heapdecc.cpp) under operator new/delete on the PDP-11, against tests/cxx/fake_decc.cpp standing in for
// C$INIT, G$MAL and G$FRE.  What is checked: C$INIT runs once and before the first malloc, sizes and addresses pass through, a null
// delete reaches nothing, plain new is fatal when malloc says 0, nothrow new returns 0.  main returns 0 or the failing check.
#include <rsx/new.h>

extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
extern volatile int dcInit, dcMals, dcFrs, dcBad, dcEarly;
extern unsigned dcLast;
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
    if (dcInit != 0) return 1;                                     // nothing before the first allocation
    unsigned char *a = new unsigned char[10];
    if (!a || dcInit != 1 || dcMals != 1 || dcEarly != 0 || dcLast != 10) return 2;
    unsigned char *b = new unsigned char[10];
    if (!b || a == b || dcInit != 1) return 3;
    for (int i = 0; i < 10; i++) { a[i] = 0x11; b[i] = 0x22; }
    for (int i = 0; i < 10; i++) if (a[i] != 0x11 || b[i] != 0x22) return 4;
    unsigned ia = (unsigned)a;
    delete[] a;
    if (dcFrs != 1) return 5;
    unsigned char *c = new unsigned char[10];
    if ((unsigned)c != ia) return 6;
    delete[] c; delete[] b;
    if (dcFrs != 3 || dcBad != 0) return 7;
    delete (int *)0;
    if (dcFrs != 3) return 8;
    void *z = operator new(0);
    if (!z || dcLast != 2) return 9;                                // the wrapper asks for at least 2 bytes
    operator delete(z);
    if (operator new(513, rsx::nothrow) != 0) return 10;
    if (operator new(65535, rsx::nothrow) != 0 || dcLast != 65535) return 11;
    if (!trips([] { sink = operator new(600); })) return 12;
    if (trips([] { sink = operator new(8); operator delete(sink); })) return 13;
    if (dcInit != 1 || dcBad != 0) return 14;
    return 0;
}
