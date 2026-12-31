// C1: the "static" heap backend (heapstat.cpp, built with -DRSX_HEAP_WORDS=256: a 512 byte arena) under operator new/delete on the PDP-11.  main returns 0 or the failing check.
#include <rsx/new.h>

extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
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
static int fill(unsigned char *p, int n, int v) { for (int i = 0; i < n; i++) p[i] = (unsigned char)v; return n; }
static bool is(unsigned char *p, int n, int v) { for (int i = 0; i < n; i++) if (p[i] != v) return false; return true; }

int main()
{
    unsigned char *a = new unsigned char[10];
    unsigned char *b = new unsigned char[10];
    if (!a || !b || a == b || ((unsigned)a & 1) || ((unsigned)b & 1)) return 1;
    fill(a, 10, 0x11); fill(b, 10, 0x22);
    if (!is(a, 10, 0x11) || !is(b, 10, 0x22)) return 2;            // no overlap
    unsigned ia = (unsigned)a;                                      // as a number: the compiler may assume a new pointer is not an old one
    delete[] a;
    unsigned char *c = new unsigned char[10];
    if ((unsigned)c != ia) return 3;                                           // the freed block comes back
    delete[] c; delete[] b;

    // the size that used to wrap: (65535 + 1) & ~1 == 0 gave a 2-byte block
    if (operator new(65535, rsx::nothrow) != 0) return 4;
    if (operator new(65534, rsx::nothrow) != 0) return 5;
    if (operator new(0xfffc, rsx::nothrow) != 0) return 6;
    if (operator new(513, rsx::nothrow) != 0) return 7;             // more than the arena
    if (!trips([] { sink = operator new(65535); })) return 8;       // plain new: fatal, not a bogus block

    void *z1 = operator new(0), *z2 = operator new(0);
    if (!z1 || !z2 || z1 == z2) return 9;
    operator delete(z1); operator delete(z2);

    // run it dry and give everything back: the same number comes out again
    void *held[64];
    int n1 = 0, n2 = 0;
    while (n1 < 64 && (held[n1] = operator new(20, rsx::nothrow)) != 0) n1++;
    if (n1 < 8 || n1 == 64) return 10;
    for (int i = 0; i < n1; i++) operator delete(held[i]);
    while (n2 < 64 && (held[n2] = operator new(20, rsx::nothrow)) != 0) n2++;
    if (n2 != n1) return 11;
    for (int i = 0; i < n2; i++) operator delete(held[i]);

    // a big block that is split
    void *big = operator new(400, rsx::nothrow);
    if (!big) return 12;
    operator delete(big);
    void *s1 = operator new(100, rsx::nothrow), *s2 = operator new(100, rsx::nothrow), *s3 = operator new(100, rsx::nothrow);
    if (!s1 || !s2 || !s3 || s1 == s2 || s2 == s3) return 13;
    operator delete(s1); operator delete(s2); operator delete(s3);

    operator delete((void *)0);                                     // fine
    if (!trips([] { void *p = operator new(8); operator delete(p); operator delete(p); })) return 14;   // twice
    if (!trips([] { char x[8]; operator delete(x); })) return 15;   // not ours
    if (!trips([] { operator delete(reinterpret_cast<void *>(0x7)); })) return 16;
    return 0;
}
