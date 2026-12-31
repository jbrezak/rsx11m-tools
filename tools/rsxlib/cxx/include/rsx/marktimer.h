// MarkTimer: a one-shot clock tick on a leased event flag (MARK).  The tick count comes from ticksFor, so a long wait is refused
// instead of wrapping.  The flag is set when it fires; stop() cancels a pending mark and clears the flag.
#ifndef _RSX_MARKTIMER_H
#define _RSX_MARKTIMER_H
#include <rsx/event.h>
#include <rsx/ticks.h>

namespace rsx {

class MarkTimer {
public:
    explicit MarkTimer(EventFlagRef efn) : efn_(efn), tps_(0), armed_(false) {}
    MarkTimer(const MarkTimer &) = delete;
    MarkTimer &operator=(const MarkTimer &) = delete;
    ~MarkTimer() { stop(); }

    Status open()
    {
        short t = exec::ticksPerSecond();
        if (t <= 0)
            return Status(Status::Lib, 1);
        tps_ = t;
        return Status::success();
    }
    Status arm(unsigned long ms)
    {
        short ticks;
        if (tps_ <= 0)
            return Status(Status::Lib, 3);                       // not opened
        if (armed_)
            return Status(Status::Lib, 4);
        Status s = ticksFor(ms, tps_, &ticks);
        if (!s.ok())
            return s;
        exec::clearEf(efn_.efn());
        s = Status::fromDsw(exec::mark(efn_.efn(), ticks));
        if (s.ok())
            armed_ = true;
        return s;
    }
    // Cancel and clear.  The status of CANMT is returned as it is (the flag is cleared and the timer is no longer armed
    // whatever it says: a mark that already fired may be reported as an error, which QIOPRB records, design section 12).
    Status stop()
    {
        if (!armed_)
            return Status::success();
        short c = exec::cancelMark(efn_.efn());
        exec::clearEf(efn_.efn());
        armed_ = false;
        return c >= 0 ? Status::success() : Status::fromDsw(c);
    }
    bool fired() const { return exec::readEf(efn_.efn()) == exec::IS_SET; }
    bool armed() const { return armed_; }
private:
    EventFlagRef efn_;
    short tps_;
    bool armed_;
};

}   // namespace rsx
#endif
