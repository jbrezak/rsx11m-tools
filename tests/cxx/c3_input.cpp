// C3: TerminalInput, the keys-and-clock input on the resource classes (attached terminal, one outstanding read, a mark timer, a
// reactor over the two flags), against the fake executive.  Host and PDP-11 (simh).  main returns 0 or the failing check number.
#include "support.h"
#include "fake_exec.h"
#include <rsx/terminal_input.h>

using namespace rsx;

static const short LUN = 9;

struct Rig {
    LunPool luns;
    EventFlagPool flags;
    Result<LunLease> l;
    Result<EventFlagLease> k, t, c;
    Rig() : luns(LUN, 1), flags(5, 4), l(luns.reserve()), k(flags.reserve()), t(flags.reserve()), c(flags.reserve())
    {
        if (l.ok()) l.value().assign("TI", 0);
    }
    bool ok() const { return l.ok() && k.ok() && t.ok() && c.ok(); }
};

static const unsigned char A[1] = {'a'};
static const unsigned char B[1] = {'b'};

static int t_open_post_key()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 1;
    TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
    if (!in.open().ok() || !fake::attached[LUN]) return 2;
    if (fake::pending() != 0) return 3;                        // nothing is asked until post()
    if (!in.post().ok() || fake::pending() != 1) return 4;
    if (in.post().ok() || fake::pending() != 1) return 5;      // one read at a time
    unsigned char b = 0;
    if (in.key(b)) return 6;                                   // nothing arrived yet
    fake::completeData(LUN, A, 1);
    if (in.wait() != TerminalInput::Key) return 7;
    if (!in.key(b) || b != 'a') return 8;
    if (in.key(b)) return 9;                                   // a key is taken once
    if (!in.post().ok()) return 10;
    fake::completeData(LUN, B, 1);
    if (in.wait() != TerminalInput::Key || !in.key(b) || b != 'b') return 11;
    return 0;
}

static int t_tick()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 20;
    TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
    if (!in.open().ok() || !in.post().ok()) return 21;
    if (!in.arm(250).ok() || fake::lastMarkTicks != 15) return 22;        // 250 ms at 60 ticks a second
    if (in.arm(250).ok()) return 23;                                      // one tick at a time
    fake::fireMark(r.t.value().efn());
    if (in.wait() != TerminalInput::Tick) return 24;
    if (!in.stop().ok()) return 25;                                       // after the tick: stop, then arm again
    if (!in.arm(100).ok() || fake::lastMarkTicks != 6) return 26;
    if (!in.stop().ok() || fake::markPending[r.t.value().efn()]) return 27;   // stop cancels a pending mark
    if (!in.stop().ok()) return 28;                                       // and is harmless when nothing is armed
    return 0;
}

static int t_both_and_none()
{
    fake::reset();
    Rig r;
    if (!r.ok()) return 30;
    TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
    if (!in.open().ok() || !in.post().ok() || !in.arm(100).ok()) return 31;
    fake::completeData(LUN, A, 1);
    fake::fireMark(r.t.value().efn());
    if (in.wait() != (TerminalInput::Key | TerminalInput::Tick)) return 32;   // one pass serves both
    unsigned char b = 0;
    if (!in.key(b) || b != 'a') return 33;
    in.stop();
    // nothing will happen: the fake counts the deadlock and the call reports it
    if (!in.post().ok()) return 34;
    if (in.wait() != -1 || fake::deadlocks != 1) return 35;
    return 0;
}

static int t_failures_and_cleanup()
{
    fake::reset();
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        fake::cfg.failFn = io::ATT;                                // the attach is refused
        fake::cfg.failStatus = -5;
        if (in.open().ok() || fake::attached[LUN]) return 40;
        fake::cfg.failFn = 0;
        if (!in.open().ok()) return 41;                            // and it can be tried again
        if (in.open().ok()) return 42;                             // not twice
    }
    if (fake::attached[LUN]) return 43;                            // the destructor detached
    {
        Rig r;
        {
            TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
            if (!in.open().ok() || !in.post().ok() || !in.arm(500).ok()) return 44;
            if (fake::pending() != 1) return 45;
        }                                                          // leaves with a read out and a mark pending
        if (fake::pending() != 0 || fake::attached[LUN] || fake::markPending[r.t.value().efn()]) return 46;
        if (fake::kills < 1) return 47;                            // the read was cancelled, not abandoned
    }
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        if (in.post().ok() || in.arm(10).ok() || in.wait() != -1) return 48;   // not open: refused, nothing happens
        if (fake::pending() != 0) return 49;
    }
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        in.open();
        fake::cfg.rejectDsw = -4;                                  // the executive refuses the read
        if (in.post().ok() || fake::pending() != 0) return 50;
        if (!in.post().ok()) return 51;                            // the request is Idle again
    }
    return 0;
}

static int t_duplex_and_write()
{
    fake::reset();
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        if (!in.open().ok() || fake::chars[52] != 1) return 60;          // a write must not queue behind a read: full duplex
        if (!in.post().ok()) return 61;
        if (!in.write("hi", 2).ok() || fake::lastWriteLen != 2 || fake::lastWrite[0] != 'h' || fake::lastWrite[1] != 'i') return 62;
        if (fake::writesWhilePending != 1 || fake::deadlocks != 0) return 63;   // went out with the read still pending
    }
    if (fake::chars[52] != 0) return 64;                                 // the destructor put the mode back
    fake::reset();
    fake::chars[52] = 1;                                                 // already full duplex: left alone
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        if (!in.open().ok() || fake::chars[52] != 1) return 65;
    }
    if (fake::chars[52] != 1) return 66;
    fake::reset();
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        if (in.write("x", 1).ok() || fake::writes != 0) return 67;      // not open
        if (!in.open(false).ok() || fake::chars[52] != 0) return 68;     // the caller can leave the mode alone
        fake::cfg.failFn = io::WAL;
        fake::cfg.failStatus = -9;
        Status w = in.write("x", 1);
        if (w.ok() || w.domain() != Status::Iosb) return 69;            // a driver error comes back as a value
        fake::cfg.failFn = 0;
        // characteristics through the same attached device
        unsigned char pair[2] = {7, 0};
        fake::chars[7] = 42;
        if (!in.characteristic(7, &pair[1]).ok() || pair[1] != 42) return 70;
        if (!in.setCharacteristic(7, 9).ok() || fake::chars[7] != 9) return 71;
    }
    // a failure to set the mode ends open() cleanly
    fake::reset();
    {
        Rig r;
        TerminalInput in(r.l.value(), r.k.value(), r.t.value(), r.c.value());
        fake::cfg.failFn = io::SF_SMC;
        fake::cfg.failStatus = -3;
        if (in.open().ok() || fake::attached[LUN] || in.isOpen()) return 72;
        fake::cfg.failFn = 0;
        if (!in.open().ok()) return 73;
    }
    if (fake::attached[LUN] || fake::chars[52] != 0) return 74;
    return 0;
}

int main()
{
    int r;
    if ((r = t_open_post_key())) return r;
    if ((r = t_tick())) return r;
    if ((r = t_both_and_none())) return r;
    if ((r = t_failures_and_cleanup())) return r;
    if ((r = t_duplex_and_write())) return r;
    return 0;
}
