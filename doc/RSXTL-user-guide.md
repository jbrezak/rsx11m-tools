## RSXTL user guide

This is the programmer's guide to RSXTL.  The design and the facts behind it are in [RSXTL-design.md](RSXTL-design.md).

<!-- toc -->

- [1. Conventions](#1-conventions)
- [2. Score card (this release)](#2-score-card-this-release)
  - [2.1 Executive directive classes](#21-executive-directive-classes)
  - [2.2 System library (SYSLIB)](#22-system-library-syslib)
  - [2.3 File control services (FCS)](#23-file-control-services-fcs)
  - [2.4 BQTCP (network transport)](#24-bqtcp-network-transport)
  - [2.5 Language-level facilities](#25-language-level-facilities)
- [3. Value types](#3-value-types)
  - [3.1 Status and Result](#31-status-and-result)
  - [3.2 Scope guards and owners](#32-scope-guards-and-owners)
- [4. Executive resources (building blocks)](#4-executive-resources-building-blocks)
  - [4.1 Logical units and event flags](#41-logical-units-and-event-flags)
  - [4.2 Devices and synchronous I/O](#42-devices-and-synchronous-io)
  - [4.3 One outstanding request, with cancel](#43-one-outstanding-request-with-cancel)
  - [4.4 Timers](#44-timers)
- [5. ASTs (building blocks)](#5-asts-building-blocks)
  - [5.1 AstGuard](#51-astguard)
  - [5.2 Registration](#52-registration)
  - [5.3 Carrying completions to task level](#53-carrying-completions-to-task-level)
  - [5.4 Reactor](#54-reactor)
  - [5.5 Inline AST routines (lambdas)](#55-inline-ast-routines-lambdas)
  - [5.6 Putting it together: how the terminal event source is made](#56-putting-it-together-how-the-terminal-event-source-is-made)
- [6. Structured exception handling](#6-structured-exception-handling)
- [7. Memory](#7-memory)
- [8. C++ exceptions (the default)](#8-c-exceptions-the-default)
- [8a. Application services: a frame and its handlers](#8a-application-services-a-frame-and-its-handlers)
  - [The command map](#the-command-map)
- [9. Building and linking](#9-building-and-linking)
- [10. Worked example: Stackpp](#10-worked-example-stackpp)
  - [10.1 Shape of the program](#101-shape-of-the-program)
  - [10.2 Use cases and the library facilities behind them](#102-use-cases-and-the-library-facilities-behind-them)
  - [10.3 The frame](#103-the-frame)
  - [10.4 Checking it](#104-checking-it)
- [11. Testing your code](#11-testing-your-code)
  - [11.1 Testing on a physical terminal](#111-testing-on-a-physical-terminal)
- [12. Known limits of this release](#12-known-limits-of-this-release)
- [Choosing the heap behind new and delete](#choosing-the-heap-behind-new-and-delete)
- [Naming the heap at the call](#naming-the-heap-at-the-call)
- [When memory is gone](#when-memory-is-gone)
- [bqt (default)](#bqt-default)
- [decc](#decc)
- [static](#static)
- [vmm (placeholder)](#vmm-placeholder)
- [Tests](#tests)
- [Reference manuals and projects](#reference-manuals-and-projects)

<!-- /toc -->

RSXTL (the RSX11 Template Library) is a small C++ library for RSX-11M-PLUS tasks built with the PDP-11 cross compiler. It turns the resources a task owns (logical
unit numbers, event flags, attached devices, outstanding I/O requests, timers, AST registrations) into objects that give
themselves back, reports every failure as a value rather than an exception, and provides structured exception handling for
the traps the executive delivers. It is freestanding: no operating-system services beyond the executive directives, no
iostreams, no dynamic type information.

**Two ways to use RSXTL.** An *application* (a game, a utility, a server) is written against the services: a frame with handlers, an event source that
reports what the device did, and one `run` (section 8a, worked in section 10). It never starts a QIO, arms an AST or waits on an event flag; the
service does, and hands the application an event. A *library author* (someone adding a new device, protocol or event source) builds those services from
the building blocks: logical units, event flags, requests, timers, ASTs and the reactor (sections 4 and 5). If you are writing an application, read
sections 1, 3, 8, 8a, 9 and 10; read 4 and 5 only to build a new event source or to reach a directive the services do not cover.

Section 2 is a score card of what is covered, set against the classes of executive
directives, the system library (SYSLIB), the file control services (FCS) and the network transport (BQTCP). The rest of the
guide describes what is covered, with examples.

### 1. Conventions

- **Everything is 16-bit.** `int`, `Size` (`unsigned short`) and `size_t` are 16 bits. The library never allocates in a place
  that can run in AST state.
- **Header only where possible.** The value types and resource classes are headers in `rsx/`; the pieces that must be linked
  are `GCC.OLB` (runtime, `exec_rsx`, the AST wrappers and registry) and, for structured exception handling, `RSXEH.OLB` (frame
  chain and SEH).
- **Failures are values.** A `Status` carries a *domain* (`Ok`, `Pending`, `Dsw` a directive status, `Iosb` a driver error,
  `Net` a transport result, `Lib` the library's own code, `App` yours) and the raw number. A function that can fail returns a
  `Status`, or a `Result<T>` when it also produces a value.
- **No throwing in the base layer.** The core classes report failure with `Status`, and never throw. Exceptions are the default for a
  C++ task (section 8): you can `throw` and `catch` in your own code, and `rsx/throwing.h` offers throwing wrappers. `"gcc": {"exceptions": false}` turns them off.
- **Resources are move-only.** A lease, a request or a registration cannot be copied; it gives its resource back in its
  destructor.

### 2. Score card (this release)

Legend: **Covered** = a typed, tested wrapper exists and is part of the supported API. **Partial** = some of the class is
wrapped; the rest is available only through the SYSLIB directive adapters. **Not covered** = no wrapper in this release
(the underlying facility remains usable directly).

#### 2.1 Executive directive classes

| Directive class | Typical directives | Coverage | What the library provides |
|---|---|---|---|
| Event flags | SETEF, CLEF, RDEF, RDAF, WTSE, WTLO, WFLOR | **Covered** | `EventFlagPool`/`EventFlagLease`, wait for one flag, for either of two, or for any of a mask in a 16-flag group, snapshot of flags 1-64, `Reactor` over a group. Significant-event waits are not wrapped. |
| I/O and devices | ALUN, GLUN, QIO, QIOW, IO.ATT/IO.DET, IO.KIL | **Covered** (GLUN not covered) | `LunPool`/`LunLease`, `QioSync`, `QioRequest<N>` (one outstanding request with a safe cancel), `AttachedDevice`, `TerminalModeGuard` |
| Asynchronous system traps | DSAR, ENAR, ASTX, QIO/MRKT with AST | **Covered** | `AstGuard`, resident entry points for QIO, MARK and IO.RAS notification, `AstRegistration`, `AstQueue`, `Reactor`, inline routines as lambdas (`AstLambda`, section 5.5). Measured cost of one AST delivered: about 130 us (The target) |
| AST related, other | SRRA, SVDB, power-fail and checkpoint ASTs | **Not covered** | |
| Trap and fault handling | SVTK | **Covered** | SEH over the SST vector table: `RSX_TRY`/`RSX_EXCEPT`, filters, cleanup frames, software raise |
| Timing | MRKT, CMKT, GTIM (tick rate) | **Partial** | `MarkTimer` (arm, fired, stop, cancel), `AstTimer` (a MARK whose AST runs a lambda), ticks and milliseconds conversion with range checks, clock rate. Date and time of day (GTIM, STIM) and scheduled requests are not wrapped. |
| Task execution control | RUN, RQST, SPWN, EXIT, ABRT, SPND, RSUM | **Not covered** | Exit is the C runtime's. |
| Task and system information | GTSK, GPRT, GMCR | **Partial** | `commandLine()` (GMCR) only |
| Memory management | CRRG, ATRG, MAP, UMAP, EXTK | **Not covered** | `new`/`delete` on BQTLIB dynamic memory (not a directive): see section 7 |
| Intertask communication | SDAT, RCVD, RCVS, RCVX, VSDA | **Not covered** | |
| Logical names and accounting | | **Not covered** | |

#### 2.2 System library (SYSLIB)

| Area | Coverage | Notes |
|---|---|---|
| Directive entry points (the `$S` forms) | **Partial** | The library reaches the executive through generated adapters and its own small wrappers for the AST-bearing forms. Other directives are callable through the same adapters without a typed wrapper. |
| Conversion routines (date, number, string formatting) | **Not covered** | The freestanding C library has its own `stdio` and `string`. |
| Memory and string utilities | **Not covered** | |

#### 2.3 File control services (FCS)

| Area | Coverage | Notes |
|---|---|---|
| FDB/FDAT, OPEN$/CLOSE$/GET$/PUT$ | **Not covered** | No RAII wrapper for file handles in this release. Files are available through the C runtime a task is linked with. |
| Record I/O to the terminal | **Covered** by `Tty` and QIO classes | Terminal I/O does not use FCS. |

#### 2.4 BQTCP (network transport)

| Area | Coverage | Notes |
|---|---|---|
| TCP on `TC:`: endpoints, connect, listen/accept, read, write, options | **Covered** (`rsx/net.h`, `net::TcpEndpoint`, `TcpServerEndpoint`) | Not sockets: the driver's own model (an endpoint context on a LUN, a request adopted onto a LUN of its own). Run on a real system: loopback of one task to its own address. |
| Bounded server | **Covered** (`net::TcpServer<N>`) | At most N connections, storage for N, no allocation: `accept()` waits for a request and takes it onto a free slot, or refuses it with `IO.REJ` when all N are in use (`rejected()`); `release()` closes the connection and gives its LUN and flag back. |
| UDP on `UD:` | **Covered** (`net::UdpEndpoint`) | `create`, `connect`, `send` (to an endpoint or the connected peer), `receive` (timeout, or `poll`; reports the source, truncation, broadcast bits). |
| Asynchronous datagrams | **Covered** (`net::UdpRequest<N>`) | An asynchronous receive that carries the sender in the request, and an asynchronous send. |
| Receive notification | **Covered** (`net::DataNotice`) | IO.RAS on a `TC:` or `UD:` LUN: the AST counts and sets a flag (a Reactor on it, then the task reads). Persistent registration, one AST per packet, answers for data already queued. |
| Name resolver | **Covered** (`net::Resolver`) | `lookup` (name or `name:port`) and `reverse` over IPLIB; link `LB:[1,1]IPLIB/LB` behind GCC.OLB. |
| Asynchronous network I/O | **Covered** (`net::TcpRequest<N>`) | A `QioRequest` whose cancel is `IO.CAN`: `IO.KIL` ends nothing on a pending `TC:` read. Use `TcpRequest` for any request on a network LUN. |

#### 2.5 Language-level facilities

| Facility | Coverage |
|---|---|
| Value types: `Status`, `Result`, `Optional`, `ScopeExit`, `UniqueResource`, `UniquePtr`, `Span`, `Delegate`, `Ring`, `List`, `Pool` | **Covered** |
| Application services: `FrameImpl`, the command map, `run`, `EventSource`, `TtyEvents` | **Covered** (section 8a) |
| `new`/`delete` on BQTLIB memory, `rsx::nothrow` | **Covered** |
| C++ `throw`/`catch` | **Covered** with the exception-enabled compiler (section 8) |
| RTTI, `dynamic_cast`, iostreams, standard containers | **Not covered** (deliberately) |

### 3. Value types

#### 3.1 `Status` and `Result<T>`

```cpp
#include <rsx/status.h>
#include <rsx/result.h>
using namespace rsx;

Status s = Status::fromDsw(dsw);            // 1 is success, anything else is a directive error
Status t = Status::fromIosb(iosb[0]);       // 0 pending, positive success, negative error
if (!s.ok()) return s;                      // domain() and raw() say what went wrong
```

`Result<T>` is a value or a `Status`: `ok()`, `value()`, `status()`. Check `ok()` before `value()`.

The standard library's spellings are available next to the project's own, so code written to them ports to a host compiler
unchanged: `has_value()`, `value_or(d)`, `operator*`, `operator->` and `error()` (the `Status`; success when there is a value)
on `Result` (compare `std::expected`), and `has_value()`, `value_or(d)` on `Optional`. The camelCase names (`hasValue`,
`valueOr`) remain.

#### 3.2 Scope guards and owners

- `scope_exit` (P0052's name; `ScopeExit` and `makeScopeExit` remain) runs its function when the scope ends unless
  `release()`d (or `dismiss()`ed). `make_scope_exit(f)` builds one, and class template argument deduction works
  (`scope_exit g([&]{ ... });`). `scope_fail`/`scope_success` are not provided: they depend on knowing whether an exception is
  unwinding, which the base layer does not have. Use `release()` on success, the commit pattern.
- `UniqueResource<Policy>` owns one handle and gives it back through the policy; the lease classes below are built on it.
- `UniquePtr<T, Deleter>` owns one heap object.
- `Optional<T>`, `Span<T>`, `Array<T,N>`, `Delegate<R(A...)>` (a function or a member function bound to an object, no heap),
  `Ring<T,N>`, `List<T>` and `Pool<T,N>` are bounded containers and function handles with no hidden allocation.

### 4. Executive resources (building blocks)

> These are the primitives the services stand on. An application normally gets its terminal, clock and keys from an event source
> (`rsx::TtyEvents`, section 8a) and does not touch a LUN or a flag itself. Read on to build an event source, or to use a directive
> the services do not cover.

#### 4.1 Logical units and event flags

```cpp
#include <rsx/lun.h>
#include <rsx/event.h>

LunPool luns(9, 2);                    // LUNs 9 and 10 belong to this part of the task
EventFlagPool flags(5, 4);             // event flags 5 to 8
Result<LunLease> lr = luns.reserve();  // handed out once, returned by the destructor
Result<EventFlagLease> e1 = flags.reserve();
if (!lr.ok() || !e1.ok()) return 1;
```

A pool refuses a range that spans two 16-flag groups where a wait needs one group, and a lease whose reassignment failed
keeps its LUN out of the pool rather than hand out a LUN in an unknown state.

#### 4.2 Devices and synchronous I/O

```cpp
LunLease &lun = lr.value();
lun.assign("TI", 0);                                   // ALUN
QioSync io(lun.ref(), e1.value().ref());               // WTQIO to a Status
AttachedDevice dev;
dev.attach(io);                                        // IO.ATT now, IO.DET when dev goes out of scope
```

`TerminalModeGuard` reads characteristics (`SF.GMC`) and restores them in its destructor:

```cpp
TerminalModeGuard g(io);
unsigned char before;
g.get(52, &before);          // TC.FDX
g.set(52, before ? 0 : 1);
// restored when g ends, or earlier with g.restore()
```

#### 4.3 One outstanding request, with cancel

`QioRequest<N>` owns a buffer of N bytes and one asynchronous request:

```cpp
QioRequest<32> w(lun.ref(), e1.value().ref(), ctl.ref());   // ctl: a second flag used for the cancel
w.submit(io::WAL, 17);
Status s = w.wait();                  // blocks on the flag
Size count; Status r = w.reap(&count);
```

States are Idle, Submitting, Pending, CancelRequested, Completed. `cancel()` issues IO.KIL, which ends *every* request the
task has on the LUN; accepting it is not completion, so call `wait()` afterwards. Destroying a pending request cancels and
waits, so the buffer is never freed under the driver.

**Terminal rule.** On a terminal that is not full duplex, a write queues behind a read still pending on the same terminal.
Do not print while a read is outstanding unless full duplex (TC.FDX) is on.

#### 4.4 Timers

```cpp
MarkTimer t(flag.ref());
t.open();
t.arm(100);                            // milliseconds; a value that does not fit gives Lib 2
exec::waitFor(flag.efn());
```

Intervals are converted with a range check (`MAX_MARK_TICKS` is 32767 ticks; the clock rate comes from the executive and was
60 Hz on the reference system).

### 5. ASTs (building blocks)

> An application never writes an AST routine. A service does, records what happened, and delivers it as an event at task level
> (section 8a: `EventSource::wait`). This section is for the author of such a service; section 5.6 shows one built from these pieces.

The task-level rules, in this release:

1. An AST routine **never allocates, waits, does I/O, throws or calls into an overlay**.
2. It records what happened and sets an event flag. Task-level code does the work.
3. Code that shares state with an AST routine runs inside an `AstGuard`.

#### 5.1 `AstGuard`

```cpp
{
    AstGuard g;                // DSAR if recognition was on; nothing otherwise
    // short critical section: no waits, no allocation, no callbacks
}                              // ENAR only if this guard did the disabling
```

A guard made when ASTs are already disabled (by the task, by an outer guard, or because it runs inside an AST routine) changes
nothing and re-enables nothing, so guards nest.

#### 5.2 Registration

The executive calls resident entry points (`rsxast` in `GCC.OLB`; in an overlaid task they must be in the root segment, which
they are when the root references them). They find a registration by key:
the I/O status block address for a QIO, the event flag number for a mark.

```cpp
struct Hits { int n; void onMark(const void *key) { n++; } } hits = {};
AstRegistration reg;
typedef AstRegistration::Routine R;
reg.arm(AstMark, reinterpret_cast<const void *>((long)flag.efn()), R::method<&Hits::onMark>(&hits));
exec::markAst(flag.efn(), 20);          // MARK with the AST entry
```

`arm` returns `Lib 40` if armed already, `Lib 41` if the table is full (`RSX_AST_SLOTS`, default 8), `Lib 42` if the key is in
use. `disarm` only removes the binding: finish the request or cancel the mark first. An AST that arrives for a key nobody holds
is counted (`rsx_ao()`), not fatal. `rsx_ia` is nonzero while an AST routine runs.

#### 5.3 Carrying completions to task level

`AstQueue<T,N>` is filled by an AST routine and drained by the task. If it overflows, a sticky flag is set; the task answers
by rescanning the status blocks of its operations, which stay authoritative.

#### 5.4 `Reactor<N>`

```cpp
Reactor<4> rc;
struct Seen { int n; void on() { n++; } } seen = {};
rc.add(flag.ref(), Reactor<4>::Callback::method<&Seen::on>(&seen));
rc.runOnce(true);                      // wait for any registered flag, serve the ones that are set
```

All sources must be flags of one 16-flag group (`Lib 50` otherwise). The flag is cleared **before** its callback runs, so a
completion that arrives during the callback is seen on the next pass. Set flags are served in rotation so a busy source
cannot starve the others. A callback is a hint to look: it must find out what happened from the source's own status.

#### 5.5 Inline AST routines (lambdas)

An event source can write its AST routine where the operation is started. `AstLambda` (`rsx/ast.h`) holds a lambda (or any callable) and
binds it to a kind and a key for as long as the object lives; the callable takes the key (`const void *`) or nothing.
`AstTimer` (`rsx/asttimer.h`) is the same on a MARK TIME. Rules: the object must outlive every AST that can still come (finish or
cancel the operation first; a lambda is never a temporary passed to `arm`), and the body runs in AST state: no allocation, no
waits, no exceptions, no calls into an overlay. It records and sets a flag; the task does the rest.

**Example 1: an asynchronous read on a TCP socket.** The completion AST is the lambda; the key is the status block.

```cpp
EventFlagRef done = ...;                       // a leased flag
static short iosb[2];
static char buf[32];
int bytes = -1;
exec::clearEf(done.efn());
AstLambda onRead(AstQio, iosb, [&](const void *) { bytes = iosb[1]; exec::setEf(done.efn()); });
if (!onRead.status().ok()) ...                 // table full or key in use
exec::qioAst(fn::RLB, sock.lun().lun(), ctl.efn(), iosb, buf, sizeof buf, 0, 0, 0, 0);
// ... later, in task state: wait for `done` (or give it to a Reactor), then use buf[0..bytes)
```

**Example 2: a timer that runs a lambda when it fires.**

```cpp
EventFlagRef flag = ...;
int ticks = 0;
AstTimer tick(flag, [&] { ticks++; });         // a callable with no argument is fine
tick.open();                                   // reads the clock frequency
tick.start(250);                               // 250 ms, rounded up to clock ticks
// the lambda runs in AST state when the time is up; the flag is set too, so a Reactor on it works
tick.rearm();                                  // after it fired, to start it again
tick.stop();                                   // cancels a pending mark
```

Both examples are tests (`tests/cxx/c4_notice.cpp`, host and simh). `DataNotice` (section 5, network) uses the same machinery for
IO.RAS notifications.

#### 5.6 Putting it together: how the terminal event source is made

An application sees the terminal as `rsx::TtyEvents` (`rsx/tty_events.h`), an `EventSource` that reports whole commands, a tick and a redraw. Under it:

```
TtyEvents       decodes bytes into commands (the application supplies the decoder); posts the next read at once
  Tty           the terminal facade: attach, characteristics, a read, a clock, wait for either
    TerminalInput   QioRequest<1> (the one-byte read, with its own cancel flag) + MarkTimer + Reactor over the key and tick flags
      LunLease, EventFlagLease, AttachedDevice, AstRegistration   the resources, each given back by its destructor
```

The whole of `TtyEvents::wait` is a loop over `Tty::wait`, which returns the flags that are set (section 5.4). It takes the key, posts the next read, hands the
byte to the application's decoder, and returns when the decoder says a command is complete (a half-received arrow is not an event):

```cpp
int TtyEvents::wait()
{
    if (!posted_) { if (!tty_.post()) return -1; posted_ = true; }
    for (;;) {
        int ev = tty_.wait();                                   // a key, a tick, or both
        if (ev < 0) return -1;
        int out = 0;
        if (ev & Tty::Tick) out |= Tick;
        if (ev & Tty::Key) {
            unsigned char byte;
            if (!tty_.key(byte) || !tty_.post()) return -1;      // the next read is out before the frame handles this one
            Command c = decode_(&state_, byte);
            if (c == RedrawCommand) out |= Redraw;
            else if (c >= 0) { cmd_ = c; have_ = true; out |= Commands; }
        }
        if (out) return out;                                    // nothing yet: a half-received sequence, wait again
    }
}
```

The frame never sees any of this. That is the point of the split: the QIO, the flags, the AST and the cancel are the event source's business, written once
and tested once (`tests/cxx/c3_input.cpp`, host and simulated PDP-11); every application that runs on it gets the clean-up on every exit path (the terminal is
detached, the pending read cancelled and waited for, in destructors) without writing it. A new device (a socket, a window, a script) is another
`EventSource`: `wait`, `command`, `arm`, `stop`. Stackpp's X11 window is `XwInput`, built the same way over the X server connection.

### 6. Structured exception handling

For hardware traps (odd address, reserved instruction, IOT, BPT, EMT, TRAP, memory protection) and software raises. Link
`RSXEH.OLB` and the start-up code that registers the SST vector table with SVTK.

```cpp
#include <rsx/seh.h>

static int filter(RsxExc *e) { return e->kind == RSX_X_ADDR ? RSX_EXECUTE_HANDLER : RSX_CONTINUE_SEARCH; }

RsxFrame f;
RSX_TRY(f, filter)
    risky();
    RSX_LEAVE(f);                     // leaving the protected block by return, goto or break needs this first
RSX_EXCEPT(f)
    // the stack has been unwound to here; rsx_ex() describes the exception
RSX_END
```

A filter answers `RSX_CONTINUE_SEARCH`, `RSX_EXECUTE_HANDLER` or `RSX_CONTINUE_EXECUTION` (resume after changing the saved
registers or PC). A cleanup is a frame made by `rsx_pc` and ended by `rsx_fn`. With no handler anywhere the task stops with
`rsx_fatal(RSX_FATAL_NOHANDLER)`. Allow at least 1024 words of stack if a handler calls library routines such as `printf`.

### 7. Memory

`operator new`/`delete` stand on one heap backend chosen at link time: `bqt` (default: BQTLIB `ALLOC`/`FREE`, no static heap, the task
extends itself on first use), `decc` (DEC C `malloc`), `static` (an arena in D space, `RSX_HEAP_WORDS`) or `vmm` (placeholder).
Choose with `"gcc": {"heap": "..."}` in the build model; the "Allocator: heap backends" section of [RSXTL-design](RSXTL-design.md) gives each backend's link line and limits
(`bqt` refuses requests above 32766 bytes; DEC's heap is unusable after its first refusal). With any backend: `rsx::nothrow`
allocation returns null, plain `new` does not return: it stops the task through `rsx::fail`, or in an exception build (`newthrow.cpp`) throws `rsx::BadAlloc`; `delete` of null does nothing. A heap can be named at the call, whatever the default is: `new (rsx::bqt) T`, `new (rsx::static_heap) T`, returned with `rsx::destroy(rsx::bqt, p)` (a block must go back to the heap it came from). Never call `MEMINI`
yourself in a `bqt` task. Do not allocate in an AST routine.

### 8. C++ exceptions (the default)

The compiler is the SJLJ one and a C++ task is built with exceptions, so `throw` and `catch` work on the same frame chain as
SEH: destructors run on a throw, on a hardware fault caught by SEH and on a software raise. Supported: single and
non-virtual multiple inheritance, catch by value, reference and pointer, `catch (...)`, rethrow, nested exceptions, up to four
exceptions in flight. Not supported: RTTI-based features and virtual inheritance in thrown types. An exception that reaches
the outermost frame stops the task (fatal 6), as does throwing with no active exception (7) and a throw from `terminate` (8).
Never throw from an AST routine.

In a build model every C++ target gets all of it without an option: its sources are compiled `-fexceptions -fno-rtti`, plain `new`
throws `rsx::BadAlloc`, and the link line gains `NEWTHROW.OBJ,CXXEH.OBJ,UNWIND.OBJ,XFRAME.OBJ,XLSDA.OBJ,RSXEH.OLB/LB` ahead of `GCC.OLB/LB`
(overlay targets: the ODL names those objects and `RSXEH/LB` itself, as `tests/gcc/ovl/ovx.odl` does, and keeps them in the root).
`"gcc": {"exceptions": false}` on a target builds it `-fno-exceptions`, without the exception runtime and with the allocation failure ending the task as before; use it for a task that has to be as small as possible or that has no use for `throw`.

**Exceptions and overlays.** Unwinding follows the live call chain, and the live chain of an overlaid task is always one branch of the overlay tree
up to the root (sibling segments occupy the same addresses and cannot call each other). So a throw may leave an overlay segment and be caught in a
segment above it or in the root, and that is all it can do: it cannot reach into a sibling branch. The same holds for `longjmp` and for any saved
context (a `jmp_buf`, an SEH frame) kept after its frame has returned: do not use one once a different segment of the same level has loaded, because
the code it names is no longer there. Keep `try`/`catch` for work that finishes inside one branch, and catch before returning to a point where
a sibling segment may load.

### 8a. Application services: a frame and its handlers

An application is a *frame* (what it does with what happens to it) and an *event source* (the device that tells it). You write the frame; the library
runs it.

```cpp
#include <rsx/app.h>
#include <rsx/tty_events.h>

class Game : public rsx::FrameImpl<Game> {          // the WTL shape: the frame derives from FrameImpl of itself
public:
    bool onStart(rsx::Clock &clock) { return draw() && clock.after(500); }                 // first picture, first tick
    rsx::Outcome onCommand(rsx::Command c, rsx::Clock &clock) { return apply(c) ? rsx::Changed : rsx::Unchanged; }
    rsx::Outcome onTick(rsx::Clock &clock) { return clock.after(500) ? rsx::Changed : rsx::Failed; }
    bool onPaint() { return draw(); }                                                        // once after a batch that changed something
    // onClose (quit), onRedraw (paint again) have defaults; name them only to change them
};

rsx::TtyEvents source(decodeKey);        // the terminal; decodeKey turns bytes into command ids (0 and up)
source.open();
Game game;
rsx::Status st = rsx::run(source, game); // success when a handler said Quit; Lib 54, 55, 56 (wait, handler, paint failed) otherwise
```

`run` calls the handlers at task level, never in an AST, in one fixed order: **close** first (it ends the run unless `onClose` says otherwise), then every
queued **command** in arrival order, then **redraw**, then **tick**; **paint** happens once after the batch if any handler said `Changed`. A command that
armed or cancelled the clock (a pause, a game over) supersedes a tick that was ready with it: the tick is dropped. Several redraws are one, and a close
is a flag of its own, so a burst of keys cannot hide it. A handler never touches the device: it changes its own state, uses the clock it is given, and says
what happened (`Unchanged`, `Changed`, `Quit`, `Failed`).

Event sources: `rsx::TtyEvents` is a terminal (an escape-sequence decoder you supply turns bytes into commands; half an arrow is not an event); an X11
window or a test script is another `rsx::EventSource` (`wait`, `command`, `arm`, `stop`). The same frame runs on both. Stackpp (section 10) runs its one `StackGame` over both.

#### The command map

When a frame has many commands, name them in a map instead of a `switch`, as ATL/WTL do with `BEGIN_MSG_MAP`. The map is one function compiled into the frame:
no table, no registration, no storage.

```cpp
class Game : public rsx::FrameImpl<Game> {
public:
    rsx::Outcome onQuit(rsx::Clock &)                { return rsx::Quit; }
    rsx::Outcome onPause(rsx::Command, rsx::Clock &c) { return c.cancel() ? rsx::Changed : rsx::Failed; }
    rsx::Outcome onMove(rsx::Command id, rsx::Clock &) { move(id); return rsx::Changed; }
    rsx::Outcome onOther(rsx::Command, rsx::Clock &)   { return rsx::Unchanged; }

    RSX_BEGIN_COMMAND_MAP()
        RSX_COMMAND_HANDLER(QUIT, onQuit)                           // Outcome fn(Clock &)
        RSX_COMMAND_HANDLER_ID(PAUSE, onPause)                      // Outcome fn(Command, Clock &)
        RSX_COMMAND_RANGE_HANDLER(LEFT, RIGHT, onMove)              // the same, for a range of ids
        RSX_COMMAND_DEFAULT(onOther)                                // every other command
    RSX_END_COMMAND_MAP()
};
```

The first entry that matches handles the command; without a `RSX_COMMAND_DEFAULT` an unmatched command leaves the outcome `Unchanged`. A frame that writes its
own `onCommand` does not need a map. Handlers a frame does not write are the inline defaults of `FrameImpl`, so they cost nothing in the task image.
The device is the one virtual interface (`EventSource`): a task chooses its terminal, ReGIS or X11 when it runs, and everything above it is compiled
for the one frame.

### 9. Building and linking

| Library | Contents | Link position |
|---|---|---|
| `GCC.OLB` | freestanding C runtime, `cxxrt`, `exec_rsx`, `rsxast` (directive wrappers, AST entries), `ast` (registry), `rsxia`, `Tty`, `Timer`, `commandLine` | after your objects |
| `RSXEH.OLB` | frame chain, SEH | after your objects |
| `SYSLIB.OLB` | executive directive adapters | last |

```
MYTASK.TSK,MYTASK.MAP=START.OBJ,MYTASK.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
UNITS=12
STACK=256
//
```

### 10. Worked example: Stackpp

Stackpp is the sample for RSXTL: a Tetris-like game ("Stacklight") in C++ that runs on any ANSI terminal, on a ReGIS terminal, or in an X11 window, from
one task (`STACKPP /VT`, `/REGIS`, `/X11`). Compiled with `-DSTACKPP_NO_X11` it is the terminal-only task `STACKVT`, without the X11 code or libraries.
It is about 1 600 lines in 21 files, and it is the best place to see how an application is written against the services. Its sources are in the
powertoys repository, `src/stackpp`; the model `rsx11m.build.json` builds the `stackpp` and `stackvt` targets.

#### 10.1 Shape of the program

```
main()                      stackpp.cpp: parse the command line, make a Session, play
  rsx::commandLine()        the MCR command line ("STACKPP /REGIS") through GMCR$
  Session (abstract)        owns one run's device, event source and display; given back in its destructor
    termsession.cpp         /VT, /REGIS: rsx::TtyEvents + rsx::Terminal::probe() + Vt100Display or RegisDisplay
    x11session.cpp          /X11: XwInput (an rsx::EventSource over the X connection) + X11Display
  rsx::EventSource          commands, tick, redraw, close: the one virtual interface (the device is chosen when the task runs)
  Display (abstract)        what the game draws; Sink (abstract) is where bytes go: the terminal, or a buffer in the host tests
  StackGame                 rsx::FrameImpl<StackGame>: the game, as handlers; Scene paints the difference
  rsx::run(source, game)    the one loop, compiled for StackGame: direct calls, no vtable, nothing stored
```

The game rules (`game.c`), the key decoder (`keys.c`) and the ReGIS writer are plain C files shared with the C version of the game. Everything that touches
the system is behind `EventSource`, `Sink` and `Display`, so the same game runs on the host in the unit tests (a `Sink` that records bytes, an `EventSource`
that replays events) and on the target.

#### 10.2 Use cases and the library facilities behind them

| Use case in the sample | Library facility | Score-card row |
|---|---|---|
| Read the command line switches (`/VT`, `/REGIS`, `/X11`) | `commandLine()` | Task information (partial) |
| React to a key, the clock, a redraw, a close, in one fixed order | `FrameImpl`, the command map, `run` (section 8a) | Application services |
| Turn bytes into commands without an event for half an arrow | `TtyEvents` with the game's decoder | Application services |
| Take over the terminal and put it back on every exit path | inside `TtyEvents` (`AttachedDevice`, `TerminalModeGuard`, section 5.6) | I/O and devices |
| Ask what terminal this is, and whether ReGIS is on | `Terminal::probe` (`SF.GMC` characteristics) | I/O and devices |
| Game clock that is stopped and re-armed on pause, restart and game over | `Clock::after`/`cancel` handed to the handlers | Timing |
| Back ends chosen when the task runs | `Session`, `Display`, `EventSource`: classes with a key function in their own `.cpp` (the object format has no COMDAT) | Language-level facilities |
| Free the session on every path | `UniquePtr` | Value types |
| A refused write or a failed timer ends the game cleanly | a handler says `Failed`; `run` returns `Status` (Lib 54, 55, 56) | Value types |

#### 10.3 The frame

The game is one class and a command map. There are no registrations and no stored handlers: the one handler it does not write (`onClose`: a close quits) is
the inline default of `FrameImpl`, so it costs nothing in the task image.

```cpp
class StackGame : public rsx::FrameImpl<StackGame> {
public:
    explicit StackGame(Display &display) : scene_(display) {}

    bool onStart(rsx::Clock &clock) { return scene_.draw(theGame) && clock.after(gmper(&theGame)); }     // first picture, first tick
    rsx::Outcome onRedraw() { scene_.invalidate(); return rsx::Changed; }                                // CTRL-L: draw everything again
    rsx::Outcome onTick(rsx::Clock &clock);                                                              // one gravity step, re-arm the clock
    bool onPaint() { return scene_.draw(theGame); }                                                      // once after a batch that changed something

    rsx::Outcome onQuit(rsx::Clock &) { return rsx::Quit; }
    rsx::Outcome onPauseOrRestart(rsx::Command id, rsx::Clock &clock);                                   // stop the clock, change the game, restart it
    rsx::Outcome onMove(rsx::Command id, rsx::Clock &clock);                                             // every other command

    RSX_BEGIN_COMMAND_MAP()
        RSX_COMMAND_HANDLER(ACT_QUIT, onQuit)
        RSX_COMMAND_HANDLER_ID(ACT_PAUSE, onPauseOrRestart)
        RSX_COMMAND_HANDLER_ID(ACT_RESTART, onPauseOrRestart)
        RSX_COMMAND_DEFAULT(onMove)
    RSX_END_COMMAND_MAP()
private:
    Scene scene_;
};

rsx::Status playGame(rsx::EventSource &source, Display &display, unsigned long seed)
{
    gmstrt(&theGame, seed);
    StackGame game(display);
    return rsx::run(source, game);
}
```

`main` makes the session, calls `playGame`, and prints one line if the `Status` is not ok. Because `run` calls `onTick` and `onCommand` in one fixed order and drops a
tick that a command superseded (a pause, a game over), the game has no ordering code of its own. The same `StackGame` is compiled once and runs on the terminal
and in the X11 window: only the `EventSource` and the `Display` differ.

Size, as a guide to what the template form costs on the PDP-11: the frame and its dispatch are about 680 bytes of code; the same game written as a class with virtual
handlers was about 730, and with handlers stored as lambdas about 1 700. The library keeps the template form for that reason.

#### 10.4 Checking it

- **Host**: `tests/test_stackpp.py` builds the game rules, `Scene`, the display classes, the key decoder and a recording `Sink` with the host compiler and drives the
  frame with a scripted `EventSource`; `tests/test_rsxtl_app.py` tests `run`, the ordering rules and the command map on their own.
- **Real system**: the powertoys drivers `stackpp_rsxterm` (VT and ReGIS through a real terminal emulator, 25 checks, run for both STACKPP and STACKVT) and `stackx_x11`
  (the X11 window, 9 checks) start the task on the target and look at what it draws and how it reacts to keys.

### 11. Testing your code

Library code is tested three ways, and yours can be too:

1. **On the host** against a fake executive (`tests/cxx/fake_exec.cpp`) that can reject calls, complete early, fail a cancel and
   deliver ASTs in a controlled order.
2. **On a simulated PDP-11** with the real wrappers and a small emulated executive; see the host testing cookbook.
3. **On a real system** with a small probe task that prints one line per check; the probes in `tests/gcc/c0` are examples.

#### 11.1 Testing on a physical terminal

The terminal classes (`Tty`, `TerminalInput`, `Terminal::probe`) have been run on a pseudo-terminal (the telnet session, RSXTERM). A
hardware terminal differs in ways a pseudo-terminal hides: line speed and flow control, the terminal's own answers to the probe, the
cursor-key mode, and what it does with an unfinished escape sequence. This is the procedure; STACKPP is the test program.

**You need**: an ANSI terminal (VT100, VT220 or compatible) on a serial line of the system (a DZ, DH or DL line, or a terminal server
port that appears as a `TTn:`), and, for the ReGIS part, a ReGIS terminal (VT125, VT240, VT330, VT340, or a VT525 in ReGIS mode).
Note the model, its firmware, its set-up (speed, bits, parity, XON/XOFF, answerback) and the line.

**Steps**

1. Log in on the terminal. Check the line: `SET /SPEED` (see `HELP SET`) and the terminal characteristics with `SET /TERM=` or the
   MCR `DEV`/`TTY` displays of your system; the line should be at the speed the terminal is set to, with hardware or XON/XOFF flow
   control as the terminal needs.
2. Put `STACKPP.TSK` where the task can run it (for example `SY:[GCCT]`; copy it with `PIP /CO` so that it is contiguous) and run it:
   `RUN [GCCT]STACKPP`. It asks the terminal what it is. With no switch (or `/VT`) it takes the ANSI profile and refuses a terminal that
   is not ANSI; `/REGIS` takes the ReGIS profile and refuses a terminal that cannot do ReGIS.
3. Check, and write down pass or fail with the terminal model:

   | # | Check | Expected |
   |---|---|---|
   | 1 | The probe | STACKPP starts with no message and no stray characters on the screen (the terminal's answer to the probe is read and not echoed) |
   | 2 | The first screen | The board, the score panel and the next-piece box are drawn completely, nothing overlaps |
   | 3 | Gravity | The piece falls by itself, at an even pace, with no flicker beyond a redraw of the changed cells |
   | 4 | Cursor keys | Left, Right, Up (turn) and Down move the piece. Try with the terminal's cursor keys in normal and in application mode (set-up), both must work |
   | 5 | Other keys | Space drops, P pauses and the picture stops, R resets, Ctrl-L redraws the whole screen, Q (either case) quits |
   | 6 | Speed | At 9600 baud and at the terminal's top speed the display keeps up; no lost keys while it redraws |
   | 7 | Quit | Q returns to the prompt; the cursor is visible, echo works, the character set and the scrolling region are back, the screen is clean enough to read the prompt |
   | 8 | Abort | Run it again and abort it from another terminal (`ABO STACKPP` or a Ctrl-C if the task has it enabled); report what is left of the terminal state (raw mode, hidden cursor, line-drawing set) |
   | 9 | Refusals | `RUN [GCCT]STACKPP /REGIS` on the plain VT100 is refused with the message that names the terminals it needs; an unknown switch is refused; a terminal that is not ANSI is refused |
   | 10 | ReGIS | On a ReGIS terminal, `/REGIS` draws the board with ReGIS (filled blocks, colours as the terminal has them) and Q leaves the terminal out of ReGIS mode |

4. Record the result as a table (model, firmware, line, speed, flow control, checks 1-10), and a photograph of checks 2 and 7 if
   something is wrong. A failure is filed against the class that owns it: the probe and the key decoding (`Terminal`, `TerminalInput`), the
   output path (`TtySink`, `Tty`), or the game.

For a quick pass without the game: `gcct.stackpp_vt100`, `gcct.stackpp_unsupported`, `gcct.stackpp_regis_refused` and
`gcct.stackpp_bad_switch` run on the terminal of the test session; run them from the physical terminal by logging in there and starting
the same commands.

### 12. Known limits of this release

- `Tty` and `Timer` (the older terminal and timer classes) are facades over `TerminalInput` and `MarkTimer` with their old
  interfaces; on The target the `gcct.stackpp_*` tests pass with them, and STACKPP runs in an RSXTERM window (2026-12-28). A run on a physical terminal is still to do (section 11.1 says how).
- Application services (section 8a): the frame is a template (`FrameImpl`), with no virtual-function or stored-handler form; the device is the one virtual interface, `EventSource`. One clock per run (one pending tick). Event sources exist for the terminal (`TtyEvents`) and, in Stackpp, an X11 window (`XwInput`); a socket or a script source is written the way section 5.6 shows.
- The reactor waits on one 16-flag group.
- One QIO or mark per key; one registry for the task.
- No FCS wrapper, intertask directives or memory-management directives (section 2). Network: the resolver needs `LB:[1,1]IPLIB/LB` linked behind GCC.OLB; `DataNotice` is persistent (it cannot be cancelled except by closing the endpoint); `UdpRequest`, `Resolver` and `DataNotice` have The target probes (`c4_udpprb2`, `c4_resprb1`, `c4_rasprb1/2`).
- No priority, no preemption among callbacks: callbacks run in task context, one at a time.

## Choosing the heap behind `new` and `delete`

Plain `operator new` and `operator delete` (`tools/rsxlib/cxx/cxxrt.cpp`) call two routines and nothing else (`rsx/heap.h`), the **default heap**:

```cpp
void *rsx_ha(size_t n);   // a block of at least n bytes (n >= 2), word aligned, or 0
void rsx_hf(void *p);     // give it back (p is never 0)
```

and every backend has entry points of its own (`bqtalloc`/`bqtfree`, `deccalloc`/`deccfree`, `statalloc`/`statfree`, `vmmalloc`/`vmmfree`; the names differ in their first six characters because RSX-11M object names are six characters). The default is a one-line **binding object** (`heapuse.cpp`) that points `rsx_ha`/`rsx_hf` at one backend. A program can also name a backend at the call, whatever the default is: see "Naming the heap at the call". What a program sees is the same for every backend and is decided in `cxxrt.cpp`: plain `new` that cannot be satisfied does not return (see "When memory is gone"), `new (rsx::nothrow)` returns 0, `delete` of a null pointer does nothing and reaches no backend, `new` of nothing is still a distinct object.

| backend | memory comes from | static D space | needs | state |
|---|---|---|---|---|
| **`bqt`** (default) | BQTLIB `ALLOC`/`FREE`, over SYSLIB `$RQCB`/`$EXTSK` | none | `LB:[1,1]BQTLIB`, `VMDM.OLB` | tested on The target |
| `decc` | DEC C `malloc`/`free` (CEISRSX) | none | `CEISRSX` modules `VEXTA`, `C$MLLD`, `C$INIT` | tested on The target; DEC's heap dies after the first refusal |
| `static` | an array in the task's D space | `RSX_HEAP_WORDS` words (default 4096 = 8 KB) | nothing | tested on The target and in simh |
| `vmm` | VMM `VALLOC`/`VFREE` (paged tier) | none | | **placeholder, not built** |

All four implementations (`heapbqt.cpp`, `heapdecc.cpp`, `heapstat.cpp`, `heapvmm.cpp`) are modules of `GCC.OLB`: a module is only taken when something refers to it, so the ones a task does not use cost nothing (the static arena is in the task only if `statalloc` is pulled in). **At most one of `bqt` and `decc` per task**: both grow the task region from the end of the image, so their blocks would overlap; `mkcross` refuses the combination. `static` can be used with either.

Select the default per target in the build model; `bqt` is what a C++ target gets when nothing is said. `heaps` lists the others the program names at the call, so that their libraries are linked:

```jsonc
{ "name": "mytool", "sources": ["main.cpp"], "gcc": { "heap": "decc" } }                          // default heap: "bqt" | "decc" | "static" | "vmm"
{ "name": "mytool", "sources": ["main.cpp"], "gcc": { "heap": "bqt", "heaps": ["static"] } }     // plus new (rsx::static_heap) T
```

`mkcross.py` then names the right objects and libraries in the generated TKB command file and builds the binding object (`HEAPDECC.OBJ`, `HEAPSTAT.OBJ`, `HEAPVMM.OBJ`, from `heapuse.cpp` with `-DRSX_HEAP_DECC` / `_STATIC` / `_VMM`; none for `bqt`, whose binding module `heapuse` is in `GCC.OLB`). The rest of this page is what that generates, for tasks that are linked by hand (`tests/gcc/build.sh` does the same for the test tasks).

How the default is chosen at link time: the binding module for `bqt` is in `GCC.OLB`, so a task that links nothing else gets it. Any other default is a binding **object listed before `GCC.OLB`**: it defines `rsx_ha`/`rsx_hf`, so the library one is never taken.

### Naming the heap at the call

`rsx/new.h` has one tag per backend, and the forms C++ already knows:

```cpp
#include <rsx/new.h>
Obj *a = new (rsx::bqt) Obj(1);                     // BQTLIB's heap, whatever the default is
Obj *b = new (rsx::static_heap) Obj(2);             // the static arena
Obj *c = new (rsx::static_heap, rsx::nothrow) Obj;  // 0 when the arena is full
int *v = new (rsx::bqt) int[100];
rsx::destroy(rsx::bqt, a);                          // a->~Obj(), then the block goes back to the bqt heap
rsx::destroy(rsx::static_heap, b);
operator delete[](v, rsx::bqt);                     // raw storage, or after running the destructors yourself
```

Tags: `rsx::bqt`, `rsx::decc`, `rsx::static_heap` (`static` is a keyword), `rsx::vmm` (not built). Plain forms report a lack of memory like plain `new` does (below); with `rsx::nothrow` they return 0. **A block must go back to the heap it came from.** `delete a` sends it to the default heap, so use `rsx::destroy` (or the two-argument `operator delete`) for tagged blocks. When a constructor throws, the compiler calls the matching tagged `operator delete` itself. A class can also define its own `operator new`/`operator delete` that call one of these.

The code of each tag is its own module of `GCC.OLB` (`tagbqt`, `tagdecc`, `tagstat`, `tagvmm`), so naming a heap links only that backend; list it in `"heaps"` so its libraries come along.

### When memory is gone

Plain `new` (and the tagged plain forms) call `rsx::out_of_memory()`, which does not return. Which one is linked is a build choice, one tiny module:

- **`newfail.cpp`** (`"exceptions": false`, in `GCC.OLB`): the task ends through `rsx::fail("out of memory")`.
- **`newthrow.cpp`** (the default for a C++ task): throws `rsx::BadAlloc` (`rsx/new.h`; `what()` is `"out of memory"`), as standard C++ throws `std::bad_alloc`. Compile it with the exception compiler (`-fexceptions -fno-rtti`, the SJLJ model of `doc/RSXTL-design.md`) and link the object **before `GCC.OLB`**, with the exception runtime of `tools/rsxlib/eh` (`cxxeh.cpp`, `unwind.c`, `frame.c`, `lsda.c`, `RSXEH.OLB`):

```
START.OBJ,MAIN.OBJ,NEWTHROW.OBJ,CXXEH.OBJ,UNWIND.OBJ,XFRAME.OBJ,XLSDA.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
```

If the constructor of the new object throws, the block is returned (to the default heap, or to the tagged one for a tagged `new`) and the members built so far are destroyed. `new (rsx::nothrow)` still returns 0 and never throws. The allocation functions themselves are built without exceptions; only `out_of_memory()` throws. `mkcross` wires all of this for every C++ target; the test task is `NEWPRB` (`tests/gcc/c0/newprb.cpp`, `tests/gcc/build.sh`).

### bqt (default)

BQTLIB's dynamic memory: `MEMINI`, `ALLOC`, `FREE`, `MEMUSE`, a thin layer over SYSLIB/VMLIB `$INIDM`, `$RQCB`, `$RLCB`, `$EXTSK`. Source `heapbqt.cpp`, glue `dm/rsxbq.mac` (`RSX.BI`, `RSX.BA`, `RSX.BF`, `RSX.BU`).

```
START.OBJ,MAIN.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
```

- `VMDM.OLB` holds `INIDM` and `EXTSK`, extracted from the target's `VMLIB.OLB` (`lbr.py extract -o dir vmlib.olb INIDM EXTSK`, then `lbr.py create-olb VMDM.OLB INIDM.OBJ EXTSK.OBJ`; `mkcross` and `tests/gcc/build.sh` do it): `link11` does not resolve `$INIDM`/`$EXTSK` through `LB:[1,1]VMLIB/LB`. It goes **after** BQTLIB.
- No static heap. The heap is the task's free memory plus what `$EXTSK` still grants. `EXTTSK=n` (words) at task-build time sets the free memory the task starts with (`$INIDM` reads it from the task's size); with none an image has about 16 bytes, and the first allocation extends the task. `ALLOC` extends in steps of **512 bytes** (`$EXTSK` with 0o1000) and retries until the request fits or `$EXTSK` refuses, so a big block costs one `EXTK$` directive per 512 bytes: give a task that allocates big blocks an `EXTTSK` of about what it needs. In all about 56 KB can be added in a flat task, 60 KB split I/D, as far as the partition allows; the task size a debugger or CDA shows changes.
- `MEMINI` runs once, inside the backend, before the first block: **a C++ task must not call `MEMINI` itself.** The heap is shared with any other BQTLIB code in the task (RMS's `GSA`, the ssh routines), which is why this is the default.
- `unsigned rsx_bu(void)` returns the bytes in use (exact; 0 after everything is freed).
- Largest request: **32766 bytes.** This is the one limit the backend enforces itself, because the allocator underneath does not report it. Disassembled with ORCAM: `ALLOC` passes `R1 = n + 2` (its size word) to SYSLIB's `$RQCB` unchecked, and `$RQCB` takes the *sign* of `R1` as its first-fit flag, so `n + 2` above 32768 comes back as a block of `65536 - (n + 2)` bytes (`ALLOC(50000)` gave 15536, `ALLOC(65535)` gave 4), with no error. 32766 (a block of 32768) is the last size that works; larger requests return 0. Every other limit (the free memory, `$EXTSK` refusing) is reported by the allocators and passed on as 0.
- Recovers completely after running out of memory.
- Exceptions (throwing `new`): the default; the target is compiled `-fexceptions -fno-rtti` and links `NEWTHROW.OBJ`, the exception runtime objects and `RSXEH.OLB` ahead of `GCC.OLB` (mkcross builds them). `"gcc": {"exceptions": false}` opts out.
- Not yet wired: ODL/overlay targets need `gcc/lb-lb:[1,1]bqtlib/lb-vmdm/lb-lb:[1,1]syslib/lb` in the library factor (done for `OVL1` and `STACKPP` in the tests).
- Cost (`tools/mapsize.py`, probe `HPRBB`): D 574 bytes in all, of which GCC.OLB 142; instruction space grows by `INIDM` + `EXTSK` (about 460) and BQTLIB's `MEMORY` (730).

### decc

DEC C's `malloc`/`free` (`C$MLLC`, `C$FREE` of `CEISRSX.OLB`) through the existing adapters `G$MAL`/`G$FRE` of `GCC.OLB`. Source `heapdecc.cpp`. This is the heap DEC C tasks (`gcc.dec`, `DECMAIN`) always had; the backend lets a GCC task started by `START.OBJ` use it too (`bqt` is the better choice unless the task also runs DEC C code that allocates).

```
START.OBJ,MAIN.OBJ,HEAPDECC.OBJ,GCC.OLB/LB,LB:[1,1]CEISRSX.OLB/LB:VEXTA:C$MLLD:C$INIT,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
```

- Why those modules: DEC's heap state is not found by name. `C$MLLC` reads the word at address `000056` (the end of the image), goes 30 bytes below it and follows the pointer stored there to the `$$C` language context, whose field `0o62` points at the malloc descriptor (`$$CMLL`, module `C$MLLD`). The pointers are a table in module `VEXTA`, placed last in the image. `C$INIT` runs the init vectors, among them `C$MLLI`, malloc's initialiser. Under DEC's start-up `C$MAIN` calls `C$INIT`; the backend calls it once, before the first `malloc`. Details and ORCAM listings are in `doc/RSXTL-design.md`.
- The heap grows with `C$EXTK` (an `EXTK$` directive): from the end of the image to the task top.
- **After the first refused request DEC's heap cannot be used any more** (even `malloc(100)` returns 0 after everything was freed). A task that must survive running out of memory uses `bqt`.
- No usage statistics. 4-byte block header (100 bytes cost 104). Requests above what the task can grow to return 0.
- Cost (probe `HPRBD`): D 698 bytes in all; the CEISRSX modules add about 2.1 KB of instruction space.

### static

An array in the task's data space: first fit, address-ordered free list that joins neighbours, word aligned blocks, a `delete` of a pointer that is not from the arena or is already free stops the task (`rsx::fail`). Source `heapstat.cpp`. For a task that must not grow at run time or that links neither BQTLIB nor CEISRSX.

```
START.OBJ,MAIN.OBJ,HEAPSTAT.OBJ,GCC.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
```

- Size: `RSX_HEAP_WORDS` (default 4096 words = 8 KB, at most 32767). `"heap": "static"` builds the default size. For another size, compile the module yourself: add `<rsxlib>/cxx/heapstat.cpp` to the target's own sources with `"gcc": {"cflags": ["-DRSX_HEAP_WORDS=512"]}` and leave `heap` unset (a heap object among the task's own objects is linked before `GCC.OLB`, so it wins over `heapbqt`; BQTLIB is then never pulled). Do not combine it with `"heap": "static"`: that would define `rsx_ha` twice.
- The arena is in the task's D space whether or not the task allocates: HPRBS shows 8620 bytes of D against 432 for the same probe on `bqt`.
- Largest request: the arena. Recovers completely after running out of memory.

### vmm (placeholder)

Planned: the VMM tier of SMBACP and RSXTERM (`VALLOC`/`VFREE`, `src/smb/doc/vmm.md`, `rsxvmm.mac`, `vmem.mac`): large blocks of virtual memory whose contents are addressable **only while locked**. That suits big buffers rather than objects, so a real backend will probably keep small objects on another heap and send only large requests here. Not built: `heapvmm.cpp` references an undefined symbol (`rsx_vmm_heap_is_not_built`), so a target with `"heap": "vmm"` fails at link time with `RSX.VM` undefined, on purpose.

```
START.OBJ,MAIN.OBJ,HEAPVMM.OBJ,GCC.OLB/LB,...        (TODO: libraries, lock/unlock interface, small-object policy)
```

### Tests

- Tags and throwing `new`: `tests/cxx/c1_tags.cpp` (all three runnable backends in one program: each tag reaches its own heap, `destroy` returns the block to the right one), `tests/seh/s2b_new.cpp` (plain and tagged `new` throw `BadAlloc`; a throwing constructor returns the block and destroys its members; needs the SJLJ compiler), The target probes `c4_tagprb` (bqt and the arena side by side, told apart by `MEMUSE`) and `c4_newprb` (the heap run dry: the throw is how the program learns of it, and it recovers).

- Host and simh, per backend: `tests/cxx/c1_alloc.cpp` (wrapper and `bqt` against `tests/cxx/fake_bqt.cpp`), `c1_alloc_static.cpp` (`static` on a 512-byte arena), `c1_alloc_decc.cpp` (`decc` against `fake_decc.cpp`, checking `C$INIT` runs once and before the first `malloc`); `tests/test_mkcross_gcc.py` (what `mkcross` links for each backend, and that an unknown one is refused).
- The target, model `tests/gcc/rsx11m.build.json`: `c4_hprbb`, `c4_hprbd`, `c4_hprbs` (the same probe `c0/heapprb.cpp` on `bqt`, `decc`, `static`), `c4_dmprb2`/`c4_dmprb2i` (`bqt` with `MEMUSE`, flat and split I/D), `c4_decmal1`/`c4_decmal2` (DEC's `malloc` itself, under DEC's and under the GCC start-up).

## Reference manuals and projects

- [RSXTL-design.md](RSXTL-design.md): design, executive facts and status.
- [gcc-rsx11m.md](gcc-rsx11m.md): `rsxcc`, the SYSLIB adapters and the runtime library.
- RSX-11M-PLUS Executive Reference Manual and I/O Drivers Reference Manual.
- GCC: [gcc-mirror/gcc](https://github.com/gcc-mirror/gcc).
