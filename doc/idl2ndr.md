# idl2ndr: IDL to NDR stub generator for RSX-11M

`tools/idl2ndr.py` reads an MS-RPC / DCE interface definition (IDL) and writes MACRO-11 stubs that
marshal and unmarshal the calls of that interface in the NDR transfer syntax, for a client, a server or
both.  Hosts run it; the output is assembled with MACRO-11 for RSX-11M and linked with the runtime
libraries named in 8.  The generator is deterministic: the same IDL and ACF give the same files (apart
from the time stamp line), whatever the order of the operations in the input.

<!-- toc -->

- [1. Purpose and scope](#1-purpose-and-scope)
  - [Standards](#standards)
- [2. Usage](#2-usage)
  - [Supported IDL](#supported-idl)
  - [Shapes](#shapes)
- [3. The attribute configuration file (ACF)](#3-the-attribute-configuration-file-acf)
- [4. Roles and the native ABI](#4-roles-and-the-native-abi)
  - [Roles](#roles)
  - [Native ABI](#native-abi)
  - [Pointers](#pointers)
  - [In, out and return](#in-out-and-return)
- [5. Generated files](#5-generated-files)
- [6. Names](#6-names)
- [7. Server metadata and dispatch](#7-server-metadata-and-dispatch)
- [8. Runtime contract](#8-runtime-contract)
- [9. Tests](#9-tests)
- [10. Limitations and open points](#10-limitations-and-open-points)

<!-- /toc -->

## 1. Purpose and scope

An interface is described once, in the IDL that its owner publishes (here a subset of MS-SRVS), plus a
small companion file, the ACF (3), for the decisions that are local to this implementation and never
travel on the wire.  From these the generator produces, for every operation, four stub routines and the
tables and symbols that connect them to application code.

What the generator does not do: it does not carry a general NDR engine.  The shapes of IDL it
understands are listed in 2; anything else is refused with the operation name and the reason, never a
traceback and never wrong code.  The MS-SRVS test interface in `tests/rpc/srvsvc.idl` is the reference
input: the generator is tested against it (9).

### Standards

The input and the wire format are not ours; the following define them.

| Subject | Specification |
|---|---|
| IDL language (attributes, types, pointers, unions, `size_is`, `string`, `switch_is`) | [DCE 1.1: Remote Procedure Call, C706, chapter 4: Interface Definition Language](https://pubs.opengroup.org/onlinepubs/9629399/chap4.htm) |
| NDR transfer syntax (alignment, conformant and varying arrays, strings, unique and reference pointers, unions, referent ids, deferred data) | [DCE 1.1 RPC, C706, chapter 14: Transfer Syntax NDR](https://pubs.opengroup.org/onlinepubs/9629399/chap14.htm) |
| Connection-oriented PDUs (bind, bind_ack, request, response, fault) and the Microsoft extensions of NDR | [MS-RPCE: Remote Procedure Call Protocol Extensions](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rpce/290c38b1-92fe-4229-91e6-4fc376610c15) |
| The test interface (Appendix A is the IDL, unmodified in `tests/rpc/srvsvc.idl` apart from the subset) | [MS-SRVS: Server Service Remote Protocol](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-srvs/accf23b0-0f57-441c-9185-43041f1b0ee9) |
| MIDL, the Microsoft IDL compiler (attribute vocabulary, `ms_union`, `[string]`, ...) | [MIDL start page](https://learn.microsoft.com/en-us/windows/win32/midl/midl-start-page) |
| The attribute configuration file, which the ACF of 3 follows | [The ACF Header](https://learn.microsoft.com/windows/win32/rpc/the-acf-header), [The ACF Body](https://learn.microsoft.com/windows/win32/rpc/the-acf-body) |
| How Microsoft's own stubs drive NDR | [RPC NDR engine](https://learn.microsoft.com/en-us/windows/win32/rpc/rpc-ndr-engine) |

## 2. Usage

```
idl2ndr.py [-r OP] [-o OUTDIR] [-a ACF] [-v] idl_file
```

| Option | Meaning |
|---|---|
| `idl_file` | the interface definition |
| `-o`, `--output` | output directory, default `generated` (a staging area: audit the files, then promote them into the source tree of the application) |
| `-a`, `--acf` | attribute configuration file; default `<idl_file base>.acf` next to the IDL when it exists |
| `-r`, `--rpc` | generate only the named operation (repeatable); the interface metadata is written either way |
| `-v` | verbose |

```
python3 tools/idl2ndr.py -o generated tests/rpc/srvsvc.idl
```

writes the files of 5 and ends with `2 of 2 operations generated`.  An operation the generator cannot
express is counted, named, and refused with a classified reason (an array that the client would have to
supply, an info arm whose structure holds an unsupported field, ...); when a shape is added the refusal
disappears.

### Supported IDL

- Interface header attributes `uuid`, `version`, `pointer_default(ref|unique|ptr)`, `ms_union`.
- `typedef` of scalar types (`DWORD`, `unsigned long`, `NET_API_STATUS`, `LONG`, `wchar_t`), structures
  (also nested), pointers to structures, and encapsulated or non-encapsulated unions selected by
  `switch_is` / `switch_type` with `case` arms.
- Conformant arrays by `size_is(field)` and strings (`[string] wchar_t *`).
- Parameter attributes `in`, `out`, combinations, `string`, `unique`, `ptr`, `size_is`, `switch_is`.
- The operation number is the position of the operation in the interface (the published IDL carries no
  `[procnum]`), so every operation must be present or declared in its place; a scanner that loses one
  moves all that follow.  Both the operation scanner and the typedef scanner count balanced brackets, so
  a union declared inside a structure and a `switch_is` list inside the parameter list are handled.

### Shapes

Generation is by shape: the generator recognises the arrangement of an operation's parameters and has an
emitter for it.  Two shapes exist.

| Shape | Arrangement | Example |
|---|---|---|
| enum | an `[in,out]` enumeration structure holding a level and a union of containers, each container a count and a conformant array of structures with string pointers | `NetrShareEnum` |
| info | an `[in] Level` and an `[out, switch_is(Level)]` union whose arms are pointers to info structures | `NetrShareGetInfo` |

The union arms that a shape supports are those whose structures hold only DWORDs and strings.  An arm
that does not is left out and listed in the header of the generated files; on the wire a Level with no
arm is `ERR.UT` when decoded and a NULL arm when encoded, and the handler answers it with an error status.

## 3. The attribute configuration file (ACF)

The IDL stays the published text.  What belongs to this implementation goes into the ACF, as in DCE and
MIDL, where the ACF "specifies behavior on the local computer and does not affect the data transmitted
over the network".  The file is parsed with the MIDL grammar:

```
[interface attributes] interface name
{
    [operation attributes] Operation();
    typedef [type attributes] Type;
}
```

C and C++ comments are allowed.  Items are matched by **name**, never by position.  A name that is not
in the IDL, a duplicate, an attribute in the wrong place and **every attribute the generator does not
honour** (`represent_as`, `allocate`, `comm_status`, `ignore`, `include`, ...) is an error with the file
and line: nothing is silently ignored.  An operation or type the ACF does not mention is named by the
allocator of 6.

| Attribute | On | Effect |
|---|---|---|
| `code`, `nocode` | interface, operation | stubs are (not) generated; an operation overrides the interface; default `code` |
| `explicit_handle` | interface | documentation: the RPC context is always the explicit argument in R0 (`auto_handle` and `implicit_handle` are refused) |
| `rsx_stem(NSE)` | operation | pins the stem of all names of the operation (1 to 3 RAD50 characters); checked like any name |
| `rsx_serve` | operation | the application has a handler `<stem>SH`; the operation table lists only the `rsx_serve` operations (none given: every generated one) |
| `rsx_overlay(SEG)` | operation | decoder, handler and encoder live in the overlay segment SEG; the table row points at CALL trampolines (7) |
| `rsx_prefix(SHI1)` | typedef | pins the prefix of the field offset symbols of a structure |

The `rsx_` attributes are the extensions: nothing in MIDL can name a stem, a structure prefix or an overlay
segment.  They are kept in one table in the generator, so a reader who knows MIDL sees at once which
attributes are standard.  `tests/rpc/srvsvc.acf` is the worked example.

## 4. Roles and the native ABI

### Roles

Every operation has four generated routines, one per role, produced from one description of the operation
so that they cannot disagree, and one routine the application supplies.

| Role | Routine | Direction | Entry |
|---|---|---|---|
| SQ | `<stem>SQ` | client request encoder: native parameter block to NDR stub | R0 RPC context, R1 parameter block, R2 buffer, R3 capacity |
| SR | `<stem>SR` | client response decoder: NDR response PDU to native response | R0 RPC context, R1 response PDU, R2 its length, R3 response area |
| SD | `<stem>SD` | server request decoder: NDR stub to native parameter block | R1 stub (even), R2 length, R3 parameter block (cleared), R4 workspace (cleared) |
| SE | `<stem>SE` | server response encoder: native response to NDR PDU | R0 RPC context, R1 response area, R2 PDU buffer, R3 capacity |
| SH | `<stem>SH` | server handler: **written by the application** | R3 parameter block, R4 response area, R1 data area size |

All four generated roles run through the same bounded stream routines (`NSINI`, `NSRLNG`, `NSRSTR`,
`NSWLNG`, `NSWREF`, `NSWSTR`, and descriptor writers for arrays): the limit is checked before every access,
and nothing that arrives from the wire (a count, an offset, a string length) is trusted.  A routine returns
with carry clear on success; carry set means R0 holds an error code of `NDRLIB.INC`:

| Code | Meaning |
|---|---|
| `ERR.OV` | the data ran out (decoders) or the buffer is too small (encoders) |
| `ERR.BD` | inconsistent data: a count, an offset or a discriminant that does not agree |
| `ERR.SL` | a string does not fit the workspace that was provided for it |
| `ERR.UT` | a shape the stubs do not support (a Level without an arm, a client-supplied array) |
| `ERR.AL` | the stream address is odd |
| `ERR.RV`, `ERR.PK`, `ERR.DR`, `ERR.FA`, `ERR.FG`, `ERR.NB` | response header: version, type, data representation, fault, fragmented, not bound |

### Native ABI

The native representation is a hybrid chosen for a 16-bit machine; the wire format is NDR's business and
never adds padding to the native layout.

- An IDL `DWORD` is **4 bytes**, low word first.  Nothing is truncated to a word.
- A pointer is **one word**.  A string travels as UTF-16 on the wire and is an ASCIZ string natively.
- Structures are word aligned; the generator computes their size and the offsets of their fields.
- Request: a **parameter block** with one slot per `[in]` parameter in order (`<stem>00`, `<stem>01`, ...
  and the total `<stem>Z`): a DWORD is stored inline, anything else as a word pointer.  Pointers to
  parameters that the server decodes refer into a **workspace** (`<stem>W..`) that the caller supplies and
  that the decoder clears; there is no allocator.
- Response: a **response area** with fixed fields (the Level, the counts, the returned DWORDs, the status)
  followed by a word pointer to a data area that holds the array of structures and, behind it, their strings.
  The application provides the data area; if it is too small the decoder or the handler reports it.

### Pointers

NDR carries a pointer as a 4-byte referent id and defers the data it refers to.  The pointer kind comes from
`pointer_default` and the parameter attribute.

| Kind | NULL | Notes |
|---|---|---|
| `ref` | not allowed | no referent id on the wire; a top-level pointer parameter without an attribute (`TotalEntries`, a `DWORD *`) |
| `unique` | allowed | referent id 0 is NULL; explicit `[unique]`, and the `pointer_default` of the interface for a nested pointer without an attribute |
| `ptr` | allowed | full pointer; the generator's choice, with a warning, when the interface has no `pointer_default` |

Emitters work from the resolved kind, never from the attribute text.

Referent ids are numbered from a first value kept in the RPC context (a Windows host starts at 0x20000,
another stack at 0x2000C), so a response can be made byte identical to a capture.

### In, out and return

`[in]` takes part in SQ and SD, `[out]` in SE and SR, `[in,out]` in all four, and the return value (the
status) in SE and SR.  The handler reads the parameter block and fills the response area, including the
status.

## 5. Generated files

For an interface `srvsvc` with operations whose stems are `NSE` and `NSG`:

| File | Content |
|---|---|
| `nsec.mac`, `nsgc.mac` | client stubs: `<stem>SQ`, `<stem>SR`, the NDR tables the response decoder walks |
| `nses.mac`, `nsgs.mac` | server stubs: `<stem>SD`, `<stem>SE`, and the read-only descriptors of the encoder |
| `nse.inc`, `nsg.inc` | the native layout of the operation (below) |
| `srvsvc.inc` | the interface include: row layout of the operation table and the largest parameter block, workspace and response area of all served operations, for the dispatcher's stack frame |
| `srvsvcs.mac` | server interface metadata (7) |

The stubs include `NDRLIB.INC`, `RPCLIB.INC` and the macro library of 8.  The file names follow the stem
(`<stem>C.MAC` client, `<stem>S.MAC` server) and obey the RAD50 limits.

`nse.inc` is the single source of the layout for the application:

```
NSE00   =  0.   ; ServerName WORD -> ASCIZ string
NSE01   =  2.   ; InfoStruct LPSHARE_ENUM_STRUCT (can be NULL)
NSE02   =  4.   ; PreferedMaximumLength DWORD
NSE03   =  8.   ; TotalEntries DWORD * (can be NULL)
NSE04   = 10.   ; ResumeHandle DWORD * (can be NULL)
NSEZ    = 12.   ; 5 parameters

NSERLV  =  0.   ; Level (DWORD)               response area
NSEREN  =  4.   ; EntriesRead (DWORD)
NSERTO  =  8.   ; TotalEntries
NSERRE  = 12.   ; ResumeHandle
NSERST  = 16.   ; Return status (DWORD)
NSERDA  = 20.   ; Data area pointer (word)
NSERSZ  = 22.   ; size of the fixed area

SHI1NM  =  0.   ; shi1_netname (wchar_t *)    structure fields
SHI1TY  =  2.   ; shi1_type (DWORD)
SHI1RM  =  6.   ; shi1_remark (wchar_t *)
SHI1SZ  =  8.   ; size of the structure

NSEWSZ  = 86.   ; workspace size (server request)
```

The parameter slots are numbered, because parameter names collide across operations; the structure field
symbols are prefix plus a two-character abbreviation of the field name (`NM` name, `TY` type, `RM` remark,
`FL` flags, ...) and `SZ` is the size.  Duplicate symbols are a generator error.

## 6. Names

Everything the generator names is RAD50: a symbol is at most 6 characters, a file base at most 9 and an
extension 3.  Names are derived from one **stem** per operation, 1 to 3 characters:

- The stem is pinned by `rsx_stem` or allocated.  The allocator tries candidates built from the words of the
  operation name (`NetrShareEnum` gives `NSE`, `NetrShareGetInfo` then `NSG`), widens them in rounds,
  and ends with a numeric tail on a collision, so the result does not depend on the order of the input.
- Each role is a fixed suffix of the stem: `<stem>SD`, `<stem>SE`, `<stem>SH`, `<stem>SQ`, `<stem>SR`;
  the parameter block `<stem>00..` and `<stem>Z`; the response area `<stem>RLV`, `<stem>RST`, `<stem>RDA`,
  `<stem>RSZ`; the workspace `<stem>W..` and `<stem>WSZ`.
- Structure fields use the prefix of the type (`rsx_prefix`, else allocated the same way).
- A symbol or file name that two things would share is an error that names both; the headers of the
  generated files record the natural and the allocated stems.

Pinning matters in practice: adding an operation or a structure to the IDL then never renames anything an
application was written against.

## 7. Server metadata and dispatch

`srvsvcs.mac` is the whole server-side knowledge of the interface, so the runtime library has none:

```
SRVSSU::  .BYTE ...            ; UUID, in the internal order (a runtime routine converts)
SRVSSV::  .WORD 3,0            ; major, minor
SRVSSA::  .ASCIZ /\PIPE\srvsvc/ ; secondary address, returned in the bind acknowledgement
SRVSSO::                       ; operation table, terminated by a 0 word
          .WORD 15.,NSESDT,NSESHT,NSESET,NSERDA   ; opnum, SD, SH, SE, data-area pointer offset
          .WORD 16.,NSGSDT,NSGSHT,NSGSET,NSGRDA
          .WORD 0
```

The dispatcher looks the opnum up in the table and calls SD, SH, SE in that order: SD decodes the request
into the parameter block, SH fills the response area (it holds only the application's own logic), SE encodes the
response.  The table row also names where the data area pointer sits in the response area, so the
dispatcher does not assume the layout of any shape.  `srvsvc.inc` gives the row size and the largest
areas for the dispatcher's frame.

**Overlays.**  An operation with `rsx_overlay(SEG)` has CALL trampolines `<stem>SDT`, `<stem>SHT`, `<stem>SET`
in `srvsvcs.mac` (a root psect): an overlay is entered by a CALL to its entry point, never by an indirect
jump through a table, so the table row points at the trampolines.  Without `rsx_overlay` the row points at
the routines directly and the output knows nothing about segments.  The overlay description (ODL) is written
by hand and names the segments; ACF and ODL are kept consistent by the build, because a trampoline whose
target is missing from the link is an undefined symbol.

**Handler policy.**  SD refuses a request whose discriminant differs from the Level (`ERR.BD`), a Level without
an arm or above 16 bits and a client-supplied array (`ERR.UT`), and a name that does not fit the workspace
(`ERR.SL`).  SE always sends a present pointer for a `[in,out]` resume handle, a NULL array pointer for an
empty list, and no arm for a Level without one.  The handler decides the status (for example
`ERROR_INVALID_LEVEL` 124, `ERROR_ACCESS_DENIED` 5, `ERROR_MORE_DATA` 234).

## 8. Runtime contract

The generated code is only half of an RPC stack.  It expects, and this repository does not contain, the
runtime library that the stubs call:

| Library | Provides |
|---|---|
| `NDRLIB.INC` / `NDRLIB` | the stream control block, the error codes, `NDRSZ`, DWORD storage and the NDR table interpreter for the client response decoder |
| `NDRSTM` | the bounded stream routines the stubs call |
| `RPCLIB.INC` / `RPCLIB` | the RPC context, the PDU header layout, `RPCRQI`/`RPCRQF` (request header and finish), `RPCCRV` (check a response), and for servers `RPCBAK` (validate a bind, build the bind acknowledgement), `RPCRQV` (validate a request, returns the stub and the opnum), `RPCRSI`/`RPCRSF` (response header and finish), `RPCFLT` (fault PDU) |
| `RPCMAC`, `BQTMAC` macros | `PUSH`, `POP`, `CALL`, `RETURN` and the RPC macros the stubs use |

An implementation that keeps to the entry conditions of 4 and these names can substitute its own runtime.
The interface block expected by the bind code is the one of `srvsvcs.mac`: UUID, major, minor and the
secondary address.

Generated code follows the MACRO-11 programming rules of this repository: local labels in steps of ten, at
most 80 columns, ASCII, and the branch range handled by structure (exit islands every few blocks) and not by
far branches throughout.  Run `lint11` over the output; it should report nothing.

Code size: an operation repeats the framing of the four roles, which matters when an interface has many
operations.  The encoders of structures and arrays therefore write them from a descriptor in read-only data
(a size word, then kind and offset bytes per field) interpreted by one routine of `NDRSTM`, and not from
unrolled code per union arm.  The same method is open for the decoders.

## 9. Tests

`tests/test_idl2ndr.py` runs the generator over `tests/rpc/srvsvc.idl` and `tests/rpc/srvsvc.acf`:

| Test | Checks |
|---|---|
| `test_srvsvc_stubs` | all eight files are written and both operations are generated |
| `test_one_operation_only` | `-r NetrShareGetInfo` writes that operation and the metadata only |
| `test_generation_is_deterministic` | two runs give the same output apart from the time stamp |

`tests/rpc/srvsvc.idl` is the subset of MS-SRVS that is generated: `NetrShareEnum` (opnum 15, the enum shape,
levels 0, 1 and 2) and `NetrShareGetInfo` (opnum 16, the info shape, levels 0, 1, 2 and 1005), with
`ms_union` and `pointer_default(unique)`.  The complete MS-SRVS IDL is a useful stress input: the parser
reads every operation at its published opnum (47 of them) and every structure and union, and the
generator refuses what it cannot yet produce with a reason.

The stubs themselves are verified on the target against a host model of the wire format and against captures
of real hosts: encoders are compared byte for byte, decoders reject every truncation of every field and every
inconsistent count or offset, the encoders are run with every buffer size around the limit and leave the bytes
after the buffer untouched, and request to response chains run through SQ, SD, a deterministic handler, SE and SR.
Those tests need the runtime library of 8 and are not part of this repository.

## 10. Limitations and open points

- Only the enum and info shapes exist.  Further shapes (a list of structures without a container, an `[out]`
  union with a variable arm, a context handle) need an emitter each.
- No multi-fragment PDUs, no authentication in the RPC layer, no object UUIDs; the server half of bind
  accepts the first context that names the interface with NDR32 and rejects the rest.
- A response for a Level without an arm (no container pointer) can be produced by SE but is not decoded by SR.
- `ResumeHandle` and `PreferedMaximumLength` are carried but not interpreted by the stubs: a list is returned in
  one response, and a list that does not fit the response window ends with `ERROR_MORE_DATA`.
- ACF attributes of MIDL that need application callbacks (`represent_as`, `allocate`, `call_as`) are errors
  by design.
- The generator is a single file of about 4,200 lines; the intermediate representation that would let the roles
  share more code is not built.
