// rsx::commandLine: see include/rsx/args.h.
#include <rsxsys.h>
#include <rsx/args.h>

namespace rsx {

int commandLine(char *buf)
{
    short status = 0;
    int n;
    for (n = 0; n < 82; n++) buf[n] = ' ';
    GETMCR(buf, &status);
    if (status < 0) { buf[0] = 0; return 0; }
    // GMCR$ leaves the line in 80 bytes, ended by a carriage return or padded with blanks
    for (n = 0; n < 80 && buf[n] != '\r' && buf[n] != '\n' && buf[n] != 0; n++) {}
    while (n > 0 && buf[n - 1] == ' ') n--;
    buf[n] = 0;
    return n;
}

}   // namespace rsx
