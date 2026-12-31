/* freestanding stdio subset: putchar, puts, printf (%d %u %x %c %s %%, l modifier, width and 0 flag), getchar, gets.
   External names are DEC C's: PUTCHA, PUTS, PRINTF, GETCHA, GETS. */
#include <stdarg.h>
#include "rsxsys.h"
#include "stdio.h"

static void wr(const char *p, int n)
{
    short fnc = 0400, lun = 1, efn = 1, sts, nul = -1, iosb[2], prm[6];

    if (n <= 0)
        return;
    prm[0] = (short)p;
    prm[1] = n;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
}

int putchar(int c)
{
    char b[2];

    if (c == '\n') {
        b[0] = '\r';
        b[1] = '\n';
        wr(b, 2);
    } else {
        b[0] = (char)c;
        wr(b, 1);
    }
    return c;
}

int puts(const char *s)
{
    const char *e = s;

    while (*e)
        e++;
    wr(s, (int)(e - s));
    wr("\r\n", 2);
    return 0;
}

/* input: one line at a time from TI: (IO.RLB, LUN 1); getchar returns the characters then '\n', EOF at end of file */
static char ibuf[82];
static int ipos, ilen;

static int fill(void)
{
    short fnc = 01000, lun = 1, efn = 1, sts, nul = -1, iosb[2], prm[6];

    prm[0] = (short)ibuf;
    prm[1] = 80;
    prm[2] = 0; prm[3] = 0; prm[4] = 0; prm[5] = 0;
    WTQIO(&fnc, &lun, &efn, &nul, iosb, prm, &sts);
    if ((char)iosb[0] != 1)
        return -1;                     /* IE.EOF or an error */
    ilen = iosb[1];
    ibuf[ilen++] = '\n';
    ipos = 0;
    return 0;
}

int getchar(void)
{
    if (ipos >= ilen && fill())
        return -1;
    return (unsigned char)ibuf[ipos++];
}

char *gets(char *s)
{
    char *p = s;
    int c;

    while ((c = getchar()) != -1 && c != '\n')
        *p++ = (char)c;
    if (c == -1 && p == s)
        return 0;
    *p = 0;
    return s;
}

static void num(unsigned long v, int base, int width, int zero, int neg)
{
    char buf[12];
    int n = 0, i;

    do {
        int d = (int)(v % (unsigned long)base);
        buf[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10);
        v /= (unsigned long)base;
    } while (v);
    if (neg)
        buf[n++] = '-';
    for (i = n; i < width; i++)
        putchar(zero ? '0' : ' ');
    while (n)
        putchar(buf[--n]);
}

int printf(const char *fmt, ...)
{
    va_list ap;
    int c, width, zero, lng;

    va_start(ap, fmt);
    while ((c = *fmt++) != 0) {
        if (c != '%') {
            putchar(c);
            continue;
        }
        width = zero = lng = 0;
        c = *fmt++;
        if (c == '0') {
            zero = 1;
            c = *fmt++;
        }
        while (c >= '0' && c <= '9') {
            width = width * 10 + (c - '0');
            c = *fmt++;
        }
        if (c == 'l') {
            lng = 1;
            c = *fmt++;
        }
        switch (c) {
        case 'd': {
            long v = lng ? va_arg(ap, long) : (long)va_arg(ap, int);
            int neg = (int)((unsigned long)v >> 16) < 0;      /* not v < 0: see libgcc.c */

            num(neg ? (unsigned long)-v : (unsigned long)v, 10, width, zero, neg);
            break;
        }
        case 'u':
            num(lng ? va_arg(ap, unsigned long) : (unsigned long)va_arg(ap, unsigned), 10, width, zero, 0);
            break;
        case 'x':
            num(lng ? va_arg(ap, unsigned long) : (unsigned long)va_arg(ap, unsigned), 16, width, zero, 0);
            break;
        case 'c':
            putchar(va_arg(ap, int));
            break;
        case 's': {
            const char *s = va_arg(ap, const char *);
            while (*s)
                putchar(*s++);
            break;
        }
        case '%':
            putchar('%');
            break;
        case 0:
            va_end(ap);
            return 0;
        default:
            putchar('%');
            putchar(c);
        }
    }
    va_end(ap);
    return 0;
}
