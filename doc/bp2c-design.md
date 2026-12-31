# bp2c design

`bp2c` is a one-file compiler (about 3,600 lines of Python) from BASIC-PLUS-2 V2.7 to the threaded MACRO-11 that DEC's compiler writes.  Its test of
correctness is text identity with DEC's output.  How to use it is in [bp2c-user-guide.md](bp2c-user-guide.md).

<!-- toc -->

- [1. Requirements and scope](#1-requirements-and-scope)
- [2. Design](#2-design)
  - [2.1 Why threaded code](#21-why-threaded-code)
  - [2.2 Pipeline](#22-pipeline)
  - [2.3 Compiler structure (single file)](#23-compiler-structure-single-file)
  - [2.4 Calls and linkage](#24-calls-and-linkage)
  - [2.5 Variant object names](#25-variant-object-names)
- [3. Task links](#3-task-links)
- [4. Verification](#4-verification)
- [5. Known gaps](#5-known-gaps)
- [6. Supported set and sources](#6-supported-set-and-sources)
- [7. Facts about the target](#7-facts-about-the-target)
- [8. Licensing and provenance](#8-licensing-and-provenance)
- [9. Open items](#9-open-items)
- [References](#references)

<!-- /toc -->

Status: 79 of the 80 sources of the test application that have a DEC output compile to text identical to it, and every BP2 task of the application
builds with `bp2c` and passes its tests on the target.


## 1. Requirements and scope

* Source compatibility with BP2 V2.7 for the programs in the supported set (section 6); no change to the BASIC source.
* Output behaviour identical to the DEC compiler. The test of correctness is exact comparison against DEC's `/MACRO` output
  (the oracle), then execution on the target.
* Unsupported constructs stop the compile with a source-located error; the compiler never emits different semantics.
* Host tools only: Python 3, `macro11`, `link11`. The oracle (a real RSX-11M-PLUS system with BP2) is needed to extend the
  compiler, not to use it.
* Out of scope: an independent runtime (OTS replacement), non-RSX dialects (RSTS/E BASIC-PLUS, VAX BASIC), floating-point
  formats other than DEC's.

## 2. Design

### 2.1 Why threaded code

DEC's compiler emits, for every statement, a run of operation words (`LIN$ ,10`, `MOI$SM ,$IDATA+0`, `CAL$ ,2`, `EOL$`,
`END$`). They are not macros. `macro11` reads `OP$ ,operand` as an implicit `.WORD OP$,operand` and an undefined name
becomes a global reference, so no macro library is needed. The vocabulary is the global entry points of `BP2OTS.OLB` plus
`$INITM`, `$INITS`, `$BOUTP` and similar, resolved by the linker. `bp2c` therefore targets a bounded and observable
vocabulary (211 distinct operations in 16,001 uses across the httpd gold corpus) and is tested by text comparison.

Operation names are `OP T $ src dst`: type `I` word, `F` real, `L` long, `S` string; addressing `M` memory, `P` parameter
(indirect), `S` stack, `I` immediate, `A` array. `CFI$`/`CIF$` convert between word and real. Constants are REAL unless
`OPTION CONSTANT TYPE=INTEGER`.

### 2.2 Pipeline

```
SOURCE.b2s  --bp2c-->  NAME.mac  --macro11 -yus-->  NAME.obj  --\
                                                                  link11 --tkb (or TKB)  -->  NAME.tsk
                       BP2OTS.OLB, RMS/IP libraries, NAME.odl  --/
```

`bp2c.py [-I DIR]... [--variant N] [-o OUT.mac] SOURCE`. `-I` gives the search path of `%INCLUDE`; `--variant` is the
`/VARIANT:n` value seen by `%IF`/`%VARIANT`.

### 2.3 Compiler structure (single file)

1. **Lexer.** Logical lines with `&` continuation and comments removed; line numbers and alphanumeric labels kept for
   `LIN$` records; `%` directives (`%INCLUDE`, `%IF`, `%VARIANT`, `%IDENT`, `%TITLE`) are processed before parsing.
2. **Parser.** Recursive descent into an AST of statements and expressions, with source-located errors.
3. **Symbols.** Declared and implicit variables (`$` string, `%` integer, otherwise real; `OPTION TYPE=EXPLICIT` makes
   implicit names an error), constants, functions, `EXTERNAL` declarations, `MAP`/`COMMON`.
4. **Storage allocation** reproduces DEC's layout: constants are pooled in `$PDATA` by type (strings, then reals, then
   words), allocated in source order and laid out in reverse; locals, strings and temporaries are allocated downward from
   the top of `$IDATA` and `$STRNG`; arrays have their own descriptors.
5. **Code generator.** One routine per statement shape emits the thread words, including DEC's peepholes where they are
   visible in the gold output (`ICI$`, `DCI$S`, commuted `+` and `*`, `MOI$xM` plus `ADI$SM`).
6. **Emitter.** MACRO-11 text with `$PDATA`, `$IDATA`, `$STRNG` sections, six-character external names and numeric local
   labels.

### 2.4 Calls and linkage

* Calls push arguments last-first, with a string-result temporary pushed last. `CAL$ ,n` carries the argument count.
* External calls follow the R5 argument-vector ABI: `BY VALUE` scalar, `BY REF` address, `BY DESC` descriptor address. A
  string descriptor is two words: address of the first byte, then the length in bytes. `STRING BY REF` to an external is
  passed as `RSI$M str`.
* `CALL f(...)` of a function ignores `BY VALUE` for the argument pass (the argument goes by reference with its count) and
  allocates no result slot (probe-verified against the oracle).
* `DEF` functions get saved temporaries (`MOI$MS`/`MOI$SM`) and advance the temporary area by 512 bytes per temporary.
* Implicit main programs, `SUB`/`FUNCTION` modules, `LONG` arithmetic (including `simple_long - complex_int` through
  `MOF$MS`, `SSL$`, `SUL$SS`), labeled `IF` with `EXIT label`, `OPEN` clauses with constant numeric arguments, `FOR` with
  constant step, `DATA`/`READ`, `PRINT USING`, `MOVE FROM` and the string intrinsics are supported.

### 2.5 Variant object names

BP2 sources compiled with different `/VARIANT` flag sets must not share an object name inside one library (`B64IDX.OBJ` for
`WWWLIB` and `WWSLIB` would collide). `tools/mkegen.py` computes a signature from the flag tokens of each compile
(`bp2_flag_tokens`, `bp2_signature`, `bp2_variant_suffixes`, `variant_object_base`, `target_object_renames`). The first
signature keeps the plain name; others get a suffix, the VARIANT number if there is one, otherwise the ordinal
(`B64IDX2.OBJ` for `VARIANT:2`, `WWW3.OBJ` for `wwsd`). `tools/mktree.py` (`follow_object_renames`) rewrites the target's
`.tkb` (`NAME.OBJ`) and overlay `.odl` (`SY:NAME`) to match; a per-target copy of the ODL is written when it changes, and a
single-source task such as `wwwd` maps `WWW` to `WWWD`.

## 3. Task links

The task link keeps DEC's shape and is driven from the model, not guessed:

```
NAME/ID,NAME=NAME/MP
   ODL: .ROOT BASIC2-RMSROT-USER,RMSALL
        USER: .FCTR NAME-LIBR
        LIBR: .FCTR IPBP2-LB:[1,1]BP2OTS/LB
        @LB:[1,1]BP2IC1   @LB:[1,1]RMSSLX   @LB:[1,1]IPBP2
   RESSUP=LB:[3,54]RMSRES/SV:0
```

The system `.odl` files (`bp2ic0-7`, `rms*`, `ipbp2`) and the `BP2SML`/`BP2RES` task and symbol files come from the target's
`LB:[1,1]` into the system mirror by `setup.sh`. Objects mounted from the target are RMS variable records without length
framing, so `link11` rejects them: everything that is linked on the host is built by `bp2c` and `macro11`. Overlays are
linked by native TKB where `link11` does not cover them; the target is the final authority.

## 4. Verification

| Level | What | Where |
|---|---|---|
| Text | `bp2c` output equals DEC's `/MACRO` output after normalising labels and comments | `tests/test_bp2c.py`, gold corpus (untracked, DEC generated) |
| Unit | unsupported input is an error with a line number; probes for individual constructs | `tests/test_bp2c.py` |
| Behaviour | host-built tasks run under `rsxtest.py` on the target (tstb64, tstsha1, tstwsvt, tstwsacpt, tstrest, acme, mkacsr, achcgi, tstrdtk, tstwsrcv, and the wwwd/wwsd tests) | target |

The oracle workflow for a new construct: write the smallest source that uses it, compile with `BP2 NAME/MACRO` on the
target, fetch the `.MAC`, change one thing at a time, then reproduce the output in `bp2c` and add the probe to the tests.

Coverage over the 82 httpd sources: 81 compile, 79 identical. The exceptions:

* `tls.b2s`: DEC's compiler produces an empty gold output.
* `tstwsvt.b2s`: compiles and runs, but the real-constant pool is ordered differently from DEC's (DEC allocates
  4, 1, 3, 5, 6, 100, 300, 0, 44, 256, -1; `bp2c` 4, 5, 0, 6, 1, 3, 44, 256, -1, 300, 100). The DEC warning about a mode
  mismatch on `CALL NOPRIV(DEFUIC)` is not the cause.
* `test.b2s`: DEC rejects the source (at line 100), so there is no gold. It also calls `EXTERNAL SUB EXE` from `BQTLIB.B2S`
  as a function (`X = EXE(...)`); `bp2c` reports that as an error after the `LONG CONSTANT` expressions compile.

## 5. Known gaps

1. Probed and matching DEC: variable `FOR ... STEP` (`FOR K=I TO J STEP I+1`, `STEP -I`, in `DEF` bodies too), `CALL` of a
   `BY VALUE` function (variable, constant, expression and repeated arguments), `LONG CONSTANT` operands, folding and
   compares. Not probed: a variable step with a loop variable that is a parameter (the `SUI$MP` form is a guess), string
   functions called through `CALL`.
2. The pool order of `tstwsvt`.
3. Language outside the httpd set: `MAT`, virtual arrays, indexed RMS beyond what httpd uses, RSTS-flavoured code.

## 6. Supported set and sources

The test corpus is a production BP2 application (21 BP2 targets, 53 `.b2s` files including the `b2s/` TCP
wrappers, the WebSocket, TLS, REST and ACME modules). Its build model carries `BP2` flags such as `VARIANT:2` for the
`wwslib` library. Further oracle samples are in the RSX11M system files and the DECUS distribution on the
target disk.

## 7. Facts about the target

* BP2 V2.7-D, RSX-11M-PLUS V4.6 BL87. The compiler writes `NAME.MAC` with `BP2 NAME/MACRO`.
* DEC objects can be assembled by host `macro11 -yus` and linked by `link11 --tkb` with the native TKB command file shape.
  A host-linked `HELLO FROM BP2 42` ran first, then tstb64 (18 of 18).
* External symbol names are at most six characters of the RAD50 set. R5 points at the argument vector; the count is in the
  low byte of the first word.
* Strings: descriptor address and length; binary data, including NUL, is preserved. External code must not resize a BP2
  string.
* `macro11` needed one change for this work: several labels on one line (`T1:T2:T3:`).

## 8. Licensing and provenance

DEC objects, libraries, generated `.MAC` and listings are kept out of the repository (the gold corpus and the OTS libraries
live in an untracked mirror of the target). The compiler and its tests are independent code; tests that need the gold
corpus are skipped when it is absent.

## 9. Open items

* Whether DEC-generated `.MAC` may be tracked as test data (default: untracked).
* An independent OTS and an object-direct back end remain optional future work.
* Comparison grammars checked and not reused: BTRAN (VAX BASIC dialect) and the SSAdvisor ANTLR grammar (RSTS BASIC-PLUS);
  both differ in semantics.

## References

- BASIC-PLUS-2 (BP2) Reference Manual and the BP2 Object Time System documentation for RSX-11M-PLUS (the oracle is the target's own compiler).
- RSX-11M-PLUS Task Builder Manual (overlays, `RESSUP`) and the MACRO-11 Language Reference Manual.
- [mkegen.md](mkegen.md) (variant object names) and [cross-tools.md](cross-tools.md) (build integration).
