// TAGPRB: new (rsx::bqt) and new (rsx::static_heap) in one task, the default heap bqt, on the real executive.  MEMUSE (BQTLIB's byte count)
// tells which heap a block came from: blocks of the static arena never show in it.  Ends with "TAGPRB done bad=N".
#include <stdio.h>
#include <rsx/new.h>

extern "C" unsigned rsx_bu(void);

static volatile unsigned big = 40000;     // a variable: the compiler refuses an array above 32767 bytes
static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }
static int dtors;
struct Obj { int v; Obj(int x = 0) : v(x) {} ~Obj() { dtors++; } };

int main()
{
    printf("info MEMUSE at the start: %u\n", rsx_bu());
    Obj *b = new (rsx::bqt) Obj(1);
    unsigned afterBqt = rsx_bu();
    Obj *s = new (rsx::static_heap) Obj(2);
    check("new (rsx::bqt) is counted by BQTLIB", b && b->v == 1 && afterBqt > 0);
    check("new (rsx::static_heap) is not", s && s->v == 2 && rsx_bu() == afterBqt);
    check("two distinct blocks", (unsigned)b != (unsigned)s);
    Obj *p = new Obj(3);
    check("plain new is the default, bqt", p && rsx_bu() > afterBqt);
    rsx::destroy(rsx::static_heap, s);
    check("destroy on the arena runs the destructor and leaves MEMUSE alone", dtors == 1 && rsx_bu() > afterBqt);
    delete p;
    rsx::destroy(rsx::bqt, b);
    check("destroy and delete return the bqt blocks", dtors == 3 && rsx_bu() == 0);
    // the arena runs out by itself, nothrow says so, and it recovers
    static void *held[700];
    int n = 0, m = 0;
    while (n < 700 && (held[n] = new (rsx::static_heap, rsx::nothrow) char[16]) != 0) n++;
    printf("info %d blocks of 16 bytes from the arena\n", n);
    check("the arena is bounded", n > 100 && n < 700);
    check("and costs BQTLIB nothing", rsx_bu() == 0);
    for (int i = 0; i < n; i++) operator delete(held[i], rsx::static_heap);
    while (m < 700 && (held[m] = new (rsx::static_heap, rsx::nothrow) char[16]) != 0) m++;
    check("freeing it all gives the same number again", m == n);
    for (int i = 0; i < m; i++) operator delete[](held[i], rsx::static_heap);
    // a request above what BQTLIB takes: the arena is the one that says no, bqt refuses on its own limit
    check("a request over both limits is null on each", new (rsx::bqt, rsx::nothrow) char[big] == 0 && new (rsx::static_heap, rsx::nothrow) char[big] == 0);
    printf("TAGPRB done bad=%d\n", bad);
    return bad ? 1 : 0;
}
