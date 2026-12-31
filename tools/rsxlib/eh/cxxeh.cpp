// C++ exceptions on the frame chain (design: doc/RSXTL-design.md, S2b).  Build with the SJLJ compiler,
// -fno-rtti.  The names are the Itanium C++ ABI's (the compiler calls them); the unwinding is ours: a throw walks the
// chain twice, newest frame first.  Phase 1 only asks (compiler frames: does a catch clause take the type? SEH frames:
// does the filter say RSX_EXECUTE_HANDLER for RSX_X_CPP?); phase 2 runs the cleanups of the frames before the one that
// answered, then gives control to it.  A hardware fault never enters a catch clause (frame.c); a C++ exception may be
// taken by an SEH frame, whose handler ends it with rsx_ce().
//
// Limits (no virtual bases, no pointer conversions or qualification changes, no exception objects over 32 bytes, 4 in
// flight): they end in rsx_fatal, never in a wrong catch.
#include <rsx/seh.h>

extern "C" void (*rsx_crh)(void *);

namespace std {
struct type_info {                      // {vptr, name}: what the compiler emits for every type
    const char *__name;
    constexpr type_info(const char *n = 0) : __name(n) {}
    virtual int __kind() const;
};
}

namespace __cxxabiv1 {
enum { K_OTHER = 0, K_FUND = 1, K_CLASS = 2, K_SI = 3, K_VMI = 4, K_PTR = 5 };

struct __fundamental_type_info : std::type_info {
    constexpr __fundamental_type_info(const char *n) : std::type_info(n) {}
    int __kind() const;
};
struct __array_type_info : std::type_info { int __kind() const; };
struct __function_type_info : std::type_info { int __kind() const; };
struct __enum_type_info : std::type_info { int __kind() const; };
struct __pbase_type_info : std::type_info {
    unsigned __flags;
    const std::type_info *__pointee;
    constexpr __pbase_type_info(const char *n, unsigned fl, const std::type_info *p) : std::type_info(n), __flags(fl), __pointee(p) {}
    int __kind() const;
};
struct __pointer_type_info : __pbase_type_info {
    constexpr __pointer_type_info(const char *n, unsigned fl, const std::type_info *p) : __pbase_type_info(n, fl, p) {}
    int __kind() const;
};
struct __pointer_to_member_type_info : __pbase_type_info { const std::type_info *__context; int __kind() const; };
struct __class_type_info : std::type_info { int __kind() const; };
struct __si_class_type_info : __class_type_info { const __class_type_info *__base_type; int __kind() const; };
struct __base_class_type_info { const __class_type_info *__base_type; long __offset_flags; };
struct __vmi_class_type_info : __class_type_info {
    unsigned __flags;
    unsigned __base_count;
    __base_class_type_info __base_info[1];
    int __kind() const;
};
}

using namespace __cxxabiv1;

int std::type_info::__kind() const { return K_OTHER; }
int __fundamental_type_info::__kind() const { return K_FUND; }
int __array_type_info::__kind() const { return K_OTHER; }
int __function_type_info::__kind() const { return K_OTHER; }
int __enum_type_info::__kind() const { return K_FUND; }
int __pbase_type_info::__kind() const { return K_OTHER; }
int __pointer_type_info::__kind() const { return K_PTR; }
int __pointer_to_member_type_info::__kind() const { return K_OTHER; }
int __class_type_info::__kind() const { return K_CLASS; }
int __si_class_type_info::__kind() const { return K_SI; }
int __vmi_class_type_info::__kind() const { return K_VMI; }

#define FUND(sym, n) extern const __fundamental_type_info sym __asm__("_ZTI" n); \
                     const __fundamental_type_info sym(n)
FUND(ti_v, "v"); FUND(ti_b, "b"); FUND(ti_w, "w"); FUND(ti_c, "c"); FUND(ti_a, "a"); FUND(ti_h, "h");
FUND(ti_s, "s"); FUND(ti_t, "t"); FUND(ti_i, "i"); FUND(ti_j, "j"); FUND(ti_l, "l"); FUND(ti_m, "m");
FUND(ti_x, "x"); FUND(ti_y, "y"); FUND(ti_f, "f"); FUND(ti_d, "d"); FUND(ti_e, "e");

