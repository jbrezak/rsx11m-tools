#include <stdio.h>
#ifndef DECLONG
#define DECLONG(x) (x)
#endif
#define A "EOFQ.DAT"
int main(void)
{
    FILE *f;
    char buf[40];
    int c;
    long t0;
    f = fopen(A, "w");
    fputs("alpha\n", f); fputs("beta\n", f); fputc('g', f); fputc('\n', f);
    fclose(f);
    f = fopen(A, "r");
    t0 = ftell(f);
    printf("a feof %d\n", feof(f) != 0);
    while ((c = fgetc(f)) != EOF) ;
    printf("b feof %d\n", feof(f) != 0);
    printf("c seek %d feof %d\n", fseek(f, t0, 0), feof(f) != 0);
    fgets(buf, sizeof buf, f);
    printf("d %s", buf);
    while ((c = fgetc(f)) != EOF) ;
    rewind(f);
    printf("e feof %d\n", feof(f) != 0);
    fgets(buf, sizeof buf, f);
    printf("f %s", buf);
    while ((c = fgetc(f)) != EOF) ;
    c = fgetc(f);
    printf("g again %d feof %d\n", c, feof(f) != 0);
    clearerr(f);
    printf("h feof %d\n", feof(f) != 0);
    fseek(f, t0, 0);
    ungetc('Z', f);
    printf("i %c\n", fgetc(f));
    fclose(f);
    remove(A);
    printf("done\n");
    return 0;
}
