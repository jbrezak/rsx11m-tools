// S2b: plain new throws rsx::BadAlloc (newthrow.cpp) when the heap is exhausted, on the SJLJ frame chain.  The heap is the fake of
// tests/cxx/fake_bqt.cpp (512 bytes).  main returns 0, else the failing check.
#include <rsx/seh.h>
#include <rsx/new.h>

#define NOINLINE __attribute__((noinline))
extern volatile int bqInits, bqAllocs, bqFrees, bqBadFrees;
extern "C" void rsx_fatal(int c) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(60 + (c & 15))); for (;;) {} }

static int logv[16], nlog;
static void put(int v) { logv[nlog++] = v; }
struct Member { int id; Member(int i) : id(i) { put(10 + i); } ~Member() { put(20 + id); } };
struct Thrower {
    Member m;
    char pad[8];
    Thrower() : m(1) { put(1); throw 5; }
};
struct Fine { Member m; Fine() : m(2) {} };

static void *volatile sink;

static int plain_throws() NOINLINE;
static int plain_throws()
{
    try { sink = new char[600]; } catch (rsx::BadAlloc &e) { return e.what()[0] == 'o' ? 1 : 2; }
    return 0;
}

static int tagged_throws() NOINLINE;
static int tagged_throws()
{
    try { sink = new (rsx::bqt) char[600]; } catch (rsx::BadAlloc &) { return 1; }
    return 0;
}

static int ctor_throws() NOINLINE;
static int ctor_throws()
{
    int fr = bqFrees;
    try { sink = new Thrower; } catch (int e) { return (e == 5 && bqFrees == fr + 1) ? 1 : 2; }     // the block went back to the default heap
    return 0;
}

static int tagged_ctor_throws() NOINLINE;
static int tagged_ctor_throws()
{
    int fr = bqFrees;
    try { sink = new (rsx::bqt) Thrower; } catch (int e) { return (e == 5 && bqFrees == fr + 1) ? 1 : 2; }   // the matching tagged delete ran
    return 0;
}

int main()
{
    if (plain_throws() != 1) return 1;
    if (bqBadFrees != 0) return 2;
    if (tagged_throws() != 1) return 3;
    // nothrow forms still return 0 and do not throw
    if (new (rsx::nothrow) char[600] != 0) return 4;
    if (new (rsx::bqt, rsx::nothrow) char[600] != 0) return 5;
    // memory that is there: no throw, usable
    Fine *f = new Fine;
    if (!f || f->m.id != 2) return 6;
    delete f;
    // a constructor that throws: members destroyed, block returned, the exception arrives
    nlog = 0;
    if (ctor_throws() != 1) return 7;
    if (nlog != 3 || logv[0] != 11 || logv[1] != 1 || logv[2] != 21) return 8;     // member built, body ran, member destroyed
    nlog = 0;
    if (tagged_ctor_throws() != 1) return 9;
    if (nlog != 3) return 10;
    // after all of that the heap is whole: a block that nearly fills it works again
    void *big = operator new(480, rsx::nothrow);
    if (!big) return 11;
    operator delete(big);
    if (bqBadFrees != 0) return 12;
    return 0;
}
