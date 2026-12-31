// TerminalInput: the keys and the clock of a terminal program on the resource classes, as the Stackpp loop wants them (a key, a
// tick, or both).  It owns an attached device, one outstanding one-byte read, a mark timer and a reactor over their two flags,
// and gives all of them back on every path out: the destructor stops the clock, cancels and reaps the read, and detaches.
//
// The three flags must be leased from one pool: the key and tick flags in the same 16-flag group (the reactor waits on one
// group; open() says Lib 50 otherwise).  A third flag, CTL, is used by the synchronous requests (attach, detach, cancel): a
// synchronous QIO sets the flag it is given, which on the key flag would look like a key.
//
// open() also makes the terminal full duplex (TC.FDX) unless told not to: on a terminal that is not, a write queues behind the
// read that is pending, so a program that draws while it waits for a key would hang.  The old mode comes back in close().
//
//     TerminalInput in(lun, keyFlag, tickFlag, ctlFlag);
//     in.open();  in.post();  in.arm(500);  in.write("ready", 5);
//     int events = in.wait();                      // Key, Tick, both, or -1 (the executive refused the wait)
//     if (events & TerminalInput::Key) { unsigned char b; if (in.key(b)) ...; in.post(); }
//     if (events & TerminalInput::Tick) { in.stop(); ... in.arm(500); }
//
// Not copyable or movable: the reactor holds its address.
#ifndef _RSX_TERMINAL_INPUT_H
#define _RSX_TERMINAL_INPUT_H
#include <rsx/lun.h>
#include <rsx/event.h>
#include <rsx/qio.h>
#include <rsx/marktimer.h>
#include <rsx/reactor.h>

namespace rsx {

class TerminalInput {
public:
    enum Event { Key = 1, Tick = 2 };

    TerminalInput(LunLease &lun, EventFlagLease &key, EventFlagLease &tick, EventFlagLease &ctl)
        : io_(lun.ref(), ctl.ref()), modes_(io_), read_(lun.ref(), key.ref(), ctl.ref()), timer_(tick.ref()), key_(key.ref()), tick_(tick.ref()),
          tk_(0), tt_(0), open_(false), got_(0) {}
    TerminalInput(const TerminalInput &) = delete;
    TerminalInput &operator=(const TerminalInput &) = delete;
    ~TerminalInput() { close(); }

    // Attach the device, read the clock rate, register the two flags.  A failure leaves nothing attached.
    Status open(bool fullDuplex = true)
    {
        if (open_)
            return Status(Status::Lib, 30);                      // already open
        Status s = dev_.attach(io_);
        if (!s.ok())
            return s;
        s = fullDuplex ? modes_.set(TC_FDX, 1) : Status::success();
        if (s.ok())
            s = timer_.open();
        if (s.ok())
            s = reactor_.add(key_, Reactor<2>::Callback::method<&TerminalInput::onKey>(this), &tk_);
        if (s.ok())
            s = reactor_.add(tick_, Reactor<2>::Callback::method<&TerminalInput::onTick>(this), &tt_);
        if (!s.ok()) {
            unregister();                                        // forget a source that was added
            modes_.restore();
            dev_.detach();
            return s;
        }
        open_ = true;
        return Status::success();
    }

    // Stop the clock, cancel and reap a read that is out, detach.  Safe to call twice.
    void close()
    {
        timer_.stop();
        if (read_.state() == QioRequest<1>::Pending) {
            read_.cancel();
        }
        if (read_.state() != QioRequest<1>::Idle) {
            read_.wait();
            read_.reap();
        }
        modes_.restore();
        dev_.detach();
        unregister();
        open_ = false;
        got_ = 0;
    }

    bool isOpen() const { return open_; }

    Status post()                                                // ask for the next key (one at a time)
    {
        if (!open_)
            return Status(Status::Lib, 31);
        return read_.submit(io::RAL | io::TF_RNE, 1);
    }

    // Output to the terminal (one synchronous write).  Does not wait for the read that may be pending: see open().
    Status write(const char *bytes, Size count)
    {
        if (!open_)
            return Status(Status::Lib, 31);
        return io_.run(io::WAL, const_cast<char *>(bytes), count);
    }
    // Characteristics: one code at a time, or raw code/value pairs (SF.GMC).  setCharacteristic() is undone by close().
    Status characteristic(unsigned char code, unsigned char *value) { return open_ ? modes_.get(code, value) : Status(Status::Lib, 31); }
    Status setCharacteristic(unsigned char code, unsigned char value) { return open_ ? modes_.set(code, value) : Status(Status::Lib, 31); }
    Status getCharacteristics(unsigned char *pairs, Size nbytes) { return open_ ? io_.run(io::SF_GMC, pairs, nbytes) : Status(Status::Lib, 31); }
    Status setCharacteristics(unsigned char *pairs, Size nbytes) { return open_ ? io_.run(io::SF_SMC, pairs, nbytes) : Status(Status::Lib, 31); }   // not undone

    Status arm(unsigned long ms) { return open_ ? timer_.arm(ms) : Status(Status::Lib, 31); }   // one tick after MS
    Status stop() { return timer_.stop(); }                      // cancel the tick (after it fired, too: it re-arms the clock)

    // Block until a key, a tick, or both; the bits of Event, or -1 when the executive refuses the wait or nothing is open.
    int wait()
    {
        if (!open_)
            return -1;
        got_ = 0;
        Result<Size> r = reactor_.runOnce(true);
        return r.ok() ? got_ : -1;
    }

    // The key the finished read delivered; false when none is ready.  The read is taken: post() again for the next.
    bool key(unsigned char &b)
    {
        Status p = read_.poll();
        if (p.pending() || read_.state() == QioRequest<1>::Idle)
            return false;                                        // not finished (or nothing asked)
        Size n = 0;                                              // finished, well or not: take it, so the next post() is possible
        if (!read_.reap(&n).ok() || n != 1)
            return false;
        b = read_.buffer()[0];
        return true;
    }

private:
    void unregister()
    {
        if (reactor_.sources() > 0) {
            reactor_.remove(tk_);
            reactor_.remove(tt_);                                // a source that was never added is refused: harmless
        }
    }
    void onKey() { got_ |= Key; }
    void onTick() { got_ |= Tick; }

    enum { TC_FDX = 52 };
    QioSync io_;
    TerminalModeGuard modes_;
    AttachedDevice dev_;
    QioRequest<1> read_;
    MarkTimer timer_;
    Reactor<2> reactor_;
    EventFlagRef key_, tick_;
    Size tk_, tt_;
    bool open_;
    int got_;
};

}   // namespace rsx
#endif
