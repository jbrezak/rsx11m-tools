// Minimal streams for the GCC path: rsx::cout, rsx::cin, rsx::endl.
// Output goes through printf/putchar, input through getchar (TI:).  No locales, no exceptions.
#ifndef _RSX_IOSTREAM_H
#define _RSX_IOSTREAM_H
#include <stdio.h>

namespace rsx {

class ostream {
public:
    ostream &operator<<(const char *s) { fputs_(s); return *this; }
    ostream &operator<<(char c) { putchar(c); return *this; }
    ostream &operator<<(int v) { return num(v < 0, v < 0 ? 0U - (unsigned)v : (unsigned)v); }
    ostream &operator<<(unsigned v) { return num(false, v); }
    // a long's sign is tested on its high word: GCC's signed 32-bit compare is wrong for some values
    ostream &operator<<(long v) { bool n = (int)((unsigned long)v >> 16) < 0; return num(n, n ? 0UL - (unsigned long)v : (unsigned long)v); }
    ostream &operator<<(unsigned long v) { return num(false, v); }
    ostream &operator<<(const void *p) { fputs_("0x"); bool h = hex_; hex_ = true; num(false, (unsigned)p); hex_ = h; return *this; }
    ostream &operator<<(ostream &(*manip)(ostream &)) { return manip(*this); }
    bool hexmode() const { return hex_; }
    void sethex(bool on) { hex_ = on; }
    ostream() : hex_(false) {}
private:
    bool hex_;
    static void fputs_(const char *s) { while (*s) putchar(*s++); }
    ostream &num(bool neg, unsigned long v) {
        int base = 10;
        if (hex_) { base = 16; neg = false; }
        char buf[12]; int n = 0;
        do { int d = (int)(v % (unsigned long)base); buf[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); v /= (unsigned long)base; } while (v);
        if (neg) putchar('-');
        while (n) putchar(buf[--n]);
        return *this;
    }
};

inline ostream &endl(ostream &o) { return o << '\n'; }
inline ostream &hex(ostream &o) { o.sethex(true); return o; }
inline ostream &dec(ostream &o) { o.sethex(false); return o; }

class istream {
public:
    istream() : fail_(false) {}
    // a word: leading blanks skipped, up to a blank or the end of the line
    istream &operator>>(char *s) {
        int c = skip();
        if (c == EOF_) { fail_ = true; *s = 0; return *this; }
        while (c != EOF_ && c != ' ' && c != '\t' && c != '\n') { *s++ = (char)c; c = getchar(); }
        *s = 0;
        if (c == '\n') unget_ = c;
        return *this;
    }
    istream &operator>>(int &v) {
        int c = skip(), neg = 0;
        if (c == '-') { neg = 1; c = getchar(); }
        if (c < '0' || c > '9') { fail_ = true; if (c != EOF_) unget_ = c; return *this; }
        int r = 0;
        while (c >= '0' && c <= '9') { r = r * 10 + (c - '0'); c = getchar(); }
        if (c != EOF_) unget_ = c;
        v = neg ? -r : r;
        return *this;
    }
    bool fail() const { return fail_; }
    operator bool() const { return !fail_; }
private:
    static const int EOF_ = -1;
    bool fail_;
    int unget_ = -2;
    int get() { if (unget_ != -2) { int c = unget_; unget_ = -2; return c; } return getchar(); }
    int skip() { int c; do c = get(); while (c == ' ' || c == '\t' || c == '\n' || c == '\r'); return c; }
};

static ostream cout;
static istream cin;

}   // namespace rsx
#endif
