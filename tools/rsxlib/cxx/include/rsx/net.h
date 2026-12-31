// rsx::net: TCP on the BQTCP/IP driver TC: through QIO.  These are not sockets: the types follow the driver's own model (an endpoint context
// on a LUN, created, then connected or put in server state, requests adopted onto LUNs of their own, closed by IO.CLN), with rsx::
// semantics throughout (Status results, owned resources, QioRequest completion), not Berkeley names or behaviour (design section 7; function codes, parameters and status in
// doc/RSXTL-design.md section 5).  Native transport: nothing here allocates or waits except the calls whose name says so, and
// an asynchronous read or write is an ordinary QioRequest on the socket's LUN, so it composes with the Reactor like a terminal read.
//
//   Closed -> create() -> Open -> connect() / (listen() | adopt()+accept()) -> close() or destructor -> Closed
//
// A request pending on a TC: or UD: LUN is cancelled with IO.CAN, not IO.KIL: use TcpRequest (a QioRequest with that cancel function).
// The endpoint context lives on the LUN until IO.CLN; the destructor always sends it (task rundown is only the backstop).
#ifndef _RSX_NET_H
#define _RSX_NET_H
#include <rsx/qio.h>
#include <rsx/ast.h>
#include <rsx/pool.h>
#include <rsx/result.h>

namespace rsx {
namespace net {

// A parameter word that is a value, not an address, travels in the buffer slot of exec::qio.
inline void *word(short v) { return (void *)(__UINTPTR_TYPE__)(unsigned short)v; }

namespace fn {                                  // function codes, from the link maps of the BQTCP clients
enum : short {
    CEP = 017425, SCR = 017410, CON = 015400, LSN = 017441, ACC = 017447, REJ = 017443, GCO = 017431, CLN = 03400,
    RAS = 017437, CAN = 017435, FLS = 017433, IFL = 017440, OPS = 017451, OPG = 017453, TIM = 017455,
    RLB = 01000, WAL = 0410,
    XMT = 014400, RCV = 015000                  // UD: transmit and receive: the codes RSXMAC gives IO.XMT/IO.RCV (031 and 032 in the high byte, as IO.CON is 033)
};
}

namespace opt {                                 // user option bits (IO.CON, IO.ACC, IO.OPS), manual 12.3.1
enum : short { TXT = 1, CR = 2, NVT = 4, ANS = 8, BUF = 16, HTR = 32, NDY = 64, KAF = 128, RXP = 256, TXP = 512, NBL = 1024, POR = 2048, RBL = 4096, ACK = 8192 };
}

// IPv4 address and port as the driver wants them: 6 bytes, the four address octets first (a.b.c.d), then the port as a word in the
// PDP-11's own order, low byte first (the BQTCP clients store the port with MOV; measured, not the network order of the wire).  The
// type never exposes the layout: construct from the octets and a port, read them back the same way.
struct Endpoint {
    unsigned char b[6];
    Endpoint() { for (int i = 0; i < 6; i++) b[i] = 0; }
    Endpoint(unsigned char a0, unsigned char a1, unsigned char a2, unsigned char a3, unsigned short port)
    {
        b[0] = a0; b[1] = a1; b[2] = a2; b[3] = a3;
        b[4] = (unsigned char)(port & 0xff); b[5] = (unsigned char)(port >> 8);
    }
    unsigned char octet(int i) const { return b[i]; }
    unsigned short port() const { return (unsigned short)((b[5] << 8) | b[4]); }
    bool any() const { return b[0] == 0 && b[1] == 0 && b[2] == 0 && b[3] == 0; }
    bool operator==(const Endpoint &o) const { for (int i = 0; i < 6; i++) if (b[i] != o.b[i]) return false; return true; }
    bool operator!=(const Endpoint &o) const { return !(*this == o); }
};

// What a read returned: COUNT bytes; EOF when the remote has closed and nothing is left (the status was IE.EOF: a success with a count
// of 0); FLAGS the high byte of the I/O status of a successful read, whose meaning depends on the endpoint's options (measured):
// text mode (TXT): the line terminator character that ended the read (13 for CR) and the terminator is not in the data; with
// partial receive (RXP): 1 when fewer bytes than asked came back (more may follow); binary without RXP: 1 when the remote closed
// or pushed with the last bytes (IOSB 401(8)).
struct Received {
    Size count;
    bool eof;
    unsigned char flags;
    Received() : count(0), eof(false), flags(0) {}
};

class TcpEndpoint {
public:
    // CTL is the flag the synchronous requests wait on.
    TcpEndpoint(LunRef lun, EventFlagRef ctl) : io_(lun, ctl), open_(false), port_(0) {}
    TcpEndpoint(TcpEndpoint &&o) : io_(o.io_), open_(o.open_), port_(o.port_) { o.open_ = false; }
    TcpEndpoint(const TcpEndpoint &) = delete;
    TcpEndpoint &operator=(const TcpEndpoint &) = delete;
    TcpEndpoint &operator=(TcpEndpoint &&o)
    {
        if (this != &o) {
            close();
            io_ = o.io_; open_ = o.open_; port_ = o.port_;
            o.open_ = false;
        }
        return *this;
    }
    ~TcpEndpoint() { close(); }

