/* libgcc subset for the PDP-11 GCC path: the division helpers GCC calls with -m45 -mint16.
   Written with shifts and subtracts only, so none of it calls itself. */

/* GCC's signed 32-bit compare (cmpsi) is wrong when the high words are equal and a low word has its top bit set,
   so the sign of a long is tested on its high word. */
#define NEG(x) ((int)((unsigned long)(x) >> 16) < 0)
#define TOP(x) ((unsigned)((x) >> 16) & 0x8000U)

unsigned __udivhi3(unsigned a, unsigned b)
{
    unsigned q = 0, bit = 1;

    if (b == 0)
        return 0;
    while (b < a && !(b & 0x8000)) {
        b <<= 1;
        bit <<= 1;
    }
    while (bit) {
        if (a >= b) {
            a -= b;
            q |= bit;
        }
        b >>= 1;
        bit >>= 1;
    }
    return q;
}

unsigned __umodhi3(unsigned a, unsigned b)
{
    unsigned bit = 1;

    if (b == 0)
        return a;
    while (b < a && !(b & 0x8000)) {
        b <<= 1;
        bit <<= 1;
    }
    while (bit) {
        if (a >= b)
            a -= b;
        b >>= 1;
        bit >>= 1;
    }
    return a;
}

int __divhi3(int a, int b)
{
    int neg = 0;

    if (a < 0) { a = -a; neg = !neg; }
    if (b < 0) { b = -b; neg = !neg; }
    a = (int)__udivhi3((unsigned)a, (unsigned)b);
    return neg ? -a : a;
}

int __modhi3(int a, int b)
{
    int neg = a < 0;

    if (a < 0) a = -a;
    if (b < 0) b = -b;
    a = (int)__umodhi3((unsigned)a, (unsigned)b);
    return neg ? -a : a;
}

unsigned long __udivsi3(unsigned long a, unsigned long b)
{
    unsigned long q = 0, bit = 1;

    if (b == 0)
        return 0;
    while (b < a && !TOP(b)) {
        b <<= 1;
        bit <<= 1;
    }
    while (bit) {
        if (a >= b) {
            a -= b;
            q |= bit;
        }
        b >>= 1;
        bit >>= 1;
    }
    return q;
}

unsigned long __umodsi3(unsigned long a, unsigned long b)
{
    unsigned long bit = 1;

    if (b == 0)
        return a;
    while (b < a && !TOP(b)) {
        b <<= 1;
        bit <<= 1;
    }
    while (bit) {
        if (a >= b)
            a -= b;
        b >>= 1;
        bit >>= 1;
    }
    return a;
}

long __divsi3(long a, long b)
{
    int neg = 0;

    if (NEG(a)) { a = -a; neg = !neg; }
    if (NEG(b)) { b = -b; neg = !neg; }
    a = (long)__udivsi3((unsigned long)a, (unsigned long)b);
    return neg ? -a : a;
}

long __modsi3(long a, long b)
{
    int neg = NEG(a);

    if (NEG(a)) a = -a;
    if (NEG(b)) b = -b;
    a = (long)__umodsi3((unsigned long)a, (unsigned long)b);
    return neg ? -a : a;
}

/* 32-bit multiply: shift and add (GCC's inline expansion with the widening multiply is disabled, see
   gcc-pdp11-mulsi.patch).  Needs no multiply, so it cannot call itself. */
unsigned long __mulsi3(unsigned long a, unsigned long b)
{
    unsigned long r = 0;

    while (b) {
        if ((unsigned)b & 1) {
            r += a;
            __asm__ volatile ("" : "+r" (r));   /* keeps GCC from turning this back into a multiply (a call to us) */
        }
        a <<= 1;
        b >>= 1;
    }
    return r;
}
