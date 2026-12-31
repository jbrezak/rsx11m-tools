// C2: LUN and event-flag pools, QioRequest, AttachedDevice, TerminalModeGuard, MarkTimer, against a fake executive that can reject,
// finish early, fail a cancel.  main returns 0 or the failing check (section * 100 + n).  Host and PDP-11 (simh).
#include "support.h"
#include "fake_exec.h"
#include <rsx/marktimer.h>
#include <rsx/qio.h>

using namespace rsx;

static int t_ticks()
{
    short t = 0;
    if (!ticksFor(1, 60, &t).ok() || t != 1) return 101;
    if (!ticksFor(17, 60, &t).ok() || t != 2) return 102;            // rounded up
    if (!ticksFor(500, 50, &t).ok() || t != 25) return 103;
    if (!ticksFor(0, 60, &t).ok() || t != 1) return 104;             // never 0: that would mean now
    if (!ticksFor(545000UL, 60, &t).ok() || t != 32700) return 105;
    if (ticksFor(546100UL + 40, 60, &t).ok()) return 106;            // 32768 ticks do not fit MARK
    if (!ticksFor(546100UL, 60, &t).ok() || t != 32766) return 107;
    Status s = ticksFor(0xffffffffUL, 60, &t);                       // the product itself overflows 32 bits
    if (s.ok() || s.raw() != 2) return 108;
    s = ticksFor(10, 0, &t);
    if (s.ok() || s.raw() != 1) return 109;
    s = ticksFor(10, -5, &t);
    if (s.ok() || s.raw() != 1) return 110;
    return 0;
}

static int t_lun()
{
    fake::reset();
    LunPool pool(9, 3);
    Result<LunLease> a = pool.reserve(), b = pool.reserve(), c = pool.reserve();
    if (!a.ok() || !b.ok() || !c.ok() || a.value().lun() != 9 || b.value().lun() != 10 || c.value().lun() != 11) return 201;
    Result<LunLease> d = pool.reserve();
    if (d.ok() || d.status().raw() != 10 || pool.available() != 0) return 202;
    {
        LunLease moved(move(b.value()));
        if (b.value().valid() || !moved.valid() || moved.lun() != 10) return 203;
    }                                                                 // the moved lease went out of scope: LUN 10 is back
    if (pool.available() != 1) return 204;
    Result<LunLease> e = pool.reserve();
    if (!e.ok() || e.value().lun() != 10) return 205;
    if (!pool.owns(9) || pool.owns(12) || pool.owns(8)) return 206;
    // restore: the device is put back before the LUN is returned
    {
        LunLease l(move(a.value()));
        if (!l.assign("TT", 1).ok() || fake::devName[9][0] != 'T' || fake::devUnit[9] != 1) return 207;
        l.restoreTo("TI", 0);
    }
    if (fake::devName[9][1] != 'I' || fake::devUnit[9] != 0 || pool.available() != 1) return 208;
    // a restore that fails keeps the LUN out of the pool
    LunLease l2(move(c.value()));
    l2.restoreTo("TI", 0);
    fake::cfg.assignDsw = -3;
    Status s = l2.release();
    if (s.ok() || s.raw() != -3 || !l2.valid() || pool.available() != 1) return 209;
    fake::cfg.assignDsw = 1;
    if (!l2.release().ok() || l2.valid() || pool.available() != 2) return 210;
    if (!trips([] { LunPool p(0, 1); (void)p; })) return 211;
    if (!trips([] { LunPool p(5, 17); (void)p; })) return 212;
    return 0;
}

