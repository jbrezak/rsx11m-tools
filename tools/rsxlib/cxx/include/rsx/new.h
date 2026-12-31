// Allocation.  Plain new and delete use the default heap (BQTLIB's unless the build says another: doc/RSXTL-user-guide.md).
// When memory is gone plain new does not return: it ends the task through rsx::fail ("out of memory"), or, in an exception build with
// newthrow.cpp linked, throws rsx::BadAlloc.  new (rsx::nothrow) T returns 0 instead.
//
// A program can name the heap at the call (one tag per backend, each in GCC.OLB; the backend's libraries must be linked):
//     T *a = new (rsx::bqt) T(...);                  failure as for plain new
//     T *b = new (rsx::static_heap, rsx::nothrow) T; 0 when the arena is full
//     rsx::destroy(rsx::bqt, a);                     a->~T(), then the block goes back to that heap
// delete a would send the block to the default heap: a block must go back to the heap it came from, so use rsx::destroy, or for an
// array of raw storage operator delete[](p, rsx::bqt).  When a constructor throws the compiler calls the matching tagged delete itself.
#ifndef _RSX_NEW_H
#define _RSX_NEW_H
#include <rsx/base.h>

namespace rsx {
struct NoThrow {};
inline constexpr NoThrow nothrow = {};

// What is thrown by plain new in an exception build (newthrow.cpp).
struct BadAlloc {
    const char *what() const { return "out of memory"; }
};
[[noreturn]] void out_of_memory();     // plain new's failure: newfail.cpp ends the task, newthrow.cpp throws BadAlloc

struct BqtHeap {};      inline constexpr BqtHeap bqt = {};                 // BQTLIB ALLOC/FREE
struct DeccHeap {};     inline constexpr DeccHeap decc = {};               // DEC C malloc/free
struct StaticHeap {};   inline constexpr StaticHeap static_heap = {};      // the static arena
struct VmmHeap {};      inline constexpr VmmHeap vmm = {};                 // VMM VALLOC/VFREE: not built

}

void *operator new(__SIZE_TYPE__, const rsx::NoThrow &) noexcept;
void *operator new[](__SIZE_TYPE__, const rsx::NoThrow &) noexcept;

#define RSX_NEW_TAG(H) \
    void *operator new(__SIZE_TYPE__, const rsx::H &); \
    void *operator new[](__SIZE_TYPE__, const rsx::H &); \
    void *operator new(__SIZE_TYPE__, const rsx::H &, const rsx::NoThrow &) noexcept; \
    void *operator new[](__SIZE_TYPE__, const rsx::H &, const rsx::NoThrow &) noexcept; \
    void operator delete(void *, const rsx::H &) noexcept; \
    void operator delete[](void *, const rsx::H &) noexcept; \
    void operator delete(void *, const rsx::H &, const rsx::NoThrow &) noexcept; \
    void operator delete[](void *, const rsx::H &, const rsx::NoThrow &) noexcept;
RSX_NEW_TAG(BqtHeap)
RSX_NEW_TAG(DeccHeap)
RSX_NEW_TAG(StaticHeap)
RSX_NEW_TAG(VmmHeap)
#undef RSX_NEW_TAG

namespace rsx {
template <class T, class Heap> inline void destroy(const Heap &h, T *p)
{
    if (!p) return;
    p->~T();
    operator delete(static_cast<void *>(p), h);
}
}
#endif
