// rsx::Timer: see include/rsx/timer.h.  The mark and the tick conversion are MarkTimer's (rsx/marktimer.h) on event flag 2.
#include <rsx/timer.h>

namespace rsx {

bool Timer::open() { return timer_.open().ok(); }
unsigned long Timer::seed() { return timeSeed(); }
bool Timer::arm(int ms) { return ms >= 0 && timer_.arm((unsigned long)ms).ok(); }
bool Timer::stop() { return timer_.stop().ok(); }
bool Timer::fired() { return exec::readEf(EFN) == exec::IS_SET; }

}   // namespace rsx
