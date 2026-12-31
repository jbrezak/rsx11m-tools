// NEWPRB: plain new throws rsx::BadAlloc when the heap says no (newthrow.cpp, the exception runtime of tools/rsxlib/eh, SJLJ compiler), on the
// real executive with BQTLIB's heap.  Ends with "NEWPRB done bad=N".
#include <stdio.h>
#include <rsx/new.h>

extern "C" unsigned rsx_bu(void);

static volatile unsigned big = 40000, bigger = 50000;     // variables: the compiler refuses an array above 32767 bytes
static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }
static int dtors;
struct Member { Member() {} ~Member() { dtors++; } };
struct Thrower { Member m; char pad[40]; Thrower() { throw 7; } };
static void *volatile sink;

int main()
{
    int caught = 0;
    try { sink = new char[big]; } catch (rsx::BadAlloc &) { caught = 1; }          // above BQTLIB's limit of 32766
    check("plain new of 40000 bytes throws BadAlloc", caught == 1 && rsx_bu() == 0);
    caught = 0;
    try { sink = new (rsx::bqt) char[bigger]; } catch (rsx::BadAlloc &) { caught = 1; }
    check("so does new (rsx::bqt)", caught == 1);
    check("nothrow returns null", new (rsx::nothrow) char[big] == 0);
    int v = 0;
    try { sink = new Thrower; } catch (int e) { v = e; }
    check("a constructor that throws: member destroyed, block returned", v == 7 && dtors == 1 && rsx_bu() == 0);
    // run the heap dry: the throw is how the program learns of it
    static void *held[100];
    int n = 0;
    try { for (; n < 100; n++) held[n] = new char[1024]; } catch (rsx::BadAlloc &) { caught = 2; }
    printf("info %d blocks of 1024 bytes before the throw\n", n);
    check("the heap ran dry and threw", caught == 2 && n > 8 && n < 100);
    for (int i = 0; i < n; i++) delete[] static_cast<char *>(held[i]);
    check("everything went back", rsx_bu() == 0);
    int again = 0;
    try { for (; again < n; again++) held[again] = new char[1024]; } catch (rsx::BadAlloc &) {}
    check("the same number can be taken again", again == n);
    for (int i = 0; i < again; i++) delete[] static_cast<char *>(held[i]);
    printf("NEWPRB done bad=%d\n", bad);
    return bad ? 1 : 0;
}