    bool isOpen() const { return open_; }
    LunRef lun() const { return io_.lun(); }
    unsigned short port() const { return port_; }       // the local port the driver gave

    // IO.CEP: an endpoint on this LUN (PORT 0: the driver picks one).  (The optional remote-endpoint buffer, P2, is not used.)
    Status create(unsigned short port = 0)
    {
        if (open_) return Status(Status::Lib, 40);
        Size got = 0;
        Status s = io_.run(fn::CEP, word((short)port), 0, 0, 0, 0, 0, &got);
        if (s.ok()) { open_ = true; port_ = (unsigned short)got; }
        return s;
    }
    // IO.SCR: take over the connection request another endpoint (a listener) queued, on this LUN.
    Status adopt(unsigned short listenerPort)
    {
        if (open_) return Status(Status::Lib, 40);
        Status s = io_.run(fn::SCR, word((short)listenerPort));
        if (s.ok()) { open_ = true; port_ = listenerPort; }
        return s;
    }
    // IO.CON: wait until connected (TIMEOUT seconds, 0 = the driver's default).
    Status connect(const Endpoint &to, short flags = 0, short timeoutSec = 0, short keepalive = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        Status s = io_.run(fn::CON, const_cast<unsigned char *>(to.b), (Size)flags, timeoutSec, keepalive, 0, 0, &got);
        if (s.ok()) port_ = (unsigned short)got;
        return s;
    }
    // IO.LSN: a server endpoint; QUEUE connection requests are kept (0: the driver's 2).
    Status listen(short queue = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::LSN, 0, (Size)queue);
    }
    // The read of a listening endpoint returns the remote endpoint of the first queued request (6 bytes).
    Status nextRequest(Endpoint &from)
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::RLB, from.b, 6);
    }
    // IO.ACC: accept the queued request (this endpoint was adopt()ed or is the listener itself).
    Status accept(Endpoint *remote = 0, short flags = 0, short timeoutSec = 0, short keepalive = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        void *where = remote ? static_cast<void *>(remote->b) : 0;
        Status s = io_.run(fn::ACC, where, (Size)flags, timeoutSec, keepalive, 0, 0, &got);
        if (s.ok()) port_ = (unsigned short)got;
        return s;
    }
    Status reject()                                         // IO.REJ: the first queued request
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::REJ);
    }

    // Binary or text per the options.  A short count is normal; EOF says the remote closed, FLAGS what the high byte of the status carried.
    Status read(void *buf, Size bytes, Received &r)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        Status s = io_.run(fn::RLB, buf, bytes, 0, 0, 0, 0, &got);
        r.count = got;
        r.eof = false;
        r.flags = s.ok() ? (unsigned char)((s.raw() >> 8) & 0xff) : 0;
        if (s.domain() == Status::Iosb && s.raw() == -10) {     // IE.EOF: the remote closed and nothing is left (measured on The target)
            r.eof = true;
            return Status::success();
        }
        return s;
    }
    // IO.WAL (unformatted).  PUSH sets the TCP push bit on this write.  The whole buffer goes or the Status says why not (with
    // NBL set a full send buffer is IE.DNR and WROTE is how much went).
    Status write(const void *buf, Size bytes, bool push = false, Size *wrote = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::WAL, const_cast<void *>(buf), bytes, push ? (short)0100000 : (short)0, 0, 0, 0, wrote);
    }
    // IO.GCO: connection information into BUF (the driver's E.SIZ bytes, size not in the manual: give it room; the layout is not
    // either, so it stays raw).  ENTRY 0 is this connection.  P2 is the entry number, not a size.
    Status connectionInfo(void *buf, short entry = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::GCO, buf, (Size)entry);
    }
    // IO.CAN: end the requests pending on this endpoint (IO.KIL does not end a pending read on TC:, measured on The target).
    Status cancelPending() { return open_ ? io_.run(fn::CAN) : Status(Status::Lib, 41); }
    Status setOptions(short options, short keepalive = 0, short *old = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        Status s = io_.run(fn::OPS, word(options), (Size)keepalive, 0, 0, 0, 0, &got);
        if (s.ok() && old) *old = (short)got;
        return s;
    }
    Status options(short &now)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        Status s = io_.run(fn::OPG, 0, 0, 0, 0, 0, 0, &got);
        if (s.ok()) now = (short)got;
        return s;
    }
    Status flushOutput() { return open_ ? io_.run(fn::FLS) : Status(Status::Lib, 41); }
    Status dropInput() { return open_ ? io_.run(fn::IFL) : Status(Status::Lib, 41); }

    // IO.CLN.  Open until it succeeds, so a failed close can be tried again; the destructor tries once.
    Status close()
    {
        if (!open_) return Status::success();
        Status s = io_.run(fn::CLN);
        if (s.ok()) open_ = false;
        return s;
    }