// what libstdc++ also provides: the pointer types the language itself makes (string literals, void *)
extern const __pointer_type_info ti_Pv __asm__("_ZTIPv");
extern const __pointer_type_info ti_PKv __asm__("_ZTIPKv");
extern const __pointer_type_info ti_Pc __asm__("_ZTIPc");
extern const __pointer_type_info ti_PKc __asm__("_ZTIPKc");
const __pointer_type_info ti_Pv("Pv", 0, &ti_v);
const __pointer_type_info ti_PKv("PKv", 0, &ti_v);
const __pointer_type_info ti_Pc("Pc", 0, &ti_c);
const __pointer_type_info ti_PKc("PKc", 1, &ti_c);

namespace {
enum { POOL = 4, PAYLOAD = 16 };        // words

struct Hdr {
    const std::type_info *type;
    void (*dtor)(void *);
    int count;                          // handlers using it; negative while it is being rethrown
    Hdr *next;                          // the caught-exception stack
    void *adj;                          // what a catch clause gets (set by the match that found the handler)
    RsxFrame *target;                   // phase 1 result ...
    int pad, sel;                       // ... the landing pad number plus one and the selector (0 for an SEH frame)
    int used;
    int data[PAYLOAD];
};

Hdr pool[POOL];
Hdr *caught;

// The compiler for this target has no weak symbols, so a translation unit that needs the type_info of a type emits its own copy, and the name
// of a copy that is not public starts with '*' (the Itanium ABI's "compare the addresses" mark).  The copies of one type are different
// objects with the same name, so the mark is ignored here: the types of two translation units match when their names do.  (Two types of
// the same name in anonymous namespaces of different units would match as well.)
inline const char *nm(const std::type_info *t) { const char *n = t->__name; return *n == '*' ? n + 1 : n; }

bool same(const std::type_info *a, const std::type_info *b)
{
    const char *p, *q;
    if (a == b)
        return true;
    for (p = nm(a), q = nm(b); *p && *p == *q; p++, q++) {}
    return *p == *q;
}

// Is C a base (or the same type) of T?  P is the object, moved to the base subobject on a yes.
bool upcast(const std::type_info *t, const std::type_info *c, void **p)
{
    if (same(t, c))
        return true;
    int k = t->__kind();
    if (k == K_SI)
        return upcast(static_cast<const __si_class_type_info *>(t)->__base_type, c, p);
    if (k == K_VMI) {
        const __vmi_class_type_info *v = static_cast<const __vmi_class_type_info *>(t);
        for (unsigned i = 0; i < v->__base_count; i++) {
            long of = v->__base_info[i].__offset_flags;
            if ((of & 1) || !(of & 2))  // a virtual or a private base is not for us
                continue;
            void *q = (char *)*p + (of >> 8);
            if (upcast(v->__base_info[i].__base_type, c, &q)) {
                *p = q;
                return true;
            }
        }
    }
    return false;
}

bool catches(const std::type_info *thrown, const std::type_info *c, void **p)
{
    int ck = c->__kind(), tk = thrown->__kind();
    if (ck == K_PTR) {                  // the same pointer type, any pointer to a catch (void *), a pointer to a base class, const added
        if (tk != K_PTR)
            return false;
        if (same(thrown, c) || (nm(c)[0] == 'P' && (nm(c)[1] == 'v' || (nm(c)[1] == 'K' && nm(c)[2] == 'v'))))
            return true;
        const __pbase_type_info *tp = static_cast<const __pbase_type_info *>(thrown), *cp = static_cast<const __pbase_type_info *>(c);
        if ((tp->__flags & ~cp->__flags & 7) != 0 || !tp->__pointee || !cp->__pointee)      // a catch may add const or volatile, not drop it
            return false;
        int pk = cp->__pointee->__kind(), tpk = tp->__pointee->__kind();
        if ((pk != K_CLASS && pk != K_SI && pk != K_VMI) || (tpk != K_CLASS && tpk != K_SI && tpk != K_VMI))
            return false;
        void **slot = static_cast<void **>(*p);             // the thrown pointer, stored in the exception object
        void *q = *slot;
        if (!q)
            return same(tp->__pointee, cp->__pointee) || upcast(tp->__pointee, cp->__pointee, &q);
        if (!upcast(tp->__pointee, cp->__pointee, &q))
            return false;
        *slot = q;                                          // the handler gets the pointer to the base subobject
        return true;
    }
    if (ck == K_FUND)
        return tk == K_FUND && same(thrown, c);
    if (ck == K_CLASS || ck == K_SI || ck == K_VMI)
        return upcast(thrown, c, p);
    return false;
}

int match(const void *ct, void *ctx)
{
    Hdr *h = static_cast<Hdr *>(ctx);
    void *p = h->data;
    if (ct && !catches(h->type, static_cast<const std::type_info *>(ct), &p))
        return 0;
    h->adj = p;
    return 1;
}

void restore(void *exc)
{
    Hdr *h = static_cast<Hdr *>(exc);
    rsx_us(h, h->target, h->pad, h->sel);
}

void begin(Hdr *h)
{
    h->count = h->count < 0 ? -h->count + 1 : h->count + 1;
    if (h != caught) {
        h->next = caught;
        caught = h;
    }
}

void raise(Hdr *h) __attribute__((noreturn));
void raise(Hdr *h)
{
    RsxFrame *f;
    rsx_crh = restore;
    for (f = rsx_top; f; f = f->prev) {         // phase 1
        int pad, sel;
        if (f->personality == &rsx_sp) {
            RsxExc e;
            if (!f->filter)
                continue;
            e.kind = RSX_X_CPP;
            e.pc = e.ps = e.sp = 0;
            e.operand = 0;
            e.sr0 = e.sr1 = e.sr2 = 0;
            e.info = h->data;
            e.ppc = 0;
            e.raw = 0;
            if (f->filter(&e) == RSX_EXECUTE_HANDLER) {
                h->target = f;
                h->pad = h->sel = 0;
                h->adj = h->data;
                rsx_hs(&e);
                begin(h);               // the handler ends it with rsx_ce
                rsx_uw(f, RSX_X_CPP + 1);
            }
        } else if (rsx_lk(f, match, h, &pad, &sel) == 2) {
            h->target = f;
            h->pad = pad;
            h->sel = sel;
            rsx_uh(f, pad, h, sel);     // phase 2
        }
    }
    rsx_fatal(RSX_FATAL_UNCAUGHT);
}

inline Hdr *of(void *obj) { return reinterpret_cast<Hdr *>(static_cast<char *>(obj) - __builtin_offsetof(Hdr, data)); }
}

