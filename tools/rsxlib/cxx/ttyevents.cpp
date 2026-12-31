// rsx::TtyEvents (rsx/tty_events.h).
#include <rsx/tty_events.h>

namespace rsx {

int TtyEvents::wait()
{
    if (!posted_) {
        if (!tty_.post()) return -1;
        posted_ = true;
    }
    for (;;) {
        int ev = tty_.wait();
        if (ev < 0) return -1;
        int out = 0;
        if (ev & Tty::Tick) out |= Tick;
        if (ev & Tty::Key) {
            unsigned char byte;
            if (!tty_.key(byte) || !tty_.post()) return -1;
            Command c = decode_(&state_, byte);
            if (c == RedrawCommand) out |= Redraw;
            else if (c >= 0) { cmd_ = c; have_ = true; out |= Commands; }
        }
        if (out) return out;
    }
}

bool TtyEvents::command(Command &out)
{
    if (!have_) return false;
    out = cmd_;
    have_ = false;
    return true;
}

}   // namespace rsx
