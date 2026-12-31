// E1: the RSXTL value types under exceptions: cleanup order on unwind, scope_exit and UniquePtr and Optional released by a throw, partial construction,
// exact/base/catch-all matching, rethrow, nested handlers, a throw from a destructor-bearing scope.  main returns 0 or the failing check.
#include <rsx/seh.h>
#include <rsx/scope_exit.h>
#include <rsx/unique_ptr.h>
#include <rsx/optional.h>

#define NOINLINE __attribute__((noinline))
extern "C" void rsx_fatal(int c) { __asm__ volatile("mov %0,r0\n\thalt" :: "r"(c + 100)); for (;;) {} }
void operator delete(void *) {}
void operator delete(void *, __SIZE_TYPE__) {}

static char trace[64];
static int tn;
static void note(char c) { if (tn < 63) trace[tn++] = c; trace[tn] = 0; }
static void reset() { tn = 0; trace[0] = 0; }
static bool is(const char *s) { const char *p = trace; while (*s && *p == *s) { p++; s++; } return !*s && !*p; }

struct Tag {
    char c;
    explicit Tag(char c_) : c(c_) { note('+'); note(c); }
    Tag(const Tag &o) : c(o.c) { note('+'); note(c); }          // a copy is a second object: it is destroyed as well
    ~Tag() { note('-'); note(c); }
};
struct Err { int code; };
struct Base { virtual ~Base() {} };
struct Derived : Base { int v; };

static void boom(int code) NOINLINE;
static void boom(int code) { throw Err{code}; }

// 1. locals are destroyed in reverse order while the exception passes
static int order() NOINLINE;
static int order()
{
    reset();
    try { Tag a('a'); { Tag b('b'); boom(1); } } catch (Err &e) { note('c'); return e.code; }
    return -1;
}

// 2. scope_exit runs on the throw; a dismissed one does not
static int scope_guard() NOINLINE;
static int scope_guard()
{
    int ran = 0, dismissed = 0;
    try {
        rsx::scope_exit g1([&] { ran++; });
        rsx::scope_exit g2([&] { dismissed++; });
        g2.dismiss();
        boom(2);
    } catch (Err &) {}
    return ran == 1 && dismissed == 0;
}

// 3. UniquePtr releases through its deleter
static int freed;
struct CountDelete { void operator()(Tag *) const { freed++; } };
static int unique_ptr_release() NOINLINE;
static int unique_ptr_release()
{
    Tag t('u');
    freed = 0;
    try { rsx::UniquePtr<Tag, CountDelete> p(&t); boom(3); } catch (Err &) {}
    return freed == 1;
}

// 4. Optional destroys what it holds
static int optional_release() NOINLINE;
static int optional_release()
{
    reset();
    try { rsx::Optional<Tag> o(Tag('o')); note('|'); boom(4); } catch (Err &) {}
    // the temporary goes after the move/copy into the Optional; what counts: one more destruction than the Optional's own copy would leave open
    int plus = 0, minus = 0;
    for (const char *p = trace; *p; p++) { if (*p == '+') plus++; if (*p == '-') minus++; }
    return plus == minus;
}

// 5. partial construction: members built so far are destroyed, the object's own destructor is not run
struct Part {
    Tag a, b;
    Tag c;
    Part(bool fail) : a('1'), b('2'), c(fail ? (boom(5), '3') : '3') {}
    ~Part() { note('P'); }
};
static int partial() NOINLINE;
static int partial()
{
    reset();
    try { Part p(true); } catch (Err &) { note('c'); }
    return is("+1+2-2-1c");
}
static int partial_ok() NOINLINE;
static int partial_ok()
{
    reset();
    { Part p(false); }
    return is("+1+2+3P-3-2-1");
}

// 6. matching: exact type, a base class, catch-all, the wrong type passing through
static int matching() NOINLINE;
static int matching()
{
    int r = 0;
    try { throw Derived(); } catch (Base &) { r |= 1; }
    try { throw Err{7}; } catch (...) { r |= 2; }
    try { try { throw 'x'; } catch (Err &) { r |= 100; } } catch (char) { r |= 4; }
    try { try { throw 5; } catch (long) { r |= 100; } } catch (int) { r |= 8; }      // int is not long: no conversion in a handler
    return r;
}

// 7. rethrow keeps the exception; cleanup between the two handlers runs
static int rethrow() NOINLINE;
static int rethrow()
{
    reset();
    try {
        try { Tag a('a'); boom(9); } catch (Err &) { note('x'); throw; }
    } catch (Err &e) { note('y'); return e.code; }
    return -1;
}

// 8. a handler's own locals are destroyed before the enclosing handler runs; a catch-all rethrow passes the type on
static int catch_all_rethrow() NOINLINE;
static int catch_all_rethrow()
{
    reset();
    try {
        try { boom(11); } catch (...) { Tag h('h'); throw; }
    } catch (Err &e) { note('z'); return e.code; }
    return -1;
}

// 9. the unwinding passes through several frames, each with its own cleanup
static void deep(int n) NOINLINE;
static void deep(int n) { Tag t('0' + n); if (n == 0) boom(12); deep(n - 1); }
static int deep_unwind() NOINLINE;
static int deep_unwind()
{
    reset();
    try { deep(3); } catch (Err &) { note('c'); }
    return is("+3+2+1+0-0-1-2-3c");
}

// 10. an exception leaves no stale context: many throw/catch rounds, then the chain is empty
static int rounds() NOINLINE;
static int rounds()
{
    int r = 0;
    for (int i = 0; i < 20; i++) {
        try { rsx::scope_exit g([&] { r++; }); boom(i); } catch (Err &e) { r += e.code == i ? 0 : 100; }
    }
    return r;
}

int main()
{
    if (order() != 1 || !is("+a+b-b-ac")) return 1;
    if (!scope_guard()) return 2;
    if (!unique_ptr_release()) return 3;
    if (!optional_release()) return 4;
    if (!partial()) return 5;
    if (!partial_ok()) return 6;
    if (matching() != 15) return 7;
    if (rethrow() != 9 || !is("+a-axy")) return 8;
    if (catch_all_rethrow() != 11 || !is("+h-hz")) return 9;
    if (!deep_unwind()) return 10;
    if (rounds() != 20) return 11;
    if (rsx_top != 0) return 12;
    return 0;
}
