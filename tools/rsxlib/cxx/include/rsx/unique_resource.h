// UniqueResource<Policy>: the owner of one handle that is released by a synchronous call (a channel, a file id, a LUN lease).
// Not for anything with a request in flight (QIO, timers, ASTs): those need the state machines of design section 5.2.
//
// A Policy is a class with
//     typedef ... Handle;                          a small copyable value
//     static Handle invalid();                     the value of "none"
//     static bool isValid(Handle);                 usually h != invalid()
//     static Status close(Handle);                 release it; a failure leaves it owned so it can be retried
//     static void leaked(Handle, Status);          the destructor could not release it: report or end the task
#ifndef _RSX_UNIQUE_RESOURCE_H
#define _RSX_UNIQUE_RESOURCE_H
#include <rsx/status.h>

namespace rsx {

// A view: it never owns, closes or aborts anything.
template <class P> class ResourceRef {
public:
    typedef typename P::Handle Handle;
    ResourceRef() : h_(P::invalid()) {}
    explicit ResourceRef(Handle h) : h_(h) {}
    Handle get() const { return h_; }
    bool valid() const { return P::isValid(h_); }
private:
    Handle h_;
};

template <class P> class UniqueResource {
public:
    typedef typename P::Handle Handle;
    UniqueResource() : h_(P::invalid()) {}
    explicit UniqueResource(Handle adopt) : h_(adopt) {}
    UniqueResource(UniqueResource &&o) : h_(o.release()) {}
    UniqueResource(const UniqueResource &) = delete;
    UniqueResource &operator=(const UniqueResource &) = delete;
    // Moving over an owner closes what it owned; if that fails the handle is reported as leaked, not kept silently.
    UniqueResource &operator=(UniqueResource &&o)
    {
        if (this != &o) {
            Status s = reset();
            if (!s.ok()) P::leaked(h_, s);
            h_ = o.release();
        }
        return *this;
    }
    ~UniqueResource()
    {
        if (P::isValid(h_)) {
            Status s = P::close(h_);
            if (!s.ok())
                P::leaked(h_, s);
        }
    }

    Handle get() const { return h_; }
    bool valid() const { return P::isValid(h_); }
    ResourceRef<P> borrow() const { return ResourceRef<P>(h_); }
    // The owner gives it up without closing (the caller now owns it).
    Handle release() { Handle h = h_; h_ = P::invalid(); return h; }
    // Close it now and report; on failure it is still owned and reset() may be called again.
    Status reset()
    {
        if (!P::isValid(h_))
            return Status::success();
        Status s = P::close(h_);
        if (s.ok())
            h_ = P::invalid();
        return s;
    }
    // Take another handle; the old one is closed first and must close, else nothing changes and the status says why.
    Status reset(Handle adopt)
    {
        Status s = reset();
        if (s.ok())
            h_ = adopt;
        return s;
    }
private:
    Handle h_;
};

}   // namespace rsx
#endif
