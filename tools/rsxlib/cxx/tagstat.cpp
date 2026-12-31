// new (rsx::static_heap) T / delete on the "static" heap, whatever the default heap is (rsx/new.h).  Plain forms report a lack of memory like plain
// new does (rsx::out_of_memory: the task ends, or rsx::BadAlloc is thrown); with rsx::nothrow they return 0.  The matching delete is the
// two-argument form, which is also what the compiler calls when the constructor throws.  A block must go back to the heap it came from.
#include <rsx/new.h>
#include <rsx/heap.h>

typedef __SIZE_TYPE__ size_t;

namespace {
void *take(size_t n)
{
    if (n < 2) n = 2;
    return statalloc(n);
}
}

void *operator new(size_t n, const rsx::StaticHeap &) { void *p = take(n); if (!p) rsx::out_of_memory(); return p; }
void *operator new[](size_t n, const rsx::StaticHeap &h) { return operator new(n, h); }
void *operator new(size_t n, const rsx::StaticHeap &, const rsx::NoThrow &) noexcept { return take(n); }
void *operator new[](size_t n, const rsx::StaticHeap &, const rsx::NoThrow &) noexcept { return take(n); }
void operator delete(void *p, const rsx::StaticHeap &) noexcept { if (p) statfree(p); }
void operator delete[](void *p, const rsx::StaticHeap &h) noexcept { operator delete(p, h); }
void operator delete(void *p, const rsx::StaticHeap &h, const rsx::NoThrow &) noexcept { operator delete(p, h); }
void operator delete[](void *p, const rsx::StaticHeap &h, const rsx::NoThrow &) noexcept { operator delete(p, h); }
