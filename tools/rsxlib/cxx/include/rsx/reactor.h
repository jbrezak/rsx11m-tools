// Reactor<N>: waits on the event flags of up to N sources at once and runs their callbacks in task state (design section 6.3).
// A source is a flag and a Delegate<void()>; the flag is set by a completed request, a mark, or an AST routine posting to an
// AstQueue.  All sources are flags of ONE 16-flag group (one WTLO$ covers one group): the second source from another group
// is refused.  Callbacks are not signals about data, they are hints to look: a callback must find out what happened from its
// own authoritative state (a request's status block, a queue), because
//   * the flag is cleared BEFORE the callback runs, so anything that completes while it runs sets the flag again and is seen by
//     the next pass: nothing is lost, and a spurious call is possible and harmless;
//   * several flags set together are served in rotation from the one after the last served, so a busy source cannot starve
//     the others.
// A timeout is a source too: add a MarkTimer's flag and look at timer.fired() in its callback.
#ifndef _RSX_REACTOR_H
#define _RSX_REACTOR_H
#include <rsx/delegate.h>
#include <rsx/event.h>

namespace rsx {

template <Size N> class Reactor {
    static_assert(N > 0 && N <= 16, "Reactor: one 16-flag group");
public:
    typedef Delegate<void()> Callback;
    Reactor() : group_(-1), next_(0), stop_(false) { for (Size i = 0; i < N; i++) src_[i].efn = 0; }
    Reactor(const Reactor &) = delete;
    Reactor &operator=(const Reactor &) = delete;

    // *token names the source for remove().  Refused: a flag of another group (Lib 50), an empty or duplicate flag (Lib 51),
    // no room (Lib 52).
    Status add(EventFlagRef flag, Callback cb, Size *token = 0)
    {
        if (!flag.valid() || !cb || flag.efn() > 64)
            return Status(Status::Lib, 51);
        if (group_ >= 0 && efnGroup(flag.efn()) != group_)
            return Status(Status::Lib, 50);
        for (Size i = 0; i < N; i++)
            if (src_[i].efn == flag.efn())
                return Status(Status::Lib, 51);
        for (Size i = 0; i < N; i++)
            if (src_[i].efn == 0) {
                src_[i].efn = flag.efn();
                src_[i].cb = cb;
                group_ = efnGroup(flag.efn());
                if (token)
                    *token = i;
                return Status::success();
            }
        return Status(Status::Lib, 52);
    }
    Status remove(Size token)
    {
        if (token >= N || src_[token].efn == 0)
            return Status(Status::Lib, 51);
        src_[token].efn = 0;
        bool any = false;
        for (Size i = 0; i < N; i++)
            if (src_[i].efn) any = true;
        if (!any)
            group_ = -1;
        return Status::success();
    }
    Size sources() const { Size n = 0; for (Size i = 0; i < N; i++) if (src_[i].efn) n++; return n; }

    // One pass: with BLOCK, wait until some source's flag is set; then serve the set ones (each once) in rotation.  Returns how
    // many callbacks ran (0 when not blocking and nothing was set).
    Result<Size> runOnce(bool block = true)
    {
        if (group_ < 0)
            return Result<Size>(Status(Status::Lib, 53));          // nothing to wait for
        unsigned short flags[4];
        for (;;) {
            short s = exec::readFlags(flags);
            if (s != 1)
                return Result<Size>(Status::fromDsw(s));
            if (anySet(flags) || !block)
                break;
            s = exec::waitMask(group_, mask());
            if (s != 1)
                return Result<Size>(Status::fromDsw(s));
        }
        Size ran = 0;
        Size start = next_;
        for (Size k = 0; k < N; k++) {
            Size i = (Size)((start + k) % N);
            if (src_[i].efn == 0 || !isSet(flags, src_[i].efn))
                continue;
            exec::clearEf(src_[i].efn);          // before the callback: a completion during it sets the flag again
            next_ = (Size)((i + 1) % N);
            src_[i].cb();
            ran++;
            if (stop_)
                break;
        }
        return Result<Size>(ran);
    }

    // Until stop().  Returns the status that ended it (success after stop()).
    Status run()
    {
        stop_ = false;
        while (!stop_) {
            Result<Size> r = runOnce(true);
            if (!r.ok())
                return r.status();
        }
        return Status::success();
    }
    void stop() { stop_ = true; }                // from a callback (task state)
private:
    static bool isSet(const unsigned short *f, short efn) { Size i = (Size)(efn - 1); return (f[i / 16] & bit(i % 16)) != 0; }
    bool anySet(const unsigned short *f) const
    {
        for (Size i = 0; i < N; i++)
            if (src_[i].efn && isSet(f, src_[i].efn)) return true;
        return false;
    }
    unsigned short mask() const
    {
        unsigned short m = 0;
        for (Size i = 0; i < N; i++)
            if (src_[i].efn) m |= bit((Size)((src_[i].efn - 1) % 16));
        return m;
    }
    struct Source { short efn; Callback cb; };
    Source src_[N];
    short group_;
    Size next_;
    bool stop_;
};

}   // namespace rsx
#endif
