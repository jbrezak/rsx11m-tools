/* abimain.c - the ABI probe task's C side (M4 / handoff line 81:
 * known-answer vectors on target).  Drives the Rust probe's qualified
 * 32-bit scalar surface check by check and writes one status line to
 * TI: via the WTQIO adapter ($QIO$WC).
 *
 * Shape follows r4probe's r4main.c: freestanding, no headers, no
 * library calls beyond the WTQIO adapter in GCC.OLB.
 *
 * Each vector is checked twice against a hardcoded host-computed
 * expected value (python3, mod 2^32 - generated once, embedded here):
 * the C side computes the same operation in `unsigned long` (the
 * target's 4-byte type, what the backend maps u32 to) and the Rust
 * side calls the exported abi_* function.  Both must equal the
 * expected value; a shared bug in the lowered helpers therefore
 * cannot pass by agreeing with itself.  The expected values are the
 * point: the C runtime is a second witness, not the ground truth.
 *
 * One character per check at the fixed positions below:
 *   R U S T _ A B I P R O B E _ . . . . . . . . . . \r \n
 * 0 ...........11 12.........................23 24 25
 * c = '.' pass, 'F' fail.  Checks, in order:
 *   0  abi_mul: wrapping 32-bit multiply (5 vectors)
 *   1  abi_add: wrapping 32-bit add (4)
 *   2  abi_sub: wrapping 32-bit sub (4)
 *   3  abi_lcg: the stackrs LCG chain, mixed u32/i16 args (5)
 *   4  abi_div: 32-bit divide, variable divisor (5)
 *   5  abi_mod: 32-bit remainder, variable divisor (5)
 *   6  abi_shr: shift right by variable i16 count (5)
 *   7  abi_sext: sign extension i16 -> u32 (5)
 *   8  abi_trunc: truncation u32 -> i16 (4)
 *   9  abi_mix3: three arguments, fused multiply-add shape (4)
 */

static short iosb[2];

extern void WTQIO(short *fnc, short *lun, short *efn, short *dpb,
                  short *iosb, short *prm, short *sts) __asm__("G$WTQ");

/* The qualified surface: the backend emits u32 as uint32_t and i16 as
 * int16_t; on pdp11 xgcc uint32_t is unsigned long (4 bytes) and
 * int16_t is short (2 bytes), so these declarations agree with the
 * generated C at the object level. */
extern unsigned long abi_mul(unsigned long, unsigned long);
extern unsigned long abi_add(unsigned long, unsigned long);
extern unsigned long abi_sub(unsigned long, unsigned long);
extern unsigned long abi_lcg(unsigned long, short);
extern unsigned long abi_div(unsigned long, unsigned long);
extern unsigned long abi_mod(unsigned long, unsigned long);
extern unsigned long abi_shr(unsigned long, short);
extern unsigned long abi_sext(short);
extern short abi_trunc(unsigned long);
extern unsigned long abi_mix3(unsigned long, unsigned long, unsigned long);

static void putline(char *s, short n)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1;
    short prm[6];
    prm[0] = (short)s;
    prm[1] = n;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
}

/* Failure diagnostics: the first failing vector's observed values
 * (hex) on a line after the status line.  Sized for the longest line
 * the block below can build (~60 chars with \r\n). */
static char dbg[112];
static short dbgpos;

static void dputs(const char *s)
{
    while (*s) dbg[dbgpos++] = *s++;
}

static void dhex32(unsigned long v)
{
    static const char H[] = "0123456789ABCDEF";
    int i;
    for (i = 28; i >= 0; i -= 4) dbg[dbgpos++] = H[(v >> i) & 15];
}

