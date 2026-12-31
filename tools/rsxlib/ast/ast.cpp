// The AST registry and the common AST entry (design section 6.2).  Resident, with rsxast.mac.  A fixed table of
// (kind, key) -> routine and context, no allocation; the table is only changed with ASTs disabled.
#include <rsx/ast.h>

#ifndef RSX_AST_SLOTS
#define RSX_AST_SLOTS 8             // build with -DRSX_AST_SLOTS=n
#endif

namespace {
struct Slot {
    int kind;                       // 0: free
    const void *key;
    void (*fn)(void *, const void *);
    void *ctx;
};
Slot slots[RSX_AST_SLOTS];
unsigned orphans;
}

extern "C" {

int rsx_ar(int kind, const void *key, void (*fn)(void *, const void *), void *ctx)
{
    rsx::AstGuard g;
    int free = -1;
    for (int i = 0; i < RSX_AST_SLOTS; i++) {
        if (slots[i].kind == kind && slots[i].key == key)
            return -2;
        if (slots[i].kind == 0 && free < 0)
            free = i;
    }
    if (free < 0)
        return -1;
    slots[free].key = key;
    slots[free].fn = fn;
    slots[free].ctx = ctx;
    slots[free].kind = kind;        // last: the slot is whole when it becomes visible
    return 0;
}

int rsx_au(int kind, const void *key)
{
    rsx::AstGuard g;
    for (int i = 0; i < RSX_AST_SLOTS; i++)
        if (slots[i].kind == kind && slots[i].key == key) {
            slots[i].kind = 0;
            return 0;
        }
    return -1;
}

// In AST state: ASTs do not nest, so the table is stable here.
void rsx_ai(int kind, const void *key)
{
    rsx_ia = 1;
    for (int i = 0; i < RSX_AST_SLOTS; i++)
        if (slots[i].kind == kind && slots[i].key == key) {
            slots[i].fn(slots[i].ctx, key);
            rsx_ia = 0;
            return;
        }
    orphans++;
    rsx_ia = 0;
}

unsigned rsx_ao(void)
{
    rsx::AstGuard g;
    unsigned n = orphans;
    orphans = 0;
    return n;
}

}
