#include "rsxsys.h"

static short iosb[2];
static short now[8];
static short pow10[4] = { 1000, 100, 10, 1 };
static char line[] = "GCC HELLO 0000\r\n";

int main(void)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1;
    short prm[6];
    short v, k, j;

    { short gts; GETTIM(now, &gts); }
    v = now[0] + 1900;
    for (j = 0; j < 4; j++) {
        k = 0;
        while (v >= pow10[j]) { v -= pow10[j]; k++; }
        line[10 + j] = '0' + k;
    }
    prm[0] = (short)line;
    prm[1] = 16;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
    return 0;
}
