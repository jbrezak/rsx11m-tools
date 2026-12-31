/* r3main.c - the R3 probe task's C side: calls the Rust probe functions
 * (rustprobe.rs, compiled by the Rustic C backend with
 * -Coverflow-checks=on against the target core subset) with known
 * values and writes one status line to TI: via the WTQIO adapter
 * ($QIO$WC).
 *
 * Shape follows cprobe's cpmain.c (R2): freestanding, no headers, no
 * library calls beyond the WTQIO adapter in GCC.OLB.
 *
 * C types match the generated C's definitions under xgcc -m45
 * -mint16:  i16 <-> short, u16 <-> unsigned short, i32 <-> long
 * (int32_t), u32 <-> unsigned long, u8/i8 <-> unsigned/signed char,
 * pointer <-> void *, usize (__rustc_usize) <-> unsigned short.
 * Object names follow rsxcc.py's dec_name convention (upper-case,
 * six RAD50-safe characters).
 *
 * One character per check at the fixed positions below:
 *   R U S T _ R 3 P R O B E _ . . . . . . . . . . . . . . . \r \n
 * 0 .........................12 13.........................29 30 31
 * c = '.' pass, 'F' fail.  Checks, in order:
 *   0  i16 scalar arithmetic (checks=on preamble helpers)
 *   1  u16 scalar add + 0xFFFF boundary
 *   2  exhaustive u8 wrapping add/sub/xor checksum (C mirror)
 *   3  checked_add semantics (None on overflow, Some in range)
 *   4  checked_mul semantics
 *   5  wrapping u8 helpers (200+100=44, 10-20=246)
 *   6  cast truncation/sign-zero extension word
 *   7  i32 <- i16/u16 wide extension (exact)
 *   8  wide integers: i64 sum/mul + i32 min/max through the ABI
 *   9  constants: u16 max, i16 min/max, shift edges
 *  10  endian byte contract (open item 6: GCC high-word-first)
 *  11  size_of cross-check against C sizeof
 *  12  repr(C) field offsets (Pair, Packed)
 *  13  slice sums: pointer+len and the fat-pointer struct
 *  14  enum match semantics (Shape)
 *  15  generic instantiation (swap at two types)
 *  16  FFI breadth: Option<fn> callback + 7 mixed-width args
 */

static short iosb[2];

extern void WTQIO(short *fnc, short *lun, short *efn, short *dpb,
                  short *iosb, short *prm, short *sts) __asm__("G$WTQ");

extern short r3addw(short a, short b);
extern short r3subw(short a, short b);
extern short r3mulw(short a, short b);
extern unsigned short r3addu(unsigned short a, unsigned short b);
extern unsigned short r3bndw(unsigned short a, unsigned short b);
extern unsigned short r3u8ex(void);
extern unsigned short r3ckad(unsigned short *f);
extern unsigned short r3ckmu(unsigned short *f);
extern unsigned short r3wrap(unsigned short *f);
extern unsigned short r3cast(unsigned short *f);
extern long r3extnd(void);
extern unsigned short r3wide(long *f);
extern unsigned short r3const(long *f);
extern unsigned short r3endian(unsigned char *f);
extern unsigned short r3sizes(long *f);
extern unsigned short r3layout(long *f);
extern unsigned short r3slicesum(const unsigned char *p, unsigned short n);
/* The fat-pointer slice: the backend renders &[u8] as this two-word
 * struct (struct _S23 in the generated C); build it by hand. */
struct r3slice { void *f0; unsigned short f1; };
extern unsigned short r3slfat(struct r3slice s);
extern unsigned short r3enum(unsigned short *f);
extern unsigned short r3generic(unsigned short *f);
extern short r3apply(void *g, short a, short b);
extern short r3cb(short a, short b);
extern unsigned short r3many(short a, unsigned short b, long c,
                             unsigned long d, unsigned char e,
                             signed char f2, const void *g);

static void putline(char *s, short n)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1;
    short prm[6];
    prm[0] = (short)s;
    prm[1] = n;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
}

