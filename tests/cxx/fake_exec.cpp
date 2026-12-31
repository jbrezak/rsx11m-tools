#include "fake_exec.h"
#include <rsx/qio.h>
#include <rsx/ast.h>

namespace fake {

Config cfg;
int deadlocks, kills, assigns;
bool attached[32];
char devName[32][2];
short devUnit[32];
unsigned char chars[256];
short lastMarkTicks;
bool markPending[97];
bool markAst_[97];
bool astDisabled, astRunning;
int astsDelivered;
bool tcLun[32];
unsigned char netRead[64];
short netReadLen, netReadStatus = 1;
int netCalls, closes, netWriteLen;
short netFn[32], netLun[32], netStatus = 1, netPort = 0;
short netParams[128];
unsigned char netWrite[64];
unsigned char netFrom[6], netTo[6];
int cans = 0, netToSeen = 0;
int rasCalls;
static bool rasOn[32];
static short rasKey[32];

namespace {
struct Pend { int kind; const void *key; };
Pend pend[16];
int npend;
struct Req { bool live; short lun, efn; short *iosb; bool ast; void *buf; rsx::Size nbytes; };
Req reqs[8];
bool flags[97];
}

static void deliver(int kind, const void *key);
static void drain()
{
    while (!astDisabled && !astRunning && npend > 0) {
        Pend p = pend[0];
        for (int i = 1; i < npend; i++) pend[i - 1] = pend[i];
        npend--;
        deliver(p.kind, p.key);
    }
}
static void deliver(int kind, const void *key)
{
    if (astDisabled || astRunning) {                 // queued while recognition is off or an AST routine is running
        if (npend < 16) { pend[npend].kind = kind; pend[npend].key = key; npend++; }
        return;
    }
    astRunning = true;
    astsDelivered++;
    rsx_ai(kind, key);
    astRunning = false;
    drain();
}

int resHostCalls, resAddrCalls;
short resLun, resEfn;
char resName[64];
unsigned char resIp[4], resAddrSeen[6];
char resText[64];
unsigned short resFlags;
bool resFail;

void reset()
{
    rasCalls = 0; for (int i = 0; i < 32; i++) rasOn[i] = false;
    cfg.rejectDsw = 0; cfg.completeOnSubmit = false; cfg.doneStatus = 1; cfg.doneCount = 0;
    cfg.killDsw = 1; cfg.killCompletes = true; cfg.failFn = 0; cfg.failStatus = 0; cfg.assignDsw = 1;
    cfg.markDsw = 1; cfg.cancelMarkDsw = 1; cfg.tps = 60; cfg.afterReadFlags = 0;
    astDisabled = astRunning = false; astsDelivered = 0; npend = 0;
    deadlocks = kills = assigns = 0; lastMarkTicks = 0;
    for (int i = 0; i < 8; i++) reqs[i].live = false;
    for (int i = 0; i < 97; i++) { flags[i] = false; markPending[i] = false; markAst_[i] = false; }
    for (int i = 0; i < 32; i++) { attached[i] = false; devName[i][0] = devName[i][1] = 0; devUnit[i] = 0; }
    for (int i = 0; i < 256; i++) chars[i] = 0;
    lastWriteLen = writes = writesWhilePending = 0;
    resHostCalls = resAddrCalls = 0; resFail = false; resFlags = 0; resName[0] = resText[0] = 0;
    cans = netToSeen = 0; netCalls = closes = netWriteLen = 0; for (int i = 0; i < 32; i++) tcLun[i] = false; netStatus = 1; netPort = 0; netReadLen = 0; netReadStatus = 1;
    for (int i = 0; i < 8; i++) clockNow[i] = 0;
    clockDsw = 1;
}

short clockNow[8];
short clockDsw = 1;
int pending() { int n = 0; for (int i = 0; i < 8; i++) if (reqs[i].live) n++; return n; }
bool efn(short n) { return flags[n]; }
void setEfn(short n) { flags[n] = true; }
void fireMark(short e)
{
    markPending[e] = false;
    flags[e] = true;
    if (markAst_[e]) { markAst_[e] = false; deliver(2, reinterpret_cast<const void *>(static_cast<unsigned long>(e))); }
}

static void finish(Req &r, short status, short count)
{
    r.iosb[0] = status;
    r.iosb[1] = count;
    flags[r.efn] = true;
    r.live = false;
    if (r.ast)
        deliver(1, r.iosb);
}

bool complete(short lun, short status, short count)
{
    for (int i = 0; i < 8; i++)
        if (reqs[i].live && reqs[i].lun == lun) { finish(reqs[i], status, count); return true; }
    return false;
}

bool completeData(short lun, const unsigned char *data, short count)
{
    for (int i = 0; i < 8; i++)
        if (reqs[i].live && reqs[i].lun == lun) {
            unsigned char *b = static_cast<unsigned char *>(reqs[i].buf);
            for (short k = 0; k < count && k < (short)reqs[i].nbytes; k++) b[k] = data[k];
            finish(reqs[i], 1, count);
            return true;
        }
    return false;
}

bool dataReady(short lun)
{
    if (lun < 0 || lun >= 32 || !rasOn[lun]) return false;
    deliver(3, (const void *)(__UINTPTR_TYPE__)(unsigned short)rasKey[lun]);
    return true;
}

unsigned char lastWrite[64];
int lastWriteLen = 0, writes = 0, writesWhilePending = 0;
static int pendingReads(short lun)
{
    int n = 0;
    for (int i = 0; i < 8; i++) if (reqs[i].live && reqs[i].lun == lun) n++;
    return n;
}

// requests that finish at once, whoever asks
static bool isNet(short fn)
{
    switch ((unsigned short)fn) {
    case 017425: case 017410: case 015400: case 017441: case 017447: case 017443: case 017431: case 03400: case 017437:
    case 017435: case 017433: case 017440: case 017451: case 017453: case 017455: case 014400:
        return true;
    }
    return false;
}

// The TC: driver, as far as the tests need it: the control functions finish at once with netStatus (and netPort in IOSB+2 where the
// driver returns a port), a write finishes at once, a read waits for completeData.  Every call is recorded.
static void netCall(short fn, short lun, void *buf, rsx::Size nbytes, short p3, short p4)
{
    if (netCalls < 32) {
        netFn[netCalls] = fn; netLun[netCalls] = lun;
        netParams[netCalls * 4] = (short)(__UINTPTR_TYPE__)buf; netParams[netCalls * 4 + 1] = (short)nbytes;
        netParams[netCalls * 4 + 2] = p3; netParams[netCalls * 4 + 3] = p4;
    }
    netCalls++;
}

static bool immediate(short fn, short lun, void *buf, rsx::Size nbytes, short *iosb)
{
    using namespace rsx::io;
    if (fn == 014400) {                                      // IO.XMT: the packet is kept, with its destination when one is given (P3: a 16-bit address)
        const unsigned char *b = static_cast<const unsigned char *>(buf);
        netWriteLen = (int)nbytes;
        for (rsx::Size i = 0; i < nbytes && i < 64; i++) netWrite[i] = b[i];
        netToSeen = 0;
#if __SIZEOF_POINTER__ == 2
        if (netParams[(netCalls - 1) * 4 + 2]) {
            const unsigned char *t = (const unsigned char *)(__UINTPTR_TYPE__)(unsigned short)netParams[(netCalls - 1) * 4 + 2];
            for (int i = 0; i < 6; i++) netTo[i] = t[i];
            netToSeen = 1;
        }
#endif
        iosb[0] = cfg.failFn == fn ? cfg.failStatus : 1; iosb[1] = (short)nbytes;
        return true;
    }
    if (fn == 017435) {                                      // IO.CAN: ends what is pending on the LUN (IO.KIL does not, on a network LUN)
        cans++;
        if (cfg.killCompletes)
            for (int i = 0; i < 8; i++)
                if (reqs[i].live && reqs[i].lun == lun) finish(reqs[i], (short)0xf1, 0);
        iosb[0] = 1; iosb[1] = 0;
        return true;
    }
    if (fn == 015000 && tcLun[lun]) {                        // IO.RCV: scripted packet at once, or none: a poll (timeout -1) says IE.NDA
        if (netReadLen > 0) {
            unsigned char *b = static_cast<unsigned char *>(buf);
            short n = netReadLen < (short)nbytes ? netReadLen : (short)nbytes;
            for (short i = 0; i < n; i++) b[i] = netRead[i];
            netReadLen = 0;
#if __SIZEOF_POINTER__ == 2
            if (netParams[(netCalls - 1) * 4 + 2]) {
                unsigned char *f = (unsigned char *)(__UINTPTR_TYPE__)(unsigned short)netParams[(netCalls - 1) * 4 + 2];
                for (int i = 0; i < 6; i++) f[i] = netFrom[i];
            }
#endif
            iosb[0] = netReadStatus; iosb[1] = n;
            return true;
        }
        if (netParams[(netCalls - 1) * 4 + 3] == -1) { iosb[0] = (short)0xb2; iosb[1] = 0; return true; }     // IE.NDA (-78)
        return false;                                         // otherwise it waits
    }
    if (isNet(fn)) {
        iosb[0] = cfg.failFn == fn && fn != 0 ? cfg.failStatus : netStatus;
        iosb[1] = (fn == 017425 || fn == 015400 || fn == 017447 || fn == 017441 || fn == 017451 || fn == 017453) ? netPort : 0;
        if (fn == 03400) { closes++; tcLun[lun] = false; }
        if (fn == 017425) tcLun[lun] = true;
        return true;
    }
    if (fn == 01000 && tcLun[lun] && netReadLen > 0) {           // IO.RLB on a TC: endpoint with scripted data: finishes at once
        unsigned char *b = static_cast<unsigned char *>(buf);
        short n = netReadLen < (short)nbytes ? netReadLen : (short)nbytes;
        for (short i = 0; i < n; i++) b[i] = netRead[i];
        netReadLen = 0;
        iosb[0] = netReadStatus; iosb[1] = n;
        return true;
    }
    if (fn == KIL && tcLun[lun]) { kills++; iosb[0] = 1; iosb[1] = 0; return true; }     // accepted, and nothing happens: as the real TC:
    if (fn != ATT && fn != DET && fn != KIL && fn != SF_GMC && fn != SF_SMC && fn != WAL)
        return false;
    short st = 1, count = 0;
    if (fn == WAL && tcLun[lun]) {                  // a write on a TC: endpoint: kept, never queued behind a read
        const unsigned char *b = static_cast<const unsigned char *>(buf);
        netWriteLen = (int)nbytes;
        for (rsx::Size i = 0; i < nbytes && i < 64; i++) netWrite[i] = b[i];
        if (cfg.failFn == fn) { iosb[0] = cfg.failStatus; iosb[1] = 0; return true; }
        iosb[0] = 1; iosb[1] = (short)nbytes;
        return true;
    }
    if (fn == WAL && pendingReads(lun) > 0 && chars[52] == 0)
        return false;                           // a terminal that is not full duplex queues a write behind its pending read
    if (cfg.failFn == fn && cfg.failFn != 0) {
        iosb[0] = cfg.failStatus;
        iosb[1] = 0;
        return true;
    }
    if (fn == WAL) {
        const unsigned char *b = static_cast<const unsigned char *>(buf);
        writes++;
        lastWriteLen = (int)nbytes;
        for (rsx::Size i = 0; i < nbytes && i < 64; i++) lastWrite[i] = b[i];
        count = (short)nbytes;
        writesWhilePending += pendingReads(lun);
    }
    if (fn == ATT) attached[lun] = true;
    else if (fn == DET) attached[lun] = false;
    else if (fn == KIL) {
        kills++;
        if (cfg.killCompletes)
            for (int i = 0; i < 8; i++)
                if (reqs[i].live && reqs[i].lun == lun) finish(reqs[i], (short)0xf1, 0);      // IE.ABO (-15)
    } else if (fn == SF_GMC || fn == SF_SMC) {
        unsigned char *p = static_cast<unsigned char *>(buf);
        for (rsx::Size i = 0; i + 1 < nbytes; i += 2) {
            if (fn == SF_GMC) p[i + 1] = chars[p[i]];
            else chars[p[i]] = p[i + 1];
        }
    }
    iosb[0] = st;
    iosb[1] = count;
    return true;
}

}   // namespace fake

