// E4PRB1: exceptions across translation units and an object library, in a flat task and with split I/D.  One line per check; a line that
// starts with FAIL is a failure; "E4PRB1 done bad=N" at the end.  The exception classes (Base, Derived, ...) have their type_info in the
// library (e4a.cpp); main has its own copies of the references; catch matching compares the type names, so both agree.
#include <stdio.h>
#include <rsx/seh.h>
#include <rsx/timer.h>
#include "e4.hpp"

struct MainErr { int v; };                 // a type whose type_info exists only in this unit
static void throw_mainerr() { throw MainErr{42}; }
static void throw_derived7() { e4_throw_derived(7); }
static void throw_leaf9() { e4_throw_leaf(9); }
static void throw_two5() { throw Two(5); }
static void no_throw() {}

static int mainerr_through_catch_base() __attribute__((noinline));
static int mainerr_through_catch_base()
{
    int r = -2;
    try { r = e4_catch_base(throw_mainerr); } catch (MainErr &) { r = 0; }
    return r == 0;
}

static int bad;
static void report(const char *what, int ok)
{
    printf("%s %s\n", ok ? "ok  " : "FAIL", what);
    bad += !ok;
}


// rounds of a kind of work completed in one second of the clock (rsx::Timer): what an exception costs in this task.  The flag is a
// directive, so it is read once per batch of rounds, not per round.
static unsigned long rate(int kind) __attribute__((noinline));
static unsigned long rate(int kind)
{
    rsx::Timer t;
    if (!t.open() || !t.arm(1000))
        return 0;
    unsigned long n = 0;
    while (!t.fired()) {
        for (int i = 0; i < 50; i++) {
            switch (kind) {
            case 0: no_throw(); break;                                              // a call through a pointer
            case 1: e4_in_lib(no_throw); break;                                     // two frames with a cleanup and a try that does not fire
            case 2: e4_catch_base(throw_derived7); break;                           // a throw caught one frame up
            default: try { e4_in_lib(throw_derived7); } catch (Base &) {} break;    // a throw through two frames, a rethrow, a catch
            }
        }
        n += 50;
    }
    t.stop();
    return n;
}

int main()
{
    void *const top0 = (void *)rsx_top;
    {   // a thrown class whose type_info lives in the library, caught as itself, as its base, as a type three levels up
        int ok = 0; try { e4_throw_derived(3); } catch (Derived &d) { ok = d.code == 3 && d.why() == 2; }
        report("derived caught as Derived", ok);
        ok = 0; try { e4_throw_derived(4); } catch (Base &b) { ok = b.code == 4 && b.why() == 2; }
        report("derived caught as Base (virtual call into the library)", ok);
        ok = 0; try { e4_throw_leaf(5); } catch (Base &b) { ok = b.code == 5 && b.why() == 4; }
        report("leaf caught as Base through two levels", ok);
        ok = 0; try { e4_throw_leaf(6); } catch (Mid &m) { ok = m.code == 6; }
        report("leaf caught as Mid", ok);
        ok = 0; try { e4_throw_derived(7); } catch (Mid &) { ok = -1; } catch (Derived &d) { ok = d.code == 7; }
        report("a sibling class is not matched (Mid skipped, Derived taken)", ok == 1);
    }
    {   // fundamental and pointer types across the unit boundary
        int ok = 0; try { e4_throw_int(77); } catch (int v) { ok = v == 77; }
        report("int", ok);
        const char *s = 0; try { e4_throw_str("boom"); } catch (const char *p) { s = p; }
        report("const char *", s && s[0] == 'b' && s[3] == 'm');
        Derived d(8); Derived *got = 0;
        try { e4_throw_ptr(&d); } catch (Base *b) { got = static_cast<Derived *>(b); }
        report("Derived * caught as Base *", got == &d);
    }
    {   // a type of this unit thrown through a library frame with a guard and a catch (...) that rethrows
        e4_log = 0;
        int ok = 0; try { e4_in_lib(throw_mainerr); } catch (MainErr &e) { ok = e.v == 42; }
        report("a type of main through library frames", ok);
        printf("    log=%d\n", e4_log);
        report("the library's guards ran once each and its catch(...) once", e4_log == 102);
        e4_log = 0;
        ok = e4_in_lib(no_throw); report("no throw: returns through the guards", ok == 1 && e4_log == 2);
    }
    {   // a library catch for a type thrown from here, and from the library itself
        report("the library catches Base& thrown by the library", e4_catch_base(throw_derived7) == 7);
        report("the library catches Base& thrown by the library (leaf)", e4_catch_base(throw_leaf9) == 9);
        report("the library does not see a MainErr as Base (it passes on)", mainerr_through_catch_base());
        report("nothing thrown", e4_catch_base(no_throw) == -1);
        report("two bases: the library catches the second base Mid", e4_catch_two(throw_two5) == 1006);
        int ok = 0; try { throw_two5(); } catch (Derived &d) { ok = d.code == 5; }
        report("two bases: main catches the first base Derived", ok);
    }
    {   // the vtable (with the type_info) of Derived is the library's one, also for an object made here
        Derived d(1);
        const void *here = *(const void *const *)&d, *lib = e4_vtable();
        printf("    vtable lib=%x here=%x\n", (unsigned)(unsigned long)lib, (unsigned)(unsigned long)here);
        report("one vtable for Derived", lib == here);
    }
    {   // addresses: the metadata sits above the padding table (high addresses)
        unsigned long pad = (unsigned long)e4_pad_address(), ti = (unsigned long)e4_vtable(), fn = (unsigned long)(void *)&e4_throw_derived;
        printf("    pad=%x vtable=%x thrower=%x\n", (unsigned)pad, (unsigned)ti, (unsigned)fn);
        report("padding is in the way: the exception metadata is above 040000 (16 KB)", ti > 040000UL && pad > 0);
    }
    {   // the pool and the frame chain after many rounds
        int n = 0;
        for (int i = 0; i < 50; i++) {
            try { e4_in_lib(throw_derived7); } catch (Base &b) { n += b.code == 7; }
        }
        report("50 rounds through the library", n == 50 && (void *)rsx_top == top0);
    }
    {   // the cost, per second of the clock (not a check: the ratios are what is of interest)
        unsigned long a = rate(0), b = rate(1), c = rate(2), d = rate(3);
        printf("    perf per second: call=%lu guarded-call=%lu throw-catch=%lu throw-rethrow-catch=%lu\n", a, b, c, d);
        report("the clock ran", a > 0 && b > 0 && c > 0 && d > 0);
    }
    printf("E4PRB1 done bad=%d\n", bad);
    return bad != 0;
}
