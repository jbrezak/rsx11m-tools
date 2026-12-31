// gcc-pdp11-movsi.patch: a multiword load into a register pair from memory addressed through one of the pair's own registers.
long table[8];
long long wide[2];
long at(int c, int w) { return table[c * 4 + w]; }
long via(const long *p) { return *p; }
long long viawide(const long long *p) { return *p; }
void mid1(const long long *q, long long *out)
{
    register const long long *p asm("r1") = q;
    register long long v asm("r0");
    asm volatile("" : "+r"(p));
    v = *p;
    asm volatile("" : "+r"(v));
    *out = v;
}
void mid2(const long long *q, long long *out)
{
    register const long long *p asm("r2") = q;
    register long long v asm("r0");
    asm volatile("" : "+r"(p));
    v = *p;
    asm volatile("" : "+r"(v));
    *out = v;
}
