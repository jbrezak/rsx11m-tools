// C1: the value types of tools/rsxlib/cxx/include/rsx, on the host and on the PDP-11 (simh).  main returns 0 or the number of
// the failing check (section * 100 + n).  No standard library: the same file builds with -fno-exceptions -fno-rtti.
#include <rsx/delegate.h>
#include <rsx/list.h>
#include <rsx/optional.h>
#include <rsx/pool.h>
#include <rsx/result.h>
#include <rsx/ring.h>
#include <rsx/scope_exit.h>
#include <rsx/span.h>
#include <rsx/status.h>
#include <rsx/unique_ptr.h>
#include <rsx/unique_resource.h>

#ifdef __pdp11__
extern "C" { int rsx_sj(int *jb) __attribute__((returns_twice)); void rsx_lj(int *jb, int v) __attribute__((noreturn)); }
static int jb[6];
#define SJ() rsx_sj(jb)
#define LJ() rsx_lj(jb, 1)
#define HALT_WITH(v) __asm__ volatile("mov %0,r0\n\thalt" :: "r"(v))
#else
#include <setjmp.h>
#include <unistd.h>
static jmp_buf jb;
#define SJ() setjmp(jb)
#define LJ() longjmp(jb, 1)
#define HALT_WITH(v) _exit(v)
#endif

static bool armed;
extern "C" void abort() { HALT_WITH(98); for (;;) {} }      // the compiler's trap for code it proved erroneous
namespace rsx {
[[noreturn]] void fail(const char *) { if (!armed) { HALT_WITH(99); for (;;) {} } armed = false; LJ(); }
}

// Does f end in rsx::fail?
static bool trips(void (*f)())
{
    armed = true;
    if (SJ() == 0) {
        f();
        armed = false;
        return false;
    }
    return true;
}

using namespace rsx;

static int live;
struct Obj {
    int v;
    Obj() : v(0) { live++; }
    Obj(int x) : v(x) { live++; }
    Obj(const Obj &o) : v(o.v) { live++; }
    Obj(Obj &&o) : v(o.v) { o.v = -1; live++; }
    Obj &operator=(const Obj &o) { v = o.v; return *this; }
    ~Obj() { live--; }
};

static int t_status()
{
    Status d;
    if (!d.ok() || d.domain() != Status::Ok) return 101;
    if (!Status::fromDsw(1).ok()) return 102;
    Status e = Status::fromDsw(-5);
    if (e.ok() || e.domain() != Status::Dsw || e.raw() != -5) return 103;
    if (Status::fromDsw(2).ok()) return 104;                     // only IS.SUC is a success of a directive
    Status i = Status::fromIosb(0x0101);
    if (!i.ok() || i.raw() != 0x0101) return 105;
    if (!Status::fromIosb(0x0002).ok()) return 106;              // another positive code: success, the driver's meaning is in raw
    if (!Status::fromIosb(0).pending() || Status::fromIosb(0).ok()) return 107;
    Status n = Status::fromIosb((short)0xfffa);                  // low byte 0xfa = -6
    if (n.ok() || n.domain() != Status::Iosb || n.raw() != -6) return 108;
    if (!(Status(Status::Net, 3) == Status(Status::Net, 3)) || Status(Status::Net, 3) == Status(Status::Lib, 3)) return 109;
    return 0;
}

static int t_optional()
{
    live = 0;
    {
        Optional<Obj> o;
        if (o.hasValue() || live != 0) return 201;
        if (!trips([] { Optional<Obj> e; (void)e.value(); })) return 202;
        o.emplace(5);
        if (!o || o->v != 5 || live != 1) return 203;
        o.emplace(6);                                            // the old one is destroyed first
        if (o->v != 6 || live != 1) return 204;
        Optional<Obj> c(o);
        if (live != 2 || c->v != 6) return 205;
        Optional<Obj> m(move(o));
        if (live != 3 || m->v != 6 || o.value().v != -1) return 206;   // o still holds a moved-from Obj
        o.reset();
        if (o.hasValue() || live != 2) return 207;
        c = m;
        if (live != 2 || c->v != 6) return 208;
        c = Optional<Obj>();
        if (c.hasValue() || live != 1) return 209;
        if (c.valueOr(Obj(9)).v != 9 || m.valueOr(Obj(9)).v != 6) return 210;
    }
    return live == 0 ? 0 : 211;
}

