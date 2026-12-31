// scope_exit<F> (P0052's name; ScopeExit is the project's older spelling): runs F when the scope ends unless released/dismissed.
// F must not throw or fail to complete; it is a cleanup.  scope_fail and scope_success are not here: they need to know whether
// the scope is being left by an exception, and the base layer has none; use dismiss() on success (the commit pattern).
#ifndef _RSX_SCOPE_EXIT_H
#define _RSX_SCOPE_EXIT_H
#include <rsx/base.h>

namespace rsx {

template <class F> class scope_exit {
public:
    explicit scope_exit(F f) : f_(move(f)), armed_(true) {}
    scope_exit(scope_exit &&o) : f_(move(o.f_)), armed_(o.armed_) { o.armed_ = false; }
    scope_exit(const scope_exit &) = delete;
    scope_exit &operator=(const scope_exit &) = delete;
    scope_exit &operator=(scope_exit &&) = delete;
    ~scope_exit() { if (armed_) f_(); }
    void release() { armed_ = false; }
    void dismiss() { armed_ = false; }
    bool armed() const { return armed_; }
private:
    F f_;
    bool armed_;
};

template <class F> scope_exit(F) -> scope_exit<F>;
template <class F> using ScopeExit = scope_exit<F>;

template <class F> scope_exit<F> make_scope_exit(F f) { return scope_exit<F>(move(f)); }
template <class F> scope_exit<F> makeScopeExit(F f) { return scope_exit<F>(move(f)); }

}   // namespace rsx
#endif
