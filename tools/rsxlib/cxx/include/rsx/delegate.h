// Delegate<R(Args...)>: a function or a method bound to an object, two words, no allocation.  An ordinary callback; the
// AST entry points have their own (design section 6).  Calling an empty one is a failed contract.
//     Delegate<int(int)> d = Delegate<int(int)>::method<&Counter::add>(&counter);
//     Delegate<int(int)> e = Delegate<int(int)>::function<&twice>();
#ifndef _RSX_DELEGATE_H
#define _RSX_DELEGATE_H
#include <rsx/base.h>

namespace rsx {

template <class Sig> class Delegate;

template <class R, class... A> class Delegate<R(A...)> {
public:
    Delegate() : thunk_(0) { u_.ctx = 0; }

    template <auto M, class C> static Delegate method(C *obj)
    {
        Delegate d;
        d.thunk_ = &callMethod<M, C>;
        d.u_.ctx = obj;
        return d;
    }
    template <auto F> static Delegate function()
    {
        Delegate d;
        d.thunk_ = &callFunction<F>;
        return d;
    }
    // A plain function pointer is kept as the context by a thunk of its own signature.
    static Delegate fromPointer(R (*f)(A...))
    {
        Delegate d;
        d.thunk_ = &callPointer;
        d.u_.fp = f;
        return d;
    }

    explicit operator bool() const { return thunk_ != 0; }
    R operator()(A... a) const
    {
        if (!thunk_)
            fail("Delegate: empty");
        return thunk_(*this, forward<A>(a)...);
    }
    bool operator==(const Delegate &o) const { return thunk_ == o.thunk_ && (thunk_ == &callPointer ? u_.fp == o.u_.fp : u_.ctx == o.u_.ctx); }
    bool operator!=(const Delegate &o) const { return !(*this == o); }
private:
    typedef R (*Thunk)(const Delegate &, A...);
    template <auto M, class C> static R callMethod(const Delegate &d, A... a) { return (static_cast<C *>(d.u_.ctx)->*M)(forward<A>(a)...); }
    template <auto F> static R callFunction(const Delegate &, A... a) { return F(forward<A>(a)...); }
    static R callPointer(const Delegate &d, A... a) { return d.u_.fp(forward<A>(a)...); }
    Thunk thunk_;
    union { void *ctx; R (*fp)(A...); } u_;
};

}   // namespace rsx
#endif
