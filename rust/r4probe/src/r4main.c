/* r4main.c - the R4 probe task's C side (handoff R4: raw bindings and
 * safe minimal RSX API; hello clock/terminal; ttio and ttprb;
 * cancellation; mixed C/Rust boundary).  Drives the Rust probe's raw
 * service sequence check by check (the ttio service set - ASNLUN,
 * attach, QIO read, MARK, CANMT, WFLORS, READEF - minus the ReGIS
 * mode query that has no terminal to answer on the telnet line, as
 * in the C ttio baseline), runs the safe-layer self-test, and writes
 * one status line to TI: via the WTQIO adapter ($QIO$WC).
 *
 * Shape follows r3probe's r3main.c: freestanding, no headers, no
 * library calls beyond the WTQIO adapter in GCC.OLB.  The task also
 * writes two evidence lines before the status line: the clock read
 * (GETTIM fields, RSX R4 CLOCK ...) and - from the Rust side - the
 * raw and safe terminal writes (R4 RAW WRITE OK / R4 SAFE WRITE OK),
 * so a passing run shows the clock and the terminal on the line.
 *
 * One character per check at the fixed positions below:
 *   R S X _ R 4 P R O B E _ . . . . . . . . . . . . . . . . \r \n
 * 0 ...........11 12.........................27 28 29
 * c = '.' pass, 'F' fail.  Checks, in order:
 *   0  raw GETTIM: service ok, hour/min/sec in range
 *   1  clock monotonic across two reads (rsxtty's seed formula)
 *   2  raw ASNLUN for TI: assigns a LUN
 *   3  raw $IO.$ATT attaches the LUN
 *   4  raw WTQIO $IO.$WAL write ("R4 RAW WRITE OK" on the line)
 *   5  read cancellation: post $IO.$RAL|$TF_RNE, $IO.$KIL, WAITFR
 *   6  raw $IO.$DET detaches
 *   7  safe layer: tty_open (bit 0 of r4stest)
 *   8  safe layer: tty_put write (bit 1)
 *   9  safe layer: tty_post read (bit 2)
 *  10  safe layer: tty_arm timer (bit 3)
 *  11  safe layer: tty_wait saw the tick (bit 4)
 *  12  safe layer: cancel leaves the timer flag clear (bit 5)
 *  13  safe layer: tty_close detaches (bit 6)
 *  14  mixed boundary: Rust invokes the C callback (bit 7 of the
 *      safe test, plus r4call over a two-argument C callback)
 *  15  safe API error path: tty_wait before open fails cleanly
 */

static short iosb[2];

extern void WTQIO(short *fnc, short *lun, short *efn, short *dpb,
                  short *iosb, short *prm, short *sts) __asm__("G$WTQ");

extern short r4clock(short *buf);
extern short r4asn(short *lun);
extern short r4put(short lun, const unsigned char *s, short n);
extern short r4ctl(short lun, short function);
extern short r4kill(short lun);
extern short r4mark(short ticks);
extern short r4wait(short *ev);
extern short r4stest(short (*cb)(short));
extern short r4call(short (*g)(short, short), short a, short b);

/* The safe layer's open/wait-before-open error path, exercised
 * directly: r4stest runs after the error-path check below, so
 * the terminal is still closed here. */
extern short r4swait(void);

static void putline(char *s, short n)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1;
    short prm[6];
    prm[0] = (short)s;
    prm[1] = n;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
}

/* Failure diagnostics: the observed values (hex) on a line after the
 * status line when any check fails.  Sized for the longest line the
 * block below can build (~84 chars with \r\n). */
static char dbg[112];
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

/* rsxtty's ttseed formula: a comparable time-of-day key. */
static unsigned long seed_of(short *now)
{
    return ((((unsigned long)now[3] * 60 + now[4]) * 60 + now[5]) << 12)
           | (unsigned long)now[6];
}

/* The two-argument callback for the r4call boundary check. */
static short cb2(short a, short b)
{
    return a * 3 - b;
}

/* The one-argument callback for the safe test: a running sum the
 * Rust side compares against n*7-3 per call. */
static short cb1(short n)
{
    return (short)(n * 7 - 3);
}

