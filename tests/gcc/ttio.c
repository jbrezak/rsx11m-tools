#include <stdio.h>
#include "rsxtty.h"
int main(void)
{
    int r, n;
    unsigned char key;
    r = ttopen(); printf("ttopen=%d\n", r);
    if (r) return 1;
    r = ttpost(); printf("ttpost=%d\n", r);
    r = ttarm(300); printf("ttarm=%d\n", r);
    for (n = 0; n < 3; n++) {
        r = ttwait(); printf("ttwait=%d\n", r);
        if (r & TTY_TICK) { ttstop(); ttarm(300); }
        if (r & TTY_KEY) { r = ttget(&key); printf("key=%d\n", key); ttpost(); }
    }
    ttclos();
    printf("done\n");
    return 0;
}
