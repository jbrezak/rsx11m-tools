// RingBuffer<T, N>: a fixed queue, no allocation.  A full queue refuses the push (returns false) and the caller decides; it is
// not synchronised: a producer in an AST and a consumer in the task need an AST guard around the consumer's calls (C3).
// T is default constructible and assignable (the slots exist all the time).
#ifndef _RSX_RING_H
#define _RSX_RING_H
#include <rsx/base.h>

namespace rsx {

template <class T, Size N> class RingBuffer {
    static_assert(N > 0 && N <= 32767, "RingBuffer: capacity");
public:
    RingBuffer() : head_(0), count_(0) {}
    Size size() const { return count_; }
    Size capacity() const { return N; }
    bool empty() const { return count_ == 0; }
    bool full() const { return count_ == N; }
    void clear() { head_ = count_ = 0; }

    bool push(const T &v)
    {
        if (count_ == N)
            return false;
        buf_[wrap(head_, count_)] = v;
        count_++;
        return true;
    }
    // The oldest entry is dropped to make room; true when something was dropped.
    bool pushOverwrite(const T &v)
    {
        bool dropped = count_ == N;
        if (dropped) { head_ = wrap(head_, 1); count_--; }
        push(v);
        return dropped;
    }
    bool pop(T &out)
    {
        if (count_ == 0)
            return false;
        out = buf_[head_];
        head_ = wrap(head_, 1);
        count_--;
        return true;
    }
    T &front() { if (!count_) fail("RingBuffer: empty"); return buf_[head_]; }
    const T &front() const { if (!count_) fail("RingBuffer: empty"); return buf_[head_]; }
    T &at(Size i) { if (i >= count_) fail("RingBuffer: index"); return buf_[wrap(head_, i)]; }
private:
    static Size wrap(Size a, Size b) { return Size(a >= N - b ? a - (N - b) : a + b); }     // (a + b) mod N without overflow
    T buf_[N];
    Size head_, count_;
};

}   // namespace rsx
#endif
