/* File I/O through DEC C's run-time library (CEISRSX, via the G$ adapters of tools/rsxdec.json).
   Writes a text file, reads it back several ways, renames and removes it.  Each stage prints one line;
   the last line is "fileio done".  Files are in the default directory and are removed at the end.
   DEC C notes learned here: FCS support is linked explicitly ($PFCXF); a long goes first-word-high (adapter "swap");
   ftell on a text stream is an opaque token, usable only with fseek; SEEK_END is not supported; fseek back to a
   token after a read hit end-of-file does not return to the start of the file. */
#include <stdio.h>
#include <stdarg.h>

#ifndef DECLONG                         /* only the GCC header needs it: DEC C's own long is already DEC's */
#define DECLONG(x) (x)
#endif

#define A "FIOTMP.DAT"
#define B "FIOTM2.DAT"

static int vs(char *b, const char *fmt, ...)
{
    va_list ap;
    int r;
    va_start(ap, fmt);
    r = vsprintf(b, fmt, ap);
    va_end(ap);
    return r;
}

static int vp(const char *fmt, ...)
{
    va_list ap;
    int r;
    va_start(ap, fmt);
    r = vprintf(fmt, ap);
    va_end(ap);
    return r;
}

static int vf(FILE *f, const char *fmt, ...)
{
    va_list ap;
    int r;
    va_start(ap, fmt);
    r = vfprintf(f, fmt, ap);
    va_end(ap);
    return r;
}

int main(void)
{
    FILE *f;
    char buf[80];
    char blk[8];
    int c, n;
    long t, t0;
    fpos_t p;
    int i, k;
    char w[20];
    static char big[512];

    f = fopen(A, "w");
    if (f == NULL) { printf("open-w failed\n"); perror("fopen"); return 1; }
    fputs("alpha\n", f);
    fprintf(f, "beta %d\n", 42);
    fputc('g', f);
    fputc('\n', f);
    if (fflush(f) != 0) printf("fflush failed\n");
    fclose(f);
    printf("wrote\n");

    f = fopen(A, "r");
    if (f == NULL) { printf("open-r failed\n"); return 1; }
    t0 = ftell(f);
    printf("start %u %u\n", (unsigned)(t0 >> 16), (unsigned)t0);
    fgets(buf, sizeof buf, f);
    printf("line1 %s", buf);
    printf("seek0 %d\n", fseek(f, t0, 0));
    fgets(buf, sizeof buf, f);
    printf("again1 %s", buf);
    fgets(buf, sizeof buf, f);
    printf("line2 %s", buf);
    c = fgetc(f);
    printf("char %c\n", c);
    ungetc(c, f);
    c = fgetc(f);
    printf("again %c\n", c);
    fgetc(f);                               /* the newline */
    c = fgetc(f);
    printf("eof %d %d\n", c == EOF, feof(f) != 0);
    fclose(f);

    f = fopen(A, "a");
    fputs("delta\n", f);
    fclose(f);
    f = fopen(A, "r");
    n = 0;
    while (fgets(buf, sizeof buf, f) != NULL) n++;
    printf("lines %d\n", n);
    fclose(f);

    f = fopen(B, "wb");
    n = fwrite("0123456789", 1, 10, f);
    printf("fwrite %d\n", n);
    fclose(f);

    f = fopen(B, "rb");
    n = fread(blk, 1, 4, f);
    blk[n] = 0;
    printf("fread %d %s\n", n, blk);
    t = ftell(f);
    printf("tell %u %u\n", (unsigned)(t >> 16), (unsigned)t);
    printf("seek %d\n", fseek(f, 6L, SEEK_SET));
    n = fread(blk, 1, 3, f);
    blk[n] = 0;
    printf("A %d %s\n", n, blk);
    printf("seek %d\n", fseek(f, 0L, SEEK_SET));
    n = fread(blk, 1, 3, f);
    blk[n] = 0;
    printf("fread %d %s\n", n, blk);
    t = ftell(f);
    printf("tell %u %u\n", (unsigned)(t >> 16), (unsigned)t);
    fclose(f);

    f = fopen(B, "wb");                     /* a long position: 140 x 512 bytes = 71680 */
    for (n = 0; n < 140; n++) fwrite(big, 1, 512, f);
    t = ftell(f);
    printf("big %u %u\n", (unsigned)(t >> 16), (unsigned)t);
    fclose(f);
    f = fopen(B, "rb");
    printf("seek %d\n", fseek(f, 70000L, SEEK_SET));
    t = ftell(f);
    printf("pos %u %u\n", (unsigned)(t >> 16), (unsigned)t);
    fclose(f);

    printf("sprintf %d\n", sprintf(buf, "%d-%s", 7, "x"));
    printf("buf %s\n", buf);
    k = sscanf("12 ab", "%d %s", &i, w);
    printf("sscanf %d %d %s\n", k, i, w);
    vs(buf, "<%d>", 5);
    printf("vsprintf %s\n", buf);
    /* longs inside a va_list are an ordinary GCC long here: no DECLONG */
    vs(buf, "<%ld|%d|%lx>", 70000L, 3, 65536L);
    printf("vsprintf long %s\n", buf);
    vp("vprintf %ld %s\n", 70000L, "ok");
    vf(stdout, "vfprintf %lu %s\n", 65536L, "x");
    printf("long %ld\n", DECLONG(70000L));
    fprintf(stdout, "to stdout\n");
    fputs("fputs stdout\n", stdout);
    putchar('p'); putc('q', stdout); putchar('\n');
    fflush(stdout);

    f = fopen(A, "r");
    fgets(buf, sizeof buf, f);
    fgetpos(f, &p);
    fgets(buf, sizeof buf, f);
    printf("pos2 %s", buf);
    fsetpos(f, &p);
    fgets(buf, sizeof buf, f);
    printf("pos2 again %s", buf);
    while (fgets(buf, sizeof buf, f) != NULL) ;
    rewind(f);
    clearerr(f);
    fgets(buf, sizeof buf, f);
    printf("rewound %s", buf);
    printf("ferror %d\n", ferror(f));
    fclose(f);

    f = fopen(A, "r");                      /* feof and fseek, step by step */
    t0 = ftell(f);
    printf("e0 %d\n", feof(f) != 0);
    while (fgets(buf, sizeof buf, f) != NULL) ;
    printf("e1 %d\n", feof(f) != 0);
    printf("s1 %d\n", fseek(f, t0, 0));
    printf("e2 %d\n", feof(f) != 0);
    fgets(buf, sizeof buf, f);
    printf("l1 %s", buf);
    while (fgets(buf, sizeof buf, f) != NULL) ;
    rewind(f);
    printf("e3 %d\n", feof(f) != 0);
    fgets(buf, sizeof buf, f);
    printf("l2 %s", buf);
    fclose(f);

    printf("rename %d\n", rename(A, "FIOTM3.DAT"));
    f = fopen(A, "r");
    printf("gone %d\n", f == NULL);
    printf("remove %d\n", remove("FIOTM3.DAT"));
    printf("remove %d\n", remove(B));
    f = fopen("FIONONE.DAT", "r");
    printf("missing %d\n", f == NULL);
    printf("fileio done\n");
    return 0;
}
