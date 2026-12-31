// Host test driver for the stackpp display classes: records what they write, prints it with escapes made visible.
#include <stdio.h>
#include <string.h>
#include <string>
#include <algorithm>
#include "display.hpp"
#include "options.hpp"
#include "x11display.hpp"
#include "regisdisplay.hpp"
#include "vt100display.hpp"

extern "C" {
#include "keys.h"
}

struct Buffer : Sink {
    std::string bytes;
    bool refuse = false;
    bool write(const char *b, unsigned n) { if (refuse) return false; bytes.append(b, n); return true; }
    std::string take() { std::string s; s.swap(bytes); return s; }
};

struct Rec : Canvas {
    std::string log;
    bool refuse = false;
    bool define(int c, const char *n) { char b[64]; snprintf(b, sizeof b, "D%d=%s;", c, n); log += b; return !refuse; }
    bool fill(int x, int y, int w, int h, int c) { char b[64]; snprintf(b, sizeof b, "F%d,%d,%d,%d,%d;", x, y, w, h, c); log += b; return !refuse; }
    bool text(int x, int y, const char *s, int c) { char b[96]; snprintf(b, sizeof b, "T%d,%d,%s,%d;", x, y, s, c); log += b; return !refuse; }
    bool flush() { log += "S;"; return !refuse; }
    std::string take() { std::string s; s.swap(log); return s; }
};

static std::string show(const std::string &s)
{
    std::string o;
    for (unsigned char c : s) { if (c == 27) o += "<ESC>"; else if (c < 32) { char b[8]; snprintf(b, sizeof b, "<%d>", c); o += b; } else o += (char)c; }
    return o;
}

static bool has(const std::string &s, const char *part) { return s.find(part) != std::string::npos; }

int main(int argc, char **argv)
{
    std::string what = argc > 1 ? argv[1] : "";
    Buffer out;

    if (what == "vt100-cell") {
        Vt100Display d(out);
        d.begin(false); d.cell(2, 3, 1); d.end();
        printf("%s\n", show(out.take()).c_str());
    } else if (what == "vt100-reset") {
        Vt100Display d(out);
        d.begin(true); d.value(Display::Score, 1234); d.end();
        printf("%s\n", show(out.take()).c_str());
    } else if (what == "vt100-refused") {
        Vt100Display d(out);
        out.refuse = true;
        d.begin(true); d.end();
        printf("failed=%d\n", d.failed());
    } else if (what == "regis-value") {
        RegisDisplay d(out);
        d.begin(false); d.value(Display::Rows, 42); d.end();
        printf("%s\n", show(out.take()).c_str());
    } else if (what == "scene") {
        struct game g;
        gmstrt(&g, 12345UL);
        for (int pass = 0; pass < 2; ++pass) {
            Buffer b;
            Vt100Display d(b);
            Scene s(d);
            s.draw(g);
            std::string first = b.take();
            s.draw(g);                                   // nothing changed
            std::string second = b.take();
            gmact(&g, ACT_LEFT);
            s.draw(g);
            std::string third = b.take();
            gmact(&g, ACT_RESTART); s.invalidate();
            s.draw(g);
            std::string fourth = b.take();
            if (pass) break;
            printf("first-has-frame=%d second-empty=%d third-has-frame=%d third-nonempty=%d fourth-has-frame=%d\n",
                   has(first, "STACKLIGHT"), second.empty(), has(third, "STACKLIGHT"), !third.empty(), has(fourth, "STACKLIGHT"));
        }
    } else if (what == "scene-failure") {
        struct game g;
        gmstrt(&g, 1UL);
        Buffer b; Vt100Display d(b); Scene s(d);
        b.refuse = true;
        int bad = s.draw(g);
        b.refuse = false;
        int good = s.draw(g);
        printf("refused=%d retried=%d frame=%d\n", bad, good, has(b.bytes, "STACKLIGHT"));
    } else if (what == "x11-cell") {
        Rec r; X11Display d(r);
        d.cell(2, 3, 1); d.cell(2, 3, 0); d.nextCell(1, 2, 6); d.end();
        printf("%s\n", r.take().c_str());
    } else if (what == "x11-value") {
        Rec r; X11Display d(r);
        d.value(Display::Score, 1234); d.value(Display::Rows, 0); d.status(Display::Over);
        printf("%s\n", r.take().c_str());
    } else if (what == "x11-reset") {
        Rec r; X11Display d(r);
        d.begin(true); d.frame();
        std::string s = r.take();
        printf("defines=%d firstfill=%s title=%d board=%d\n", (int)std::count(s.begin(), s.end(), '='),
               s.substr(s.find("F"), s.find(";", s.find("F")) - s.find("F")).c_str(), has(s, "T10,20,STACKLIGHT,8"), has(s, "F150,20,160,320,0"));
    } else if (what == "x11-failure") {
        Rec r; X11Display d(r);
        r.refuse = true; d.cell(0, 0, 1);
        int bad = d.failed();
        r.refuse = false; d.begin(true);
        printf("failed=%d cleared=%d\n", bad, d.failed());
    } else if (what == "options") {
        const char *lines[] = {"", "STACKPP", "STACKPP /REGIS", "stackpp /x11", "STACKPP /V", "STACKPP /R", "STACKPP /X", "STACKPP /BOGUS",
                               "STACKPP /REGIS/X11", "STACKPP /X11 /X11"};
        for (const char *l : lines) {
            Options o = parseOptions(l);
            printf("[%s] backend=%d error=%s %s\n", l, (int)o.backend, o.error ? o.error : "-", o.bad);
        }
    } else if (what == "choose") {
        const char *why;
        Options v, r, x; r.backend = Options::Regis; x.backend = Options::X11;
        struct { Options *o; bool ansi, regis; } cases[] = {{&v, true, false}, {&v, true, true}, {&v, false, false}, {&r, true, true},
                                                            {&r, true, false}, {&x, false, false}};
        for (auto &c : cases) { Choice k = choose(*c.o, c.ansi, c.regis, &why); printf("%d%s ", (int)k, why ? "!" : ""); }
        printf("\n");
    } else {
        return 2;
    }
    return 0;
}
