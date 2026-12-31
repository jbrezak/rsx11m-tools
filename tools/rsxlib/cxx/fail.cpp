// The default for rsx::fail (rsx/base.h): say what was violated, then end the task with an IOT trap (the task is terminated
// with a trap message unless an SST routine handles it: the SEH of tools/rsxlib/eh sees it as RSX_X_IOT).  It never spins.
#include <rsx/base.h>

extern "C" int puts(const char *);

namespace rsx {
[[noreturn]] void fail(const char *msg)
{
    puts("rsx: ");
    puts(msg);
    for (;;)
        __asm__ volatile("iot");
}
}

// Kept here, not with new/delete: a task with virtual functions but no allocation must not need the heap.
extern "C" void __cxa_pure_virtual() { rsx::fail("pure virtual function called"); }
