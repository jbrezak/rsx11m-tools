// QIO resources (design sections 5.1 and 5.2): a synchronous request, a request with a life of its own, an attached device and a
// terminal mode that is put back.  No AST here (C3): completion is seen in the I/O status block and the flag.
//
//   Idle -> Submitting -> Pending -> Completed -> (reap) Idle
//                            |-> CancelRequested -> Completed
//   A submit the executive rejected goes back to Idle: it accepted nothing.
#ifndef _RSX_QIO_H
#define _RSX_QIO_H
#include <rsx/event.h>
#include <rsx/lun.h>

namespace rsx {

namespace io {                                   // function codes (RSXMAC QIOSY$, TTSYM$)
enum : short { ATT = 01400, DET = 02000, KIL = 012, RAL = 01010, WAL = 0410, TF_RNE = 020, SF_GMC = 02560, SF_SMC = 02440 };
}

// One request that waits for its answer: the I/O status low byte becomes the Status (a directive that was rejected is a Dsw status).
class QioSync {
public:
    QioSync(LunRef lun, EventFlagRef efn) : lun_(lun), efn_(efn) {}
    Status run(short fn, void *buf = 0, Size nbytes = 0, short p3 = 0, short p4 = 0, short p5 = 0, short p6 = 0, Size *count = 0) const
    {
        short iosb[2] = {0, 0};
        short dsw = exec::qioWait(fn, lun_.lun(), efn_.efn(), iosb, buf, nbytes, p3, p4, p5, p6);
        if (dsw != 1)
            return Status::fromDsw(dsw);
        if (count)
            *count = (Size)iosb[1];
        return Status::fromIosb(iosb[0]);
    }
    LunRef lun() const { return lun_; }
private:
    LunRef lun_;
    EventFlagRef efn_;
};

// BYTES of owned buffer, stable while a request is in flight: not copyable, not movable.
template <Size N> class QioRequest {
public:
    enum State { Idle, Submitting, Pending, CancelRequested, Completed };

    // EFN is set when the request completes and only then; CTL is another flag for the cancel (a synchronous IO.KIL sets or
    // clears the flag it is given, which would look like the request completing).
    // CANCELFN is the function that ends a pending request: IO.KIL for most devices; a read pending on a TC: endpoint is ended by
    // IO.CAN and not by IO.KIL (measured on The target), so a request on a network LUN is made with net::fn::CAN (or as a net::TcpRequest).
    QioRequest(LunRef lun, EventFlagRef efn, EventFlagRef ctl, short cancelFn = io::KIL)
        : lun_(lun), efn_(efn), ctl_(ctl), cancelFn_(cancelFn), state_(Idle), count_(0) { iosb_[0] = iosb_[1] = 0; }
    QioRequest(const QioRequest &) = delete;
    QioRequest &operator=(const QioRequest &) = delete;
    // A request still in flight cannot be abandoned: its buffer and status block are on this object.  Cancel it and wait for the
    // executive to hand them back; if that is not possible there is no safe return (the storage would be written after it is gone).
    ~QioRequest()
    {
        if (state_ == Pending || state_ == CancelRequested || state_ == Submitting) {
            if (state_ == Pending)
                cancel();
            if (state_ == CancelRequested) {
                exec::waitFor(efn_.efn());
                poll();
            }
            if (state_ != Completed && state_ != Idle)
                fail("QioRequest: destroyed while in flight");
        }
    }

    State state() const { return state_; }
    unsigned char *buffer() { return buf_; }
    static Size capacity() { return N; }

    // BYTES of the buffer go as the first two parameter words.  Rejected (not Idle, too long, or the executive says no): nothing
    // was submitted and the object is Idle (or unchanged, if it was busy).
    Status submit(short fn, Size bytes, short p3 = 0, short p4 = 0, short p5 = 0, short p6 = 0)
    {
        if (state_ != Idle)
            return Status(Status::Lib, 20);                      // busy: one request at a time
        if (bytes > N)
            return Status(Status::Lib, 21);
        return start(fn, bytes, p3, p4, p5, p6);
    }

    // For a function whose second parameter word is not a length (IO.CON and IO.ACC: user flags): the buffer is still P1 (the
    // endpoint to connect to goes in buffer()), WORD2 is passed as it is.
    Status submitWords(short fn, short word2, short p3 = 0, short p4 = 0, short p5 = 0, short p6 = 0)
    {
        if (state_ != Idle)
            return Status(Status::Lib, 20);
        return start(fn, (Size)word2, p3, p4, p5, p6);
    }
private:
    Status start(short fn, Size bytes, short p3, short p4, short p5, short p6)
    {
        state_ = Submitting;
        exec::clearEf(efn_.efn());                               // before the request, never after it completes
        iosb_[0] = iosb_[1] = 0;
        short dsw = exec::qio(fn, lun_.lun(), efn_.efn(), iosb_, buf_, bytes, p3, p4, p5, p6);
        if (dsw != 1) {
            state_ = Idle;
            return Status::fromDsw(dsw);
        }
        state_ = Pending;
        poll();                                                  // it may have finished before qio returned
        return Status::success();
    }
public:

    // The state after looking at the status block: Pending status while the request is not done.
    Status poll()
    {
        if (state_ == Pending || state_ == CancelRequested) {
            if ((iosb_[0] & 0xff) != 0) {
                state_ = Completed;
                result_ = Status::fromIosb(iosb_[0]);
                count_ = (Size)iosb_[1];
            }
        }
        if (state_ == Completed)
            return result_;
        if (state_ == Idle)
            return Status(Status::Lib, 22);
        return Status(Status::Pending, 0);
    }

    // Wait for the flag, then look.  Pending status when the flag came without a completed block.
    Status wait()
    {
        if (state_ == Idle)
            return Status(Status::Lib, 22);
        if (state_ == Pending || state_ == CancelRequested) {
            short s = exec::waitFor(efn_.efn());
            if (s < 0)
                return Status::fromDsw(s);
        }
        return poll();
    }

    // The cancel function ends every request this task has on the LUN, not only this one.  Accepting it is not completion: wait() for that.
    Status cancel()
    {
        if (state_ != Pending)
            return state_ == CancelRequested ? Status::success() : Status(Status::Lib, 23);
        short iosb[2] = {0, 0};
        short dsw = exec::qioWait(cancelFn_, lun_.lun(), ctl_.efn(), iosb, 0, 0, 0, 0, 0, 0);
        if (dsw != 1)
            return Status::fromDsw(dsw);
        poll();
        if (state_ == Pending)
            state_ = CancelRequested;
        return Status::success();
    }

    // Take the result and become Idle.  The flag is left alone.
    Status reap(Size *count = 0)
    {
        if (poll().pending() || state_ == Idle)
            return state_ == Idle ? Status(Status::Lib, 22) : Status(Status::Pending, 0);
        Status s = result_;
        if (count)
            *count = count_;
        state_ = Idle;
        return s;
    }
private:
    LunRef lun_;
    EventFlagRef efn_, ctl_;
    short cancelFn_;
    State state_;
    Size count_;
    Status result_;
    short iosb_[2];
    unsigned char buf_[N ? N : 1];
};

// IO.ATT on construction by attach(), IO.DET by detach() or the destructor (the executive detaches at task exit as well, so a
// failed detach in a destructor cannot outlive the task; call detach() to see the status).
class AttachedDevice {
public:
    AttachedDevice() : attached_(false) {}
    AttachedDevice(const AttachedDevice &) = delete;
    AttachedDevice &operator=(const AttachedDevice &) = delete;
    ~AttachedDevice() { detach(); }
    Status attach(const QioSync &io)
    {
        if (attached_)
            return Status(Status::Lib, 30);
        Status s = io.run(io::ATT);
        if (s.ok()) { io_ = io; attached_ = true; }
        return s;
    }
    Status detach()
    {
        if (!attached_)
            return Status::success();
        Status s = io_.run(io::DET);
        if (s.ok())
            attached_ = false;                                   // on failure it is still attached and can be retried
        return s;
    }
    bool attached() const { return attached_; }
private:
    QioSync io_{LunRef(), EventFlagRef()};
    bool attached_;
};

// Terminal characteristics changed for a while: each set() remembers the old value, restore() puts them back newest first.  A
// restore that fails stops there and keeps what is left, so it can be tried again.
class TerminalModeGuard {
public:
    explicit TerminalModeGuard(const QioSync &io) : io_(io), n_(0) {}
    TerminalModeGuard(const TerminalModeGuard &) = delete;
    TerminalModeGuard &operator=(const TerminalModeGuard &) = delete;
    ~TerminalModeGuard() { restore(); }

