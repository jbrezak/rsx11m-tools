// RESPRB1: rsx::net::Resolver on the real BQTCP resolver (IPLIB H2IPP and IP2H through net/rsxres.mac).  Looks up RESPRB_NAME (a name the
// system's RESOLV$ORDER methods know: the HOSTS file, a HOST$name logical or DNS; resprb_name.h is written by build.sh from the environment
// RESPRB_NAME, default "localhost"), asks for the name of the address back, tries the "name:port" form and a name that cannot exist.
// "info" lines are measurements; FAIL lines are contract violations.  Ends with "RESPRB1 done bad=N".
#include <stdio.h>
#include <rsx/resolver.h>
#include "resprb_name.h"

using namespace rsx;
using namespace rsx::net;

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }

int main()
{
    LunPool luns(5, 5);
    EventFlagPool flags(5, 8);
    Result<LunLease> l = luns.reserve();
    Result<EventFlagLease> c = flags.reserve();
    check("resources", l.ok() && c.ok());
    if (bad) { printf("RESPRB1 done bad=%d\n", bad); return 1; }

    Resolver res(l.value().ref(), c.value().ref());
    Endpoint e;
    Status s = res.lookup(RESPRB_NAME, e, 7);
    printf("info lookup %s: domain %d raw %d  %u.%u.%u.%u port %u\n", RESPRB_NAME, (int)s.domain(), (int)s.raw(), (unsigned)e.octet(0), (unsigned)e.octet(1),
           (unsigned)e.octet(2), (unsigned)e.octet(3), (unsigned)e.port());
    check("lookup", s.ok() && !e.any());
    check("a name without a port leaves the default", s.ok() && e.port() == 7);

    char name[64];
    Size n = 0;
    s = res.reverse(e, name, sizeof name, ResNoNameAddr, &n);
    printf("info reverse: domain %d raw %d  length %u  '%s'\n", (int)s.domain(), (int)s.raw(), (unsigned)n, s.ok() && n < sizeof name ? (name[n] = 0, name) : "");
    check("reverse", s.ok() && n > 0);

    Endpoint p;
    char spec[80];
    Size k = 0;
    for (const char *q = RESPRB_NAME; *q && k < 60; q++) spec[k++] = *q;
    for (const char *q = ":8080"; *q; q++) spec[k++] = *q;
    spec[k] = 0;
    s = res.lookup(spec, p, 7);
    printf("info lookup %s: domain %d raw %d  port %u\n", spec, (int)s.domain(), (int)s.raw(), (unsigned)p.port());
    check("name:port", s.ok() && p.port() == 8080 && p == Endpoint(e.octet(0), e.octet(1), e.octet(2), e.octet(3), 8080));

    Endpoint none;
    s = res.lookup("no-such-host.invalid", none);
    printf("info lookup of a name that cannot exist: domain %d raw %d\n", (int)s.domain(), (int)s.raw());
    check("an unknown name is an error", !s.ok());

    // the same Resolver again after an error
    s = res.lookup(RESPRB_NAME, e, 7);
    check("lookup after an error", s.ok() && !e.any());
    printf("RESPRB1 done bad=%d\n", bad);
    return bad ? 1 : 0;
}
