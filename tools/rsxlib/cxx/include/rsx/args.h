// The MCR command line of the task ("STACKPP /REGIS"), through the GMCR$ directive.
#ifndef _RSX_ARGS_H
#define _RSX_ARGS_H

namespace rsx {

// Copies the command line into BUF (at least 82 bytes), ends it with a zero byte, and returns its length.
// 0 when the task was started without one (RUN from DCL, say).
int commandLine(char *buf);

}   // namespace rsx
#endif
