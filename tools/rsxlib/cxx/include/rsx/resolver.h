// rsx::net::Resolver: host names and addresses through the BQTCP/IP resolver ACP (manual chapter 9; IPLIB's H2IPP and IP2H).
// The routines talk to the ACP on a LUN and an event flag of their own (the manual's RESLUN and RESEFN): the Resolver holds the ones it
// was given, so they come from the pools like every other LUN and flag.  The LUN does not need to be a TC: endpoint and is reassigned
// by the library; the calls are synchronous (the resolver waits on its flag) and stateless.
// Link LB:[1,1]IPLIB/LB behind GCC.OLB.  The resolver gives no reason for a failure (carry only): Lib 60 for a lookup that failed,
// 61 for a reverse lookup.  The order of the methods (logical names, HOSTS, DNS) is the system's: the logical RESOLV$ORDER.
#ifndef _RSX_RESOLVER_H
#define _RSX_RESOLVER_H
#include <rsx/net.h>

namespace rsx {
namespace net {

// IP2H's flags (manual 9.2.4)
enum ResolveFlag : unsigned short {
    ResAddr = 1,        // Q.ADR: write the address in numbers
    ResAppend = 2,      // Q.AAPP: the address in () after the name
    ResNoNameAddr = 4,  // Q.NADR: no match: the address in numbers
    ResNoNameQ = 8,     // Q.NQM: no match: '?'
    ResWildcard = 16,   // Q.WLD: 0.0.0.0 is '*'
    ResPort = 32,       // Q.PORT: append :n (the port follows the address)
    ResNul = 64         // Q.NULL: a NUL after the string (not counted)
};

class Resolver {
public:
    Resolver(LunRef lun, EventFlagRef efn) : lun_(lun), efn_(efn) {}

    // NAME (a string; it ends at a colon, and a number after the colon is the port, as in "host:80") to OUT.  A name without a port leaves
    // DEFAULTPORT.  Host names are 255 bytes at most.
    Status lookup(const char *name, Endpoint &out, unsigned short defaultPort = 0) const
    {
        Size n = 0;
        while (name && name[n]) n++;
        if (n == 0 || n > 255) return Status(Status::Lib, 62);
        unsigned char b[6];
        for (int i = 0; i < 4; i++) b[i] = 0;
        b[4] = (unsigned char)(defaultPort & 0xff); b[5] = (unsigned char)(defaultPort >> 8);
        if (exec::resolveHost(lun_.lun(), efn_.efn(), name, n, b) != 1) return Status(Status::Lib, 60);
        out = Endpoint(b[0], b[1], b[2], b[3], (unsigned short)(b[4] | (b[5] << 8)));
        return Status::success();
    }

    // The name of ADDR into BUF (SIZE bytes, FLAGS above).  *WRITTEN is the length.  With no flag a failed match is an error (Lib 61).
    Status reverse(const Endpoint &addr, char *buf, Size size, unsigned short flags = ResNoNameAddr, Size *written = 0) const
    {
        if (!buf || size == 0) return Status(Status::Lib, 62);
        Size n = 0;
        if (exec::resolveAddress(lun_.lun(), efn_.efn(), buf, size, addr.b, flags, &n) != 1) return Status(Status::Lib, 61);
        if (written) *written = n;
        return Status::success();
    }
private:
    LunRef lun_;
    EventFlagRef efn_;
};

}   // namespace net
}   // namespace rsx
#endif
