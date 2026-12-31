// The terminal as an EventSource (rsx/app.h): the one-byte reads of rsx::Tty, decoded into commands by the application's decoder, and the
// Tty's timer as the clock.  The decoder sees every byte and keeps its own state (a half-received arrow): it returns a Command (0 and up),
// NoCommand while the bytes so far are not one, or RedrawCommand.  Half an arrow is therefore not an event: wait() goes on waiting.
// The next read goes out as soon as a byte is taken, so no key waits for the application.
#ifndef _RSX_TTY_EVENTS_H
#define _RSX_TTY_EVENTS_H
#include <rsx/app.h>
#include <rsx/tty.h>

namespace rsx {

class TtyEvents : public EventSource {
public:
    typedef Command (*Decoder)(int *state, unsigned char byte);
    explicit TtyEvents(Decoder decode) : decode_(decode), state_(0), posted_(false), have_(false), cmd_(0) {}
    bool open() { return tty_.open(); }
    Tty &tty() { return tty_; }              // writes, characteristics, seed: the display's side of the same terminal
    int wait();
    bool command(Command &out);
    bool arm(int ms) { return tty_.arm(ms); }
    bool stop() { return tty_.stop(); }
private:
    Tty tty_;
    Decoder decode_;
    int state_;
    bool posted_, have_;
    Command cmd_;
};

}   // namespace rsx
#endif