/* generated: host-computed expected values (python3, mod 2^32) */
static const unsigned long mul_a[] = {0x80000000ul,0xfffful,0x12345678ul,0x7ffffffful,0xdeadbeeful};
static const unsigned long mul_b[] = {0x2ul,0xfffful,0x3ul,0x2ul,0xcafeul};
static const unsigned long mul_e[] = {0x0ul,0xfffe0001ul,0x369d0368ul,0xfffffffeul,0x90c0722ul};
static const unsigned long add_a[] = {0xfffffffful,0x80000000ul,0x12345678ul,0xdeadbeeful};
static const unsigned long add_b[] = {0x1ul,0x80000000ul,0x100ul,0xcafef00dul};
static const unsigned long add_e[] = {0x0ul,0x0ul,0x12345778ul,0xa9acaefcul};
static const unsigned long sub_a[] = {0x100ul,0x0ul,0x12345678ul,0x80000000ul};
static const unsigned long sub_b[] = {0x200ul,0x1ul,0x12345677ul,0xfffffffful};
static const unsigned long sub_e[] = {0xffffff00ul,0xfffffffful,0x1ul,0x80000001ul};
static const unsigned long lcg_s[] = {0x12345678ul,0xfffffffful,0x80000000ul,0x0ul,0x1ul};
static const short lcg_n[] = {10,5,3,7,12};
static const unsigned long lcg_e[] = {0x81cf8b52ul,0xb7b55ca6ul,0x51ccf6e9ul,0x57fe6c2dul,0x6c20f30dul};
static const unsigned long div_a[] = {0xfffffffful,0x12345678ul,0x80000000ul,0x3b9aca00ul,0xdeadbeeful};
static const unsigned long div_b[] = {0x7ul,0x100ul,0x3ul,0xaul,0xcafeul};
static const unsigned long div_e[] = {0x24924924ul,0x123456ul,0x2aaaaaaaul,0x5f5e100ul,0x118d3ul};
static const unsigned long mod_a[] = {0xfffffffful,0x12345678ul,0x80000000ul,0x3b9ac9fful,0xdeadbeeful};
static const unsigned long mod_b[] = {0x7ul,0x5ul,0x100ul,0x270ful,0xcafeul};
static const unsigned long mod_e[] = {0x3ul,0x1ul,0x0ul,0x9ul,0x9f95ul};
static const unsigned long shr_a[] = {0x80000000ul,0xfffffffful,0x12345678ul,0xfffffffful,0x80000001ul};
static const short shr_s[] = {16,31,4,0,1};
static const unsigned long shr_e[] = {0x8000ul,0x1ul,0x1234567ul,0xfffffffful,0x40000000ul};
static const short sext_v[] = {-1,-2,-32768,32767,0};
static const unsigned long sext_e[] = {0xfffffffful,0xfffffffeul,0xffff8000ul,0x7ffful,0x0ul};
static const unsigned long trunc_v[] = {0x12345678ul,0xffff8000ul,0xfffffffful,0x7ffful};
static const short trunc_e[] = {22136,-32768,-1,32767};
static const unsigned long mix3_a[] = {0x80000000ul,0xfffful,0x12345678ul,0xdeadbeeful};
static const unsigned long mix3_b[] = {0x3ul,0xfffful,0x100ul,0xcafeul};
static const unsigned long mix3_c[] = {0x1ul,0x1ul,0x100ul,0x1234ul};
static const unsigned long mix3_e[] = {0x80000001ul,0xfffe0002ul,0x34567900ul,0x90c1956ul};

/* The first failing vector, recorded for the diagnostics line. */
static short havefail, fcheck, fvec;
static unsigned long fc, fr, fe;

static void record(short check, short vec, unsigned long c, unsigned long r,
                   unsigned long e)
{
    if (!havefail) {
        havefail = 1; fcheck = check; fvec = vec; fc = c; fr = r; fe = e;
    }
}

