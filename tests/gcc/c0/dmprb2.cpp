// DMPRB2: operator new/delete on BQTLIB's dynamic memory (tools/rsxlib/cxx/cxxrt.cpp, glue tools/rsxlib/dm/rsxbq.mac), with MEMUSE
// as the measure.  Ends with "DMPRB2 done bad=N".
#include <stdio.h>
#include <rsx/new.h>

extern "C" {
unsigned rsx_bu(void);
}

static int bad;
static void *ALLOC(unsigned n) { return operator new(n, rsx::nothrow); }
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }

int main()
{
    printf("info MEMUSE before the first allocation: %u\n", rsx_bu());
    void *a = ALLOC(100), *b = ALLOC(100), *c = ALLOC(100);
    printf("info blocks %u %u %u, MEMUSE %u\n", (unsigned)(unsigned long)a, (unsigned)(unsigned long)b, (unsigned)(unsigned long)c, rsx_bu());
    check("three blocks", a && b && c);
    if (!(a && b && c)) { printf("DMPRB2 done bad=%d\n", bad); return 1; }
    {
        unsigned long pa = (unsigned long)a, pb = (unsigned long)b, pc = (unsigned long)c;
        bool ok = (pa + 100 <= pb || pb + 100 <= pa) && (pb + 100 <= pc || pc + 100 <= pb) && (pa + 100 <= pc || pc + 100 <= pa);
        check("blocks do not overlap (in either address order)", ok);
    }
    check("word aligned", ((unsigned long)a & 1) == 0);
    for (int i = 0; i < 100; i++) { ((unsigned char *)a)[i] = 1; ((unsigned char *)b)[i] = 2; ((unsigned char *)c)[i] = 3; }
    unsigned used = rsx_bu();
    operator delete(b);
    printf("info MEMUSE after a free: %u (was %u)\n", rsx_bu(), used);
    check("MEMUSE falls on free", rsx_bu() < used);
    void *b2 = ALLOC(100);
    printf("info reuse of the freed block: %s\n", b2 == b ? "same address" : "different address");
    operator delete(a); operator delete(b2); operator delete(c);
    printf("info MEMUSE after freeing all: %u\n", rsx_bu());
    check("everything returned", rsx_bu() == 0);
    // $RQCB reads n + 2 as signed (the sign is its first-fit flag): above 32766 bytes ALLOC returns a block of the wrong size, so heapbqt.cpp
    // refuses those requests; 32766 itself is a block of 32768 and must work, end to end
    check("requests above 32766 bytes are refused", ALLOC(32767) == 0 && ALLOC(50000) == 0 && ALLOC(65535) == 0 && rsx_bu() == 0);
    {
        unsigned char *big = (unsigned char *)ALLOC(32766);
        printf("info 32766 bytes: %u, MEMUSE %u\n", (unsigned)big, rsx_bu());
        check("the largest request (32766 bytes) gets all of it", big != 0 && rsx_bu() == 32768);
        if (big) { big[0] = 1; big[32765] = 2; check("both ends of it are writable", big[0] == 1 && big[32765] == 2); operator delete(big); }
        check("and goes back", rsx_bu() == 0);
    }
    // growth: ask for more than the image leaves
    static void *piece[100];
    int n = 0;
    while (n < 100 && (piece[n] = ALLOC(1024)) != 0) n++;
    printf("info %d blocks of 1024 bytes before ALLOC refused, MEMUSE %u\n", n, rsx_bu());
    for (int i = 0; i < n; i++) operator delete(piece[i]);
    printf("info MEMUSE after freeing them: %u\n", rsx_bu());
    printf("DMPRB2 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
