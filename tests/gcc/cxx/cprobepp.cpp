// cprobe in C++: the sizes of the types, then the terminal as a class chosen by the driver's answer.
#include <stdio.h>
#include <rsx/terminal.h>

int main()
{
    printf("CPROBE++: char=8 int=%d long=%d\n", (int)(8 * sizeof(int)), (int)(8 * sizeof(long)));

    rsx::Tty tty;
    if (!tty.open()) { puts("CPROBE++: cannot attach the terminal"); return 1; }
    rsx::Terminal *t = rsx::Terminal::probe(tty);
    printf("CPROBE++: terminal=%s cols=%d rows=%d ansi=%s regis=%s\n", t->name(), t->cols(), t->rows(),
           t->ansi() ? "yes" : "no", t->regis() ? "yes" : "no");
    delete t;
    tty.close();
    return 0;
}
