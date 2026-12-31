// The executive as the resource classes see it (design: doc/RSXTL-design.md, section 5): a few
// directives with raw status values, no policy.  exec_rsx.cpp is the real one (the adapters of rsxsys.h); the host tests link a
// fake that can reject, complete early, fail a cancel (tests/cxx/fake_exec.cpp).  Every function returns the directive
// status word (DSW): 1 (IS.SUC) accepted, negative IE.xxx otherwise.  None of them waits unless its name says so.
#ifndef _RSX_EXEC_H
#define _RSX_EXEC_H
#include <rsx/base.h>

namespace rsx {
namespace exec {

enum { IS_CLR = 0, IS_SET = 2 };                 // READEF: the flag was clear / set
enum { MAX_MARK_TICKS = 32767 };

// ASNLUN: LUN to the device DEV (two characters) and UNIT.
short assign(short lun, const char *dev, short unit);
// QIO without a wait.  BUF and NBYTES are the first two parameter words (a buffer), P3..P6 the others.  IOSB (two words) is
// zeroed by the caller and filled by the driver; EFN is set when the request completes.  No AST.
short qio(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short p5, short p6);
// WTQIO: the same, waits for completion; the I/O status is in IOSB.
short qioWait(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short p5, short p6);
short waitFor(short efn);                        // WAITFR: blocks until the flag is set
short waitForAny(short efn1, short efn2);        // WFLORS: both flags in the same 16-flag group
short readEf(short efn);                         // IS_SET, IS_CLR or an error
short clearEf(short efn);
short mark(short efn, short ticks);              // MARK, ticks (units 1): the flag is set after TICKS
short cancelMark(short efn);                     // CANMT
short ticksPerSecond();                          // from GETTIM; 0 when it fails
short getTime(short *eight);                     // GETTIM: year, month, day, hour, minute, second, tick, ticks per second; the DSW

// AST support (design section 6).  The AST routines are the resident entry points of ast/rsxast.mac: a request that completes,
// or a mark that expires, enters rsx_ai (ast.cpp), which finds the registration made for its key (the I/O status block address
// for a QIO, the flag number for a mark) and calls it in AST state.
short disableAst();                              // DSAR$: 1 when recognition was enabled and now is disabled; else it was disabled already
short enableAst();                               // ENAR$
short qioAst(short fn, short lun, short efn, short *iosb, void *buf, Size nbytes, short p3, short p4, short p5, short p6);
// BQTCP IO.RAS: P1 is the notification AST (RSX.AN, kind AstRas), P2 the user parameter KEY, which the registry finds the routine by.  The
// QIO itself has no completion AST.  The DSW.
short qioNotify(short fn, short lun, short efn, short *iosb, short key);
short markAst(short efn, short ticks);           // MARK with the AST entry
short setEf(short efn);                          // SETEF: allowed in an AST
short waitMask(short group, unsigned short mask);  // WTLO$: any of the flags of the 16-flag GROUP (0 = 1-16, 1 = 17-32 ...) in MASK
short readFlags(unsigned short *four);           // RDAF$: flags 1-64, bit 0 of word 0 is flag 1

// The BQTCP/IP name resolver (IPLIB H2IPP and IP2H, via net/rsxres.mac; netres.cpp).  Not part of exec_rsx.cpp: a task that does not
// use it must not need IPLIB.  Both return 1 (IS.SUC) or -1 when the resolver reports an error (it gives no more than the carry).
// OUT holds the address and the port word (six bytes; the port is left as it is when NAME has none); NAME ends at a colon.
short resolveHost(short lun, short efn, const char *name, Size len, unsigned char *out);
// BUF gets the name of the address IP (four bytes, then the port word with the PORT flag); FLAGS are Q.xxx of the manual; *WRITTEN the length.
short resolveAddress(short lun, short efn, char *buf, Size size, const unsigned char *ip, unsigned short flags, Size *written);

}   // namespace exec
}   // namespace rsx
#endif
