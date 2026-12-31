// C4 notifications and inline AST routines (RSXTL): net::DataNotice (IO.RAS), and AstLambda / AstTimer, the examples of the programmers
// guide ("Inline AST routines"), against the fake executive.  Host and PDP-11 (simh).  A program of its own: c4_net.cpp fills the simh
// image at -O0.
#include "support.h"
#include "fake_exec.h"
#include <rsx/net.h>
#include <rsx/asttimer.h>

using namespace rsx;
using namespace rsx::net;

static const short LUN = 7;

struct Rig {
    LunPool luns;
    EventFlagPool flags;
    Result<LunLease> l, l2;
    Result<EventFlagLease> c, c2;
    Rig() : luns(LUN, 2), flags(5, 4), l(luns.reserve()), l2(luns.reserve()), c(flags.reserve()), c2(flags.reserve()) {}
    bool ok() const { return l.ok() && l2.ok() && c.ok() && c2.ok(); }
};

static int t_data_notice()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 200;
    UdpEndpoint u(r.l.value().ref(), r.c.value().ref());
    if (!u.create().ok()) return 201;
    EventFlagPool more(9, 2);
    Result<EventFlagLease> ctl = more.reserve(), ready = more.reserve();
    if (!ctl.ok() || !ready.ok()) return 202;
    exec::clearEf(ready.value().efn());
    DataNotice n(u.lun(), ctl.value().ref(), ready.value().ref());
    if (n.armed() || n.calls() != 0) return 203;
    if (!n.arm().ok() || !n.armed()) return 204;
    if (fake::rasCalls != 1) return 205;
    if (n.arm().ok()) return 206;                                   // already armed
    if (n.take()) return 207;                                       // nothing yet
    if (!fake::dataReady(u.lun().lun())) return 208;                // a packet arrives: the AST runs
    if (n.calls() != 1 || !n.take() || n.take()) return 209;        // counted, the flag set once
    if (!fake::dataReady(u.lun().lun()) || !fake::dataReady(u.lun().lun())) return 210;
    if (n.calls() != 3 || !n.take()) return 211;                    // persistent: no re-arming
    if (rsx_ao() != 0) return 212;                                  // no orphan ASTs
    if (!n.disarm().ok() || n.armed()) return 213;
    fake::dataReady(u.lun().lun());                                 // the driver still notifies: an orphan, harmless
    if (n.calls() != 3 || rsx_ao() != 1) return 214;
    // a refused QIO leaves the notice unarmed and the registry free
    fake::cfg.rejectDsw = -5;
    if (n.arm().ok() || n.armed()) return 215;
    if (!n.arm().ok()) return 216;
    return 0;
}

// Example 1 (programmers guide, "Inline AST routines"): an asynchronous read on a TCP socket whose completion AST is a lambda.
static int t_lambda_tcp_read()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 220;
    TcpEndpoint sock(r.l.value().ref(), r.c.value().ref());
    if (!sock.create().ok()) return 221;
    EventFlagRef done = r.c2.value().ref();
    static short iosb[2];
    static char buf[32];
    int bytes = -1;
    exec::clearEf(done.efn());
    // the routine is written where the read is started; it only records and sets the flag
    AstLambda onRead(AstQio, iosb, [&](const void *) { bytes = iosb[1]; exec::setEf(done.efn()); });
    if (!onRead.status().ok()) return 222;
    iosb[0] = iosb[1] = 0;
    if (exec::qioAst(fn::RLB, sock.lun().lun(), r.c.value().efn(), iosb, buf, sizeof buf, 0, 0, 0, 0) != 1) return 223;
    if (bytes != -1 || exec::readEf(done.efn()) == exec::IS_SET) return 224;           // nothing yet
    unsigned char data[5] = { 'h', 'e', 'l', 'l', 'o' };
    if (!fake::completeData(sock.lun().lun(), data, 5)) return 225;                  // the data arrives: the AST runs the lambda
    if (bytes != 5 || exec::readEf(done.efn()) != exec::IS_SET || buf[0] != 'h') return 226;
    if (rsx_ao() != 0) return 227;
    return 0;
}

// Example 2: a Timer whose lambda runs when it fires (a MARK TIME AST), with a lambda that takes no argument.
static int t_lambda_timer()
{
    fake::reset();
    fake::cfg.tps = 60;
    EventFlagPool pool(9, 1);
    Result<EventFlagLease> f = pool.reserve();
    if (!f.ok()) return 230;
    int ticks = 0;
    AstTimer tick(f.value().ref(), [&] { ticks++; });
    if (!tick.open().ok()) return 231;
    if (!tick.start(250).ok() || !tick.armed()) return 232;
    if (tick.start(250).ok()) return 233;                                            // already running
    if (ticks != 0) return 234;
    fake::fireMark(f.value().efn());                                                 // the time is up: the AST runs the lambda
    if (ticks != 1 || exec::readEf(f.value().efn()) != exec::IS_SET) return 235;     // and the flag is set for a Reactor
    tick.rearm();
    if (!tick.start(100).ok()) return 236;
    fake::fireMark(f.value().efn());
    if (ticks != 2) return 237;
    tick.rearm();
    if (!tick.start(100).ok() || !tick.stop().ok() || tick.armed()) return 238;     // cancelled before it fired
    if (rsx_ao() != 0) return 239;
    return 0;
}

int main()
{
    int r;
    if ((r = t_data_notice()) != 0) return r;
    if ((r = t_lambda_tcp_read()) != 0) return r;
    if ((r = t_lambda_timer()) != 0) return r;
    return 0;
}
