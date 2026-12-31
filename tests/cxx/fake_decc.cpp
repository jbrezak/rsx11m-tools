// A stand-in for DEC C's heap (C$INIT, C$MLLC through the adapter G$MAL, C$FREE through G$FRE) for the heapdecc.cpp test: a first-fit heap
// over a small array that counts what it is asked.  Freestanding, for the PDP-11 under simh.
typedef unsigned short word;

int dcInit, dcMals, dcFrs, dcBad, dcEarly;
unsigned dcLast;
static word heap[256];
static word start[64], len[64];

extern "C" {
void fake_init(void) __asm__("C$INIT");
void *fake_malloc(unsigned n) __asm__("G$MAL");
void fake_free(void *p) __asm__("G$FRE");

void fake_init(void) { dcInit++; for (int i = 0; i < 64; i++) start[i] = 0; }

void *fake_malloc(unsigned bytes)
{
    dcMals++;
    if (!dcInit) dcEarly++;
    dcLast = bytes;
    word w = (word)((bytes + 1) / 2);
    if (w == 0 || w > 255) return 0;
    for (word at = 1; at + w <= 256; at++) {
        bool clash = false;
        for (int i = 0; i < 64; i++)
            if (start[i] && at < start[i] + len[i] && start[i] < at + w) { clash = true; at = (word)(start[i] + len[i] - 1); break; }
        if (clash) continue;
        for (int i = 0; i < 64; i++)
            if (!start[i]) { start[i] = at; len[i] = w; return &heap[at]; }
        return 0;
    }
    return 0;
}

void fake_free(void *p)
{
    dcFrs++;
    for (int i = 0; i < 64; i++)
        if (start[i] && &heap[start[i]] == p) { start[i] = 0; return; }
    dcBad++;
}
}