private:
    QioSync io_;
    bool open_;
    unsigned short port_;
};

// A server endpoint: create + listen, then for each request nextRequest() (who is asking), accept() onto a socket of its own, or
// reject().  The listener stays open for further requests.
class TcpServerEndpoint {
public:
    TcpServerEndpoint(LunRef lun, EventFlagRef ctl) : sock_(lun, ctl) {}
    Status open(unsigned short port, short queue = 0)
    {
        Status s = sock_.create(port);
        if (!s.ok()) return s;
        s = sock_.listen(queue);
        if (!s.ok()) sock_.close();
        return s;
    }
    Status nextRequest(Endpoint &from) { return sock_.nextRequest(from); }
    // The request goes to CONN (its LUN: adopt, then accept), and CONN is open and connected when this returns ok.
    Status accept(TcpEndpoint &conn, Endpoint *remote = 0, short flags = 0, short timeoutSec = 0, short keepalive = 0)
    {
        Status s = conn.adopt(sock_.port());
        if (!s.ok()) return s;
        s = conn.accept(remote, flags, timeoutSec, keepalive);
        if (!s.ok()) conn.close();
        return s;
    }
    Status reject() { return sock_.reject(); }
    Status close() { return sock_.close(); }
    bool isOpen() const { return sock_.isOpen(); }
    unsigned short port() const { return sock_.port(); }
    TcpEndpoint &socket() { return sock_; }
private:
    TcpEndpoint sock_;
};

// An asynchronous request on a TC: or UD: LUN: a QioRequest whose cancel is IO.CAN (IO.KIL is accepted by the driver and ends nothing).
// The data is in buffer(): a read is submitted for BYTES, a write copies the data in first.  receive() is the datagram read without the
// source address (the synchronous UdpEndpoint::receive gives it).
template <Size N> class TcpRequest : public QioRequest<N> {
public:
    TcpRequest(LunRef lun, EventFlagRef efn, EventFlagRef ctl) : QioRequest<N>(lun, efn, ctl, fn::CAN) {}
    Status read(Size bytes) { return this->submit(fn::RLB, bytes); }
    Status receive(Size bytes) { return this->submit(fn::RCV, bytes); }
    Status write(const void *data, Size bytes, bool push = false)
    {
        if (bytes > N) return Status(Status::Lib, 21);
        if (this->state() != QioRequest<N>::Idle) return Status(Status::Lib, 20);
        const unsigned char *p = static_cast<const unsigned char *>(data);
        for (Size i = 0; i < bytes; i++) this->buffer()[i] = p[i];
        return this->submit(fn::WAL, bytes, push ? (short)0100000 : (short)0);
    }
};

// What a datagram receive returned: COUNT bytes (a packet's excess is lost: TRUNCATED, the status IS.TNC = 2, measured); EMPTY when a poll found nothing (IE.NDA is not an error
// there); BROADCAST / NOREPLY the two bits of the status high byte (a broadcast; one that must not be answered indiscriminately).
struct Datagram {
    Size count;
    bool empty, broadcast, noReply, truncated;
    Datagram() : count(0), empty(false), broadcast(false), noReply(false), truncated(false) {}
};

enum : short { ieNoData = -78 };                // IE.NDA

