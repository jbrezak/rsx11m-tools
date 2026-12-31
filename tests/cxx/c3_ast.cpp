// C3: AstGuard, the AST registry and entry, AstQueue, Reactor, against a fake executive that delivers ASTs the way the real one
// does (not while recognition is disabled or an AST routine runs; queued, first in first out).  Host and PDP-11 (simh).
#include "support.h"
#include "fake_exec.h"
#include <rsx/ast.h>
#include <rsx/qio.h>
#include <rsx/reactor.h>

using namespace rsx;

static int iaInside, order[8], norder;
static short iosbs[10][2];

struct Probe {
    int hits;
    void onAst(const void *key)
    {
        hits++;
        iaInside = rsx_ia;
        if (norder < 8) order[norder++] = (int)((const short (*)[2])key - iosbs);
    }
};

static int t_guard()
{
    fake::reset();
    {
        AstGuard a;
        if (!a.active() || !fake::astDisabled) return 101;
        {
            AstGuard b;                                   // already disabled: changes nothing
            if (b.active()) return 102;
        }
        if (!fake::astDisabled) return 103;               // the inner guard did not enable them
    }
    if (fake::astDisabled) return 104;
    // in an AST routine the guard is inactive too (recognition is off there)
    static bool innerActive;
    innerActive = true;
    struct R { static void f(void *, const void *) { AstGuard g; innerActive = g.active(); } };
    if (rsx_ar(AstQio, &iosbs[0], &R::f, 0) != 0) return 105;
    exec::qioAst(io::RAL, 9, 1, iosbs[0], 0, 0, 0, 0, 0, 0);
    fake::complete(9, 1, 0);
    rsx_au(AstQio, &iosbs[0]);
    if (innerActive || fake::astsDelivered != 1) return 106;
    return 0;
}

static int t_registry()
{
    fake::reset();
    Probe p = {0};
    AstRegistration r1, r2, extra[8];
    typedef AstRegistration::Routine R;
    if (!r1.arm(AstQio, &iosbs[0], R::method<&Probe::onAst>(&p)).ok() || !r1.armed()) return 201;
    if (r1.arm(AstQio, &iosbs[1], R::method<&Probe::onAst>(&p)).raw() != 40) return 202;       // armed already
    if (r2.arm(AstQio, &iosbs[0], R::method<&Probe::onAst>(&p)).raw() != 42) return 203;       // the key is taken
    if (!r2.arm(AstMark, &iosbs[0], R::method<&Probe::onAst>(&p)).ok()) return 204;            // another kind: another key
    int armed = 0;
    for (int i = 0; i < 8; i++) {
        Status s = extra[i].arm(AstQio, &iosbs[2 + (i % 8)], R::method<&Probe::onAst>(&p));
        if (s.ok()) armed++; else if (s.raw() != 41) return 205;
    }
    if (armed != 6) return 206;                                                                 // 8 slots, two used
    r1.disarm();
    if (r1.armed() || !extra[7].arm(AstQio, &iosbs[0], R::method<&Probe::onAst>(&p)).ok()) return 207;   // the slot is free again
    rsx_ao();
    // an AST for a key nobody holds is counted and does nothing
    exec::qioAst(io::RAL, 9, 1, iosbs[9], 0, 0, 0, 0, 0, 0);
    fake::complete(9, 1, 0);
    if (rsx_ao() != 1 || p.hits != 0 || rsx_ia != 0) return 208;
    return 0;
}

