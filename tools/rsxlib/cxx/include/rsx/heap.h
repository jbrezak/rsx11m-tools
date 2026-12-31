// The heap interface under operator new/delete.  Every backend implements its own entry points; which one is the *default* (what plain
// new and delete use) is a separate, tiny binding object chosen at link time:
//
//   heapbqt.cpp     bqtalloc / bqtfree     BQTLIB ALLOC/FREE
//   heapdecc.cpp    deccalloc / deccfree   DEC C malloc/free (C$INIT once, then G$MAL/G$FRE)
//   heapstat.cpp  statalloc / statfree   a static arena in the task's D space (RSX_HEAP_WORDS)
//   heapvmm.cpp     vmmalloc / vmmfree     the VMM VALLOC/VFREE tier (placeholder: not built yet)
//   heapuse.cpp     rsx_ha / rsx_hf           the binding: -DRSX_HEAP_DECC / _STATIC / _VMM, bqt when none (that one is in GCC.OLB)
//
// A program can also name a backend at the call: new (rsx::bqt) T, new (rsx::static_heap) T (rsx/new.h).  See
// doc/RSXTL-user-guide.md for what each backend needs at link time.  An entry point pair does only the allocation: the policy
// when memory is gone (plain new: rsx::fail or a throw; nothrow new: 0) is in cxxrt.cpp, newfail.cpp / newthrow.cpp and tag_*.cpp.
#ifndef RSX_HEAP_H
#define RSX_HEAP_H

extern "C" {
// A block of at least n bytes (n is at least 2), word aligned, or 0 when there is none.  Prepares the heap on first use.
// The block comes back with the matching *_f of the same backend; p is never 0.
void *bqtalloc(__SIZE_TYPE__ n);      void bqtfree(void *p);
void *deccalloc(__SIZE_TYPE__ n);     void deccfree(void *p);
void *statalloc(__SIZE_TYPE__ n);   void statfree(void *p);
void *vmmalloc(__SIZE_TYPE__ n);      void vmmfree(void *p);

// The default heap: what plain new and delete use.
void *rsx_ha(__SIZE_TYPE__ n);
void rsx_hf(void *p);
}

#endif
