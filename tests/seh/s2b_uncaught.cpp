// S2b: an exception no frame takes ends the task through rsx_fatal(RSX_FATAL_UNCAUGHT).  rsx_fatal here halts with R0 = its code.
#include <rsx/seh.h>

extern "C" void rsx_fatal(int c) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(c)); for (;;) {} }

static void f() __attribute__((noinline));
static void f() { throw 1; }

int main()
{
    try { f(); } catch (long) { return 1; }
    return 0;
}