static int t_deliver()
{
    fake::reset();
    Probe p = {0};
    AstRegistration r[3];
    typedef AstRegistration::Routine R;
    for (int i = 0; i < 3; i++) r[i].arm(AstQio, &iosbs[i], R::method<&Probe::onAst>(&p));
    // one completion: the routine runs in AST state, once, with the flag set
    exec::qioAst(io::RAL, 9, 1, iosbs[0], 0, 0, 0, 0, 0, 0);
    fake::complete(9, 1, 4);
    if (p.hits != 1 || iaInside != 1 || rsx_ia != 0 || !fake::efn(1) || iosbs[0][1] != 4) return 301;
    // completions while recognition is disabled wait, and are delivered in order when it is enabled again
    norder = 0;
    exec::qioAst(io::RAL, 10, 2, iosbs[1], 0, 0, 0, 0, 0, 0);
    exec::qioAst(io::RAL, 11, 3, iosbs[2], 0, 0, 0, 0, 0, 0);
    {
        AstGuard g;
        fake::complete(11, 1, 0);                         // the later request first
        fake::complete(10, 1, 0);
        if (p.hits != 1 || !fake::efn(2) || !fake::efn(3)) return 302;     // flags are set, the routines have not run
    }
    if (p.hits != 3 || norder != 2 || order[0] != 2 || order[1] != 1) return 303;   // in the order they completed
    // a mark with an AST: the key is the flag number
    static const void *markKey;
    struct M { static void f(void *, const void *k) { markKey = k; } };
    rsx_ar(AstMark, reinterpret_cast<const void *>(5), &M::f, 0);
    if (exec::markAst(5, 60) != 1) return 304;
    fake::fireMark(5);
    rsx_au(AstMark, reinterpret_cast<const void *>(5));
    if (markKey != reinterpret_cast<const void *>(5) || !fake::efn(5)) return 305;
    return 0;
}

struct Done { const void *key; };
static AstQueue<int, 4> q;
static int handled;

static void post(void *, const void *key) { q.push((int)((const short (*)[2])key - iosbs)); }

static int t_queue()
{
    fake::reset();
    EventFlagPool ep(5, 2);
    EventFlagLease wake(move(ep.reserve().value()));
    q.wakeOn(wake.ref());
    int v = 0;
    if (q.pop(v) || q.takeOverflow()) return 401;
    for (int i = 0; i < 6; i++) rsx_ar(AstQio, &iosbs[i], &post, 0);
    for (int i = 0; i < 6; i++) exec::qioAst(io::RAL, (short)(9 + i), 1, iosbs[i], 0, 0, 0, 0, 0, 0);
    {
        AstGuard g;                                       // six completions arrive before the task looks: the queue holds four
        for (int i = 0; i < 6; i++) fake::complete((short)(9 + i), 1, 0);
    }
    if (!fake::efn(wake.efn()) || q.size() != 4) return 402;
    if (!q.takeOverflow() || q.takeOverflow()) return 403;               // sticky once, then cleared
    for (int i = 0; i < 4; i++) if (!q.pop(v) || v != i) return 404;     // what fit, in order
    if (q.pop(v)) return 405;
    // the consumer rescans the status blocks of everything it cares about: the two that did not fit are found there
    int found = 0;
    for (int i = 0; i < 6; i++) if ((iosbs[i][0] & 0xff) == 1) found++;
    if (found != 6) return 406;
    for (int i = 0; i < 6; i++) rsx_au(AstQio, &iosbs[i]);
    return 0;
}

static int hitsA, hitsB, pendingC;
static Reactor<4> *rx;
static void cbA() { hitsA++; }
static void cbB() { hitsB++; }
static void cbC() { while (pendingC > 0) { pendingC--; handled++; } }
static void hookArrive() { pendingC++; fake::setEfn(7); }     // a completion lands between the snapshot and the clear
static void cbStop() { rx->stop(); }

