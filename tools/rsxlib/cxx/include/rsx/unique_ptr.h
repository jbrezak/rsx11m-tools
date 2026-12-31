// UniquePtr<T, Deleter>: the owner of one object.  The deleter is a stateless class with an operator()(T *) that does the
// right release (delete, a pool's free, an overlay-resident routine).  The default calls delete.
#ifndef _RSX_UNIQUE_PTR_H
#define _RSX_UNIQUE_PTR_H
#include <rsx/base.h>

namespace rsx {

template <class T> struct DefaultDelete { void operator()(T *p) const { delete p; } };

template <class T, class D = DefaultDelete<T>> class UniquePtr {
public:
    UniquePtr() : p_(0) {}
    explicit UniquePtr(T *p) : p_(p) {}
    UniquePtr(UniquePtr &&o) : p_(o.release()) {}
    UniquePtr(const UniquePtr &) = delete;
    UniquePtr &operator=(const UniquePtr &) = delete;
    UniquePtr &operator=(UniquePtr &&o) { if (this != &o) reset(o.release()); return *this; }
    ~UniquePtr() { reset(); }

    T *get() const { return p_; }
    T *release() { T *p = p_; p_ = 0; return p; }
    void reset(T *p = 0) { T *old = p_; p_ = p; if (old) D()(old); }
    explicit operator bool() const { return p_ != 0; }
    T &operator*() const { check(); return *p_; }
    T *operator->() const { check(); return p_; }
private:
    void check() const { if (!p_) fail("UniquePtr: empty"); }
    T *p_;
};

}   // namespace rsx
#endif
