// AstTimer: a one-shot MARK whose AST runs a lambda when the time is up (rsx/ast.h AstLambda on the kind AstMark, key = the event
// flag).  The flag is set as well, so a Reactor on it works too.  The lambda runs in AST state (no allocation, waits, exceptions); it takes
// the key or nothing.  stop() cancels a pending mark.  The object has to outlive the mark.
//     rsx::AstTimer tick(flag, [&] { ticks++; });
//     tick.open(); tick.start(250);
#ifndef _RSX_ASTTIMER_H
#define _RSX_ASTTIMER_H
#include <rsx/ast.h>
#include <rsx/ticks.h>

namespace rsx {

template <class F> class AstTimer {
public:
    AstTimer(EventFlagRef efn, F f) : efn_(efn), tps_(0), armed_(false), ast_(AstMark, (const void *)(__UINTPTR_TYPE__)(unsigned short)efn.efn(), f) {}
    AstTimer(const AstTimer &) = delete;
    AstTimer &operator=(const AstTimer &) = delete;
    ~AstTimer() { stop(); }

    Status open()
    {
        if (!ast_.status().ok())
            return ast_.status();
        short t = exec::ticksPerSecond();
        if (t <= 0)
            return Status(Status::Lib, 1);
        tps_ = t;
        return Status::success();
    }
    Status start(unsigned long ms)
    {
        short ticks;
        if (tps_ <= 0)
            return Status(Status::Lib, 3);                   // not opened
        if (armed_)
            return Status(Status::Lib, 4);
        Status s = ticksFor(ms, tps_, &ticks);
        if (!s.ok())
            return s;
        exec::clearEf(efn_.efn());
        s = Status::fromDsw(exec::markAst(efn_.efn(), ticks));
        if (s.ok())
            armed_ = true;
        return s;
    }
    Status stop()
    {
        if (!armed_)
            return Status::success();
        short c = exec::cancelMark(efn_.efn());
        armed_ = false;
        return c >= 0 ? Status::success() : Status::fromDsw(c);
    }
    // After the lambda ran (or the flag shows it did) the timer can be started again.
    void rearm() { armed_ = false; }
    bool armed() const { return armed_; }
private:
    EventFlagRef efn_;
    short tps_;
    bool armed_;
    AstLambda<F> ast_;
};
template <class F> AstTimer(EventFlagRef, F) -> AstTimer<F>;

}   // namespace rsx
#endif
