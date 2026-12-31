// Optional<T>: a T that may not be there, stored in place (no allocation).  Reading an empty one is a failed contract.
#ifndef _RSX_OPTIONAL_H
#define _RSX_OPTIONAL_H
#include <rsx/base.h>

namespace rsx {

template <class T> class Optional {
public:
    Optional() : has_(false) {}
    Optional(const T &v) : has_(true) { construct<T>(s_.ptr(), v); }
    Optional(T &&v) : has_(true) { construct<T>(s_.ptr(), move(v)); }
    Optional(const Optional &o) : has_(false) { if (o.has_) { construct<T>(s_.ptr(), *o.s_.ptr()); has_ = true; } }
    Optional(Optional &&o) : has_(false) { if (o.has_) { construct<T>(s_.ptr(), move(*o.s_.ptr())); has_ = true; } }
    ~Optional() { reset(); }

    Optional &operator=(const Optional &o)
    {
        if (this != &o) { reset(); if (o.has_) { construct<T>(s_.ptr(), *o.s_.ptr()); has_ = true; } }
        return *this;
    }
    Optional &operator=(Optional &&o)
    {
        if (this != &o) { reset(); if (o.has_) { construct<T>(s_.ptr(), move(*o.s_.ptr())); has_ = true; } }
        return *this;
    }

    template <class... A> T &emplace(A &&...a)
    {
        reset();
        construct<T>(s_.ptr(), forward<A>(a)...);
        has_ = true;
        return *s_.ptr();
    }
    void reset() { if (has_) { has_ = false; destroy(s_.ptr()); } }

    bool hasValue() const { return has_; }
    bool has_value() const { return has_; }          // the standard's spelling
    explicit operator bool() const { return has_; }
    T &value() { check(); return *s_.ptr(); }
    const T &value() const { check(); return *s_.ptr(); }
    T &operator*() { return value(); }
    const T &operator*() const { return value(); }
    T *operator->() { return &value(); }
    const T *operator->() const { return &value(); }
    T valueOr(const T &d) const { return has_ ? *s_.ptr() : d; }
    T value_or(const T &d) const { return has_ ? *s_.ptr() : d; }
private:
    void check() const { if (!has_) fail("Optional: empty"); }
    Storage<T> s_;
    bool has_;
};

}   // namespace rsx
#endif
