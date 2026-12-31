// What the C1/C2 tests share: the failure hook (rsx::fail), trips(), and halting with a result on the host and the PDP-11.
#ifndef TESTS_CXX_SUPPORT_H
#define TESTS_CXX_SUPPORT_H
#include <rsx/base.h>

#ifdef __pdp11__
extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
static int jb[6];
#define SJ() rsx_sj(jb)
#define LJ() rsx_lj(jb, 1)
#define HALT_WITH(v) __asm__ volatile("mov %0,r0\n\thalt" :: "r"(v))
#else
#include <setjmp.h>
#include <unistd.h>
static jmp_buf jb;
#define SJ() setjmp(jb)
#define LJ() longjmp(jb, 1)
#define HALT_WITH(v) _exit(v)
#endif

static bool armed;
extern "C" void abort() { HALT_WITH(98); for (;;) {} }      // the compiler's trap for code it proved erroneous
namespace rsx {
[[noreturn]] void fail(const char *msg)
{
    if (!armed) {
#ifndef __pdp11__
        const char *p = msg; while (*p) p++;
        if (write(2, msg, p - msg) < 0) {}
        if (write(2, "\n", 1) < 0) {}
#else
        (void)msg;
#endif
        HALT_WITH(99);
        for (;;) {}
    }
    armed = false;
    LJ();
}
}

// Does f end in rsx::fail?
__attribute__((unused)) static bool trips(void (*f)())
{
    armed = true;
    if (SJ() == 0) {
        f();
        armed = false;
        return false;
    }
    return true;
}
#endif
