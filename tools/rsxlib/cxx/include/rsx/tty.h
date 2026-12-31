// The terminal as RSX-11M sees it: attach TI:, characteristics, writes, one-byte reads and a timer.
// The same QIO scheme as powertoys' rsxtty.c, as a class; the work is done by TerminalInput (rsx/terminal_input.h) on LUN 4 and
// event flags 1 (input), 2 (timer) and 3 (control).  Tasks that use it link the AST support of GCC.OLB (rsxast, ast, rsxia).
#ifndef _RSX_TTY_H
#define _RSX_TTY_H

namespace rsx {

class Tty {
public:
    enum Event { Key = 1, Tick = 2 };

    Tty();
    ~Tty() { close(); }

    bool open();                                   // assign LUN 4 to TI:, attach it
    void close();                                  // cancel what is pending, detach
    bool isOpen() const;

    // SF.GMC / SF.SMC: PAIRS is { code, value, code, value ... }, NBYTES = 2 * pairs
    bool getCharacteristics(unsigned char *pairs, int nbytes);
    bool setCharacteristics(unsigned char *pairs, int nbytes);

    bool write(const char *bytes, unsigned count);
    bool puts(const char *text);

    // keys and a timer, waited for together
    bool post();                                   // start a one-byte read
    int wait();                                    // blocks; returns Event bits, or -1
    bool key(unsigned char &byte);                 // the byte of the finished read
    bool arm(int ms);                              // one timer tick after MS
    bool stop();                                   // cancel the timer

    unsigned long seed();                          // from the clock

private:
    struct Impl;
    Impl *p_;
    Tty(const Tty &);                              // not copyable
    Tty &operator=(const Tty &);
};

}   // namespace rsx
#endif