static int t_result()
{
    Result<int> r(42);
    if (!r.ok() || r.value() != 42 || !r.status().ok()) return 301;
    Result<int> f(Status(Status::Dsw, -3));
    if (f.ok() || f.status() != Status(Status::Dsw, -3) || f.valueOr(7) != 7) return 302;
    if (!trips([] { Result<int> x(Status(Status::App, 1)); (void)x.value(); })) return 303;
    if (!trips([] { Result<int> x((Status::success())); (void)x; })) return 304;       // a failure that is not one
    live = 0;
    {
        Result<Obj> o(Obj(3));
        if (!o.ok() || o.value().v != 3 || live != 1) return 305;
    }
    return live == 0 ? 0 : 306;
}

static int ran;
static int t_scope_exit()
{
    ran = 0;
    { auto g = makeScopeExit([] { ran++; }); if (ran != 0 || !g.armed()) return 401; }
    if (ran != 1) return 402;
    { auto g = makeScopeExit([] { ran += 10; }); g.dismiss(); }
    if (ran != 1) return 403;
    {
        auto g = makeScopeExit([] { ran += 100; });
        auto h = move(g);                                        // one run for the pair
        if (g.armed() || !h.armed()) return 404;
    }
    return ran == 101 ? 0 : 405;
}

struct IntPolicy {
    typedef int Handle;
    static int closed, failFor, leakedCount;
    static Handle invalid() { return -1; }
    static bool isValid(Handle h) { return h >= 0; }
    static Status close(Handle h) { if (h == failFor) return Status(Status::Lib, 7); closed++; return Status::success(); }
    static void leaked(Handle, Status) { leakedCount++; }
};
int IntPolicy::closed, IntPolicy::failFor = -2, IntPolicy::leakedCount;
typedef UniqueResource<IntPolicy> Chan;

static int t_unique_resource()
{
    IntPolicy::closed = IntPolicy::leakedCount = 0;
    { Chan c(4); if (!c.valid() || c.get() != 4) return 501; }
    if (IntPolicy::closed != 1) return 502;
    { Chan c; if (c.valid()) return 503; }
    if (IntPolicy::closed != 1) return 504;                      // nothing owned, nothing closed
    {
        Chan a(5);
        Chan b(move(a));
        if (a.valid() || !b.valid() || b.get() != 5) return 505;
        ResourceRef<IntPolicy> v = b.borrow();
        if (!v.valid() || v.get() != 5) return 506;
    }
    if (IntPolicy::closed != 2) return 507;                      // once for the pair
    {
        Chan a(6);
        int h = a.release();
        if (h != 6 || a.valid()) return 508;
    }
    if (IntPolicy::closed != 2) return 509;                      // released, not closed
    IntPolicy::failFor = 9;
    {
        Chan c(9);
        Status s = c.reset();
        if (s.ok() || s.raw() != 7 || !c.valid() || c.get() != 9) return 510;   // still owned: retry is possible
        IntPolicy::failFor = -2;
        if (!c.reset().ok() || c.valid()) return 511;
    }
    if (IntPolicy::leakedCount != 0) return 512;
    IntPolicy::failFor = 8;
    { Chan c(8); }                                               // the destructor cannot close it: reported
    IntPolicy::failFor = -2;
    if (IntPolicy::leakedCount != 1) return 513;
    {
        Chan c(1);
        if (!c.reset(2).ok() || c.get() != 2) return 514;
        c = Chan(3);
        if (c.get() != 3) return 515;
    }
    return 0;
}

static int deleted;
struct Del { void operator()(Obj *p) const { deleted++; delete p; } };
static int t_unique_ptr()
{
    live = deleted = 0;
    {
        UniquePtr<Obj, Del> p(new Obj(8));
        if (!p || p->v != 8 || (*p).v != 8 || live != 1) return 601;
        UniquePtr<Obj, Del> q(move(p));
        if (p || !q) return 602;
        if (!trips([] { UniquePtr<Obj, Del> e; (void)e->v; })) return 603;
        q.reset(new Obj(9));
        if (deleted != 1 || live != 1) return 604;
        Obj *raw = q.release();
        if (q || live != 1) return 605;
        delete raw;
    }
    return live == 0 && deleted == 1 ? 0 : 606;
}

