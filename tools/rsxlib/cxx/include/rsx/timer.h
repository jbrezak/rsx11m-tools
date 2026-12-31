// A one-shot clock tick on an event flag (MARK, in clock ticks), for programs that wait on it together with other flags.  The
// work is MarkTimer's (rsx/marktimer.h) on the fixed flag EFN; the interface is the older bool one.
#ifndef _RSX_TIMER_H
#define _RSX_TIMER_H
#include <rsx/marktimer.h>

namespace rsx {

class Timer {
public:
    enum { EFN = 2 };                  // the flag the tick sets
    Timer() : timer_(EventFlagRef(EFN)) {}
    bool open();                       // reads the clock frequency
    static unsigned long seed();       // from the clock
    bool arm(int ms);                  // one tick after MS (rounded up, at least one)
    bool stop();                       // cancel it and clear the flag
    bool fired();                      // the flag is set now
private:
    MarkTimer timer_;
};

}   // namespace rsx
#endif
