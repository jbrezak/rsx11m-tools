/* 32-bit arithmetic through the libgcc helpers: multiply, divide, remainder, shifts, compare */
#include <stdio.h>

volatile long a = 21L, b = 10L, big = 100000L;
volatile unsigned long ua = 100000UL, ub = 10UL;

int main(void)
{
    printf("mul %ld\n", a * b);
    printf("mulbig %ld\n", big * 3L);
    printf("div %ld rem %ld\n", big / b, big % b);
    printf("udiv %lu urem %lu\n", ua / ub, ua % ub);
    printf("shl %ld shr %ld\n", a << 12, big >> 3);
    printf("cmp %d %d\n", big > a, a > big);
    printf("sgn %d %d %d %d\n", big < 0, -big < 0, big < 200000L, -big > -200000L);   /* signed compare with equal high words */
    printf("neg %ld\n", -big);
    return 0;
}
