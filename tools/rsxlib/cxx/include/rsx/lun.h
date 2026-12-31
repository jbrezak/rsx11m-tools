// LunPool / LunLease / LunRef: task LUNs handed out from a range the build chose (design decision D2; section 5.1), never
// picked by the library.  A lease returns its LUN to the pool when it ends.  If a device must be put back (the LUN was assigned
// for the lease and the program's own device is known), say so with restoreTo(): the lease reassigns it first, and when that
// fails the LUN is NOT returned to the pool (quarantined: nobody gets a LUN in an unknown state).
#ifndef _RSX_LUN_H
#define _RSX_LUN_H
#include <rsx/exec.h>
#include <rsx/result.h>

namespace rsx {

class LunRef {
public:
    LunRef() : lun_(0) {}
    explicit LunRef(short lun) : lun_(lun) {}
    short lun() const { return lun_; }
    bool valid() const { return lun_ > 0; }
private:
    short lun_;
};

class LunPool;

class LunLease {
public:
    LunLease() : pool_(0), lun_(0), restore_(false), runit_(0) { rdev_[0] = rdev_[1] = 0; }
    LunLease(LunLease &&o) : pool_(o.pool_), lun_(o.lun_), restore_(o.restore_)
    {
        rdev_[0] = o.rdev_[0]; rdev_[1] = o.rdev_[1]; runit_ = o.runit_;
        o.pool_ = 0; o.lun_ = 0; o.restore_ = false;
    }
    LunLease(const LunLease &) = delete;
    LunLease &operator=(const LunLease &) = delete;
    LunLease &operator=(LunLease &&o) { if (this != &o) { release(); new (detail::Here(), this) LunLease(move(o)); } return *this; }
    ~LunLease() { release(); }

    bool valid() const { return lun_ > 0; }
    short lun() const { return lun_; }
    LunRef ref() const { return LunRef(lun_); }
    Status assign(const char *dev, short unit) { return Status::fromDsw(exec::assign(lun_, dev, unit)); }
    void restoreTo(const char *dev, short unit) { rdev_[0] = dev[0]; rdev_[1] = dev[1]; runit_ = unit; restore_ = true; }
    // Give the LUN back now; on a failed restore it stays reserved and the lease keeps it (so release() can be retried).
    Status release();
private:
    friend class LunPool;
    LunPool *pool_;
    short lun_;
    bool restore_;
    char rdev_[2];
    short runit_;
};

class LunPool {
public:
    // LUNs FIRST .. FIRST+COUNT-1 (COUNT at most 16).
    LunPool(short first, Size count) : first_(first), count_(count), used_(0)
    {
        if (first < 1 || count == 0 || count > 16)
            fail("LunPool: range");
    }
    Result<LunLease> reserve()
    {
        for (Size i = 0; i < count_; i++)
            if (!(used_ & bit(i))) {
                used_ |= bit(i);
                LunLease l;
                l.pool_ = this;
                l.lun_ = (short)(first_ + i);
                return Result<LunLease>(move(l));
            }
        return Result<LunLease>(Status(Status::Lib, 10));          // none left
    }
    Size available() const { Size n = 0; for (Size i = 0; i < count_; i++) if (!(used_ & bit(i))) n++; return n; }
    bool owns(short lun) const { return lun >= first_ && lun < first_ + (short)count_; }
private:
    friend class LunLease;
    void give(short lun) { used_ &= (unsigned short)~bit((Size)(lun - first_)); }
    short first_;
    Size count_;
    unsigned short used_;
};

inline Status LunLease::release()
{
    if (!pool_)
        return Status::success();
    if (restore_) {
        Status s = Status::fromDsw(exec::assign(lun_, rdev_, runit_));
        if (!s.ok())
            return s;
    }
    pool_->give(lun_);
    pool_ = 0; lun_ = 0; restore_ = false;
    return Status::success();
}

}   // namespace rsx
#endif
