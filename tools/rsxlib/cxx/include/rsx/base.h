// Basics the rsx value types share (design: doc/RSXTL-design.md, section 4).
// Freestanding: no standard headers; builds with -fno-exceptions -fno-rtti, C++17.  The same headers are tested on the
// host (with the 16-bit Size, so overflow checks behave the same) and on the PDP-11.
#ifndef _RSX_BASE_H
#define _RSX_BASE_H

namespace rsx {

typedef unsigned short Size;            // every length, index and count: 16 bits on the host too

// A failed contract check (index out of range, double free, value of an empty Result, call of an empty Delegate): ends the
// task, it never returns and never throws.  Defined in cxxrt.cpp (puts the message, then IOT); a test supplies its own.
[[noreturn]] void fail(const char *msg);

template <class T> struct RemoveRef { typedef T Type; };
template <class T> struct RemoveRef<T &> { typedef T Type; };
template <class T> struct RemoveRef<T &&> { typedef T Type; };

template <class T> constexpr typename RemoveRef<T>::Type &&move(T &&t) noexcept
{
    return static_cast<typename RemoveRef<T>::Type &&>(t);
}
template <class T> constexpr T &&forward(typename RemoveRef<T>::Type &t) noexcept { return static_cast<T &&>(t); }
template <class T> constexpr T &&forward(typename RemoveRef<T>::Type &&t) noexcept { return static_cast<T &&>(t); }

// 1 << i for i < 16 from a table: the PDP-11 GCC's variable shift is not trusted (gcc-pdp11-lshr.patch) and a table is smaller.
inline unsigned short bit(Size i)
{
    static const unsigned short t[16] = {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200, 0x400, 0x800, 0x1000, 0x2000, 0x4000, 0x8000};
    return t[i & 15];
}

namespace detail {
struct Here {};                         // placement new with a tag of ours: no clash with <new> where the host has it
}
}

inline void *operator new(__SIZE_TYPE__, rsx::detail::Here, void *p) noexcept { return p; }
inline void operator delete(void *, rsx::detail::Here, void *) noexcept {}

namespace rsx {
template <class T, class... A> inline T *construct(void *where, A &&...a)
{
    return new (detail::Here(), where) T(forward<A>(a)...);
}
template <class T> inline void destroy(T *p) noexcept { p->~T(); }

// Untouched storage for one T, aligned for it (a union member keeps the compiler from constructing it).
template <class T> union Storage {
    Storage() {}
    ~Storage() {}
    T value;
    T *ptr() { return &value; }
    const T *ptr() const { return &value; }
};

}   // namespace rsx
#endif
