// Result<T>: a T or the Status that says why there is none.  A success carries no Status of its own (it is Status::success());
// a failure built from an ok Status is a bug and ends the task.
#ifndef _RSX_RESULT_H
#define _RSX_RESULT_H
#include <rsx/optional.h>
#include <rsx/status.h>

namespace rsx {

template <class T> class Result {
public:
    Result(const T &v) : v_(v) {}
    Result(T &&v) : v_(move(v)) {}
    Result(Status s) : s_(s) { if (s.ok()) fail("Result: ok status without a value"); }

    bool ok() const { return v_.hasValue(); }
    bool has_value() const { return ok(); }           // the standard's spellings (std::expected)
    explicit operator bool() const { return ok(); }
    Status status() const { return v_.hasValue() ? Status::success() : s_; }
    T &value() { return v_.value(); }
    const T &value() const { return v_.value(); }
    T valueOr(const T &d) const { return v_.valueOr(d); }
    T value_or(const T &d) const { return v_.valueOr(d); }
    Status error() const { return status(); }          // Status::success() when there is a value
    T &operator*() { return v_.value(); }
    const T &operator*() const { return v_.value(); }
    T *operator->() { return &v_.value(); }
    const T *operator->() const { return &v_.value(); }
private:
    Optional<T> v_;
    Status s_;
};

}   // namespace rsx
#endif