/* Failure diagnostics: when any check fails, the observed values are
 * printed (hex) on a line after the status line. */
static char dbg[72];
static short dbgpos;

static void dputs(const char *s)
{
    while (*s) dbg[dbgpos++] = *s++;
}

static void dhex(unsigned short v)
{
    static const char H[] = "0123456789ABCDEF";
    dbg[dbgpos++] = H[(v >> 12) & 15];
    dbg[dbgpos++] = H[(v >> 8) & 15];
    dbg[dbgpos++] = H[(v >> 4) & 15];
    dbg[dbgpos++] = H[v & 15];
}

int main(void)
{
    static char line[] = "RUST R3PROBE .................\r\n";
    short fails = 0;
    unsigned short v;
    long buf[4];
    unsigned short ck4ret, ck4v, ck10ret, ck10b0, ck10b1, ck10b2, ck10b3;
    int a, b;

    /* 0: i16 scalar arithmetic (each op lowered to the preamble's
     * __rustc_*_overflow helpers; all values in range) */
    if (r3addw(2, 3) != 5 || r3addw(-1, 1) != 0 || r3subw(10, 4) != 6
        || r3mulw(7, 6) != 42 || r3mulw(-3, 5) != -15) { line[13] = 'F'; fails++; }
    /* 1: u16 add + boundary (0xFFFF + 0 must not trip the check) */
    if (r3addu(40000, 1000) != 41000 || r3bndw(0xFFFF, 0) != 0xFFFF) { line[14] = 'F'; fails++; }
    /* 2: exhaustive u8 checksum - mirror the Rust loop in C
     * (wrapping add/sub truncate mod 256; xor is exact) */
    {
        unsigned long sum = 0;
        for (a = 0; a < 256; a++) {
            for (b = 0; b < 256; b++) {
                sum += (unsigned long)((a + b) & 0xFF);
                sum += (unsigned long)((a - b) & 0xFF);
                sum += (unsigned long)(a ^ b);
            }
        }
        if (r3u8ex() != (unsigned short)(sum & 0xFFFF)) { line[15] = 'F'; fails++; }
    }
    /* 3: checked_add: (0xFFFF,1) -> None, (0xFFFE,1) -> Some(0xFFFF) */
    v = 0;
    if (r3ckad(&v) != 0 || v != 0xFFFF) { line[16] = 'F'; fails++; }
    /* 4: checked_mul: (0x100,0x100) -> None, (0x100,0xFF) -> Some(0xFF00) */
    v = 0;
    ck4ret = r3ckmu(&v);
    ck4v = v;
    if (ck4ret != 0 || v != 0xFF00) { line[17] = 'F'; fails++; }
    /* 5: wrapping helpers: 200+100 = 44, 10-20 = 246 (mod 256) */
    v = 0;
    if (r3wrap(&v) != 0 || v != (unsigned short)(44 | (246 << 8))) { line[18] = 'F'; fails++; }
    /* 6: cast word: (-2i16)^(0xFFFFu16)^0x2345^0x2345^0xAB^(-1i8)
     * = 0xFFFE ^ 0xFFFF ^ 0x2345 ^ 0x2345 ^ 0x00AB ^ 0xFFFF = 0xFF55 */
    v = 0;
    if (r3cast(&v) != 0 || v != 0xFF55) { line[19] = 'F'; fails++; }
    /* 7: wide extension: (-2i16 as i32) << 16 | 0xFFFF = -65537 */
    if (r3extnd() != -65537L) { line[20] = 'F'; fails++; }
    /* 8: wide integers: (0x1_0000_0002 + 0xFFFF_FFFF) & 0xFFFF_FFFF = 1;
     * i64 100000*100000 in range (internal check); i32 min/max */
    if (r3wide(buf) != 0 || buf[0] != 1
        || buf[1] != -2147483647L - 1L || buf[2] != 2147483647L) { line[21] = 'F'; fails++; }
    /* 9: constants: u16 max, i16 min/max, shift edges (internal check) */
    if (r3const(buf) != 0 || buf[0] != 65535L || buf[1] != -32768L
        || buf[2] != 32767L || buf[3] != -2147483647L - 1L) { line[22] = 'F'; fails++; }
    /* 10: endian contract (open item 6): xgcc -m45 -mint16 stores a
     * 32-bit scalar high word first, bytes little-endian within the
     * word: 0x12345678 -> 34 12 78 56.  The probe stores the u32 into
     * this buffer; the bytes are read back HERE, on the C side across
     * the call boundary - reading them inside the generated C lets
     * xgcc's constant folder assume a little-endian image for the
     * whole 32-bit value and mis-fold the loads (R3 finding).  The
     * buffer is a long so the u32 store gets word-aligned storage. */
    {
        long et = 0;
        unsigned char *eb = (unsigned char *)&et;
        ck10ret = r3endian(eb);
        ck10b0 = eb[0]; ck10b1 = eb[1]; ck10b2 = eb[2]; ck10b3 = eb[3];
        if (ck10ret != 0 || eb[0] != 0x34 || eb[1] != 0x12
            || eb[2] != 0x78 || eb[3] != 0x56) { line[23] = 'F'; fails++; }
    }
    /* 11: size_of cross-check: u8/u16/u32/i64 against C sizeof */
    if (r3sizes(buf) != 0 || buf[0] != (long)sizeof(unsigned char)
        || buf[1] != (long)sizeof(unsigned short)
        || buf[2] != (long)sizeof(unsigned long)
        || buf[3] != (long)sizeof(long long)) { line[24] = 'F'; fails++; }
    /* 12: repr(C) offsets in words/bytes: Pair{u16,u8} a@0 b@2;
     * Packed{u8,u16} x@0 y@2 (word-aligned fields, size 4) */
    if (r3layout(buf) != 0 || buf[0] != 0 || buf[1] != 2
        || buf[2] != 0 || buf[3] != 1) { line[25] = 'F'; fails++; }
    /* 13: slice sums: {1,2,3,100,200} -> 306, both the pointer+len
     * shape and the hand-built fat-pointer struct */
    {
        static const unsigned char data[5] = { 1, 2, 3, 100, 200 };
        struct r3slice s;
        s.f0 = (void *)data;
        s.f1 = 5;
        if (r3slicesum(data, 5) != 306 || r3slfat(s) != 306) { line[26] = 'F'; fails++; }
    }
    /* 14: enum match semantics: None matches None, Point(0x1111,
     * 0x2222) destructures; *f records the size rustc chose (6:
     * discriminant + two u16 fields - a measured artifact) */
    v = 0;
    if (r3enum(&v) != 0 || v != 6) { line[27] = 'F'; fails++; }
    /* 15: generic instantiation: swap at u16 and i16 */
    v = 0;
    if (r3generic(&v) != 0) { line[28] = 'F'; fails++; }
    /* 16: FFI breadth: the callback through Option<fn> (3*3-5 = 4;
     * None -> 0xDEAD as i16 = -8531) and 7 mixed-width args
     * (1^2^3^4^5^6^0x1234 = 0x1233) */
    if (r3apply((void *)r3cb, 3, 5) != 4 || r3apply((void *)0, 0, 0) != -8531
        || r3many(1, 2, 3, 4, 5, 6, (const void *)0x1234) != 0x1233) { line[29] = 'F'; fails++; }

    if (fails) {
        dbgpos = 0;
        dputs("R3DBG CK4 ret="); dhex(ck4ret); dputs(" v="); dhex(ck4v);
        dputs(" CK10 ret="); dhex(ck10ret);
        dputs(" "); dhex(ck10b0); dputs(" "); dhex(ck10b1);
        dputs(" "); dhex(ck10b2); dputs(" "); dhex(ck10b3);
        dputs("\r\n");
        putline(dbg, dbgpos);
    }
    putline(line, (short)(sizeof(line) - 1));
    return fails == 0 ? 0 : 1;
}