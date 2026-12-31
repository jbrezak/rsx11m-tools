// Span<T> (a pointer and a 16-bit length, not owning) and Array<T, N> (a fixed array).  Indexes are checked; sub-ranges
// are checked without adding the offset to the length, which would wrap at 65535.
#ifndef _RSX_SPAN_H
#define _RSX_SPAN_H
#include <rsx/base.h>

namespace rsx {

template <class T> class Span {
public:
    Span() : p_(0), n_(0) {}
    Span(T *p, Size n) : p_(p), n_(n) { if (!p && n) fail("Span: null with a length"); }
    template <Size N> Span(T (&a)[N]) : p_(a), n_(N) {}

    T *data() const { return p_; }
    Size size() const { return n_; }
    bool empty() const { return n_ == 0; }
    T *begin() const { return p_; }
    T *end() const { return p_ + n_; }
    T &operator[](Size i) const { if (i >= n_) fail("Span: index"); return p_[i]; }

    Span first(Size n) const { if (n > n_) fail("Span: first"); return Span(p_, n); }
    Span last(Size n) const { if (n > n_) fail("Span: last"); return Span(p_ + (n_ - n), n); }
    Span subspan(Size off, Size n) const
    {
        if (off > n_ || n > Size(n_ - off))
            fail("Span: subspan");
        return Span(p_ + off, n);
    }
    Span subspan(Size off) const { if (off > n_) fail("Span: subspan"); return Span(p_ + off, Size(n_ - off)); }
    Span<const T> asConst() const { return Span<const T>(p_, n_); }
private:
    T *p_;
    Size n_;
};

template <class T, Size N> struct Array {
    static_assert(N == 0 || (unsigned long)N * sizeof(T) <= 0xffffUL, "Array: larger than a 16-bit address space");
    T v[N ? N : 1];

    constexpr Size size() const { return N; }
    T *data() { return v; }
    const T *data() const { return v; }
    T *begin() { return v; }
    T *end() { return v + N; }
    const T *begin() const { return v; }
    const T *end() const { return v + N; }
    T &operator[](Size i) { if (i >= N) fail("Array: index"); return v[i]; }
    const T &operator[](Size i) const { if (i >= N) fail("Array: index"); return v[i]; }
    void fill(const T &x) { for (Size i = 0; i < N; i++) v[i] = x; }
    Span<T> span() { return Span<T>(v, N); }
    Span<const T> span() const { return Span<const T>(v, N); }
};

}   // namespace rsx
#endif
