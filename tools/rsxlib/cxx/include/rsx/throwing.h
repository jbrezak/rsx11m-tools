// The throwing facade (E2): the status API turned into exceptions for a task built with the EH profile (-fexceptions, "gcc": {"exceptions": true}).
// The classes themselves are unchanged and keep returning Status: a task, or a call, that does not want exceptions uses them as before, and the
// two styles mix freely in one program.  Nothing here allocates: an exception carries the Status and a literal saying what was attempted.
//
//     eh::check(ep.connect(addr), "connect");                 // throws rsx::Error when the status is not ok
//     Lun l = eh::value(pool.reserve(), "LUN");               // a Result<T>: the value, or the throw
//     eh::submit(req, io::RAL, 8, "read"); Size n = eh::finish(req, "read");
//
// Unwinding is safe for pending I/O because the owners quiesce in their destructors (QioRequest cancels and waits for the executive to hand its
// buffer back; leases release the LUN and the flag afterwards, in reverse order of construction).  Never throw out of an AST routine, a
// completion callback or a destructor: those stay status-only (doc/RSXTL-design.md section 9.3).
#ifndef _RSX_THROWING_H
#define _RSX_THROWING_H
#ifndef __cpp_exceptions
#error "rsx/throwing.h needs -fexceptions (the EH profile)"
#endif
#include <rsx/qio.h>
#include <rsx/result.h>
#include <rsx/status.h>
#include <rsx/terminal_input.h>

namespace rsx {

// What was thrown: the native status with its domain, and the operation (a string literal: no allocation, nothing to free).
struct Error {
    Status status;
    const char *what;
};

namespace eh {

[[noreturn]] inline void raise(Status s, const char *what = "") { throw Error{s, what}; }

// Success passes; everything else, a Pending status as well, is an error here: the caller asked for a result that is not there yet.
inline void check(Status s, const char *what = "") { if (!s.ok()) raise(s, what); }

// The classes that answer with a bool (Tty and the older interfaces): false is a Lib status 50, "the call failed", without a native code.
inline void check(bool ok, const char *what = "") { if (!ok) raise(Status(Status::Lib, 50), what); }

template <class T> T &value(Result<T> &r, const char *what = "") { if (!r.ok()) raise(r.status(), what); return r.value(); }
template <class T> T value(Result<T> &&r, const char *what = "") { if (!r.ok()) raise(r.status(), what); return move(r.value()); }

// A request: submit throws when the executive or the request refuses (nothing is in flight then); finish waits for the completion and returns
// the byte count, throwing the I/O status when the operation failed.
template <Size N> void submit(QioRequest<N> &q, short fn, Size bytes, const char *what = "", short p3 = 0, short p4 = 0, short p5 = 0, short p6 = 0)
{
    check(q.submit(fn, bytes, p3, p4, p5, p6), what);
}
template <Size N> Size finish(QioRequest<N> &q, const char *what = "")
{
    check(q.wait(), what);
    Size n = 0;
    check(q.reap(&n), what);
    return n;
}

// TerminalInput::wait returns the event bits, or -1 when the wait itself failed (nothing is pending, nothing can arrive): thrown here.
inline int wait(TerminalInput &in, const char *what = "wait")
{
    int ev = in.wait();
    if (ev < 0) raise(Status(Status::Lib, 51), what);
    return ev;
}

}   // namespace eh
}   // namespace rsx

// The text of the expression is the "what": RSX_CHECK(ep.connect(to)) throws Error{status, "ep.connect(to)"} when the call is not ok.  A literal, so
// nothing is allocated and nothing needs to be freed.
#define RSX_CHECK(expr) ::rsx::eh::check((expr), #expr)
#define RSX_VALUE(expr) ::rsx::eh::value((expr), #expr)
#endif