int main(void)
{
    static char line[] = "RUST ABIPROBE ..........\r\n";
    short i;
    short fails = 0;
    unsigned long c, r;

    /* 0: abi_mul - C side: unsigned long multiply wraps mod 2^32 */
    for (i = 0; i < 5; i++) {
        c = mul_a[i] * mul_b[i];
        r = abi_mul(mul_a[i], mul_b[i]);
        if (c != mul_e[i] || r != mul_e[i]) {
            line[14] = 'F'; fails++;
            record(0, i, c, r, mul_e[i]);
        }
    }
    /* 1: abi_add */
    for (i = 0; i < 4; i++) {
        c = add_a[i] + add_b[i];
        r = abi_add(add_a[i], add_b[i]);
        if (c != add_e[i] || r != add_e[i]) {
            line[15] = 'F'; fails++;
            record(1, i, c, r, add_e[i]);
        }
    }
    /* 2: abi_sub */
    for (i = 0; i < 4; i++) {
        c = sub_a[i] - sub_b[i];
        r = abi_sub(sub_a[i], sub_b[i]);
        if (c != sub_e[i] || r != sub_e[i]) {
            line[16] = 'F'; fails++;
            record(2, i, c, r, sub_e[i]);
        }
    }
    /* 3: abi_lcg - the stackrs chain, mixed u32/i16 arguments */
    for (i = 0; i < 5; i++) {
        unsigned long s = lcg_s[i];
        short n = lcg_n[i];
        while (n > 0) { s = s * 1664525ul + 1013904223ul; n -= 1; }
        c = s;
        r = abi_lcg(lcg_s[i], lcg_n[i]);
        if (c != lcg_e[i] || r != lcg_e[i]) {
            line[17] = 'F'; fails++;
            record(3, i, c, r, lcg_e[i]);
        }
    }
    /* 4: abi_div */
    for (i = 0; i < 5; i++) {
        c = div_a[i] / div_b[i];
        r = abi_div(div_a[i], div_b[i]);
        if (c != div_e[i] || r != div_e[i]) {
            line[18] = 'F'; fails++;
            record(4, i, c, r, div_e[i]);
        }
    }
    /* 5: abi_mod */
    for (i = 0; i < 5; i++) {
        c = mod_a[i] % mod_b[i];
        r = abi_mod(mod_a[i], mod_b[i]);
        if (c != mod_e[i] || r != mod_e[i]) {
            line[19] = 'F'; fails++;
            record(5, i, c, r, mod_e[i]);
        }
    }
    /* 6: abi_shr - variable i16 shift count */
    for (i = 0; i < 5; i++) {
        c = shr_a[i] >> shr_s[i];
        r = abi_shr(shr_a[i], shr_s[i]);
        if (c != shr_e[i] || r != shr_e[i]) {
            line[20] = 'F'; fails++;
            record(6, i, c, r, shr_e[i]);
        }
    }
    /* 7: abi_sext - sign extension i16 -> u32 */
    for (i = 0; i < 5; i++) {
        c = (unsigned long)sext_v[i];
        r = abi_sext(sext_v[i]);
        if (c != sext_e[i] || r != sext_e[i]) {
            line[21] = 'F'; fails++;
            record(7, i, c, r, sext_e[i]);
        }
    }
    /* 8: abi_trunc - truncation u32 -> i16 (compare the low 16 bits) */
    for (i = 0; i < 4; i++) {
        c = (unsigned long)(short)trunc_v[i];
        r = (unsigned long)abi_trunc(trunc_v[i]);
        if ((c & 0xFFFFul) != ((unsigned long)trunc_e[i] & 0xFFFFul)
            || (r & 0xFFFFul) != ((unsigned long)trunc_e[i] & 0xFFFFul)) {
            line[22] = 'F'; fails++;
            record(8, i, c, r, (unsigned long)trunc_e[i]);
        }
    }
    /* 9: abi_mix3 - three arguments, fused multiply-add shape */
    for (i = 0; i < 4; i++) {
        c = mix3_a[i] * mix3_b[i] + mix3_c[i];
        r = abi_mix3(mix3_a[i], mix3_b[i], mix3_c[i]);
        if (c != mix3_e[i] || r != mix3_e[i]) {
            line[23] = 'F'; fails++;
            record(9, i, c, r, mix3_e[i]);
        }
    }

    if (fails) {
        dbgpos = 0;
        dputs("ABIDBG check=");
        dhex32((unsigned long)fcheck);
        dputs(" vec=");
        dhex32((unsigned long)fvec);
        dputs(" c=");
        dhex32(fc);
        dputs(" r=");
        dhex32(fr);
        dputs(" e=");
        dhex32(fe);
        dputs("\r\n");
        putline(dbg, dbgpos);
    }
    putline(line, (short)(sizeof(line) - 1));
    return fails == 0 ? 0 : 1;
}