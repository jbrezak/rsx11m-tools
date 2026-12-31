// ASTs (design section 6): a guard around code an AST must not interrupt, a registration of an AST routine, and a queue that
// carries completions from AST state to task state.  The resident parts are tools/rsxlib/ast (RSXAST.OLB): link them in the
// root segment.  An AST routine here runs with the registry's rules: no allocation, no I/O waits, no exceptions, no calls into an
// overlay; it posts into a queue and sets a flag, and the task's reactor does the rest.
#ifndef _RSX_AST_H
#define _RSX_AST_H
#include <rsx/delegate.h>
#include <rsx/event.h>
#include <rsx/ring.h>

extern "C" {
int rsx_ar(int kind, const void *key, void (*fn)(void *ctx, const void *key), void *ctx);   // 0 ok, -1 table full, -2 key in use
int rsx_au(int kind, const void *key);                                                      // 0 removed, -1 none
void rsx_ai(int kind, const void *key);          // the AST entry points call this (rsxast.mac)
unsigned rsx_ao(void);                           // ASTs that came for a key nobody had registered (cleared by the call)
extern int rsx_ia;                               // nonzero while an AST routine runs
}

namespace rsx {

enum AstKind { AstQio = 1, AstMark = 2, AstRas = 3 };

// Recognition of ASTs is off for the guard's life if it was on when the guard was made.  A guard made while ASTs were already
// disabled (by the task, by another guard, by an AST routine in progress) changes nothing and enables nothing: the previous
// state is what it gets back.  Keep the region tiny: no waits, no allocation, no callbacks.  An SST can still happen inside it.
class AstGuard {
public:
    AstGuard() : active_(exec::disableAst() == 1) { __asm__ volatile("" ::: "memory"); }
    AstGuard(const AstGuard &) = delete;
    AstGuard &operator=(const AstGuard &) = delete;
    ~AstGuard() { __asm__ volatile("" ::: "memory"); if (active_) exec::enableAst(); }
    bool active() const { return active_; }          // this guard did the disabling
private:
    bool active_;
};

// An AST routine bound to a key for as long as the object is armed; not copyable or movable (the address of the delegate is
// what the AST finds).  disarm() only removes the binding: the source must be finished first (the request completed or
// cancelled and waited for, the mark cancelled), or an AST already queued arrives for nobody (counted by rsx_ao, harmless).
class AstRegistration {
public:
    typedef Delegate<void(const void *)> Routine;
    AstRegistration() : kind_(0), key_(0) {}
    AstRegistration(const AstRegistration &) = delete;
    AstRegistration &operator=(const AstRegistration &) = delete;
    ~AstRegistration() { disarm(); }

    Status arm(AstKind kind, const void *key, Routine r)
    {
        if (kind_)
            return Status(Status::Lib, 40);                      // already armed
        routine_ = r;
        int rc = rsx_ar(kind, key, &AstRegistration::enter, this);
        if (rc != 0)
            return Status(Status::Lib, rc == -1 ? 41 : 42);      // table full / key already registered
        kind_ = kind;
        key_ = key;
        return Status::success();
    }
    Status disarm()
    {
        if (!kind_)
            return Status::success();
        rsx_au(kind_, key_);
        kind_ = 0;
        return Status::success();
    }
    bool armed() const { return kind_ != 0; }
private:
    static void enter(void *self, const void *key) { static_cast<AstRegistration *>(self)->routine_(key); }
    int kind_;
    const void *key_;
    Routine routine_;
};

// Completions on their way from AST state (push) to task state (pop).  A full queue loses nothing that matters: it sets the
// sticky overflow flag and the consumer rescans the authoritative state of every operation (each request's own status
// block).  push() may set a flag so that a waiting task wakes.  pop() and takeOverflow() run under an AstGuard.
template <class T, Size N> class AstQueue {
public:
    AstQueue() : overflow_(false) {}
    void wakeOn(EventFlagRef f) { wake_ = f; }
    // From an AST routine (or anywhere ASTs cannot interrupt).
    bool push(const T &v)
    {
        bool ok = ring_.push(v);
        if (!ok)
            overflow_ = true;
        if (wake_.valid())
            exec::setEf(wake_.efn());
        return ok;
    }
    bool pop(T &out) { AstGuard g; return ring_.pop(out); }
    Size size() { AstGuard g; return ring_.size(); }
    // True once after an overflow: the consumer then reconciles every source instead of trusting the queue.
    bool takeOverflow() { AstGuard g; bool o = overflow_; overflow_ = false; return o; }
private:
    RingBuffer<T, N> ring_;
    bool overflow_;
    EventFlagRef wake_;
};


// An AST routine written inline: a lambda (or any callable) held in the object, bound to (KIND, KEY) while the object lives.  The callable
// takes the key (`const void *`) or nothing.  The object has to outlive every AST that can still come (the source finished or cancelled
// first); the lambda runs in AST state, so the registry's rules apply: no allocation, no waits, no exceptions, no calls into an overlay.
//     short iosb[2];
//     AstLambda onRead(AstQio, iosb, [&](const void *) { bytes = iosb[1]; exec::setEf(done); });
//     exec::qioAst(io::RLB, lun, efn, iosb, buf, size, 0, 0, 0, 0);
template <class F> class AstLambda {
public:
    AstLambda(AstKind kind, const void *key, F f) : f_(f), status_(reg_.arm(kind, key, AstRegistration::Routine::template method<&AstLambda::call>(this))) {}
    AstLambda(const AstLambda &) = delete;
    AstLambda &operator=(const AstLambda &) = delete;
    Status status() const { return status_; }        // the result of the registration (table full, key in use)
    bool armed() const { return reg_.armed(); }
    void disarm() { reg_.disarm(); }
private:
    template <class G> static auto invoke(G &g, const void *k, int) -> decltype(g(k), void()) { g(k); }
    template <class G> static void invoke(G &g, const void *, long) { g(); }
    void call(const void *k) { invoke(f_, k, 0); }
    F f_;
    AstRegistration reg_;
    Status status_;
};
template <class F> AstLambda(AstKind, const void *, F) -> AstLambda<F>;

}   // namespace rsx
#endif