static int t_efn()
{
    fake::reset();
    if (!trips([] { EventFlagPool p(12, 8); (void)p; })) return 301;     // 12-19 crosses the 16-flag group
    if (!trips([] { EventFlagPool p(20, 8); (void)p; })) return 302;     // 25-27 are the system's
    if (!trips([] { EventFlagPool p(0, 4); (void)p; })) return 303;
    if (!trips([] { EventFlagPool p(33, 4); (void)p; })) return 304;     // common flags: not ours to hand out
    EventFlagPool pool(1, 3), upper(17, 8);
    Result<EventFlagLease> a = pool.reserve(), b = pool.reserve(), c = pool.reserve(), d = pool.reserve();
    if (!a.ok() || !b.ok() || !c.ok() || d.ok() || a.value().efn() != 1 || c.value().efn() != 3) return 305;
    fake::setEfn(2);
    {
        EventFlagLease x(move(b.value()));
        if (!fake::efn(2)) return 306;
    }
    if (fake::efn(2) || pool.available() != 1) return 307;               // released: cleared and back in the pool
    if (efnGroup(1) != 0 || efnGroup(16) != 0 || efnGroup(17) != 1 || efnGroup(24) != 1) return 308;
    EventSet set;
    if (!set.add(a.value().ref()).ok() || !set.add(c.value().ref()).ok()) return 309;
    if (set.add(a.value().ref()).ok() || set.size() != 2) return 310;    // two at most
    fake::setEfn(3);
    Result<unsigned short> w = set.wait();
    if (!w.ok() || w.value() != 2) return 311;                           // the second flag only
    fake::setEfn(1);
    if (set.wait().value() != 3) return 312;
    Result<EventFlagLease> hi = upper.reserve();
    EventSet mixed;
    if (!mixed.add(a.value().ref()).ok() || mixed.add(hi.value().ref()).ok()) return 313;   // another group: refused here
    if (EventSet().wait().ok()) return 314;
    return 0;
}