// UDP on UD: (manual 12.2): one packet a read or write.  Create (a local port, 0 = the driver's one), optionally connect to a peer, then
// send and receive; a send to an explicit endpoint overrides the connected one.  Only one endpoint can exist for a local port.
class UdpEndpoint {
public:
    UdpEndpoint(LunRef lun, EventFlagRef ctl) : io_(lun, ctl), open_(false), port_(0) {}
    UdpEndpoint(UdpEndpoint &&o) : io_(o.io_), open_(o.open_), port_(o.port_) { o.open_ = false; }
    UdpEndpoint(const UdpEndpoint &) = delete;
    UdpEndpoint &operator=(const UdpEndpoint &) = delete;
    UdpEndpoint &operator=(UdpEndpoint &&o)
    {
        if (this != &o) { close(); io_ = o.io_; open_ = o.open_; port_ = o.port_; o.open_ = false; }
        return *this;
    }
    ~UdpEndpoint() { close(); }

    bool isOpen() const { return open_; }
    LunRef lun() const { return io_.lun(); }
    unsigned short port() const { return port_; }

    // IO.CEP.  UNBUFFERED: do not use buffered I/O on receive (P2).
    Status create(unsigned short port = 0, bool unbuffered = false)
    {
        if (open_) return Status(Status::Lib, 40);
        Size got = 0;
        Status s = io_.run(fn::CEP, word((short)port), unbuffered ? 1 : 0, 0, 0, 0, 0, &got);
        if (s.ok()) { open_ = true; port_ = (unsigned short)got; }
        return s;
    }
    // IO.CON: the default peer.  An endpoint that was not created is made, with a random port.
    Status connect(const Endpoint &to, bool unbuffered = false, short timeoutSec = 0)
    {
        Size got = 0;
        Status s = io_.run(fn::CON, const_cast<unsigned char *>(to.b), unbuffered ? 1 : 0, timeoutSec, 0, 0, 0, &got);
        if (s.ok()) { open_ = true; port_ = (unsigned short)got; }
        return s;
    }
    // IO.XMT: TO (when not 0) is where this packet goes, else the connected peer.  TTL 0: the system's.  SENT: bytes the driver took.
    Status send(const void *buf, Size bytes, const Endpoint *to = 0, short ttl = 0, Size *sent = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        return io_.run(fn::XMT, const_cast<void *>(buf), bytes, to ? (short)(__UINTPTR_TYPE__)to->b : (short)0, ttl, 0, 0, sent);
    }
    // IO.RCV: wait (TIMEOUT seconds, 0 = the driver's default, -1 = poll: D.empty when nothing is queued) for a packet.  FROM, when not 0,
    // gets its source.
    Status receive(void *buf, Size bytes, Datagram &d, Endpoint *from = 0, short timeoutSec = 0)
    {
        if (!open_) return Status(Status::Lib, 41);
        Size got = 0;
        d = Datagram();
        Status s = io_.run(fn::RCV, buf, bytes, from ? (short)(__UINTPTR_TYPE__)from->b : (short)0, timeoutSec, 0, 0, &got);
        if (s.domain() == Status::Iosb && s.raw() == ieNoData) { d.empty = true; return Status::success(); }
        if (!s.ok()) return s;
        d.count = got;
        d.broadcast = ((s.raw() >> 8) & 1) != 0;
        d.noReply = ((s.raw() >> 8) & 2) != 0;
        d.truncated = (s.raw() & 0xff) == 2;
        return s;
    }
    Status poll(void *buf, Size bytes, Datagram &d, Endpoint *from = 0) { return receive(buf, bytes, d, from, -1); }
    Status cancelPending() { return open_ ? io_.run(fn::CAN) : Status(Status::Lib, 41); }
    Status close()
    {
        if (!open_) return Status::success();
        Status s = io_.run(fn::CLN);
        if (s.ok()) open_ = false;
        return s;
    }
private:
    QioSync io_;
    bool open_;
    unsigned short port_;
};

