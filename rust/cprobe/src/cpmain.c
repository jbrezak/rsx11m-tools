/* cpmain.c - the R2 cprobe task's C side: calls the Rust probe functions
 * (rustprobe.rs, compiled by the Rustic C backend as a genuine #![no_std]
 * crate against the target core subset) with known values and writes one
 * status line to TI: via the WTQIO adapter ($QIO$WC).
 *
 * The R1 gate caller (rust/probe/src/r1main.c) with the R2 output line;
 * checks, order and expected values are unchanged so the R1 and R2
 * results are directly comparable.
 *
 * Mirrors tests/gcc/hello.c's QIO sequence.  Freestanding: no headers,
 * no library calls beyond the WTQIO adapter in GCC.OLB.
 *
 * The Rust functions are declared with the C types that match the
 * generated C's definitions under xgcc -m45 -mint16:
 *   i16 <-> short, i32 <-> long, pointer <-> short *,
 *   usize (__rustc_usize, 16-bit) <-> unsigned short.
 * Object names follow rsxcc.py's dec_name convention (upper-case, six
 * RAD50-safe characters): rpaddw -> RPADDW, rptop -> RPTOP, ...
 */

static short iosb[2];

extern void WTQIO(short *fnc, short *lun, short *efn, short *dpb,
                  short *iosb, short *prm, short *sts) __asm__("G$WTQ");

extern short rpaddw(short a, short b);
extern short rpsubw(short a, short b);
extern short rpmulw(short a, short b);
extern long rpaddl(long a, long b);
extern short rpldw(const short *p);
extern void rpstw(short *p, short v);
extern unsigned short rptop(const short *p);
extern unsigned short rpaddu(unsigned short a, unsigned short b);

static void putline(char *s, short n)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1;
    short prm[6];
    prm[0] = (short)s;
    prm[1] = n;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
}

int main(void)
{
    /* One character per check at the fixed positions below:
     *   R U S T _ C P R O B E _ . . . . . . . . \r \n
     * 0 1 2 3 4 5 6 7 8 9 1011 12............19 20 21
     * c = '.' pass, 'F' fail.  Checks, in order:
     *   0 i16 add        1 i16 sub       2 i16 mul
     *   3 i32 add        4 word store/load round trip
     *   5 pointer -> usize (16-bit)      6 pointer-width add
     *   7 negative i16 through the ABI */
    static char line[] = "RUST CPROBE ........\r\n";
    short cell = 0;
    short fails = 0;
    unsigned short w, w2;

    /* 0: i16 add */
    if (rpaddw(2, 3) != 5 || rpaddw(-1, 1) != 0) { line[12] = 'F'; fails++; }
    /* 1: i16 sub */
    if (rpsubw(10, 4) != 6) { line[13] = 'F'; fails++; }
    /* 2: i16 mul (values inside the i16 range; C int is 16-bit) */
    if (rpmulw(7, 6) != 42 || rpmulw(-3, 5) != -15) { line[14] = 'F'; fails++; }
    /* 3: i32 add (long arithmetic, result beyond 16 bits) */
    if (rpaddl(100000, 200000) != 300000) { line[15] = 'F'; fails++; }
    /* 4: word store/load round trip */
    rpstw(&cell, (short)0x1234);
    if (rpldw(&cell) != (short)0x1234) { line[16] = 'F'; fails++; }
    /* 5: pointer -> usize is 16-bit and equals the word address */
    w = rptop(&cell);
    if (w != (unsigned short)&cell) { line[17] = 'F'; fails++; }
    /* 6: pointer-width arithmetic */
    w2 = rpaddu(w, 2);
    if (w2 != (unsigned short)((unsigned short)&cell + 2)) { line[18] = 'F'; fails++; }
    /* 7: negative i16 values through the ABI (sign extension) */
    if (rpaddw(-30000, -1000) != (short)(-30000 - 1000)) { line[19] = 'F'; fails++; }

    putline(line, (short)(sizeof(line) - 1));
    return fails == 0 ? 0 : 1;
}