static int t_qio()
{
    fake::reset();
    LunPool lp(9, 2);
    EventFlagPool ep(1, 4);
    LunLease lun(move(lp.reserve().value()));
    EventFlagLease ef(move(ep.reserve().value())), ctl(move(ep.reserve().value()));
    Size count = 0;

    {   // an ordinary request
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        if (r.state() != QioRequest<16>::Idle || r.capacity() != 16) return 401;
        if (!r.submit(io::RAL, 8).ok() || r.state() != QioRequest<16>::Pending || fake::pending() != 1) return 402;
        if (!r.poll().pending() || fake::efn(ef.efn())) return 403;
        if (r.submit(io::RAL, 1).raw() != 20 || r.state() != QioRequest<16>::Pending) return 404;   // busy: nothing changes
        if (!fake::complete(lun.lun(), 1, 5)) return 405;
        if (!r.wait().ok() || r.state() != QioRequest<16>::Completed) return 406;
        if (!r.reap(&count).ok() || count != 5 || r.state() != QioRequest<16>::Idle) return 407;
        if (r.reap().ok() || r.poll().ok()) return 408;                        // nothing to reap
        if (r.submit(io::RAL, 17).raw() != 21) return 409;                     // longer than the buffer
    }
    {   // rejected: the executive accepted nothing
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        fake::cfg.rejectDsw = -5;
        Status s = r.submit(io::RAL, 4);
        if (s.ok() || s.domain() != Status::Dsw || s.raw() != -5 || r.state() != QioRequest<16>::Idle || fake::pending() != 0) return 410;
        if (!r.submit(io::RAL, 4).ok()) return 411;
        fake::complete(lun.lun(), 1, 0);
        r.wait();
    }
    {   // finished before submit returned
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        fake::cfg.completeOnSubmit = true; fake::cfg.doneCount = 3;
        if (!r.submit(io::RAL, 4).ok() || r.state() != QioRequest<16>::Completed) return 412;
        if (!r.reap(&count).ok() || count != 3) return 413;
        fake::cfg.completeOnSubmit = false;
    }
    {   // finished with an error
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
        fake::complete(lun.lun(), (short)0xfffa, 0);                           // low byte 0xfa = -6
        Status s = r.wait();
        if (s.ok() || s.domain() != Status::Iosb || s.raw() != -6) return 414;
        if (r.reap().raw() != -6) return 415;
    }
    {   // cancel: the request ends with IE.ABO
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
        if (!r.cancel().ok() || r.state() != QioRequest<16>::Completed) return 416;
        Status s = r.reap();
        if (s.ok() || s.raw() != (signed char)0xf1) return 417;
    }
    {   // the request completes while the cancel is on its way: the cancel finds nothing to kill and the result is the real one
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
        fake::complete(lun.lun(), 1, 7);
        if (!r.cancel().ok() || r.state() != QioRequest<16>::Completed || !r.reap(&count).ok() || count != 7) return 418;
    }
    {   // a cancel that is accepted but does not complete: CancelRequested until it does
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        fake::cfg.killCompletes = false;
        r.submit(io::RAL, 4);
        if (!r.cancel().ok() || r.state() != QioRequest<16>::CancelRequested) return 419;
        int before = fake::deadlocks;
        if (!r.wait().pending() || fake::deadlocks != before + 1) return 420;  // would wait forever: the fake says so
        fake::complete(lun.lun(), (short)0xf1, 0);
        if (r.wait().ok() || r.state() != QioRequest<16>::Completed) return 421;
        r.reap();
        fake::cfg.killCompletes = true;
    }
    {   // stale flag: a new submit starts with the flag clear
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
        fake::complete(lun.lun(), 1, 1);
        r.wait(); r.reap();
        if (!fake::efn(ef.efn())) return 422;                                   // reaping leaves the flag alone
        r.submit(io::RAL, 4);
        if (fake::efn(ef.efn())) return 423;
        int before = fake::deadlocks;
        if (!r.wait().pending() || fake::deadlocks != before + 1) return 424;
        fake::complete(lun.lun(), 1, 2);
        if (!r.wait().ok()) return 425;
        r.reap();
    }
    {   // destroyed unreaped but done: fine; destroyed in flight: cancelled and waited for
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
        fake::complete(lun.lun(), 1, 1);
    }
    {
        QioRequest<16> r(lun.ref(), ef.ref(), ctl.ref());
        r.submit(io::RAL, 4);
    }
    if (fake::pending() != 0) return 426;
    // destroyed in flight and it cannot be cancelled: no safe way out
    if (!trips([] {
            LunPool lp(9, 1); EventFlagPool ep(1, 2);
            LunLease l(move(lp.reserve().value())); EventFlagLease e(move(ep.reserve().value())), c(move(ep.reserve().value()));
            fake::cfg.killDsw = -1;
            QioRequest<4> r(l.ref(), e.ref(), c.ref());
            r.submit(io::RAL, 4);
        })) return 427;
    // cancel accepted, never completes: also no safe way out
    fake::reset();
    if (!trips([] {
            LunPool lp(9, 1); EventFlagPool ep(1, 2);
            LunLease l(move(lp.reserve().value())); EventFlagLease e(move(ep.reserve().value())), c(move(ep.reserve().value()));
            fake::cfg.killCompletes = false;
            QioRequest<4> r(l.ref(), e.ref(), c.ref());
            r.submit(io::RAL, 4);
        })) return 428;
    if (fake::kills != 1) return 429;
    fake::reset();
    return 0;
}

static int t_device()
{
    fake::reset();
    LunPool lp(9, 1);
    EventFlagPool ep(1, 1);
    LunLease lun(move(lp.reserve().value()));
    EventFlagLease ef(move(ep.reserve().value()));
    QioSync io(lun.ref(), ef.ref());
    {
        AttachedDevice d;
        if (!d.attach(io).ok() || !d.attached() || !fake::attached[9]) return 501;
        if (d.attach(io).raw() != 30) return 502;
        fake::cfg.failFn = io::DET; fake::cfg.failStatus = (short)0xfffa;
        Status s = d.detach();
        if (s.ok() || !d.attached() || !fake::attached[9]) return 503;          // still attached: retry is possible
        fake::cfg.failFn = 0;
        if (!d.detach().ok() || d.attached() || fake::attached[9]) return 504;
        if (!d.detach().ok()) return 505;                                       // detaching nothing is fine
        if (!d.attach(io).ok()) return 506;
    }
    if (fake::attached[9]) return 507;                                          // the destructor detached it
    {
        AttachedDevice d;
        fake::cfg.failFn = io::ATT; fake::cfg.failStatus = (short)0xfff4;
        if (d.attach(io).ok() || d.attached()) return 508;
        fake::cfg.failFn = 0;
    }
    return 0;
}

