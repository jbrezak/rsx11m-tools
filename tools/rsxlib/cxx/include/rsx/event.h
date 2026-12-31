// Event flags: a pool over a range of task-local flags, leases, and a set that is waited on together.
// Executive facts (design section 5.1): flags 1-24 are the task's own, 25-32 and 57-64 belong to the system, 33-56 are common
// to every task, 65-96 group global.  One wait (WTLO$/WFLORS) covers one group of 16 (1-16, 17-32): a pool is one
// group, a set refuses flags of another.
#ifndef _RSX_EVENT_H
#define _RSX_EVENT_H
#include <rsx/exec.h>
#include <rsx/result.h>

namespace rsx {

inline short efnGroup(short efn) { return (short)((efn - 1) / 16); }

class EventFlagRef {
public:
    EventFlagRef() : efn_(0) {}
    explicit EventFlagRef(short efn) : efn_(efn) {}
    short efn() const { return efn_; }
    bool valid() const { return efn_ > 0; }
private:
    short efn_;
};

class EventFlagPool;

class EventFlagLease {
public:
    EventFlagLease() : pool_(0), efn_(0) {}
    EventFlagLease(EventFlagLease &&o) : pool_(o.pool_), efn_(o.efn_) { o.pool_ = 0; o.efn_ = 0; }
    EventFlagLease(const EventFlagLease &) = delete;
    EventFlagLease &operator=(const EventFlagLease &) = delete;
    EventFlagLease &operator=(EventFlagLease &&o) { if (this != &o) { release(); pool_ = o.pool_; efn_ = o.efn_; o.pool_ = 0; o.efn_ = 0; } return *this; }
    ~EventFlagLease() { release(); }

    bool valid() const { return efn_ > 0; }
    short efn() const { return efn_; }
    EventFlagRef ref() const { return EventFlagRef(efn_); }
    // Clear the flag and return it.  Only when no producer (a request, a mark) can still set it: that is the owner's rule.
    void release();
private:
    friend class EventFlagPool;
    EventFlagPool *pool_;
    short efn_;
};

class EventFlagPool {
public:
    // Flags FIRST .. FIRST+COUNT-1: task-local (1-24) and inside one 16-flag group.
    EventFlagPool(short first, Size count) : first_(first), count_(count), used_(0)
    {
        if (first < 1 || count == 0 || count > 16 || first + (short)count - 1 > 24 || efnGroup(first) != efnGroup((short)(first + count - 1)))
            fail("EventFlagPool: range");
    }
    Result<EventFlagLease> reserve()
    {
        for (Size i = 0; i < count_; i++)
            if (!(used_ & bit(i))) {
                used_ |= bit(i);
                EventFlagLease l;
                l.pool_ = this;
                l.efn_ = (short)(first_ + i);
                return Result<EventFlagLease>(move(l));
            }
        return Result<EventFlagLease>(Status(Status::Lib, 11));
    }
    Size available() const { Size n = 0; for (Size i = 0; i < count_; i++) if (!(used_ & bit(i))) n++; return n; }
private:
    friend class EventFlagLease;
    short first_;
    Size count_;
    unsigned short used_;
};

inline void EventFlagLease::release()
{
    if (!pool_)
        return;
    exec::clearEf(efn_);
    pool_->used_ &= (unsigned short)~bit((Size)(efn_ - pool_->first_));
    pool_ = 0; efn_ = 0;
}

// One or two flags of one group, waited for together (WFLORS takes two flags in the adapter that exists; more need a
// verified adapter).  wait() returns a mask: bit 0 for the first flag, bit 1 for the second.
class EventSet {
public:
    EventSet() : n_(0) {}
    Status add(EventFlagRef f)
    {
        if (!f.valid() || n_ == 2)
            return Status(Status::Lib, 12);
        if (n_ == 1 && efnGroup(e_[0]) != efnGroup(f.efn()))
            return Status(Status::Lib, 13);                      // a mixed-group wait aborts the task: refuse it here
        e_[n_++] = f.efn();
        return Status::success();
    }
    Result<unsigned short> wait()
    {
        if (n_ == 0)
            return Result<unsigned short>(Status(Status::Lib, 12));
        short s = n_ == 1 ? exec::waitFor(e_[0]) : exec::waitForAny(e_[0], e_[1]);
        if (s < 0)
            return Result<unsigned short>(Status::fromDsw(s));
        unsigned short mask = 0;
        for (Size i = 0; i < n_; i++) {
            short r = exec::readEf(e_[i]);
            if (r < 0)
                return Result<unsigned short>(Status::fromDsw(r));
            if (r == exec::IS_SET)
                mask |= bit(i);
        }
        return Result<unsigned short>(mask);
    }
    Size size() const { return n_; }
private:
    short e_[2];
    Size n_;
};

}   // namespace rsx
#endif
