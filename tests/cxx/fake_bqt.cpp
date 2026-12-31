// A stand-in for BQTLIB's dynamic memory (rsxbq.mac: MEMINI, ALLOC, FREE) for the allocator tests: a small first-fit heap that counts
// what it is asked.  Freestanding, so it runs on the host and on the PDP-11 under simh.
typedef unsigned short word;

int bqInits, bqAllocs, bqFrees, bqBadFrees;
word bqLastSize;
static word heap[256];                          // 512 bytes
static word used[64];                           // allocation table: start (in words) of each live block, 0 when the slot is free
static word len[64];

extern "C" {
void rsx_bi(void)
{
    bqInits++;
    for (int i = 0; i < 64; i++) used[i] = 0;
}

void *rsx_ba(unsigned bytes)
{
    bqAllocs++;
    bqLastSize = (word)bytes;
    word w = (word)((bytes + 1) / 2);
    if (w == 0 || w > 255) return 0;
    for (word at = 1; at + w <= 256; at++) {                    // word 0 is never used: a block never starts at 0
        bool clash = false;
        for (int i = 0; i < 64; i++)
            if (used[i] && at < used[i] + len[i] && used[i] < at + w) { clash = true; at = (word)(used[i] + len[i] - 1); break; }
        if (clash) continue;
        for (int i = 0; i < 64; i++)
            if (!used[i]) { used[i] = at; len[i] = w; return &heap[at]; }
        return 0;
    }
    return 0;
}

void rsx_bf(void *p)
{
    bqFrees++;
    for (int i = 0; i < 64; i++)
        if (used[i] && &heap[used[i]] == p) { used[i] = 0; return; }
    bqBadFrees++;
}
}