    Status get(unsigned char code, unsigned char *value)
    {
        unsigned char pair[2] = {code, 0};
        Status s = io_.run(io::SF_GMC, pair, 2);
        if (s.ok())
            *value = pair[1];
        return s;
    }
    // Set CODE to VALUE for the guard's life.  A characteristic that already has that value is left alone and not recorded.
    Status set(unsigned char code, unsigned char value)
    {
        unsigned char old;
        Status s = get(code, &old);
        if (!s.ok())
            return s;
        if (old == value)
            return Status::success();
        if (n_ == MAX)
            return Status(Status::Lib, 31);
        unsigned char pair[2] = {code, value};
        s = io_.run(io::SF_SMC, pair, 2);
        if (!s.ok())
            return s;
        code_[n_] = code;
        old_[n_] = old;
        n_++;
        return Status::success();
    }
    Status restore()
    {
        while (n_ > 0) {
            unsigned char pair[2] = {code_[n_ - 1], old_[n_ - 1]};
            Status s = io_.run(io::SF_SMC, pair, 2);
            if (!s.ok())
                return s;
            n_--;
        }
        return Status::success();
    }
    Size pending() const { return n_; }
private:
    enum { MAX = 8 };
    QioSync io_;
    unsigned char code_[MAX], old_[MAX];
    Size n_;
};

}   // namespace rsx
#endif
