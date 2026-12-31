// Heap backend "decc": DEC C's malloc/free (C$MLLC, C$FREE of CEISRSX) through the adapters G$MAL and G$FRE of GCC.OLB.
// DEC's malloc keeps its state in the C run-time's context ($$C, found through the table VEXTA puts at the end of the image) and
// is prepared by C$INIT (the init vector C$MLLI), which C$MAIN calls under DEC's start-up.  A GCC task started by START.OBJ calls
// C$INIT itself, once, here.  Link: GCC.OLB, LB:[1,1]CEISRSX.OLB/LB:VEXTA:C$MLLD:C$INIT, LB:[1,1]CEISRSX.OLB/LB.
// DEC's heap is unusable after the first refusal (see the heap document): a task that must survive running out of memory uses bqt.
#include <rsx/heap.h>

extern "C" {
void *dec_malloc(unsigned n) __asm__("G$MAL");
void dec_free(void *p) __asm__("G$FRE");
void dec_init(void) __asm__("C$INIT");

void *deccalloc(__SIZE_TYPE__ n)
{
    static bool ready;
    if (!ready) { dec_init(); ready = true; }
    return dec_malloc((unsigned)n);
}

void deccfree(void *p) { dec_free(p); }
}