static int t_span()
{
    int a[5] = {1, 2, 3, 4, 5};
    Span<int> s(a);
    if (s.size() != 5 || s[4] != 5 || s.empty()) return 701;
    if (!trips([] { int x[2] = {0, 0}; Span<int> t(x); (void)t[2]; })) return 702;
    if (s.first(2).size() != 2 || s.last(2)[0] != 4) return 703;
    if (s.subspan(1, 3)[0] != 2 || s.subspan(1, 3).size() != 3 || s.subspan(5).size() != 0) return 704;
    if (!trips([] { int x[2] = {0, 0}; Span<int>(x).subspan(1, 2); })) return 705;
    if (!trips([] { int x[2] = {0, 0}; Span<int>(x).subspan(3); })) return 706;
    if (!trips([] { int x[2] = {0, 0}; Span<int>(x).first(3); })) return 707;
    // lengths near 65535: off + n would wrap to a small number and pass a naive check
    char *fake = reinterpret_cast<char *>(0x100);
    Span<char> big(fake, 65000);
    if (!trips([] { Span<char>(reinterpret_cast<char *>(0x100), 65000).subspan(60000, 6000); })) return 708;
    if (!trips([] { Span<char>(reinterpret_cast<char *>(0x100), 65000).subspan(10, 65535); })) return 709;
    if (big.subspan(60000, 5000).size() != 5000) return 710;
    if (!trips([] { Span<char> n(0, 3); (void)n; })) return 711;
    Array<int, 3> ar;
    ar.fill(7);
    if (ar.size() != 3 || ar[2] != 7 || ar.span().size() != 3) return 712;
    if (!trips([] { Array<int, 3> z; (void)z[3]; })) return 713;
    Span<const int> c = s.asConst();
    if (c[0] != 1) return 714;
    int sum = 0;
    for (int v : s) sum += v;
    return sum == 15 ? 0 : 715;
}

struct Counter {
    int n;
    int add(int d) { n += d; return n; }
};
static int twice(int x) { return 2 * x; }
static int thrice(int x) { return 3 * x; }
static int t_delegate()
{
    typedef Delegate<int(int)> D;
    Counter c = {10};
    D m = D::method<&Counter::add>(&c);
    if (!m || m(5) != 15 || c.n != 15) return 801;
    D f = D::function<&twice>();
    if (f(21) != 42) return 802;
    D p = D::fromPointer(&thrice);
    if (p(3) != 9) return 803;
    if (D() || !trips([] { D e; e(1); })) return 804;
    D m2 = D::method<&Counter::add>(&c);
    if (!(m == m2) || m == f || p == D::fromPointer(&twice) || !(p == D::fromPointer(&thrice))) return 805;
    Counter other = {0};
    if (m == D::method<&Counter::add>(&other)) return 806;
    if (sizeof(D) > 2 * sizeof(void *)) return 807;              // two words
    return 0;
}

static int t_ring()
{
    RingBuffer<int, 3> r;
    int v;
    if (!r.empty() || r.pop(v) || r.capacity() != 3) return 901;
    if (!r.push(1) || !r.push(2) || !r.push(3) || r.push(4) || !r.full()) return 902;
    if (!r.pop(v) || v != 1 || !r.push(4)) return 903;           // wraps
    if (r.size() != 3 || r.front() != 2 || r.at(2) != 4) return 904;
    if (!r.pushOverwrite(5) || r.front() != 3) return 905;      // 2 dropped
    for (int i = 0; i < 2000; i++) {                             // many laps: the index arithmetic never overflows
        if (!r.pop(v) || !r.push(i)) return 906;
    }
    if (!r.pop(v) || v != 1997 || !r.pop(v) || v != 1998 || !r.pop(v) || v != 1999 || !r.empty()) return 907;
    if (!trips([] { RingBuffer<int, 2> e; (void)e.front(); })) return 908;
    if (!trips([] { RingBuffer<int, 2> e; e.push(1); (void)e.at(1); })) return 909;
    return 0;
}

struct Item : ListNode<> {
    int id;
    Item(int i) : id(i) {}
};
static int t_list()
{
    Item a(1), b(2), c(3);
    {
        IntrusiveList<Item> l;
        if (!l.empty() || l.front() || l.size() != 0) return 1001;
        l.pushBack(b);
        l.pushBack(c);
        l.pushFront(a);
        if (l.size() != 3 || l.front()->id != 1 || l.back()->id != 3) return 1002;
        int order = 0;
        for (Item &i : l) order = order * 10 + i.id;
        if (order != 123) return 1003;
        l.remove(b);
        if (b.linked() || l.size() != 2 || l.next(a)->id != 3) return 1004;
        l.remove(b);                                             // not linked: nothing happens
        if (!trips([] { IntrusiveList<Item> x; Item i(1); x.pushBack(i); x.pushBack(i); })) return 1005;
        if (l.popFront()->id != 1 || a.linked()) return 1006;
        Item d(4);
        {
            IntrusiveList<Item> l2;
            l2.pushBack(d);
            if (!d.linked()) return 1007;
        }                                                        // the list goes first: its nodes are released
        if (d.linked()) return 1008;
        {
            Item e(5);
            l.pushBack(e);
            if (l.size() != 2) return 1009;
        }                                                        // a node leaves its list when destroyed
        if (l.size() != 1) return 1010;
    }
    return c.linked() ? 1011 : 0;
}

