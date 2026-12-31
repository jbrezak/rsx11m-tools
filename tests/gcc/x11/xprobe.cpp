// X11 window probe: opens the window, draws one Stacklight frame through X11Display, then runs for about ten seconds
// (or until a Q key or a close request), counting the keys it gets.  Nothing may print while the window is open: the
// X11 drivers own LUN 1, which stdio uses.
#include <stdio.h>
#include "x11display.hpp"
#include "xwport.hpp"

int main()
{
    int why = 0, keys = 0, ticks = 0, last = 0, stage = 0;
    bool drawn = false;
    int defs[10] = {-1,-1,-1,-1,-1,-1,-1,-1,-1,-1}, fillok = -1;
    {
        XwCanvas canvas;
        if (!canvas.open(X11Display::WIDTH, X11Display::HEIGHT)) stage = canvas.stage();
        else {
            static const char *nm[] = {"black","blue","red","green","magenta","cyan","yellow","gray70","white","gray40"};
            for (int i = 0; i < 10; ++i) defs[i] = canvas.define(i, nm[i]) ? 1 : 0;
            fillok = canvas.fill(0, 0, 50, 50, 2) ? 1 : 0;
            X11Display d(canvas);
            d.begin(true);
            d.frame();
            d.cell(0, 19, 1); d.cell(1, 19, 2); d.cell(2, 19, 3); d.cell(3, 19, 4);
            d.nextCell(1, 1, 6); d.nextCell(2, 1, 6); d.nextCell(1, 2, 6); d.nextCell(2, 2, 6);
            d.value(Display::Score, 1234);
            d.value(Display::Level, 3);
            d.value(Display::Rows, 12);
            d.end();
            drawn = !d.failed();
            XwInput in;
            if (in.open() && in.arm(250)) {
                for (bool quit = false; !quit && ticks < 40;) {
                    int e = in.wait();
                    if (e < 0) { why = ticks * 1000 + 1; break; }
                    if (e & Input::Key) {
                        unsigned char b;
                        while (in.key(b)) { ++keys; last = b; if (b == 'q') quit = true; }
                    }
                    if (e & Input::Tick) { ++ticks; in.stop(); in.arm(250); }
                }
                in.stop();
            }
        }
    }
    printf("why %d\n", why); printf("defs"); for (int i = 0; i < 10; ++i) printf(" %d", defs[i]); printf(" fill %d\n", fillok);
    printf("XPROBE: stage %d drawn %d keys %d last %d ticks %d\n", stage, drawn, keys, last, ticks);
    return stage != 0;
}
