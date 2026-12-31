// Host driver for rsx::Terminal::probe: Tty is stubbed to answer SF.GMC with a chosen type code.
#include <stdio.h>
#include <stdlib.h>
#include <rsx/terminal.h>
namespace rsx {
static int g_type, g_regis;
Tty::Tty() {}
void Tty::close() {}
bool Tty::getCharacteristics(unsigned char *p, int) { p[1] = g_type; p[3] = 80; p[5] = 45; p[7] = g_regis; return true; }
}
int main(int argc, char **argv)
{
    rsx::g_type = strtol(argv[1], 0, 8);
    rsx::g_regis = argc > 2 && argv[2][0] == '1';
    rsx::Tty tty;
    rsx::Terminal *t = rsx::Terminal::probe(tty);
    printf("%s ansi=%d regis=%d rows=%d\n", t->name(), t->ansi(), t->regis(), t->rows());
    return 0;
}
