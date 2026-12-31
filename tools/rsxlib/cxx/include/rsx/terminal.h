// What kind of terminal is this?  Asks the driver (terminal type and ReGIS characteristics) and
// returns the matching class.
#ifndef _RSX_TERMINAL_H
#define _RSX_TERMINAL_H
#include <rsx/tty.h>

namespace rsx {

// Every polymorphic class here has a key function (its first virtual function is defined in terminal.cpp).  The
// object format has no COMDAT: a class whose virtual functions are all inline would put its vtable in every
// module that uses it, and the task builder would report the symbol as multiply defined.
class Terminal {
public:
    virtual ~Terminal();
    virtual const char *name() const = 0;
    virtual bool ansi() const { return false; }        // understands ANSI escape sequences
    bool regis() const { return regis_; }              // TC.RGS: ReGIS graphics are enabled
    int cols() const { return cols_; }
    int rows() const { return rows_; }

    // Reads the characteristics through TTY (which must be open); the caller deletes the result.
    static Terminal *probe(Tty &tty);

protected:
    Terminal() : cols_(80), rows_(24), regis_(false) {}
    int cols_, rows_;
    bool regis_;
};

class Vt52 : public Terminal {
public:
    const char *name() const;
};

class Vt100 : public Terminal {                         // VT100 and the VT1xx family
public:
    const char *name() const;
    bool ansi() const { return true; }
    explicit Vt100(const char *name = "VT100") : name_(name) {}
private:
    const char *name_;
};

class Vt200 : public Vt100 {                            // VT2xx and later: 8-bit controls, soft character sets
public:
    Vt200() : Vt100("VT2XX") {}
    virtual bool eightBit() const;
};

class Unknown : public Terminal {
public:
    const char *name() const;
};

}   // namespace rsx
#endif