namespace rsx {
namespace exec {

short resolveHost(short lun, short efn, const char *name, Size len, unsigned char *out)
{
    fake::resHostCalls++; fake::resLun = lun; fake::resEfn = efn;
    Size i = 0;
    for (; i < len && i < 63 && name[i] != ':'; i++) fake::resName[i] = name[i];
    fake::resName[i] = 0;
    if (fake::resFail) return -1;
    for (int k = 0; k < 4; k++) out[k] = fake::resIp[k];
    if (i < len && name[i] == ':') {                         // a number after the colon is the port
        unsigned v = 0;
        for (Size j = i + 1; j < len && name[j] >= '0' && name[j] <= '9'; j++) v = v * 10 + (unsigned)(name[j] - '0');
        out[4] = (unsigned char)(v & 0xff); out[5] = (unsigned char)(v >> 8);
    }
    return 1;
}

short resolveAddress(short lun, short efn, char *buf, Size size, const unsigned char *ip, unsigned short flags, Size *written)
{
    fake::resAddrCalls++; fake::resLun = lun; fake::resEfn = efn; fake::resFlags = flags;
    for (int k = 0; k < 6; k++) fake::resAddrSeen[k] = ip[k];
    if (fake::resFail) return -1;
    Size n = 0;
    while (fake::resText[n] && n < size) { buf[n] = fake::resText[n]; n++; }
    if (written) *written = n;
    return 1;
}

short assign(short lun, const char *dev, short unit)
{
    fake::assigns++;
    if (fake::cfg.assignDsw != 1)
        return fake::cfg.assignDsw;
    fake::devName[lun][0] = dev[0]; fake::devName[lun][1] = dev[1]; fake::devUnit[lun] = unit;
    return 1;
}

static short qio2(bool ast, short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4)
{
    using namespace fake;
    netCall(fn, lun, buf, nbytes, p3, p4);
    if (cfg.rejectDsw != 0) { short d = cfg.rejectDsw; cfg.rejectDsw = 0; return d; }
    if (immediate(fn, lun, buf, nbytes, iosb)) { flags[efn] = true; return 1; }
    for (int i = 0; i < 8; i++)
        if (!reqs[i].live) {
            reqs[i].live = true; reqs[i].lun = lun; reqs[i].efn = efn; reqs[i].iosb = iosb; reqs[i].ast = ast; reqs[i].buf = buf; reqs[i].nbytes = nbytes;
            if (cfg.completeOnSubmit) finish(reqs[i], cfg.doneStatus, cfg.doneCount);
            return 1;
        }
    return -1;                                  // IE.UPN: no pool nodes
}

short getTime(short *eight)
{
    if (fake::clockDsw != 1) return fake::clockDsw;
    for (int i = 0; i < 8; i++) eight[i] = fake::clockNow[i];
    eight[7] = fake::cfg.tps;
    return 1;
}

short qio(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short, short)
{
    return qio2(false, fn, lun, efn, iosb, buf, nbytes, p3, p4);
}

short qioAst(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short, short)
{
    return qio2(true, fn, lun, efn, iosb, buf, nbytes, p3, p4);
}

short qioNotify(short, short lun, short efn, short *iosb, short key)
{
    using namespace fake;
    rasCalls++;
    if (cfg.rejectDsw != 0) { short d = cfg.rejectDsw; cfg.rejectDsw = 0; return d; }
    rasOn[lun] = true;
    rasKey[lun] = key;
    iosb[0] = 1; iosb[1] = 0;
    flags[efn] = true;
    return 1;
}

short qioWait(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short p5, short p6)
{
    using namespace fake;
    using namespace rsx;
    iosb[0] = iosb[1] = 0;
    if (fn == io::KIL && cfg.killDsw != 1) return cfg.killDsw;
    netCall(fn, lun, buf, nbytes, p3, p4);
    if (cfg.rejectDsw != 0) { short d = cfg.rejectDsw; cfg.rejectDsw = 0; return d; }
    if (immediate(fn, lun, buf, nbytes, iosb)) { flags[efn] = true; return 1; }
    netCalls--;                                  // qio records the call again
    short d = qio(fn, lun, efn, iosb, buf, nbytes, p3, p4, p5, p6);
    if (d == 1 && (iosb[0] & 0xff) == 0) deadlocks++;      // a synchronous request that nothing will finish
    return d;
}

short waitFor(short efn)
{
    if (!fake::efn(efn)) fake::deadlocks++;
    return 1;
}
short waitForAny(short e1, short e2)
{
    if (!fake::efn(e1) && !fake::efn(e2)) fake::deadlocks++;
    return 1;
}
short disableAst()
{
    if (fake::astDisabled || fake::astRunning) return -8;       // already disabled (an AST routine runs with recognition off)
    fake::astDisabled = true;
    return 1;
}
short enableAst()
{
    if (fake::astRunning) return 1;
    fake::astDisabled = false;
    fake::drain_();
    return 1;
}
short setEf(short efn) { fake::setEfn(efn); return 1; }
short waitMask(short group, unsigned short mask)
{
    for (short i = 0; i < 16; i++)
        if ((mask & (1u << i)) && fake::efn((short)(group * 16 + i + 1))) return 1;
    fake::deadlocks++;
    return -99;                                      // would block for ever: the caller gets an error instead of a hang
}
short readFlags(unsigned short *four)
{
    for (int w = 0; w < 4; w++) {
        four[w] = 0;
        for (int b = 0; b < 16; b++)
            if (fake::efn((short)(w * 16 + b + 1))) four[w] |= (unsigned short)(1u << b);
    }
    if (fake::cfg.afterReadFlags) fake::cfg.afterReadFlags();
    return 1;
}
short markAst(short efn, short ticks)
{
    short d = mark(efn, ticks);
    if (d == 1) fake::markAst_[efn] = true;
    return d;
}
short readEf(short efn) { return fake::efn(efn) ? IS_SET : IS_CLR; }
short clearEf(short efn)
{
    fake::clearFlag(efn);
    return 1;
}
short mark(short efn, short ticks)
{
    if (fake::cfg.markDsw != 1) return fake::cfg.markDsw;
    fake::lastMarkTicks = ticks;
    fake::markPending[efn] = true;
    return 1;
}
short cancelMark(short efn) { fake::markPending[efn] = false; return fake::cfg.cancelMarkDsw; }
short ticksPerSecond() { return fake::cfg.tps; }

}   // namespace exec
}   // namespace rsx

namespace fake { void clearFlag(short n) { flags[n] = false; } void drain_() { drain(); } }