extern "C" {

void *__cxa_allocate_exception(unsigned size)
{
    if (size > PAYLOAD * sizeof(int))
        rsx_fatal(RSX_FATAL_NOEXC);
    for (int i = 0; i < POOL; i++)
        if (!pool[i].used) {
            pool[i].used = 1;
            pool[i].count = 0;
            return pool[i].data;
        }
    rsx_fatal(RSX_FATAL_NOEXC);
}

void __cxa_free_exception(void *obj) { of(obj)->used = 0; }

void __cxa_throw(void *obj, const std::type_info *type, void (*dtor)(void *))
{
    Hdr *h = of(obj);
    h->type = type;
    h->dtor = dtor;
    h->count = 0;
    raise(h);
}

void *__cxa_begin_catch(void *exc)
{
    Hdr *h = static_cast<Hdr *>(exc);
    begin(h);
    return h->type->__kind() == K_PTR ? *static_cast<void **>(h->adj) : h->adj;     // a pointer is caught by value
}

void __cxa_end_catch(void)
{
    Hdr *h = caught;
    if (!h)
        return;
    if (h->count < 0) {                 // leaving a catch clause by a rethrow: the exception goes on
        if (++h->count == 0)
            caught = h->next;
        return;
    }
    if (--h->count == 0) {
        caught = h->next;
        if (h->dtor)
            h->dtor(h->data);
        h->used = 0;
    }
}

void __cxa_rethrow(void)
{
    Hdr *h = caught;
    if (!h)
        rsx_fatal(RSX_FATAL_TERMINATE);
    h->count = -h->count;
    raise(h);
}

void __cxa_call_unexpected(void *) { rsx_fatal(RSX_FATAL_TERMINATE); }
void __cxa_call_terminate(void *) { rsx_fatal(RSX_FATAL_TERMINATE); }
void rsx_ce(void) { __cxa_end_catch(); }
}

namespace std { void terminate() { rsx_fatal(RSX_FATAL_TERMINATE); } }
