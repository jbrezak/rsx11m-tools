// Variable shifts, every count (0 up, right and left, signed and unsigned).  main returns 0 or the failing check.
#include "support.h"

#define NOINLINE __attribute__((noinline))
static unsigned short shr(unsigned short x, unsigned short n) NOINLINE;
static unsigned short shr(unsigned short x, unsigned short n) { return x >> n; }
static short sar(short x, unsigned short n) NOINLINE;
static short sar(short x, unsigned short n) { return x >> n; }
static unsigned short shl(unsigned short x, unsigned short n) NOINLINE;
static unsigned short shl(unsigned short x, unsigned short n) { return x << n; }
static unsigned long shrl(unsigned long x, unsigned short n) NOINLINE;
static unsigned long shrl(unsigned long x, unsigned short n) { return x >> n; }
static unsigned char shrb(unsigned char x, unsigned short n) NOINLINE;
static unsigned char shrb(unsigned char x, unsigned short n) { return x >> n; }
static unsigned bit(unsigned short used, unsigned short i) NOINLINE;
static unsigned bit(unsigned short used, unsigned short i) { return !(used & (1u << i)); }

int main()
{
    static const unsigned short vals[] = {0x0001, 0x8000, 0xffff, 0x1234, 0x00ff, 0xa5a5};
    for (unsigned k = 0; k < sizeof vals / sizeof vals[0]; k++) {
        unsigned short x = vals[k];
        unsigned short ref = x;
        for (unsigned short n = 0; n < 16; n++) {
            if (shr(x, n) != ref) return 1;
            if (shl(x, n) != (unsigned short)(x * (1u << n)) && n < 16) return 2;
            short sref = (short)x;
            for (unsigned short m = 0; m < n; m++) sref = (short)((sref & 0x8000) ? ((sref >> 1) | (short)0x8000) : (sref >> 1));
            if (sar((short)x, n) != sref) return 3;
            ref >>= 1;
        }
    }
    for (unsigned short n = 0; n < 8; n++) {
        unsigned char ref = 0xb5;
        for (unsigned short m = 0; m < n; m++) ref = (unsigned char)(ref / 2);
        if (shrb(0xb5, n) != ref) return 4;
    }
    unsigned long xl = 0x80000001UL, refl = xl;
    for (unsigned short n = 0; n < 32; n++) {
        if (shrl(xl, n) != refl) return 5;
        refl >>= 1;
    }
    for (unsigned short i = 0; i < 16; i++) {                         // the bit test that found it
        if (bit(0x0001, i) != (i == 0 ? 0u : 1u)) return 6;
        if (bit(0x8000, i) != (i == 15 ? 0u : 1u)) return 7;
    }
    return 0;
}
