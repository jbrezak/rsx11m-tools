// Heap backend "vmm": PLACEHOLDER, not built.  The plan is the VMM tier of SMBACP and RSXTERM (VALLOC/VFREE; src/smb/doc/vmm.md): large
// blocks of virtual memory whose contents are addressable only while locked, which suits buffers better than objects, so an
// implementation will probably keep small objects on another heap and send only big requests here.  Until then selecting this backend
// must not link: the reference below is deliberately never defined.
#include <rsx/heap.h>

extern "C" void rsx_vmm_heap_is_not_built(void);

extern "C" {
void *vmmalloc(__SIZE_TYPE__)
{
    rsx_vmm_heap_is_not_built();
    return 0;
}

void vmmfree(void *) { rsx_vmm_heap_is_not_built(); }
}
