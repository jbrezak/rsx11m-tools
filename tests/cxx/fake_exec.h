// A fake executive for the C2 tests: it implements rsx/exec.h with behaviour a test can script (rejections, completion on
// submit, a cancel that fails or does not complete, failing synchronous requests) and records what happened.  Freestanding, so
// the same tests run on the host and on the PDP-11 under simh.
#ifndef TESTS_CXX_FAKE_EXEC_H
#define TESTS_CXX_FAKE_EXEC_H
#include <rsx/exec.h>

namespace fake {

struct Config {
    short rejectDsw;          // the next qio (asynchronous) is rejected with this DSW (0: not)
    bool completeOnSubmit;    // an asynchronous request finishes before qio returns
    short doneStatus;         // ... with this I/O status word and count
    short doneCount;
    short killDsw;            // DSW of IO.KIL (1: accepted)
    bool killCompletes;       // IO.KIL completes the requests on the LUN with IE.ABO
    short failFn;             // a synchronous request with this function code ends with failStatus (0: none)
    short failStatus;         // its I/O status word
    short assignDsw;          // DSW of ASNLUN
    short markDsw, cancelMarkDsw;
    short tps;                // ticks per second (0: GETTIM fails)
    void (*afterReadFlags)(); // called when readFlags has returned a snapshot: a completion can arrive before the caller clears a flag
};
extern Config cfg;

void reset();
bool complete(short lun, short status, short count);     // finish the oldest request on LUN
bool completeData(short lun, const unsigned char *data, short count);
bool dataReady(short lun);      // data arrives on LUN: the IO.RAS notification AST (kind AstRas) is delivered, if one is registered
extern int rasCalls;            // IO.RAS QIOs seen   // finish the oldest request on LUN with these bytes (a read)
int pending();                                           // requests in flight
bool efn(short n);                                       // the flag is set
void setEfn(short n);
void clearFlag(short n);
void drain_();
extern int deadlocks;                                    // waits on a flag nothing will set (the fake returns instead of hanging)
extern int kills;
extern bool attached[32];
extern char devName[32][2];
extern short devUnit[32];
extern int assigns;
extern unsigned char chars[256];                         // terminal characteristics by code
extern short lastMarkTicks;
extern short clockNow[8];                                // what getTime returns (word 7 is cfg.tps), and its DSW
extern short clockDsw;
extern unsigned char lastWrite[64];                      // the last IO.WAL (first 64 bytes), its length, how many, how many with a read pending
extern int lastWriteLen, writes, writesWhilePending;
extern bool markPending[97];
// TC: (BQTCP): every network QIO is recorded (function, LUN, P1..P4 as numbers); the control functions finish at once with
// netStatus and, where the driver returns a port, netPort in IOSB+2; IO.CLN counts in closes; IO.WAL on a LUN that made an endpoint (IO.CEP) keeps its bytes in netWrite.
extern int netCalls, closes, netWriteLen;
extern short netFn[32], netLun[32], netStatus, netPort;
extern short netParams[128];                             // P1..P4 of each recorded call, four words a call
inline short netP(int call, int word) { return netParams[call * 4 + word]; }
extern unsigned char netWrite[64];
extern unsigned char netRead[64];                       // the next IO.RLB on an endpoint finishes at once with these bytes and netReadStatus
extern short netReadLen, netReadStatus;
extern unsigned char netFrom[6], netTo[6];             // UD: the source IO.RCV reports; the destination IO.XMT was given (netToSeen, on a 16-bit host only)
extern int cans, netToSeen;                             // IO.CAN calls; IO.KIL on a network LUN is accepted and ends nothing
// The resolver (exec::resolveHost / resolveAddress): the arguments of the last call are kept; a host lookup answers resIp (and the port of a
// ":n" in the name, else leaves the port word alone), a reverse lookup writes resText; resFail makes either report the carry.
extern int resHostCalls, resAddrCalls;
extern short resLun, resEfn;
extern char resName[64];
extern unsigned char resIp[4], resAddrSeen[6];
extern char resText[64];
extern unsigned short resFlags;
extern bool resFail;
void fireMark(short efn);                                // the mark expires (an AST if it was made with one)
extern bool astDisabled, astRunning;
extern int astsDelivered;
extern bool markAst_[97];

}   // namespace fake
#endif