// An asynchronous datagram read or write on a UD: LUN.  The source of a received packet (and the destination of a sent one) are
// members, so they are still there when the request finishes: a stack Endpoint of the caller would not be.  The cancel is IO.CAN.
// receive() starts the read; when it has finished (poll(), wait(), a reactor flag), take() gives the datagram and source() the sender.
// The status bits are those of the synchronous UdpEndpoint::receive (broadcast, no-reply, truncated; an IE.NDA is `empty`, not an error).
template <Size N> class UdpRequest : public QioRequest<N> {
public:
    UdpRequest(LunRef lun, EventFlagRef efn, EventFlagRef ctl) : QioRequest<N>(lun, efn, ctl, fn::CAN) {}
    // TIMEOUTSEC: 0 = the driver's default, -1 = poll (finishes at once, empty when nothing is queued).
    Status receive(Size bytes, short timeoutSec = 0)
    {
        if (this->state() != QioRequest<N>::Idle) return Status(Status::Lib, 20);
        from_ = Endpoint();
        return this->submit(fn::RCV, bytes, (short)(__UINTPTR_TYPE__)from_.b, timeoutSec);
    }
    // The packet is copied into the buffer; TO 0 = the connected peer.
    Status send(const void *data, Size bytes, const Endpoint *to = 0, short ttl = 0)
    {
        if (bytes > N) return Status(Status::Lib, 21);
        if (this->state() != QioRequest<N>::Idle) return Status(Status::Lib, 20);
        const unsigned char *p = static_cast<const unsigned char *>(data);
        for (Size i = 0; i < bytes; i++) this->buffer()[i] = p[i];
        if (to) to_ = *to;
        return this->submit(fn::XMT, bytes, to ? (short)(__UINTPTR_TYPE__)to_.b : (short)0, ttl);
    }
    // Take the result of a finished receive (the request becomes Idle): Pending while it is not done.
    Status take(Datagram &d)
    {
        Size got = 0;
        Status s = this->reap(&got);
        if (s.pending() || (s.domain() == Status::Lib && s.raw() == 22)) return s;        // not done; nothing was asked
        d = Datagram();
        if (s.domain() == Status::Iosb && s.raw() == ieNoData) { d.empty = true; return Status::success(); }
        if (!s.ok()) return s;
        d.count = got;
        d.broadcast = ((s.raw() >> 8) & 1) != 0;
        d.noReply = ((s.raw() >> 8) & 2) != 0;
        d.truncated = (s.raw() & 0xff) == 2;
        return s;
    }
    const Endpoint &source() const { return from_; }
private:
    Endpoint from_, to_;
};

// One accepted connection of a TcpServer: the LUN and flag it took from the pools, and the endpoint on them.  Gives all back when the
// server frees it (the endpoint is closed first).
class Connection {
public:
    Connection(LunLease &&lun, EventFlagLease &&ctl) : lun_(move(lun)), ctl_(move(ctl)), ep_(lun_.ref(), ctl_.ref()) {}
    TcpEndpoint &socket() { return ep_; }
    LunRef lun() const { return lun_.ref(); }
    EventFlagRef controlFlag() const { return ctl_.ref(); }
    Status assign() { return lun_.assign("TC", 0); }
private:
    LunLease lun_;
    EventFlagLease ctl_;
    TcpEndpoint ep_;
};

// A server with at most N connections at once (storage for N, none allocated): the listener, and a pool of connection slots.  accept()
// waits for a request (a synchronous read of the listener), and when every slot is in use it refuses the request with IO.REJ instead of
// queueing it without bound (counted: rejected()).  release() ends a connection and frees its slot.  The server takes its LUNs and flags
// from the pools given, one for the listener and one a connection.
template <Size N> class TcpServer {
public:
    TcpServer(LunPool &luns, EventFlagPool &flags) : luns_(luns), flags_(flags), accepted_(0), rejected_(0) {}
    TcpServer(const TcpServer &) = delete;
    TcpServer &operator=(const TcpServer &) = delete;
    ~TcpServer() { close(); }

    Status open(unsigned short port, short queue = 0)
    {
        if (lis_.hasValue()) return Status(Status::Lib, 40);
        Result<LunLease> l = luns_.reserve();
        if (!l.ok()) return l.status();
        Result<EventFlagLease> c = flags_.reserve();
        if (!c.ok()) return c.status();
        Status s = l.value().assign("TC", 0);
        if (!s.ok()) return s;
        llun_ = move(l.value());
        lctl_ = move(c.value());
        lis_.emplace(llun_.ref(), lctl_.ref());
        s = lis_.value().open(port, queue);
        if (!s.ok()) lis_.reset();
        return s;
    }
    // Wait for a request and take it onto a slot of its own.  A full server refuses it (Lib 60) after telling the driver.
    Result<Connection *> accept(Endpoint *remote = 0, short flags = 0, short timeoutSec = 0, short keepalive = 0)
    {
        if (!lis_.hasValue()) return Result<Connection *>(Status(Status::Lib, 41));
        Endpoint from;
        Status s = lis_.value().nextRequest(from);
        if (!s.ok()) return Result<Connection *>(s);
        if (remote) *remote = from;
        if (pool_.used() >= N) { lis_.value().reject(); rejected_++; return Result<Connection *>(Status(Status::Lib, 60)); }
        Result<LunLease> l = luns_.reserve();
        Result<EventFlagLease> c = flags_.reserve();
        if (!l.ok() || !c.ok()) { lis_.value().reject(); rejected_++; return Result<Connection *>(l.ok() ? c.status() : l.status()); }
        Connection *conn = pool_.alloc(move(l.value()), move(c.value()));
        if (!conn) { lis_.value().reject(); rejected_++; return Result<Connection *>(Status(Status::Lib, 60)); }
        s = conn->assign();
        if (s.ok()) s = lis_.value().accept(conn->socket(), 0, flags, timeoutSec, keepalive);
        if (!s.ok()) { pool_.free(conn); return Result<Connection *>(s); }
        accepted_++;
        return Result<Connection *>(conn);
    }
    void release(Connection *c) { if (c && pool_.owns(c)) pool_.free(c); }
    Status close() { Status s = Status::success(); if (lis_.hasValue()) { s = lis_.value().close(); lis_.reset(); } return s; }

    Size capacity() const { return N; }
    Size active() const { return pool_.used(); }
    Size accepted() const { return accepted_; }
    Size rejected() const { return rejected_; }
    bool isOpen() const { return lis_.hasValue() && lis_.value().isOpen(); }
    unsigned short port() const { return lis_.hasValue() ? lis_.value().port() : (unsigned short)0; }
private:
    LunPool &luns_;
    EventFlagPool &flags_;
    LunLease llun_;
    EventFlagLease lctl_;
    Optional<TcpServerEndpoint> lis_;
    StaticPool<Connection, N> pool_;
    Size accepted_, rejected_;
};


