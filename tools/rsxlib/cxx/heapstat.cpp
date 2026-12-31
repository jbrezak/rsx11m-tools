// Heap backend "static": a static arena in the task's data space, first fit with an address-ordered free list that joins neighbours,
// word aligned blocks (the strictest alignment of any type here), a delete of a pointer that is not from the arena or is already
// free stops the task.  The size is a build choice: -DRSX_HEAP_WORDS=n (default 4096 words = 8 KB, at most 32767), so a task that must
// not grow at run time, or has no BQTLIB, reserves exactly what it wants.  Link: nothing but GCC.OLB; the object adds its arena
// to the task's D space whether or not the task allocates.
#include <rsx/new.h>
#include <rsx/heap.h>

typedef __SIZE_TYPE__ size_t;

#ifndef RSX_HEAP_WORDS
#define RSX_HEAP_WORDS 4096
#endif
static_assert(RSX_HEAP_WORDS > 4 && RSX_HEAP_WORDS < 32768, "RSX_HEAP_WORDS");

namespace {
// size is the bytes of data that follow the header, even; bit 0 is set while the block is free (that is how a delete of
// a block that is already free is told).  next is only meaningful while free.
struct Block { size_t size; Block *next; };
unsigned short arena[RSX_HEAP_WORDS];
Block *freelist;
bool ready;
const size_t HDR = sizeof(size_t);
const size_t FREE = 1;

void init()
{
    freelist = reinterpret_cast<Block *>(arena);
    freelist->size = (sizeof(arena) - HDR) | FREE;
    freelist->next = 0;
    ready = true;
}

void *take(size_t n)
{
    if (!ready) init();
    if (n > sizeof(arena))                   // also keeps the rounding below from wrapping at 65535
        return 0;
    n = (n + 1) & ~size_t(1);
    if (n < sizeof(Block *)) n = sizeof(Block *);
    Block **link = &freelist;
    for (Block *b = freelist; b; link = &b->next, b = b->next) {
        size_t have = b->size & ~FREE;
        if (have < n) continue;
        if (have >= n + HDR + sizeof(Block *) + 2) {         // split
            Block *rest = reinterpret_cast<Block *>(reinterpret_cast<char *>(b) + HDR + n);
            rest->size = (have - n - HDR) | FREE;
            rest->next = b->next;
            b->size = n;
            *link = rest;
        } else {
            *link = b->next;
            b->size = have;
        }
        return reinterpret_cast<char *>(b) + HDR;
    }
    return 0;
}
}

static void give(void *p)
{
    char *c = static_cast<char *>(p);
    if (!ready || c < reinterpret_cast<char *>(arena) + HDR || c >= reinterpret_cast<char *>(arena) + sizeof(arena)
        || (reinterpret_cast<size_t>(c) & 1))
        rsx::fail("delete: not from the arena");
    Block *b = reinterpret_cast<Block *>(c - HDR);
    if (b->size & FREE)
        rsx::fail("delete: already free");
    b->size |= FREE;
    Block *prev = 0, *at = freelist;     // the free list is in address order, so neighbours can be joined
    while (at && at < b) { prev = at; at = at->next; }
    b->next = at;
    if (prev) prev->next = b; else freelist = b;
    if (at && reinterpret_cast<char *>(b) + HDR + (b->size & ~FREE) == reinterpret_cast<char *>(at)) {
        b->size = ((b->size & ~FREE) + HDR + (at->size & ~FREE)) | FREE;
        b->next = at->next;
    }
    if (prev && reinterpret_cast<char *>(prev) + HDR + (prev->size & ~FREE) == reinterpret_cast<char *>(b)) {
        prev->size = ((prev->size & ~FREE) + HDR + (b->size & ~FREE)) | FREE;
        prev->next = b->next;
    }
}

extern "C" {
void *statalloc(size_t n) { return take(n); }
void statfree(void *p) { give(p); }
}
