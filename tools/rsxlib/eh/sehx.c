/* The exception handed to the running handler: the part of the SEH dispatcher that C++ exceptions need (cxxeh.cpp hands the exception of a
 * fault-converting filter on through rsx_hs), kept apart from seh.c so that a task that only throws and catches does not link the SST
 * dispatcher and its assembly entry (about 900 bytes). */
#include <rsx/seh.h>

RsxExc rsx_last;                        /* the SST stack is gone by the time the handler runs: it is kept here */

const RsxExc *rsx_ex(void) { return &rsx_last; }

void rsx_hs(const RsxExc *e) { rsx_last = *e; rsx_last.raw = 0; rsx_last.ppc = 0; }