// Receive notification (IO.RAS, BQTCP 12.3.4.18) on a TC: or UD: LUN.  Measured on The target (rasprb1, 2026-12-28): the AST routine is given
// as P1 and a user parameter as P2; the frame is [user parameter, DSW, PC, PS, flag mask]; the registration is persistent (one AST for
// every packet, no re-arming), it also answers for data that is already queued when it is made, and a second registration replaces the
// first (one AST per packet).  The AST only counts and sets READY; the task reads the data itself, when the flag is set (a Reactor on
// READY, or wait()).  A destroyed or disarmed notice leaves the driver's registration in place: the ASTs that still come are counted
// as orphans by the registry (rsx_ao), harmless; close the endpoint to end them.
class DataNotice {
public:
    DataNotice(LunRef lun, EventFlagRef ctl, EventFlagRef ready) : lun_(lun), ctl_(ctl), ready_(ready), calls_(0) { iosb_[0] = iosb_[1] = 0; }
    // the user parameter is one word: the registry key is this address as that word gives it back (the address itself on the PDP-11)
    short word() const { return (short)(__UINTPTR_TYPE__)this; }
    DataNotice(const DataNotice &) = delete;
    DataNotice &operator=(const DataNotice &) = delete;
    ~DataNotice() { disarm(); }

    Status arm()
    {
        if (reg_.armed())
            return Status(Status::Lib, 43);
        Status s = reg_.arm(AstRas, (const void *)(__UINTPTR_TYPE__)(unsigned short)word(), AstRegistration::Routine::method<&DataNotice::onAst>(this));
        if (!s.ok())
            return s;
        iosb_[0] = iosb_[1] = 0;
        exec::clearEf(ctl_.efn());
        short dsw = exec::qioNotify(fn::RAS, lun_.lun(), ctl_.efn(), iosb_, word());
        if (dsw != 1) {
            reg_.disarm();
            return Status::fromDsw(dsw);
        }
        exec::waitFor(ctl_.efn());
        s = Status::fromIosb(iosb_[0]);
        if (!s.ok())
            reg_.disarm();
        return s;
    }
    Status disarm() { return reg_.disarm(); }
    bool armed() const { return reg_.armed(); }
    // The number of notifications so far (it only grows).
    unsigned calls() const { AstGuard g; return calls_; }
    // True once per set flag: clears READY; the caller then reads until the endpoint says empty.
    bool take() { AstGuard g; bool set = exec::readEf(ready_.efn()) == exec::IS_SET; if (set) exec::clearEf(ready_.efn()); return set; }
private:
    void onAst(const void *) { calls_++; exec::setEf(ready_.efn()); }
    LunRef lun_;
    EventFlagRef ctl_, ready_;
    volatile unsigned calls_;
    short iosb_[2];
    AstRegistration reg_;
};

}   // namespace net
}   // namespace rsx
#endif
