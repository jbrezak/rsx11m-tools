/* DECMAL1/DECMAL2: DEC C's malloc/free (C$MLLC, C$FREE of CEISRSX), under DEC C's start-up (DECMAIN, C$MAIN: DECMAL1) and under the GCC
   start-up (START.OBJ: DECMAL2, which calls C$INIT itself once: C$INIT runs the malloc initialisation C$MLLI).  The checks are what holds;
   the "info" lines record how the allocator behaves at the end of the address space (see doc/RSXTL-design.md).
   Ends with "DECMAL done bad=N". */
#include <stdio.h>
#ifdef GCCSTART
void *malloc(unsigned n) __asm__("G$MAL");
void free(void *p) __asm__("G$FRE");
void cinit(void) __asm__("C$INIT");
#else
#include <stdlib.h>
#endif

static int bad;
static void check(const char *what, int ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }

int main()
{
    static void *piece[100];
    char *a, *b, *c, *b2;
    int i, n;
#ifdef GCCSTART
    cinit();
#endif
    a = (char *)malloc(100); b = (char *)malloc(100); c = (char *)malloc(100);
    printf("info blocks %u %u %u\n", (unsigned)a, (unsigned)b, (unsigned)c);
    check("three blocks", a && b && c);
    if (!(a && b && c)) { printf("DECMAL done bad=%d\n", bad); return 1; }
    check("blocks do not overlap", ((unsigned)a + 100 <= (unsigned)b || (unsigned)b + 100 <= (unsigned)a) &&
                                   ((unsigned)b + 100 <= (unsigned)c || (unsigned)c + 100 <= (unsigned)b) &&
                                   ((unsigned)a + 100 <= (unsigned)c || (unsigned)c + 100 <= (unsigned)a));
    check("word aligned", (((unsigned)a | (unsigned)b | (unsigned)c) & 1) == 0);
    for (i = 0; i < 100; i++) { a[i] = 1; b[i] = 2; c[i] = 3; }
    free(b);
    b2 = (char *)malloc(100);
    printf("info reuse of the freed block: %s\n", b2 == b ? "same address" : "different address");
    check("contents of the others kept", a[0] == 1 && a[99] == 1 && c[0] == 3 && c[99] == 3);
    free(a); free(b2); free(c);
    for (n = 0; n < 10; n++) piece[n] = malloc(1024);
    for (n = 0; n < 10; n++) free(piece[n]);
    for (n = 0; n < 10; n++) piece[n] = malloc(1024);
    printf("info ten 1024-byte blocks, freed and taken again: first %u last %u (%s)\n", (unsigned)piece[0], (unsigned)piece[9], piece[0] && piece[9] ? "all there" : "some missing");
    check("freed memory is reused before the limit", piece[0] != 0 && piece[9] != 0);
    for (n = 0; n < 10; n++) if (piece[n]) free(piece[n]);
    n = 0;
    while (n < 100 && (piece[n] = malloc(1024)) != 0) n++;
    printf("info %d blocks of 1024 bytes before malloc refused\n", n);
    for (i = 0; i < n; i++) free(piece[i]);
    { unsigned sz[5]; void *q; int k;
      sz[0] = 100; sz[1] = 512; sz[2] = 1024; sz[3] = 2048; sz[4] = 8192;
      for (k = 0; k < 5; k++) { q = malloc(sz[k]); printf("info after freeing all: malloc(%u) = %u\n", sz[k], (unsigned)q); if (q) free(q); } }
    i = 0;
    while (i < 100 && (piece[i] = malloc(1024)) != 0) i++;
    printf("info %d blocks of 1024 bytes after freeing them\n", i);
    for (i = 0; i < n; i++) free(piece[i]);
    printf("DECMAL done bad=%d\n", bad);
    return bad ? 1 : 0;
}
