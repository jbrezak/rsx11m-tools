// The default heap binding: rsx_ha/rsx_hf (what plain new and delete use) are one backend's entry points.  Compiled once per backend:
//   no define       bqt, in GCC.OLB: a task that links nothing else gets BQTLIB's heap
//   -DRSX_HEAP_DECC / -DRSX_HEAP_STATIC / -DRSX_HEAP_VMM    an object (HEAPDECC.OBJ ...) linked before GCC.OLB, which wins over the library one
// The backend itself (heap_*.cpp) is a module of GCC.OLB and is pulled in by the reference below.
#include <rsx/heap.h>

#if defined(RSX_HEAP_DECC)
#define A deccalloc
#define F deccfree
#elif defined(RSX_HEAP_STATIC)
#define A statalloc
#define F statfree
#elif defined(RSX_HEAP_VMM)
#define A vmmalloc
#define F vmmfree
#else
#define A bqtalloc
#define F bqtfree
#endif

extern "C" {
void *rsx_ha(__SIZE_TYPE__ n) { return A(n); }
void rsx_hf(void *p) { F(p); }
}
