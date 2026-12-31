// Heap backend "bqt" (the default one): BQTLIB's dynamic memory, MEMINI/ALLOC/FREE through the glue ../dm/rsxbq.mac.  No static heap:
// ALLOC extends the task region itself ($EXTSK underneath) and FREE takes only the address.  The heap is shared with any other
// BQTLIB code of the task, so a C++ task must not call MEMINI itself: it runs here once, before the first block.
// Link: GCC.OLB (holds this module and the glue), then LB:[1,1]BQTLIB/LB and VMDM.OLB (INIDM, EXTSK; see the heap document).
#include <rsx/heap.h>

// The one limit that is not the underlying allocator's to report.  Disassembled on The target (ORCAM): ALLOC passes R1 = n + 2 (its size
// word) to SYSLIB's $RQCB without a check, and $RQCB reads the *sign* of R1 as its first-fit flag (negative: take the first block that
// fits, then NEG).  So n + 2 above 32768 comes back as a block of 65536 - (n + 2) rounded to 4: ALLOC(50000) gave 15536 bytes, ALLOC(65535)
// gave 4, with no error.  32766 (block 32768) is the largest request that gets what it asked for.  Everything else defers to the
// allocators underneath: the heap is the task's free memory (EXTTSK at build time) plus what $EXTSK still grants, and ALLOC reports
// failure (carry, so 0 here) when $EXTSK refuses.
static const __SIZE_TYPE__ MAX_REQUEST = 32766;

extern "C" {
void rsx_bi(void);
void *rsx_ba(unsigned bytes);
void rsx_bf(void *p);

void *bqtalloc(__SIZE_TYPE__ n)
{
    static bool ready;
    if (n > MAX_REQUEST) return 0;
    if (!ready) { rsx_bi(); ready = true; }
    return rsx_ba((unsigned)n);
}

void bqtfree(void *p) { rsx_bf(p); }
}
