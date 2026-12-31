// HEAPPRB: operator new/delete on whichever heap backend the task links (bqt, decc or static: tools/rsxlib/cxx/heap_*.cpp), the same
// source in three tasks.  Ends with "HEAPPRB done bad=N".  Nothing here runs a heap dry (DEC C's cannot be used after a refusal).
#include <stdio.h>
#include <rsx/new.h>

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }
static void *ALLOC(unsigned n) { return operator new(n, rsx::nothrow); }

int main()
{
    unsigned char *a = (unsigned char *)ALLOC(100), *b = (unsigned char *)ALLOC(100), *c = (unsigned char *)ALLOC(100);
    printf("info blocks %u %u %u\n", (unsigned)a, (unsigned)b, (unsigned)c);
    check("three blocks", a && b && c);
    if (!(a && b && c)) { printf("HEAPPRB done bad=%d\n", bad); return 1; }
    unsigned pa = (unsigned)a, pb = (unsigned)b, pc = (unsigned)c;
    check("blocks do not overlap", (pa + 100 <= pb || pb + 100 <= pa) && (pb + 100 <= pc || pc + 100 <= pb) && (pa + 100 <= pc || pc + 100 <= pa));
    check("word aligned", ((pa | pb | pc) & 1) == 0);
    for (int i = 0; i < 100; i++) { a[i] = 1; b[i] = 2; c[i] = 3; }
    operator delete(b);
    unsigned char *b2 = (unsigned char *)ALLOC(100);
    check("a block after a free", b2 != 0);
    check("the other blocks keep their contents", a[0] == 1 && a[99] == 1 && c[0] == 3 && c[99] == 3);
    operator delete(a); operator delete(b2); operator delete(c);
    // many small objects, in and out, and again
    void *held[40];
    int n = 0;
    for (int round = 0; round < 3; round++) {
        n = 0;
        while (n < 40 && (held[n] = ALLOC(24)) != 0) n++;
        if (round == 0) printf("info %d blocks of 24 bytes\n", n);
        for (int i = 0; i < n; i++) operator delete(held[i]);
    }
    check("forty small blocks, three rounds", n == 40);
    int *p = new int(7);
    int *q = new int[10];
    check("new and new[]", p && q && *p == 7);
    delete p; delete[] q;
    delete (int *)0;
    void *z1 = operator new(0), *z2 = operator new(0);
    check("a distinct block for a request of nothing", z1 && z2 && z1 != z2);
    operator delete(z1); operator delete(z2);
    check("a request that cannot be met returns null (nothrow)", operator new(65500, rsx::nothrow) == 0);
    printf("HEAPPRB done bad=%d\n", bad);
    return bad ? 1 : 0;
}
