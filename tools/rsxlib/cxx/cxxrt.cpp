// C++ run-time for the GCC path: the parts of operator new/delete that do not depend on how a failure is reported.  They stand on the default
// heap (rsx/heap.h: rsx_ha, rsx_hf, one backend bound at link time).  No exceptions, no run-time type information, no standard library.
// new (rsx::nothrow) returns 0 when memory is gone; delete of a null pointer does nothing and reaches no backend.  Plain new calls
// rsx::out_of_memory() when the heap says no: newfail.cpp ends the task through rsx::fail (the default, in GCC.OLB), newthrow.cpp
// throws rsx::BadAlloc (exception builds, linked before GCC.OLB).
#include <rsx/new.h>
#include <rsx/heap.h>

typedef __SIZE_TYPE__ size_t;

namespace {
void *take(size_t n)
{
    if (n < 2) n = 2;                         // new of nothing is still a distinct object
    return rsx_ha(n);
}
}

void *operator new(size_t n)       // not noexcept: with exceptions the failure is a throw (rsx::out_of_memory); this file is built without
{
    void *p = take(n);
    if (!p) rsx::out_of_memory();
    return p;
}
void *operator new[](size_t n) { return operator new(n); }
void *operator new(size_t n, const rsx::NoThrow &) noexcept { return take(n); }
void *operator new[](size_t n, const rsx::NoThrow &) noexcept { return take(n); }

void operator delete(void *p) noexcept { if (p) rsx_hf(p); }
void operator delete[](void *p) noexcept { operator delete(p); }
void operator delete(void *p, size_t) noexcept { operator delete(p); }
void operator delete[](void *p, size_t) noexcept { operator delete(p); }
