// S2b: multiple inheritance, pointers, catch by value, a throw from a catch clause, nested try.  main returns 0 or the failing check.
#include <rsx/seh.h>

#define NOINLINE __attribute__((noinline))
extern "C" void rsx_fatal(int c) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(c + 100)); for (;;) {} }
void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

struct A { int a; virtual ~A() {} };
struct B { int b; virtual ~B() {} };
struct M : A, B { int m; };
struct Pt { int x, y; };

static void throw_m() NOINLINE;
static void throw_m() { M m; m.a = 1; m.b = 2; m.m = 3; throw m; }
static void throw_ptr(const char *s) NOINLINE;
static void throw_ptr(const char *s) { throw s; }
static void throw_pt() NOINLINE;
static void throw_pt() { Pt p = {11, 22}; throw p; }
static void throw_vp(Pt *p) NOINLINE;
static void throw_vp(Pt *p) { throw p; }

static int via_second_base() NOINLINE;
static int via_second_base()
{
    try { throw_m(); } catch (B &b) { return b.b; }     // the second base: the pointer is adjusted
    return -1;
}

static int via_first_base() NOINLINE;
static int via_first_base()
{
    try { throw_m(); } catch (A &a) { return a.a; }
    return -1;
}

static int by_value() NOINLINE;
static int by_value()
{
    try { throw_pt(); } catch (Pt p) { return p.x + p.y; }
    return -1;
}

static int pointer() NOINLINE;
static int pointer()
{
    try { throw_ptr("hi"); } catch (const char *s) { return s[0] == 'h' && s[1] == 'i'; }
    return -1;
}

static int to_void_pointer() NOINLINE;
static int to_void_pointer()
{
    Pt p = {4, 5};
    try { throw_vp(&p); } catch (void *q) { return q == &p; }
    return -1;
}

static int pointer_is_not_class() NOINLINE;
static int pointer_is_not_class()
{
    try { try { throw_ptr("x"); } catch (Pt &) { return -1; } } catch (const char *) { return 1; }
    return -1;
}

static int nested() NOINLINE;
static int nested()
{
    int r = 0;
    try {
        try { throw 1; } catch (int) { r += 1; throw 'c'; }     // a new exception from a handler, the first one ends
    } catch (char c) { r += c == 'c' ? 10 : 100; }
    return r;
}

static int caught_twice() NOINLINE;
static int caught_twice()
{
    int r = 0;
    for (int i = 0; i < 6; i++) {
        try { throw i; } catch (int e) {
            try { throw e + 1; } catch (int f) { r += f; }
        }
    }
    return r;                                                   // 1+2+3+4+5+6
}

int main()
{
    if (via_second_base() != 2) return 1;
    if (via_first_base() != 1) return 2;
    if (by_value() != 33) return 3;
    if (pointer() != 1) return 4;
    if (to_void_pointer() != 1) return 5;
    if (pointer_is_not_class() != 1) return 6;
    if (nested() != 11) return 7;
    if (caught_twice() != 21) return 8;
    if (rsx_top != 0) return 9;
    return 0;
}