static int t_modes()
{
    fake::reset();
    LunPool lp(9, 1);
    EventFlagPool ep(1, 1);
    LunLease lun(move(lp.reserve().value()));
    EventFlagLease ef(move(ep.reserve().value()));
    QioSync io(lun.ref(), ef.ref());
    fake::chars[52] = 0; fake::chars[5] = 1; fake::chars[6] = 2;
    {
        TerminalModeGuard g(io);
        if (!g.set(52, 1).ok() || fake::chars[52] != 1 || g.pending() != 1) return 601;
        if (!g.set(5, 1).ok() || g.pending() != 1) return 602;                  // already that value: not recorded
        if (!g.set(6, 9).ok() || fake::chars[6] != 9 || g.pending() != 2) return 603;
        fake::cfg.failFn = io::SF_SMC; fake::cfg.failStatus = (short)0xfff0;
        if (g.set(5, 7).ok() || fake::chars[5] != 1 || g.pending() != 2) return 604;   // a failed set changes and records nothing
        Status s = g.restore();
        if (s.ok() || g.pending() != 2 || fake::chars[6] != 9) return 605;      // restore stops at the failure and keeps the rest
        fake::cfg.failFn = 0;
        if (!g.restore().ok() || g.pending() != 0 || fake::chars[6] != 2 || fake::chars[52] != 0) return 606;
        unsigned char v = 0;
        if (!g.get(6, &v).ok() || v != 2) return 607;
        g.set(52, 1);
    }
    if (fake::chars[52] != 0) return 608;                                       // the destructor restored it
    {
        TerminalModeGuard g(io);
        for (int i = 0; i < 8; i++) if (!g.set((unsigned char)(100 + i), 1).ok()) return 609;
        if (g.set(120, 1).raw() != 31) return 610;                              // the ninth does not fit
    }
    if (fake::chars[100] != 0 || fake::chars[107] != 0) return 611;
    return 0;
}

static int t_timer()
{
    fake::reset();
    EventFlagPool ep(1, 2);
    EventFlagLease ef(move(ep.reserve().value()));
    {
        MarkTimer t(ef.ref());
        if (t.arm(100).raw() != 3) return 701;                                  // not opened
        fake::cfg.tps = 0;
        if (t.open().ok() || t.open().raw() != 1) return 702;
        fake::cfg.tps = 60;
        if (!t.open().ok()) return 703;
        if (!t.arm(1000).ok() || fake::lastMarkTicks != 60 || !t.armed() || !fake::markPending[ef.efn()]) return 704;
        if (t.arm(10).raw() != 4) return 705;                                   // one at a time
        if (t.fired()) return 706;
        fake::fireMark(ef.efn());
        if (!t.fired()) return 707;
        if (!t.stop().ok() || t.armed() || fake::efn(ef.efn())) return 708;     // cleared
        if (t.arm(600000UL).raw() != 2 || t.armed()) return 709;                // 36000 ticks do not fit
        fake::cfg.markDsw = -9;
        Status s = t.arm(10);
        if (s.ok() || s.raw() != -9 || t.armed()) return 710;
        fake::cfg.markDsw = 1;
        if (!t.arm(10).ok()) return 711;
    }
    if (fake::markPending[ef.efn()]) return 712;                                // the destructor cancelled the mark
    return 0;
}

int main()
{
    int r;
#ifdef C2_ONLY
    return C2_ONLY();
#endif
    if ((r = t_ticks())) return r;
    if ((r = t_lun())) return r;
    if ((r = t_efn())) return r;
    if ((r = t_qio())) return r;
    if ((r = t_device())) return r;
    if ((r = t_modes())) return r;
    if ((r = t_timer())) return r;
    return 0;
}
