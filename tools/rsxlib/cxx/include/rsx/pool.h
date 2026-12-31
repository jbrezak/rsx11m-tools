// Fixed storage with stable addresses, no allocation.
//   StaticPool<T, N>    N slots of T; alloc() builds one, free() destroys it; an Id (slot + generation) goes stale when the
//                       slot is freed, so a late completion naming a freed slot is recognised and ignored.
//   BufferPool<Size, N> N blocks of Size bytes, word aligned, the same ids.
//   Arena<Bytes>        bump allocation, released all at once; the size checks cannot wrap.
// Storage that an I/O request or an AST can still reach must not be freed: that is the owner's rule (design section 5.2).
#ifndef _RSX_POOL_H
#define _RSX_POOL_H
#include <rsx/base.h>

namespace rsx {

struct PoolId {
    Size slot;
    Size gen;
    bool operator==(const PoolId &o) const { return slot == o.slot && gen == o.gen; }
    static PoolId none() { PoolId i = {0xffff, 0}; return i; }
};

template <class T, Size N> class StaticPool {
    static_assert(N > 0 && N < 0xffff, "StaticPool: capacity");
    static_assert((unsigned long)N * sizeof(T) <= 0xffffUL, "StaticPool: larger than a 16-bit address space");
public:
    StaticPool() : used_(0) { for (Size i = 0; i < N; i++) { slot_[i].gen = 1; slot_[i].live = false; } }
    ~StaticPool() { for (Size i = 0; i < N; i++) if (slot_[i].live) destroy(slot_[i].s.ptr()); }
    StaticPool(const StaticPool &) = delete;
    StaticPool &operator=(const StaticPool &) = delete;

    Size capacity() const { return N; }
    Size used() const { return used_; }

    // 0 when the pool is full.
    template <class... A> T *alloc(A &&...a)
    {
        for (Size i = 0; i < N; i++)
            if (!slot_[i].live) {
                T *p = construct<T>(slot_[i].s.ptr(), forward<A>(a)...);
                slot_[i].live = true;
                used_++;
                return p;
            }
        return 0;
    }
    void free(T *p)
    {
        Size i = indexOf(p);
        if (i == 0xffff || !slot_[i].live)
            fail("StaticPool: bad or double free");
        destroy(p);
        slot_[i].live = false;
        if (++slot_[i].gen == 0)            // generation 0 is never handed out
            slot_[i].gen = 1;
        used_--;
    }
    PoolId idOf(T *p) const
    {
        Size i = indexOf(p);
        if (i == 0xffff || !slot_[i].live)
            return PoolId::none();
        PoolId id = {i, slot_[i].gen};
        return id;
    }
    // The object an id names, or 0 when it was freed (or its slot reused) since.
    T *get(PoolId id)
    {
        if (id.slot >= N || !slot_[id.slot].live || slot_[id.slot].gen != id.gen)
            return 0;
        return slot_[id.slot].s.ptr();
    }
    bool owns(const T *p) const { return indexOf(p) != 0xffff; }
private:
    struct Slot { Storage<T> s; Size gen; bool live; };
    Size indexOf(const T *p) const
    {
        for (Size i = 0; i < N; i++)            // no pointer arithmetic across the array: slot sizes need not divide evenly
            if (p == slot_[i].s.ptr())
                return i;
        return 0xffff;
    }
    Slot slot_[N];
    Size used_;
};

template <Size Bytes> struct Block { unsigned short w[(Bytes + 1) / 2]; };

template <Size Bytes, Size N> class BufferPool {
public:
    void *alloc() { Block<Bytes> *b = pool_.alloc(); return b ? b->w : 0; }
    void free(void *p) { pool_.free(reinterpret_cast<Block<Bytes> *>(p)); }
    PoolId idOf(void *p) const { return pool_.idOf(reinterpret_cast<Block<Bytes> *>(p)); }
    void *get(PoolId id) { Block<Bytes> *b = pool_.get(id); return b ? b->w : 0; }
    Size blockSize() const { return Bytes; }
    Size used() const { return pool_.used(); }
    Size capacity() const { return N; }
private:
    StaticPool<Block<Bytes>, N> pool_;
};

template <Size Bytes> class Arena {
public:
    Arena() : used_(0) {}
    // n bytes aligned to ALIGN (a power of two, at most 2 here), or 0.
    void *alloc(Size n, Size align = 2)
    {
        Size pad = Size(used_ & (align - 1)) ? Size(align - (used_ & (align - 1))) : 0;
        if (pad > Bytes - used_ || n > Size(Bytes - used_ - pad))
            return 0;
        void *p = buf() + used_ + pad;
        used_ = Size(used_ + pad + n);
        return p;
    }
    void reset() { used_ = 0; }
    Size used() const { return used_; }
    Size left() const { return Size(Bytes - used_); }
private:
    unsigned short wbuf_[(Bytes + 1) / 2];
    unsigned char *buf() { return reinterpret_cast<unsigned char *>(wbuf_); }
    Size used_;
};

}   // namespace rsx
#endif
