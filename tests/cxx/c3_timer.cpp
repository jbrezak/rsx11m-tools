// C3: rsx::Timer (a one-shot tick on event flag 2) and the clock seed, on the fake executive.  Host and PDP-11 (simh).
// main returns 0 or the number of the failing check.
#include "support.h"
#include "fake_exec.h"
#include <rsx/timer.h>
#include <rsx/tty.h>
#include <rsx/new.h>
#ifndef __pdp11__
#include <stdlib.h>
void *operator new(unsigned long n, const rsx::NoThrow &) noexcept { return malloc(n); }   // the PDP-11 build links cxxrt
#endif

int main()
{
    using rsx::Timer;
    fake::reset();
    {
        Timer t;
        if (!t.open()) return 1;
        if (t.fired()) return 2;
        if (!t.arm(250) || fake::lastMarkTicks != 15) return 3;       // 250 ms at 60 ticks a second, rounded up
        if (t.fired()) return 4;
        fake::fireMark(Timer::EFN);
        if (!t.fired()) return 5;
        if (!t.stop() || t.fired()) return 6;                         // stop clears the flag
        if (!t.arm(1) || fake::lastMarkTicks != 1) return 7;          // one millisecond is one tick, not none
        if (!t.stop() || fake::markPending[Timer::EFN]) return 8;     // and cancels a pending mark
    }
    fake::reset();
    fake::cfg.tps = 0;                                                // the clock cannot be read
    {
        Timer t;
        if (t.open()) return 9;
        if (t.arm(100)) return 10;                                    // not opened: refused
    }
    fake::reset();
    fake::cfg.markDsw = -4;
    {
        Timer t;
        if (!t.open() || t.arm(100)) return 11;                       // the executive refuses the mark
    }
    fake::reset();
    fake::clockNow[3] = 1; fake::clockNow[4] = 2; fake::clockNow[5] = 3; fake::clockNow[6] = 4;
    if (Timer::seed() != 15249412UL) return 12;                       // ((1 * 60 + 2) * 60 + 3) << 12 | 4
    fake::clockDsw = -2;
    if (Timer::seed() != 1UL) return 13;
    fake::clockDsw = 1;
    fake::clockNow[3] = 1; fake::clockNow[4] = 2; fake::clockNow[5] = 3; fake::clockNow[6] = 4;
    rsx::Tty tty; if (tty.seed() != 15249412UL) return 14;                  // the terminal class gives the same seed
    return 0;
}
