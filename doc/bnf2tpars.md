# `bnf2tpars.py` — BNF to TPARS Generator User Guide

`bnf2tpars.py` reads a BNF grammar file and generates RSX-11M MACRO-11 source
that implements the grammar using the **TPARS** table-driven parser framework.
The generated tables plug directly into any program that calls `.TPARS`.

---

## Table of Contents

1. [Background: TPARS](#1-background-tpars)
2. [BNF Grammar Syntax](#2-bnf-grammar-syntax)
3. [Built-in Primitives](#3-built-in-primitives)
4. [Running the Tool](#4-running-the-tool)
5. [Reading the Generated Output](#5-reading-the-generated-output)
6. [Automatic Transformations](#6-automatic-transformations)
7. [Example: UFD Parser](#7-example-ufd-parser)
8. [Example: Kerberos CLI](#8-example-kerberos-cli)
9. [Adding Action Code](#9-adding-action-code)
10. [References](#10-references)

---

## 1. Background: TPARS

TPARS (Table-driven PARSer) is the standard RSX-11M command-line parsing
framework, documented in the
*RSX-11M/M-PLUS I/O Operations Reference Manual*, Chapter 7.
It is a recursive-descent, first-match parser driven by static tables assembled
by three MACRO-11 macros:

| Macro | Purpose |
|-------|---------|
| `ISTAT$  stab,ktab[,$DEBUG]` | Opens the state table; declares the keyword table symbol |
| `STATE$  [label]`            | Declares a new state, optionally giving it a label |
| `TRAN$   type[,next][,action][,mask][,maskaddr]` | Declares one transition within the current state |
| `STATE$` (no label, after last rule) | Closes the state table |
| `.END` | Ends the module |

By default the output is a module that assembles on its own: it has a `.TITLE`,
makes the start state global (`ISTAT$` already makes the state and keyword
tables global) and ends with `.END`. With `--frag` those three are omitted, so
that another module can `.INCLUDE` the table.

### How TPARS Works

At runtime the caller loads registers and calls `.TPARS`:

```mac-11
        MOV  #<3*400>,R1    ; options word (bit 0=1: blanks are syntax)
        MOV  #KTAB,R2       ; keyword table
        MOV  #S.START,R5    ; entry state
        CALL .TPARS
        BCC  OK             ; C clear = parse succeeded
```

TPARS walks the input string one character at a time.  At each state it tries
the transitions in order and takes the **first** one that matches.  Transitions
can be:

- A **character literal** (`'X`) — matches exactly that character.
- A **keyword** (`"WORD"`) — matches the string case-insensitively.
- A **built-in type** (`$ALPHA`, `$DIGIT`, `$DNUMB`, `$RAD50`, …) — matches a
  class of characters.
- A **subexpression call** (`!LABEL`) — pushes the current state and jumps to
  another state, returning via `$EXIT`.
- `$LAMDA` — always matches without consuming any input (the "always" or
  "epsilon" transition, always placed last).
- `$EOS` — matches only when the input pointer is at end of string.

`$EXIT` in a `TRAN$` target pops back to the calling state (or signals
successful completion at the top level).

### Transition Ordering

Because TPARS is first-match, ordering matters:

1. Character literals (`'X`) — most specific, try first
2. Keywords (`"WORD"`) — multi-char, but non-greedy
3. `$EOS` — only at end of input
4. `$ALPHA`, `$DIGIT`, `$BLANK` — single-character class matchers
5. `$DNUMB`, `$STRNG`, `$RAD50` — greedy multi-character matchers
6. Subexpression calls (`!LABEL`)
7. `$LAMDA` — catch-all, always last

`bnf2tpars.py` enforces this order automatically.

---

## 2. BNF Grammar Syntax

Grammar files use standard
[Backus-Naur Form (BNF)](https://en.wikipedia.org/wiki/Backus%E2%80%93Naur_form)
extended with a few RSX-11M–specific conventions.

### File Format

```bnf
; Lines beginning with semicolon are comments

<rule_name> ::= <other_rule> "KEYWORD" "X" | <empty>
```

- Whitespace and line breaks between tokens are insignificant.
- A rule can span multiple lines.
- A rule ends when the next `<name> ::=` is seen.

### Nonterminals

Written as `<name>` with angle brackets.  Name may contain letters, digits,
spaces, and underscores; spaces are mapped to underscores internally.

```bnf
<device>   ::= <letter> <letter> <unit_part> ":"
<unit_part> ::= <digit_seq> | <empty>
```

### Terminals

| BNF notation | Meaning | Generated TPARS |
|---|---|---|
| `"X"` (single char) | Literal character | `'X` |
| `"WORD"` (alnum only) | Case-insensitive keyword | `"WORD"` |
| `"="` | Non-alnum single char | `'=` |
| `"/OPT"` (mixed) | Split at alnum boundary | `'/` then `"OPT"` |
| `""` (empty string) | Always match, no input | treated as `<empty>` |

### Alternatives

Separate alternatives with `|`:

```bnf
<label_part> ::= <rad50> | <empty>
<prot_char>  ::= "R" | "W" | "E" | "D"
```

### Empty Alternative

`<empty>` is the standard way to make a rule optional.  It generates a
`$LAMDA` transition that always matches.  Place optional alternatives last in
the BNF to match the first-match semantics of TPARS.

Use `<eos>` instead of `<empty>` when the intent is to accept input **only at
end of string** — see [Built-in Primitives](#3-built-in-primitives).

---

## 3. Built-in Primitives

These rule names map directly to TPARS built-in transition types.  If a rule
with one of these names appears in the grammar file it is treated as a
declaration comment only — no states are generated for it.

| BNF name | Aliases | TPARS type | Matches |
|---|---|---|---|
| `<empty>` | | `$LAMDA` | Always; consumes nothing |
| `<eos>` | | `$EOS` | End of input string only |
| `<whitespace>` | | `$BLANK` | One or more spaces/tabs |
| `<letter>` | | `$ALPHA` | One letter A–Z |
| `<digit>` | | `$DIGIT` | One digit 0–9 |
| `<any_char>` | | `$ANY` | Any single character |
| `<identifier>` | `<alphanumeric_seq>`, `<alphanumeric_sequence>` | `$STRNG` | Alphanumeric run (non-empty) |
| `<digit_seq>` | `<digit_sequence>` | `$DNUMB` | Decimal number string |
| `<rad50>` | `<rad50_seq>`, `<rad50_string>` | `$RAD50` | RAD50 string |

### `<eos>` vs `<empty>`

```bnf
; Accepts only when the entire input is consumed:
<command> ::= "UFD" <device> | <eos>

; Accepts anywhere (trailing garbage is silently ignored):
<command> ::= "UFD" <device> | <empty>
```

`<eos>` is the defensive choice for top-level commands.  `<empty>` is
appropriate inside sub-rules where the caller controls when parsing continues.

### RAD50 Extension

[RAD50](https://en.wikipedia.org/wiki/DEC_Radix-50) is the DEC character
encoding used for RSX-11M file names and identifiers.  The legal characters
are: `A`–`Z`, `0`–`9`, `.`, and `$` (space is encoded as zero).

Use `<rad50>` in your grammar wherever an RSX-11M filename component,
directory name, task name, or device mnemonic is expected.  TPARS's `$RAD50`
type greedily consumes a maximal run of RAD50 characters.

```bnf
<filename>    ::= <rad50>
<ext_part>    ::= "." <rad50> | <empty>
<standard_dir> ::= <rad50>
```

After a `$RAD50` match, `.PSTPT` points to the first character and `.PSTCN`
holds the character count — the same interface as `$STRNG`.

### `<alphanumeric>` Is Not a Primitive

`<alphanumeric>` is deliberately **not** in the primitive table.  It means
"one character that is either a letter or a digit" — a two-way dispatch, not
a greedy string matcher.  The generator produces the correct two-transition
state automatically:

```asm
        STATE$  S.ALPHANUMERIC
        TRAN$   $ALPHA,$EXIT
        TRAN$   $DIGIT,$EXIT
```

Do not confuse it with `<alphanumeric_seq>` (= `$STRNG`) which matches a
multi-character run.

---

## 4. Running the Tool

```
python3 tools/bnf2tpars.py GRAMMAR.bnf [options]
```

| Option | Default | Description |
|---|---|---|
| `--start RULE` | first rule in file | Top-level (entry) rule |
| `--prefix S.` | `S.` | Prefix prepended to all state labels |
| `--statetab STAB` | `STAB` | Symbol for the state table |
| `--keytab KTAB` | `KTAB` | Symbol for the keyword table |
| `--output FILE` | stdout | Write output to FILE instead of stdout |

### Typical Invocation

```bash
# Preview on stdout
python3 tools/bnf2tpars.py tests/test_ufd.bnf

# Write to a source file, custom table names
python3 tools/bnf2tpars.py myprog.bnf \
    --prefix KP. --statetab KSTAB --keytab KKTAB \
    --output src/kpars.mac
```

The output is a `.PSECT`-free fragment.  Place it inside a read-only psect
in your module, typically alongside the `$RONLY=1` equate that TPARS requires:

```mac-11
        .PSECT  TXT,D,RO
$RONLY=1
        ; --- generated tables go here ---
```

---

## 5. Reading the Generated Output

### Header Comment

The generator emits a usage comment at the top showing exactly how to invoke
TPARS for the grammar:

```mac-11
; To invoke TPARS:
;   MOV  #<3*400>,R1    ; options word
;   MOV  #KTAB,R2
;   MOV  #S.UFD.COMMAND,R5
;   CALL .TPARS
```

### `ISTAT$` and Macro Declarations

```mac-11
        .MCALL  ISTAT$,STATE$,TRAN$

$RONLY=1
        ISTAT$  STAB,KTAB,$DEBUG
```

`$RONLY=1` marks the following data as read-only (required by TPARS).
`$DEBUG` enables the optional parse-trace hook (set `.TPDEB` to your debug
routine before calling `.TPARS`).

### States and Transitions

Each rule becomes one or more states.  The entry state for rule `<foo_bar>`
gets label `S.FOO.BAR` (underscores → dots, all uppercase, prefix prepended).

Sub-states needed for multi-symbol sequences or left-factoring get numeric
suffixes: `S.FOO.BAR.0`, `S.FOO.BAR.1`, …

```asm
        STATE$  S.OPT.NAME          ; entry for <opt_name>
        TRAN$   "ALLOC",S.OPT.NAME.0
        TRAN$   "PRO",S.OPT.NAME.2

        STATE$  S.OPT.NAME.0        ; after "ALLOC"
        TRAN$   '=,S.OPT.NAME.1

        STATE$  S.OPT.NAME.1        ; after "ALLOC="
        TRAN$   $DNUMB,$EXIT
```

### Subexpression Calls

When one rule references another, the generated transition uses `!LABEL`:

```asm
        TRAN$   !S.OPT.NAME,S.OPT.LIST
```

This pushes a return address and jumps to `S.OPT.NAME`.  When `S.OPT.NAME`
reaches `$EXIT`, TPARS pops back and continues at `S.OPT.LIST`.

---

## 6. Automatic Transformations

### Transition Ordering

The generator always emits transitions in TPARS-recommended priority order
regardless of the order they appear in the BNF.  Within the same priority
level, BNF order is preserved so that more specific alternatives (placed
earlier by the grammar author) are tried first.

### Left-Factoring

When two or more alternatives in a rule begin with the same symbol, TPARS
would only ever try the first one (first-match semantics).  The generator
detects this and automatically **left-factors** the shared prefix into an
intermediate state:

```bnf
<opt_name> ::= "ALLOC" "=" <digit_seq>
             | "PRO"   "=" "[" <prot_body> "]"
```

Both alternatives begin with a keyword.  The generator dispatches on the
keyword and then continues in per-alternative states:

```asm
        STATE$  S.OPT.NAME
        TRAN$   "ALLOC",S.OPT.NAME.0   ; → ALLOC path
        TRAN$   "PRO",S.OPT.NAME.2     ; → PRO path
```

The same technique handles shared character-literal prefixes, such as multiple
switch alternatives that all start with `"/"`.

### Loop Optimization

Right-recursive rules model repeating constructs:

```bnf
<opt_list> ::= "/" <opt_name> <opt_list> | <empty>
```

A naïve implementation would call `!S.OPT.LIST` recursively, consuming stack.
When the first-token sets of the recursive and non-recursive alternatives are
disjoint (so TPARS can always tell which path to take), the generator converts
this to an explicit **loop**:

```asm
        STATE$  S.OPT.LIST
        TRAN$   '/,S.OPT.LIST.0        ; start of one option
        TRAN$   $LAMDA,$EXIT           ; no more options → exit

        STATE$  S.OPT.LIST.0
        TRAN$   !S.OPT.NAME,S.OPT.LIST ; parse name, then loop back
```

This matches the idiomatic style used in hand-written RSX-11M parsers and in
the TPARS manual examples.  If ambiguity is detected the generator falls back
to the safe recursive-call style.

---

## 7. Example: UFD Parser

The UFD command creates a User File Directory on an RSX-11M volume.
Section 7.6.1 of the *I/O Operations Reference Manual* uses this command as
the primary TPARS tutorial example.

### Command Syntax

```
UFD DK0:LABEL[201,202] /ALLOC=100./PRO=[RWED,RWED,RWE,R]
```

Fields:
- `UFD` — command keyword
- `DK0:` — device name (two letters, optional unit digit, colon)
- `LABEL` — optional volume label (RAD50 string)
- `[201,202]` — UIC (User Identification Code): `[group,member]`
- `/ALLOC=100.` — allocate N blocks
- `/PRO=[RWED,…]` — protection mask (R=read, W=write, E=extend, D=delete)

### BNF Grammar (`tests/test_ufd.bnf`)

```bnf
<ufd_command>  ::= "UFD" <device> <label_part> <uic_part> <opt_list>

; --- Device: two-letter name, optional unit number, colon ---
<device>       ::= <letter> <letter> <unit_part> ":"
<unit_part>    ::= <digit_seq> | <empty>

; --- Optional volume label (RAD50 alphanumeric string) ---
<label_part>   ::= <rad50> | <empty>

; --- UIC in [group,member] form ---
<uic_part>     ::= <uic>
<uic>          ::= "[" <digit_seq> "," <digit_seq> "]"

; --- Option list: zero or more /SWITCH=value ---
<opt_list>     ::= "/" <opt_name> <opt_list> | <empty>

<opt_name>     ::= "ALLOC" "=" <digit_seq>
                 | "PRO"   "=" "[" <prot_body> "]"

; --- Protection body: R/W/E/D chars and commas in any order ---
<prot_body>    ::= <prot_char> <prot_body> | "," <prot_body> | <empty>
<prot_char>    ::= "R" | "W" | "E" | "D"
```

Key points:
- `<rad50>` is used for the volume label — it maps directly to TPARS `$RAD50`,
  matching any run of RAD50 characters (A–Z, 0–9, `.`, `$`).
- `<digit_seq>` is mapped to TPARS `$DNUMB`, the built-in decimal number matcher
  (`<octal_num>` maps to `$NUMBR`: octal unless followed by a period).
- `<opt_list>` is right-recursive — the generator converts it to a loop.
- `<prot_body>` has two recursive alternatives (character and comma) — both are
  converted to loop-back transitions.

### Generated MACRO-11

Running `python3 tools/bnf2tpars.py tests/test_ufd.bnf` produces:

```mac-11
        STATE$  S.UNIT.PART
        TRAN$   $DNUMB,$EXIT           ; digit_seq → $DNUMB (built-in)
        TRAN$   $LAMDA,$EXIT          ; or empty

        STATE$  S.DEVICE
        TRAN$   $ALPHA,S.DEVICE.0     ; first letter

        STATE$  S.DEVICE.0
        TRAN$   $ALPHA,S.DEVICE.1     ; second letter

        STATE$  S.DEVICE.1
        TRAN$   !S.UNIT.PART,S.DEVICE.2  ; optional unit number

        STATE$  S.DEVICE.2
        TRAN$   ':,$EXIT              ; mandatory colon

        STATE$  S.LABEL.PART
        TRAN$   $RAD50,$EXIT          ; <rad50> → $RAD50 (built-in)
        TRAN$   $LAMDA,$EXIT          ; or empty

        STATE$  S.UIC
        TRAN$   '[,S.UIC.0

        STATE$  S.UIC.0
        TRAN$   $DNUMB,S.UIC.1

        STATE$  S.UIC.1
        TRAN$   <',>,S.UIC.2          ; comma (angle brackets escape the comma)

        STATE$  S.UIC.2
        TRAN$   $DNUMB,S.UIC.3

        STATE$  S.UIC.3
        TRAN$   '],$EXIT

        STATE$  S.PROT.CHAR
        TRAN$   'R,$EXIT
        TRAN$   'W,$EXIT
        TRAN$   'E,$EXIT
        TRAN$   'D,$EXIT

        ; <prot_body> — loop-optimized (two recursive alts, both safe)
        STATE$  S.PROT.BODY
        TRAN$   <',>,S.PROT.BODY      ; comma → loop (comma was in BNF after prot_char,
                                      ;   but char literals sort before subexprs)
        TRAN$   !S.PROT.CHAR,S.PROT.BODY  ; prot_char → loop
        TRAN$   $LAMDA,$EXIT          ; empty → done

        STATE$  S.OPT.NAME
        TRAN$   "ALLOC",S.OPT.NAME.0  ; left-factored keyword dispatch
        TRAN$   "PRO",S.OPT.NAME.2

        STATE$  S.OPT.NAME.0          ; after "ALLOC"
        TRAN$   '=,S.OPT.NAME.1

        STATE$  S.OPT.NAME.1
        TRAN$   $DNUMB,$EXIT

        STATE$  S.OPT.NAME.2          ; after "PRO"
        TRAN$   '=,S.OPT.NAME.3

        STATE$  S.OPT.NAME.3
        TRAN$   '[,S.OPT.NAME.4

        STATE$  S.OPT.NAME.4
        TRAN$   !S.PROT.BODY,S.OPT.NAME.5

        STATE$  S.OPT.NAME.5
        TRAN$   '],$EXIT

        ; <opt_list> — loop-optimized (recursive alt starts with '/', non-recursive is empty)
        STATE$  S.OPT.LIST
        TRAN$   '/,S.OPT.LIST.0
        TRAN$   $LAMDA,$EXIT

        STATE$  S.OPT.LIST.0
        TRAN$   !S.OPT.NAME,S.OPT.LIST  ; parse one option, loop back

        STATE$  S.UFD.COMMAND
        TRAN$   "UFD",S.UFD.COMMAND.0

        STATE$  S.UFD.COMMAND.0
        TRAN$   !S.DEVICE,S.UFD.COMMAND.1

        STATE$  S.UFD.COMMAND.1
        TRAN$   !S.LABEL.PART,S.UFD.COMMAND.2

        STATE$  S.UFD.COMMAND.2
        TRAN$   !S.UIC.PART,S.UFD.COMMAND.3

        STATE$  S.UFD.COMMAND.3
        TRAN$   !S.OPT.LIST,$EXIT

        STATE$
        .END
```

### Annotating with Action Code

The generated tables are a structural skeleton.  To record parsed values, add
`action`, `mask`, and `maskaddr` fields to specific transitions — see
[Section 9](#9-adding-action-code) for the full syntax.

For example, to capture the ALLOC count after it is matched:

```mac-11
        ; Replace:
        TRAN$   $DNUMB,$EXIT

        ; With (saves count + pointer via action routine):
        TRAN$   $DNUMB,$EXIT,SAVE.ALLOC
```

And to record which protection characters were seen:

```mac-11
        ; Set bit PR.READ in PROFLG when 'R' is matched:
        TRAN$   'R,S.PROT.BODY,,PR.READ,PROFLG
```

---

## 8. Example: Kerberos CLI

A hand-written TPARS parser for the
`KRB` command-line tool.  It illustrates several techniques that go beyond
what the generator produces automatically.

### Command Grammar

```
KRB INIT [username] [/FORWARDABLE] [/PROXIABLE] [/RENEWABLE[=<time>]]
KRB DESTROY
KRB LIST [/VERBOSE]
KRB PASSWD
KRB BYE
```

A compact BNF for the same grammar (using primitives):

```bnf
<command_top>  ::= <command> <subcommand>

<command>      ::= "KRB" | "KEB"

<subcommand>   ::= "INIT"    <init_opts>
                 | "DESTROY" <eos>
                 | "LIST"    <list_opts>
                 | "PASSWD"  <eos>
                 | "BYE"     <eos>

<init_opts>    ::= <user_part> <ki_sw_list>

<user_part>    ::= <identifier> | <empty>

<ki_sw_list>   ::= "/" <ki_switch> <ki_sw_list> | <empty>

<ki_switch>    ::= "FORWARDABLE"
                 | "PROXIABLE"
                 | "RENEWABLE" <renew_time>

<renew_time>   ::= "=" <identifier> | <empty>

<list_opts>    ::= "/" "VERBOSE" | <empty>
```

### How the Hand-Written Parser Differs

The hand-written `kerbcli.mac` demonstrates patterns the generator does not
yet emit automatically but that you can add by hand after generation:

#### 1. Preprocessing with `$LAMDA` + Action

Before keyword matching, the parser uppercases the remaining input so that
keyword comparison is case-insensitive for any mix of input case:

```mac-11
        STATE$  CMDTOP
        TRAN$   $LAMDA,,UPCASE        ; always fires; calls UPCASE, no input consumed
        STATE$                        ; anonymous continuation state
        TRAN$   "INIT",P.INIT,...     ; now dispatch on uppercase keywords
        TRAN$   "DESTROY",P.EOL,...
        ...
```

The pattern `STATE$ label / TRAN$ $LAMDA,,action / STATE$` is a TPARS idiom
for a preprocessing step: the first state always fires the action and advances
to the second (anonymous) state for dispatch.

#### 2. Flag Setting with mask/maskaddr

TPARS can set a bit in a word variable directly from a transition, without
calling a subroutine:

```mac-11
; In data section:
KIFLGS: .WORD  0          ; kinit option flags

; Bit definitions:
KI.FWD==^X01              ; /FORWARDABLE
KI.REN==^X02              ; /RENEWABLE
KI.PXY==^X04              ; /PROXIABLE

; In state table:
        TRAN$  "FORWARDABLE",KISW,,KI.FWD,KIFLGS
        TRAN$  "PROXIABLE",  KISW,,KI.PXY,KIFLGS
        TRAN$  "RENEWABLE",  P.RNU,,KI.REN,KIFLGS
```

When a keyword matches, TPARS executes `BISB #KI.FWD,KIFLGS` (or equivalent)
automatically before transferring to the next state.  This is the most
efficient way to accumulate option flags.

#### 3. Dispatch via Stored Function Pointer

Each top-level command stores a function pointer in `FUNC` so that after
parsing completes, the caller can dispatch with a single `CALL @FUNC`:

```mac-11
        TRAN$  "INIT",   P.INIT,,KINIT, FUNC
        TRAN$  "DESTROY",P.EOL,, KDESTR,FUNC
        TRAN$  "LIST",   P.LIST,,KLIST, FUNC
```

The `maskaddr` field is `FUNC`; the `mask` field is the address of the handler
routine.  TPARS stores the handler's address into `FUNC` when the keyword
matches.

#### 4. The Switch Loop Pattern

The kinit switch list (`KISW`) is a hand-crafted loop:

```mac-11
        STATE$  KISW                  ; switch loop head
        TRAN$   '/,KIOPT              ; another switch
        TRAN$   !P.EOL,$EXIT          ; or end of line → done

        STATE$  KIOPT
        TRAN$   $LAMDA,,UPCASE        ; upcase before keyword dispatch
        STATE$
        TRAN$   "FORWARDABLE",KISW,,KI.FWD,KIFLGS  ; loop back to KISW
        TRAN$   "PROXIABLE",  KISW,,KI.PXY,KIFLGS
        TRAN$   "RENEWABLE",  P.RNU,,KI.REN,KIFLGS
        ...
```

The generator produces this loop structure automatically for right-recursive
rules when it is provably safe.  The UPCASE preprocessing step must be added
by hand.

#### 5. `P.EOL` — Reusable End-of-Line Subexpression

```mac-11
        STATE$  P.EOL
        TRAN$   $EOS,$EXIT
        TRAN$   <';>,$EXIT            ; RSX-11M uses ';' as comment delimiter
```

This is a two-transition subexpression that accepts either true end-of-string
or a semicolon (start of comment).  It is called as `!P.EOL` wherever the
grammar expects the command to end.  Define reusable terminal subexpressions
like this alongside the generated tables.

---

## 9. Adding Action Code

The full `TRAN$` syntax is:

```
TRAN$  type [,next_state [,action_routine [,mask_value [,mask_address]]]]
```

All fields after `type` are optional.  Use commas as placeholders when a later
field is needed but an earlier one is not:

```mac-11
TRAN$  "VERBOSE",NEXT,,KL.VBS,KLFLGS   ; no action routine, but mask is set
TRAN$  $LAMDA,,UPCASE                   ; action only, no mask
```

### Fields

| Field | Type | Effect |
|---|---|---|
| `type` | Transition type (see §1) | What to match |
| `next_state` | Label or `$EXIT` | State to enter when match succeeds |
| `action_routine` | Subroutine label | Called (via `CALL`) immediately after match |
| `mask_value` | Constant or label | Value to OR into `mask_address` |
| `mask_address` | Word address | Variable to update (BISB mask_value,mask_address) |

### TPARS Variables Available in Action Routines

| Variable | Description |
|---|---|
| `.PCHAR` | Last character matched by `$ANY`, `$ALPHA`, or `$DIGIT` |
| `.PSTPT` | Pointer to first character of last `$STRNG`, `$DNUMB`, or `$RAD50` match |
| `.PSTCN` | Character count of last string match |
| `.PFLAG` | TPARS options word (same as R1 on entry; can be modified at runtime) |

Action routines must preserve all registers except those modified intentionally.
They are called with a `CALL` instruction so they must end with `RETURN`.

### Controlling Blank Handling at Runtime

The blank-handling mode (bit 0 of R1/`.PFLAG`) can be toggled by action
routines:

```mac-11
E.SPC:  BIS  #1,.PFLAG    ; turn on blank-as-syntax (for username parsing)
        RETURN

D.SPC:  BIC  #1,.PFLAG    ; turn off (back to blank-suppress mode)
        RETURN
```

This is used in `kerbcli.mac` to allow spaces within a username while keeping
blanks invisible between command keywords.

### Skipping a Character Conditionally

Action routines can cause TPARS to skip a character (advance past it without
retrying) by adding 2 to the return address on the stack:

```mac-11
UCC:    ; called for each character by $ANY,U2,UCC
        CMPB  .PCHAR,#'A
        BLO   5$           ; not a valid username char → skip
        ...                ; valid → fall through to RETURN
5$:     ADD   #2,(SP)      ; skip: TPARS will not retry this char
10$:    RETURN
```

---

## 10. References

- **RSX-11M/M-PLUS I/O Operations Reference Manual**, Chapter 7 — TPARS.
  The primary reference for all TPARS macros, transition types, runtime
  variables, and the UFD example in §7.6.1.  A scanned OCR copy is available
  in the RSX-11M-PLUS I/O Operations manual.

- **Backus-Naur Form (BNF)** —
  [Wikipedia: Backus–Naur form](https://en.wikipedia.org/wiki/Backus%E2%80%93Naur_form).
  The notation used by `bnf2tpars.py` grammar files.

- **RAD50 Encoding** —
  [Wikipedia: DEC Radix-50](https://en.wikipedia.org/wiki/DEC_Radix-50).
  Background on the character set matched by `$RAD50` / `<rad50>`.

- **A hand-written Kerberos CLI parser** — a TPARS parser for the
  Kerberos CLI; the reference implementation for loop style, flag masks, and
  preprocessing actions.

- **`tests/test_ufd.bnf`**, **`tests/test_filespec.bnf`**,
  **`tests/test_kerbcli.bnf`** — Example grammar files in this repository.
