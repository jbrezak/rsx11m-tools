// rsx::Tty: see include/rsx/tty.h.  The terminal, its read, its clock and its flags are TerminalInput's; this class keeps the
// interface the programs use (bool results, LUN 4, flags 1-3, full duplex while open).
#include <rsx/tty.h>
#include <rsx/terminal_input.h>
#include <rsx/new.h>

namespace rsx {

struct Tty::Impl {
    LunPool luns;
    EventFlagPool flags;
    Result<LunLease> lun;
    Result<EventFlagLease> key, tick, ctl;
    TerminalInput in;
    Impl()
        : luns(4, 1), flags(1, 3), lun(luns.reserve()), key(flags.reserve()), tick(flags.reserve()), ctl(flags.reserve()),
          in(lun.value(), key.value(), tick.value(), ctl.value()) {}
};

Tty::Tty() : p_(0) {}

bool Tty::isOpen() const { return p_ != 0 && p_->in.isOpen(); }

bool Tty::open()
{
    if (p_) return false;
    p_ = new (nothrow) Impl;
    if (!p_) return false;
    if (!p_->lun.value().assign("TI", 0).ok() || !p_->in.open().ok()) { close(); return false; }
    return true;
}

void Tty::close()
{
    if (!p_) return;
    p_->in.close();
    delete p_;
    p_ = 0;
}

bool Tty::getCharacteristics(unsigned char *pairs, int nbytes) { return p_ && p_->in.getCharacteristics(pairs, (Size)nbytes).ok(); }
bool Tty::setCharacteristics(unsigned char *pairs, int nbytes) { return p_ && p_->in.setCharacteristics(pairs, (Size)nbytes).ok(); }
bool Tty::write(const char *bytes, unsigned count) { return p_ && p_->in.write(bytes, (Size)count).ok(); }

bool Tty::puts(const char *text)
{
    unsigned n = 0;
    while (text[n]) n++;
    return write(text, n);
}

bool Tty::post() { return p_ && p_->in.post().ok(); }
bool Tty::key(unsigned char &byte) { return p_ && p_->in.key(byte); }
bool Tty::arm(int ms) { return p_ && p_->in.arm((unsigned long)ms).ok(); }
bool Tty::stop() { return p_ && p_->in.stop().ok(); }
int Tty::wait() { return p_ ? p_->in.wait() : -1; }

unsigned long Tty::seed() { return timeSeed(); }

}   // namespace rsx
