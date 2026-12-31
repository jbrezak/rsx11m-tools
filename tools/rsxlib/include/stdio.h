#ifndef _RSX_STDIO_H
#define _RSX_STDIO_H
#ifdef __cplusplus
extern "C" {
#endif
/* freestanding stdio for the GCC path: output and line input on TI: through SYSLIB WTQIO on LUN 1 */
int putchar(int c);
int puts(const char *s);
int printf(const char *fmt, ...);
int getchar(void);               /* a line at a time from TI:; -1 at end of file */
char *gets(char *s);             /* reads a line without its newline; 0 at end of file */
#ifdef __cplusplus
}
#endif
#endif