int main(void)
{
    static char line[] = "RSX R4PROBE ................\r\n";
    static char clkline[] = "RSX R4 CLOCK YY HH:MM:SS\r\n";
    short now1[8], now2[8];
    short fails = 0, r, killr, lun = -1;
    unsigned short safebad;

    /* 0: raw GETTIM - service ok, clock word positive, time fields
     * in range (the layout rsxtty.c established: [0] year-1900,
     * [3..6] hour/min/sec/centisecond) */
    r = r4clock(now1);
    if (r != 0 || now1[3] < 0 || now1[3] > 23
        || now1[4] < 0 || now1[4] > 59 || now1[5] < 0 || now1[5] > 59) {
        line[12] = 'F'; fails++;
    }
    /* clock evidence line (always printed, pass or fail) */
    {
        static const char D[] = "0123456789";
        short y = (short)(now1[0] % 100);
        clkline[13] = D[y / 10]; clkline[14] = D[y % 10];
        clkline[16] = D[now1[3] / 10]; clkline[17] = D[now1[3] % 10];
        clkline[19] = D[now1[4] / 10]; clkline[20] = D[now1[4] % 10];
        clkline[22] = D[now1[5] / 10]; clkline[23] = D[now1[5] % 10];
        putline(clkline, (short)(sizeof(clkline) - 1));
    }
    /* 1: clock monotonic across two reads */
    r = r4clock(now2);
    if (r != 0 || seed_of(now2) < seed_of(now1)) { line[13] = 'F'; fails++; }
    /* 2: raw ASNLUN - the LUN lease.  On failure checks 3-6 have no
     * terminal LUN to drive; they are marked without running rather
     * than driven against the task's own TI: assignment (LUN 1). */
    r = r4asn(&lun);
    if (r != 0 || lun < 0) {
        line[14] = 'F'; line[15] = 'F'; line[16] = 'F'; line[17] = 'F';
        line[18] = 'F'; fails += 5; lun = -1;
    }
    if (lun >= 0) {
        /* 3: attach */
        r = r4ctl(lun, 01400); /* $IO.$ATT */
        if (r != 0) { line[15] = 'F'; fails++; }
        /* 4: raw write */
        {
            static const unsigned char msg[] = "R4 RAW WRITE OK\r\n";
            if (r4put(lun, msg, (short)sizeof(msg)) != 0) { line[16] = 'F'; fails++; }
        }
        /* 5: read cancellation - post, kill, wait for completion */
        killr = r4kill(lun);
        if (killr != 0) { line[17] = 'F'; fails++; }
        /* 6: detach */
        r = r4ctl(lun, 02000); /* $IO.$DET */
        if (r != 0) { line[18] = 'F'; fails++; }
    }
    /* 15 (checked first, before the safe test opens anything): the
     * safe API's error path - wait before open must fail cleanly */
    r = r4swait();
    if (r != -1) { line[27] = 'F'; fails++; }
    /* 7..14: the safe-layer self-test; its failure bits map to the
     * dots above */
    safebad = (unsigned short)r4stest(cb1);
    if (safebad & 1) { line[19] = 'F'; fails++; }
    if (safebad & 2) { line[20] = 'F'; fails++; }
    if (safebad & 4) { line[21] = 'F'; fails++; }
    if (safebad & 8) { line[22] = 'F'; fails++; }
    if (safebad & 16) { line[23] = 'F'; fails++; }
    if (safebad & 32) { line[24] = 'F'; fails++; }
    if (safebad & 64) { line[25] = 'F'; fails++; }
    if (safebad & 128) { line[26] = 'F'; fails++; }
    /* 14 also: the two-argument C callback across the boundary -
     * cb2(5,9) - 2 = 4, and the None path's -8531 */
    if (r4call(cb2, 5, 9) != 4 || r4call(0, 0, 0) != -8531) {
        line[26] = 'F'; fails++;
    }

    if (fails) {
        dbgpos = 0;
        dputs("R4DBG clock=");
        dhex((unsigned short)now1[0]); dputs("/");
        dhex((unsigned short)now1[3]); dputs(":");
        dhex((unsigned short)now1[4]); dputs(":");
        dhex((unsigned short)now1[5]);
        dputs(" seed1="); dhex((unsigned short)(seed_of(now1) & 0xFFFF));
        dputs(" seed2="); dhex((unsigned short)(seed_of(now2) & 0xFFFF));
        dputs(" asn="); dhex((unsigned short)lun);
        dputs(" safe="); dhex(safebad);
        dputs(" kill="); dhex((unsigned short)killr);
        dputs("\r\n");
        putline(dbg, dbgpos);
    }
    putline(line, (short)(sizeof(line) - 1));
    return fails == 0 ? 0 : 1;
}