static int t_reactor()
{
    fake::reset();
    Reactor<4> r;
    rx = &r;
    typedef Reactor<4>::Callback C;
    Size ta, tb;
    if (r.runOnce().ok() || r.runOnce().status().raw() != 53) return 501;              // no sources
    if (!r.add(EventFlagRef(5), C::function<&cbA>(), &ta).ok() || !r.add(EventFlagRef(6), C::function<&cbB>(), &tb).ok()) return 502;
    if (r.add(EventFlagRef(17), C::function<&cbA>()).raw() != 50) return 503;           // another 16-flag group
    if (r.add(EventFlagRef(5), C::function<&cbA>()).raw() != 51 || r.add(EventFlagRef(0), C::function<&cbA>()).raw() != 51) return 504;
    if (r.add(EventFlagRef(7), C()).raw() != 51) return 505;
    // nothing set, not blocking: nothing runs
    if (r.runOnce(false).value() != 0) return 506;
    // blocking with nothing that can ever set a flag: the fake counts the deadlock
    int d = fake::deadlocks;
    r.runOnce(true);
    if (fake::deadlocks != d + 1) return 507;
    // one flag: its callback runs once and the flag is cleared
    fake::setEfn(5);
    if (r.runOnce(false).value() != 1 || hitsA != 1 || fake::efn(5)) return 508;
    // two flags at once: both are served in one pass
    fake::setEfn(5); fake::setEfn(6);
    if (r.runOnce(false).value() != 2 || hitsA != 2 || hitsB != 1) return 509;
    // fairness: a source that sets itself again does not starve the other (alternation from the one after the last served)
    struct Again { static void f() { hitsA += 100; fake::setEfn(5); } };
    Size tx;
    r.remove(ta);
    r.add(EventFlagRef(5), C::function<&Again::f>(), &tx);
    hitsA = hitsB = 0;
    fake::setEfn(5); fake::setEfn(6);
    for (int i = 0; i < 4; i++) r.runOnce(false);
    if (hitsB != 1) return 510;                                                         // B was served in the first pass, then not set again
    // a completion arriving between the snapshot and the clear is not lost: the callback reconciles from its own state
    r.remove(tx); r.remove(tb);
    Size t7;
    r.add(EventFlagRef(7), C::function<&cbC>(), &t7);
    pendingC = 1; handled = 0;
    fake::setEfn(7);
    fake::cfg.afterReadFlags = &hookArrive;
    r.runOnce(false);
    fake::cfg.afterReadFlags = 0;
    if (handled != 2 || pendingC != 0) return 511;                                      // both completions seen, one callback
    // the flag set by the hook after a snapshot that did not have it is served in the next pass
    r.remove(t7);
    Size ta2, tb2;
    r.add(EventFlagRef(5), C::function<&cbA>(), &ta2); r.add(EventFlagRef(6), C::function<&cbB>(), &tb2);
    hitsA = hitsB = 0;
    fake::setEfn(5);
    struct Late { static void f() { fake::setEfn(6); fake::cfg.afterReadFlags = 0; } };
    fake::cfg.afterReadFlags = &Late::f;
    if (r.runOnce(false).value() != 1 || hitsA != 1 || hitsB != 0 || !fake::efn(6)) return 512;
    if (r.runOnce(false).value() != 1 || hitsB != 1) return 513;
    // run() until a callback stops it
    r.remove(ta2); r.remove(tb2);
    Size ts;
    r.add(EventFlagRef(8), C::function<&cbStop>(), &ts);
    fake::setEfn(8);
    if (!r.run().ok()) return 514;
    if (r.remove(ts).raw() == 51 || r.remove(ts).raw() != 51 || r.sources() != 0) return 515;
    return 0;
}

static int t_end_to_end()
{
    fake::reset();
    // AST posts to a queue and wakes the reactor; the reactor's callback drains it; a burst bigger than the queue is
    // recovered from the status blocks.
    static AstQueue<int, 4> eq;
    EventFlagPool ep(1, 4);
    EventFlagLease wake(move(ep.reserve().value()));
    eq.wakeOn(wake.ref());
    struct P { static void f(void *, const void *k) { eq.push((int)((const short (*)[2])k - iosbs)); } };
    static int total, seenMask;
    total = seenMask = 0;
    struct Drain {
        static void f()
        {
            int v;
            while (eq.pop(v)) { total++; seenMask |= 1 << v; }
            if (eq.takeOverflow())
                for (int i = 0; i < 6; i++)
                    if (!(seenMask & (1 << i)) && (iosbs[i][0] & 0xff) == 1) { total++; seenMask |= 1 << i; }
        }
    };
    Reactor<2> r;
    r.add(wake.ref(), Reactor<2>::Callback::function<&Drain::f>());
    for (int i = 0; i < 6; i++) { rsx_ar(AstQio, &iosbs[i], &P::f, 0); exec::qioAst(io::RAL, (short)(9 + i), 5, iosbs[i], 0, 0, 0, 0, 0, 0); }
    {
        AstGuard g;
        for (int i = 0; i < 6; i++) fake::complete((short)(9 + i), 1, 0);
    }
    if (r.runOnce(false).value() != 1) return 601;
    if (total != 6 || seenMask != 63) return 602;
    for (int i = 0; i < 6; i++) rsx_au(AstQio, &iosbs[i]);
    return 0;
}

int main()
{
    int r;
    if ((r = t_guard())) return r;
    if ((r = t_registry())) return r;
    if ((r = t_deliver())) return r;
    if ((r = t_queue())) return r;
    if ((r = t_reactor())) return r;
    if ((r = t_end_to_end())) return r;
    return 0;
}
