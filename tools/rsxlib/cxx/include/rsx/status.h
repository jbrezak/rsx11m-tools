// Status: a native result code with the domain it came from.  Raw values are kept, never reinterpreted: a directive's DSW,
// an I/O status block's first word, a BQTCP result, a library or an application code each mean something else.
#ifndef _RSX_STATUS_H
#define _RSX_STATUS_H
#include <rsx/base.h>

namespace rsx {

class Status {
public:
    enum Domain : unsigned char {
        Ok,         // success; raw may carry extra information (an I/O status of 2, a byte count of a terminator)
        Pending,    // an I/O status block that is still zero: the operation has not completed
        Dsw,        // a directive status word: IE.xxx (negative)
        Iosb,       // the low byte of an I/O status block's first word: a driver or ACP error (negative)
        Net,        // a BQTCP result
        Lib,        // a library's own code
        App         // the application's
    };
    constexpr Status() : raw_(0), dom_(Ok) {}
    constexpr Status(Domain d, short raw) : raw_(raw), dom_(d) {}

    static constexpr Status success(short raw = 1) { return Status(Ok, raw); }
    // DSW: IS.SUC (1) is success, every other value is the directive's error.
    static constexpr Status fromDsw(short dsw) { return dsw == 1 ? Status(Ok, dsw) : Status(Dsw, dsw); }
    // The first word of an I/O status block: zero is not complete yet, the low byte 1 or any other positive value is a
    // success (the driver's own meaning of it stays in raw), a negative low byte is an error.
    static constexpr Status fromIosb(short w0)
    {
        return (signed char)(w0 & 0xff) > 0 ? Status(Ok, w0)
             : (w0 & 0xff) == 0 ? Status(Pending, w0) : Status(Iosb, (signed char)(w0 & 0xff));
    }

    constexpr bool ok() const { return dom_ == Ok; }
    constexpr bool pending() const { return dom_ == Pending; }
    constexpr Domain domain() const { return dom_; }
    constexpr short raw() const { return raw_; }
    constexpr bool operator==(const Status &o) const { return dom_ == o.dom_ && raw_ == o.raw_; }
    constexpr bool operator!=(const Status &o) const { return !(*this == o); }
private:
    short raw_;
    Domain dom_;
};

}   // namespace rsx
#endif