static int t_pool()
{
    live = 0;
    {
        StaticPool<Obj, 3> p;
        Obj *x = p.alloc(1), *y = p.alloc(2), *z = p.alloc(3);
        if (!x || !y || !z || p.used() != 3 || live != 3) return 1101;
        if (p.alloc(4) != 0) return 1102;
        PoolId ix = p.idOf(x), iy = p.idOf(y);
        if (p.get(ix) != x || p.get(iy) != y || !(ix == p.idOf(x))) return 1103;
        p.free(y);
        if (p.get(iy) != 0 || live != 2 || p.used() != 2) return 1104;        // a stale id names nothing
        Obj *w = p.alloc(7);
        if (w != y || p.get(iy) != 0 || p.get(p.idOf(w))->v != 7) return 1105;  // the slot is reused, the old id stays stale
        if (p.owns(&*x) == false || p.owns(reinterpret_cast<Obj *>(0x10))) return 1108;
        if (p.get(PoolId::none()) != 0) return 1109;
    }
    if (live != 0) return 1110;                                  // the pool destroys what is still alive
        if (!trips([] { StaticPool<Obj, 2> q; Obj *o = q.alloc(1); q.free(o); q.free(o); })) return 1106;
        if (!trips([] { StaticPool<Obj, 2> q; Obj o(1); q.free(&o); })) return 1107;
    BufferPool<10, 2> bp;
    void *b1 = bp.alloc(), *b2 = bp.alloc();
    if (!b1 || !b2 || bp.alloc() != 0 || b1 == b2 || ((unsigned long)(unsigned short)(unsigned long)b1 & 1)) return 1111;
    unsigned char *q = static_cast<unsigned char *>(b1);
    for (int i = 0; i < 10; i++) q[i] = (unsigned char)i;
    unsigned char *r = static_cast<unsigned char *>(b2);
    for (int i = 0; i < 10; i++) r[i] = 0xff;
    for (int i = 0; i < 10; i++) if (q[i] != i) return 1112;
    PoolId id = bp.idOf(b1);
    bp.free(b1);
    if (bp.get(id) != 0 || bp.used() != 1) return 1113;
    Arena<20> ar;
    void *a1 = ar.alloc(3), *a2 = ar.alloc(2);
    if (!a1 || !a2 || ((unsigned long)(unsigned short)(unsigned long)a2 & 1) || ar.used() != 6) return 1114;   // 3, pad 1, 2
    if (ar.alloc(15) != 0 || ar.alloc(65535) != 0 || ar.alloc(14) == 0 || ar.left() != 0) return 1115;
    ar.reset();
    return ar.alloc(20) && ar.left() == 0 ? 0 : 1116;
}

// The spellings of the standard library (std::optional, std::expected, P0052) next to the project's own: code written to the
// standard names ports to a host compiler unchanged.
static int t_std_names()
{
    Optional<int> e, f(5);
    if (e.has_value() || !f.has_value() || f.value_or(9) != 5 || e.value_or(9) != 9) return 1201;
    Result<int> ok(7), bad(Status(Status::Dsw, -5));
    if (!ok.has_value() || bad.has_value() || ok.value_or(1) != 7 || bad.value_or(1) != 1) return 1202;
    if (*ok != 7 || !ok.error().ok() || bad.error() != Status(Status::Dsw, -5)) return 1203;
    struct P { int a; };
    Result<P> rp(P{3});
    if (rp->a != 3) return 1204;
    int n = 0;
    {
        scope_exit g([&] { n++; });
        if (n != 0) return 1205;
    }
    if (n != 1) return 1206;
    {
        scope_exit g([&] { n += 10; });
        g.release();                                              // P0052's name for dismiss
    }
    if (n != 1) return 1207;
    {
        auto g = make_scope_exit([&] { n += 100; });
        (void)g;
    }
    if (n != 101) return 1208;
    return 0;
}

int main()
{
    int r;
    if ((r = t_status())) return r;
    if ((r = t_optional())) return r;
    if ((r = t_result())) return r;
    if ((r = t_scope_exit())) return r;
    if ((r = t_unique_resource())) return r;
    if ((r = t_unique_ptr())) return r;
    if ((r = t_span())) return r;
    if ((r = t_delegate())) return r;
    if ((r = t_ring())) return r;
    if ((r = t_list())) return r;
    if ((r = t_pool())) return r;
    if ((r = t_std_names())) return r;
    return 0;
}
