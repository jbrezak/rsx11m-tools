// Time to clock ticks without losing bits: (ms * ticksPerSecond + 999) / 1000 in 32 bits, refused when it does not fit MARK's
// 15-bit magnitude.  A tick count of 0 would mean "now"; a request for any wait is at least one tick.
#ifndef _RSX_TICKS_H
#define _RSX_TICKS_H
#include <rsx/exec.h>
#include <rsx/status.h>

namespace rsx {

// 0 for ok and *ticks set; Status(Lib, 1) for a tick rate that is not positive; Status(Lib, 2) for a wait too long to mark.
// A seed from the clock (hours, minutes, seconds, ticks): the same value Tty and Timer have always given.  1 when the clock cannot be read.
inline unsigned long timeSeed()
{
    short now[8];
    if (exec::getTime(now) < 0)
        return 1UL;
    return ((((unsigned long)now[3] * 60 + (unsigned long)now[4]) * 60 + (unsigned long)now[5]) << 12) | (unsigned long)now[6];
}

inline Status ticksFor(unsigned long ms, short ticksPerSecond, short *ticks)
{
    if (ticksPerSecond <= 0)
        return Status(Status::Lib, 1);
    unsigned long t = (ms * (unsigned long)(unsigned short)ticksPerSecond + 999UL) / 1000UL;
    if (ms != 0 && ms > 0xffffffffUL / (unsigned long)(unsigned short)ticksPerSecond)
        return Status(Status::Lib, 2);                  // the product itself overflowed 32 bits
    if (t > 32767UL)
        return Status(Status::Lib, 2);
    if (t == 0)
        t = 1;
    *ticks = (short)t;
    return Status::success();
}

}   // namespace rsx
#endif
