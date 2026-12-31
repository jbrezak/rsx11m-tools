// The real resolver calls for rsx/exec.h: the C ABI of net/rsxres.mac.  A separate object, so that only a task that uses the Resolver
// pulls the module and with it IPLIB (link LB:[1,1]IPLIB/LB behind GCC.OLB).
#include <rsx/exec.h>

extern "C" {
int rsx_hi(short lun, short efn, const char *name, unsigned short len, unsigned char *out) __asm__("RSX.HI");
int rsx_ih(short lun, short efn, char *buf, unsigned short size, const unsigned char *ip, unsigned short flags) __asm__("RSX.IH");
}

namespace rsx {
namespace exec {

short resolveHost(short lun, short efn, const char *name, Size len, unsigned char *out)
{
    return rsx_hi(lun, efn, name, (unsigned short)len, out) == 0 ? 1 : -1;
}

short resolveAddress(short lun, short efn, char *buf, Size size, const unsigned char *ip, unsigned short flags, Size *written)
{
    int n = rsx_ih(lun, efn, buf, (unsigned short)size, ip, flags);
    if (n < 0)
        return -1;
    if (written)
        *written = (Size)n;
    return 1;
}

}   // namespace exec
}   // namespace rsx
