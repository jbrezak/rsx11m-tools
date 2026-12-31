# Post-Mortem Dump (PMD): design and as-built

Analyze RSX-11M/M-PLUS **task-level** post-mortem and snapshot dumps from the
development host. This is the task-scoped sibling of the crash dump analyzer
(`doc/cda.md`) and completes the debugging matrix:

|             | Live              | Post-mortem            |
|-------------|-------------------|------------------------|
| **Task**    | ODT (existing DAP)| **PMD** (this design)  |
| **System**  | XDT (cda doc §4.4)| CDA / `cda.py`         |

<!-- toc -->

- [1. How a PMD is produced](#1-how-a-pmd-is-produced)
- [2. The listing format (what pmd.py parses)](#2-the-listing-format-what-pmdpy-parses)
- [3. Stage 1 — tools/pmd.py](#3-stage-1--toolspmdpy)
  - [Test fixtures & validation](#test-fixtures--validation)
  - [Reading an abort whose PC is outside every task segment](#reading-an-abort-whose-pc-is-outside-every-task-segment)
- [4. Stage 2 — workflow / skill](#4-stage-2--workflow--skill)
- [5. Stage 3 — front-end integration](#5-stage-3--front-end-integration)
  - [5c. Test-runner integration (auto-fetch on abort)](#5c-test-runner-integration-auto-fetch-on-abort)
  - [5c-i. Symbolic stack traceback in the test log (the payoff)](#5c-i-symbolic-stack-traceback-in-the-test-log-the-payoff)
- [5a. Trial analysis (fixture ssh.pmd)](#5a-trial-analysis-fixture-sshpmd)
- [5b. Symbolication trial (SSH.MAP + SSH.symbol-table.json)](#5b-symbolication-trial-sshmap--sshsymbol-tablejson)
- [5d. Automatic fault root-cause (ported from CDA §2.8)](#5d-automatic-fault-root-cause-ported-from-cda-28)
- [5e. Processor mode & supervisor-mode libraries](#5e-processor-mode--supervisor-mode-libraries)
- [6. Open questions / risks](#6-open-questions--risks)

<!-- /toc -->

Staged the same way as CDA:

1. **`tools/pmd.py`** — parse a `.PMD` listing into structured JSON.
2. **Workflow / skill** — enable dumps, reproduce, fetch, symbolicate,
   diagnose.
3. **Front-end integration** — `rsx11m_pmd_*` tools and build-model
   wiring.

Reference: the RSX-11M-PLUS Task Builder manual (`TKB.txt`), Chapter 8 ("Memory Dumps":
Postmortem Dumps §8.1, Snapshot Dumps §8.2) and the `/PM` switch (§6.1.19).
A real M-PLUS V4 dump for format validation is on the
`crash.dsk.gz` volume (`NTNNS.PMD;1`, 291 blocks — extracted
copy at `NTNNS.PMD.gz`), along with `PMD.TSK` itself and the
`[13,8]PMD.MAC` sources.

---

## 1. How a PMD is produced

The **PMD task** (must be installed; DEC recommends a 4K partition) formats a
dump of an aborted task. A task becomes dump-eligible three ways:

1. **Task build**: `/PM` on the `.TSK` output file — sets the Postmortem Dump
   flag in the task's label block. Default is `/-PM`.
2. **Install**: `INS file/PMD=YES` (or `=NO`) overrides the label-block flag.
3. **Abort**: MCR `ABO taskname/PMD` requests a dump for that abort.

Notes that shape the design:

- A task that aborts itself via the `ABRT$` directive is **not** dumped even
  with the flag set (the system assumes you know why it exited).
- The dump is written as a **formatted text listing** to `[1,4]` on the
  system disk (create the UFD first or PMD errors out), then queued to the
  print spooler — and **the spooler deletes `.PMD` files after printing**.
  On a spooler-less system the file stays on disk. Either way, fetch
  promptly; an 8K-partition dump runs ~340 blocks.
- PMD dumps from memory, or from the checkpoint image if the task got
  checkpointed mid-dump (it then locks the task out of memory until done).

**Snapshot dumps** are the same listing, produced *on demand from a running
task* via macros: `SNPBK$` allocates the Snapshot Dump control block
(`..SPBK`, offsets `SB.CTL/SB.DEV/SB.UNT/SB.EFN/SB.ID/SB.LM1…`), `SNAP$`
triggers a dump. Control flags select sections — `SC.HDR` header, `SC.LUN`
LUNs, `SC.OVL` overlay segments, `SC.STK` stack, `SC.WRD` word-octal+RAD50
memory, `SC.BYT` byte-octal+ASCII memory — plus up to four memory ranges
(L1..H4), an ID number to distinguish call sites, and an event flag for
synchronization. Snapshots (unlike post-mortems, which run after I/O
rundown) also show **open file names** in the LUN table.

Snapshot dumps are a first-class *debugging* technique, not just an input
format — they capture rich structured state from a *running* task without
halting it, which is exactly what timing-sensitive code (protocol handlers,
drivers-in-a-task) needs. Their use is covered in
`doc/rsx11m-debugging-playbook.md`; a buildable instrumentation example is
`snap-example.mac`. For `pmd.py` they parse identically to a
post-mortem — same sections, plus a snapshot ID in the header.

## 2. The listing format (what `pmd.py` parses)

Unlike `crash.dsk` (raw memory needing symbols to interpret), the `.PMD`
file is already-interpreted *text*. Sections, in order (TKB Fig. 8-1,
validated against the fixture's `NTNNS.PMD`):

1. Title: `POST-MORTEM DUMP` (or snapshot + ID), task name, date/time.
2. `PC: nnnnnn` + **abort reason** (e.g. `ODD ADDRESS OR OTHER TRAP FOUR`,
   `IOT EXECUTION`).
3. `REGS:` R0–R5, SP, PS.
4. `TASK STATUS:` 3-letter flag mnemonics (ATL/TAL codes: MSG, AST, DST,
   CHK/-CHK, HLT, STP, PRV, ROV, MCR, …).
5. Event flag mask word(s).
6. `CURRENT UIC:` and `DSW:`.
7. Priority (default/running), I/O count, TI: device.
8. Load device and starting LBN of the task image.
9. FPU or EAE registers (only if the task uses them and was built `/FP`/`/EA`).
10. `LOGICAL UNITS` table: LUN → device (+ open file names for snapshots).
11. `OVERLAY SEGMENTS LOADED AND RESIDENT LIBRARIES MAPPED`: per segment,
    starting **relative block** in the task image file, virtual `BASE`,
    `LENGTH` (and names under manual load / for resident libraries).
12. `TASK STACK`: address/contents with ASCII and RAD50 columns (from SP up
    to the initial stack pointer `H.ISP`; a hung-above-initial SP dumps one
    word).
13. `TASK IMAGE`: per address window —
    `PARTITION: name  VIRTUAL LIMITS: lo - hi` (M-PLUS I/D-space tasks say
    `I-SPACE VIRTUAL LIMITS` / `D-SPACE VIRTUAL LIMITS`) — then 4-word rows:
    octal words + RAD50 on one line, octal bytes + ASCII on the next, with
    runs compressed as `*** DUPLICATE THROUGH xxxxxx ***`.

Parser-relevant quirks observed in the real file:

- Column 1 of every line is a **print-control character** (`0`, `1`, space,
  `+`, and other bytes when the FCS FTN attribute is mangled in transfer) —
  strip it, don't trust it.
- Occasional non-ASCII bytes (form feeds); parse byte-wise, decode
  tolerantly.
- The octal-words / octal-bytes / ASCII / RAD50 redundancy is a built-in
  integrity check: `pmd.py` verifies words against bytes and flags
  mismatches (OCR-grade corruption, truncated spool).

## 3. Stage 1 — `tools/pmd.py`

Same conventions as `cda.py` (stdlib-only, library + CLI, `--json`):

```
python3 tools/pmd.py NTNNS.PMD [--json] CMD

  info        header: task, time, PC, abort reason, snapshot ID if present
  regs        R0-R5, SP, PS (+ FPU/EAE if present), task status flags, DSW
  luns        logical unit table
  overlays    segment table: relative block, base, length, name
  stack       stack words with ASCII/RAD50
  backtrace   ordered call-site frames from the JSR/EMT stack scan (innermost
              first), each with I/D space + a confidence tag; feeds the
              symbolic traceback (§5c-i). Addresses only — the resolver adds
              names.
  memory [a b] reconstructed memory (duplicates re-expanded), optionally
               limited to a virtual range; `--raw` emits words as JSON
  find PC     which window/segment/library contains an address (uses the
              overlay table + any --suplib ranges; flags mode aliasing, §5e)
  fault       automatic root-cause for an odd-address / trap-4 / access-
              violation abort: back the PC up to the faulting instruction,
              disassemble it, compute the bad effective address from the saved
              registers, trace the offending register's provenance, and name
              the corrupted structure via data symbols (task-level port of
              `cda.py fault` — see §5d)
  strings     ASCII + RAD50 strings from reconstructed memory (§5a lesson:
              for hand-rolled/ported tasks the in-memory strings often name the
              failing subsystem faster than a symbol lookup)

  --suplib NAME:LOW-HIGH[:mode]   supervisor/resident library mapping from the
              task label block (`tin`) or the TKB `.MAP` — the dump carries
              neither the shared library code nor (often) a RESIDENT LIBRARIES
              MAPPED section, so this supplies the range that lets `find`/`fault`
              place a supervisor-mode PC (repeatable; §5e)
  --symbols FILE   the task's own `.MAP` / `*.symbol-table.json` — resolves the
              backtrace call sites and the fault PC to `module!symbol+off`
              (and `LST:line` for JSON). The §5b payoff, inline (§5e)
  --maps-dir DIR   directory of `.MAP` / `*.symbol-table.json` artifacts indexed
              by region NAME; a `--suplib` library is looked up here by name and
              its supervisor-mode PC symbolicated against it (§5e)
```

**Status: implemented.** `tools/pmd.py` exists and is exercised by
`tests/test_pmd.py` (29 tests) against both fixture shapes — the clean
FTP-ASCII `ssh.pmd` and the raw-record `NTNNS.PMD.gz`. The PDP-11
disassembler, effective-address computation, RAD50 and PS decode are imported
from `cda.py`, so the `fault` pass stays in lockstep with the crash-dump one.
The `backtrace` call sites reproduce the §5b resolution
(`137640 136106 135744 133450 104714`); `strings` recovers the §5a SSH
protocol-phase evidence; `fault` characterises both the odd/near-null wild
branch (`ssh.pmd`, PC=1) and the even-PC bad dispatch into a data/library
window (`NTNNS`, PC=120002).

- **Output JSON schema is the contract** for the tool layer; sections mirror
  the listing sections 1:1.
- `memory` re-expands `DUPLICATE THROUGH` runs so consumers see a flat
  virtual→word map per window (I and D space kept separate).
- No target access, no symbols required — pure text transform. Symbol
  correlation happens a layer up (§4), where the symbolication machinery already exists.
- Record framing: `.PMD` is FCS variable-record text; fetched via FTP ASCII
  mode it arrives as plain lines. `pmd.py` also accepts the raw-record form
  (same 2-byte-count framing `stb_decode.py` handles) for files extracted
  straight from a disk image.

### Test fixtures & validation

Primary fixture set is the **SSH client task**, because it comes with the full
symbolication chain (validated in §5a/§5b):

- `ssh.pmd` — real M-PLUS V4 post-mortem, split I/D, two
  I-space + two D-space windows, `DUPLICATE THROUGH` runs, JSR-scannable
  stack. Drives the parser and the backtrace/symbolication tests.
- `SSH.MAP` — TKB memory map for the same task.
- `SSH.symbol-table.json` — the resolver artifact; backtrace
  frames resolve through it to module + `.LST` line (§5b).

Secondary: `NTNNS.PMD.gz` (real dump, single I-space window,
resident library) for a non-split-I/D shape. Plus synthetic minimal listings
per section and for the DUPLICATE re-expansion math.

**TODO — overlaid-task fixture.** All current fixtures are non-overlaid (or
resident-library) tasks. Capture a PMD from an *overlaid* task (one whose
`.MAP` shows multiple root/overlay segments) so the overlay-resolution path
(§5b) is exercised: the analyzer must pick the segment actually resident per
the PMD overlay table before trusting a symbol name. Generate on the target
and add as `tests/fixtures/<name>.pmd` with its `.MAP`/`.symbol-table.json`.

**TODO — snapshot-dump fixture.** `snap-example.mac` is a
buildable `SNAP$` instrumentation example, but no *captured* snapshot listing
is in the fixtures yet (it must be generated on the target — the exact
header wording of a snapshot vs. post-mortem should be taken from a real
capture, not guessed). Build `snap-example.mac` into a task, run it, and add
the resulting `[1,4]TTnn.PMD` snapshot as `tests/fixtures/<name>.snap.pmd` so
the parser's snapshot-header handling is validated against real output.

### Reading an abort whose PC is outside every task segment

`fault` reports "PC is not in any task instruction segment" when control was
dispatched to an address that no window, overlay or `--suplib` range covers
(`PC=020146` with `SP=177770` in the RSXTERM dump of 2026-12-28). Treat the
pair as evidence of a damaged frame rather than a bad instruction:

- an SP outside the task stack limits (the `Stack limits` line of the map) with a
  one-word `TASK STACK` section means the stack was unwound or replaced, e.g. a
  system-state (`SWSTK$`) routine that returned with a different stack depth
  than it was entered with, so the Executive restored a wrong saved PC/SP;
- low PCs that equal a task address minus a window base (here `140144-120000`)
  point at a table or mapping bias used as a code address;
- the saved R0-R5 are the task's user registers at the abort, so they still
  describe the task-state code that was running before the damage.

Run the tool from any directory: it imports `cda.py` from its own directory
(also under `python3 -I`).

## 4. Stage 2 — workflow / skill

1. **Enable**: add `"PM"` to the target's `taskSwitches` in
   `rsx11m.build.json` (the TKB command generator emits arbitrary task switches), or `INS task/PMD=YES`, or abort with
   `ABO task/PMD`. Preflight on the target (once): PMD installed
   (`INS $PMD`), UFD `[1,4]` exists.
2. **Reproduce** the failure (run the task / test suite).
3. **Fetch**: list `[1,4]*.PMD;*`, download the right dump (FTP ASCII),
   optionally delete on target (they're big, and a spooler may race you).

   **Dump file name = the *running task name*, not the `.TSK` name.** When a
   task is run interactively it is installed under the terminal-derived name
   `TTnn` (the unit the user is logged in on). So an `SSH.TSK` run from TT31
   installs and executes as task **TT31**, and its post-mortem lands at
   `[1,4]TT31.PMD` — which is exactly why the fixture header reads
   `TASK: TT31` and the file is `ssh.pmd` (a TT31 dump). The correlation is:
   PMD file basename **=** the `.PMD` listing's `TASK:` field **=** the
   installed/running name. Consequences for `rsx11m_pmd_fetch`:
   - Don't match on `.TSK`/build target name; match on the running name.
     Accept an explicit `runName` (e.g. `TT31`), default to the caller's TI:
     terminal, and otherwise offer the newest `*.PMD` and read its `TASK:`
     header back to the user for confirmation.
   - The build target that produced the code is recovered *after* parsing —
     from the `.MAP` task name (`...SSH`) and the symbol table — not from the
     file name. Keep a mapping (running name → build target) so
     `rsx11m_pmd_analyze` can auto-locate the matching `*.symbol-table.json`.
   - Installed (named) tasks keep their install name, so a task `INS`'d as
     `...SSH` dumps to `[1,4]SSH.PMD`; only the interactive/terminal case
     produces `TTnn.PMD`. Handle both.
4. **Parse**: `pmd.py --json`.
5. **Symbolicate** — the payoff step, and it reuses what ODT debugging already has:
   - The crash PC and stack words are located via the **overlay table**:
     each segment's starting relative block matches a segment in the TKB
     `.MAP`, giving segment name and base → PC−base is a segment offset →
     the existing map/LST resolver (the `rsx11m_find_pc` machinery) turns it into module+source line.
     Example from the fixture dump: PC `120002` falls in the segment based
     at `120000` (a resident library) — instantly narrows the fault.
   - Stack words that look like return addresses get the same treatment,
     yielding a best-effort backtrace.
   - RAD50 columns often make task/file names in memory legible directly.
6. **Diagnose**: abort reason + symbolicated PC + DSW + status flags cover
   the common cases (odd-address trap, access violation, unhandled SST).

Deliverable: fold into the `rsx11m-crash-analysis` skill (cda doc §3) as the
task-level branch: *task aborted → PMD path; system crashed → CDA path*.

## 5. Stage 3 — front-end integration

Same architecture as CDA: `pmd.py --json` as subprocess; the front end adds target I/O and symbolication.

| Tool | Action |
|------|--------|
| `rsx11m_pmd_list` | list `[1,4]*.PMD;*` on the target (FTP/telnet), each with its `TASK:` header so the running name is visible |
| `rsx11m_pmd_fetch` | download a dump by running name (`runName`, default = caller's TI: terminal, e.g. `TT31`), parse, return JSON; `delete: true` removes it on target |
| `rsx11m_pmd_analyze` | parsed dump + build-model MAP/LST correlation → symbolicated report: fault PC **and full symbolic stack traceback** (each frame → module!symbol+off, source:line), the same output the test runner renders (§5c-i) |
| `rsx11m_pmd_enable` | set `/PMD=YES` on an installed task, or report what's missing (PMD not installed, no `[1,4]`) |
| `rsx11m_pmd_fault` | automatic fault root-cause (§5d): faulting instruction, computed odd/invalid effective address, offending-register provenance, and the named corrupted structure — the task-level sibling of `cda.py fault` |

Integration beyond the tools:

- Build model: document `taskSwitches: ["PM"]` in `doc/cross-tools.md`;
  optionally a per-target `postMortem: true` sugar flag that injects it.
- Test runner: auto-fetch a PMD on a test abort — see §5c below.
- Snippets: `SNPBK$`/`SNAP$` snapshot-dump macros (and a `.MSG` trace line)
  alongside the existing Macro-11 snippets, so instrumenting a running task is
  one completion away. See `doc/rsx11m-debugging-playbook.md`.
- Editor: `.PMD` files get a read-only view with the symbolicated summary at top (later; the tools come first).

### 5c. Test-runner integration (auto-fetch on abort)

**Answer to "can the test runner detect, locate, and download a PMD?" — yes,
with one addition.** The test runner already does the hard part: it recognizes a crash in the telnet stream, and on a resolved PC it loads `<debugDir>/<taskName>.symbol-table.json` and reports the source line. What it does *not* yet do is notice that a
*post-mortem file* was produced and pull it back. Adding that is a bounded addition to the existing crash path:

1. **Detect that a dump was generated (not just that the task died).** A task
   only dumps if built `/PM` or installed `/PMD=YES`, and an `ABRT$`
   self-abort never dumps — so a crash in the stream is *necessary but not
   sufficient*. There are two signals, use both:
   - **Stream marker (primary trigger).** When `/PM` is set, the abort banner
     ends with the exact line `Postmortem Dump will be generated` (leading
     whitespace, printed right after the register dump). Match that literal
     (case-insensitive, trimmed) in `parseCrashOutput` (or a sibling
     `parsePmdNotice`) as the trigger. Captured real output:
     `pmd-abort-banner.txt`.
   - **The whole abort banner is parseable — richer than the ODT trap line.**
     The banner carries the task name, abort reason, and a full register dump
     in the stream, e.g.:

     ```
     15:23:57  Task "TT0   " terminated
               T-bit trap or BPT execution
               And with pending I/O requests
               R0=014516 ... R5=000004
               SP=001370
               PC=000001
               PS=154026
               Postmortem Dump will be generated
     ```

     So even before the PMD file arrives, the runner can lift `PC`/`PS`/`R0-R5`
     and the reason directly from this banner (extend `parseCrashOutput` to
     recognize the `Task "…" terminated` form alongside the ODT `_`-prompt
     form). Note the reason wording differs from the `.PMD` listing header
     (`T-bit trap or BPT execution` in the banner vs.
     `T BIT TRAP OR BPT EXECUTION` in the dump) — keep both spellings.
   - **Directory poll (confirmation + file locator).** The marker says a dump
     is *starting*, not *complete*, so on seeing it, poll `[1,4]` over the
     existing telnet session (`DIR [1,4]*.PMD`) for a dump newer than the
     test's start time and wait for its block count to stabilize (step 3). The
     directory format is parseable — `NAME.PMD;ver  <blocks>.  <date>` — e.g.
     `TT0.PMD;1  1799.  11-JUL-26 15:23`.
2. **Locate the right dump — the banner names it.** No inference needed: the
   abort banner's `Task "TT0   " terminated` field *is* the running name, and
   the dump basename matches it exactly — `Task "TT0   "` → `[1,4]TT0.PMD`
   (trailing pad spaces trimmed; the quoted field is fixed-width). So the
   runner captures the name from the same banner that triggered the fetch and
   matches the newest `[1,4]<name>.PMD;*`. (The §4 discussion of running-name
   vs. `.TSK` name still holds — `TT0` is the terminal-derived running name of
   whatever `.TSK` was launched — but the runner no longer has to *derive* it.)
3. **Wait for it to finish, then download.** PMD formatting takes time (the
   task is checkpointed; ~340 blocks for an 8K task), so poll until the file
   size stabilizes before transferring, with a timeout. Download needs an
   **FTP client** — the runner currently holds only a telnet client, so this step adds an FTP client (the one the macro-library harvest already uses), fetched in ASCII mode to
   `<debugDir>/<runname>.PMD`. Co-locating it with the symbol table means
   `rsx11m_pmd_analyze` finds both by task name with no extra wiring.
4. **Analyze and attach.** Run `pmd.py --json` + the resolver on the
   downloaded file and append the full symbolicated backtrace (not just the
   single stream PC) to the `crashed` build-status `output`/`message`, so the
   test failure surfaces the source-line call chain (§5b), not just
   `Crashed: OD at nnnnnn`.

Guardrails: gate on a config flag (`fetchPmdOnCrash`, default on) and skip
gracefully when PMD isn't enabled for the task or `[1,4]` is absent (the
`rsx11m_pmd_enable` preflight explains what's missing). Beware the spooler
race (§6.2): if `[1,4]` is spooled, print-and-delete can remove the dump
before the poll sees it — the runner should fetch promptly and, on dev/test
systems, `[1,4]` spooling should be off. The download reuses
`rsx11m_pmd_fetch` internally so there is one code path for manual and
automatic fetches.

This makes the test runner close the loop on its own: build `/PM` → run →
abort → dump auto-fetched to the debug dir → symbolicated failure report, no
manual round-trip.

### 5c-i. Symbolic stack traceback in the test log (the payoff)

The headline deliverable of the whole PMD path: turn the runner's current
*one-line* fault location into a full **symbolic stack traceback** in the test
log. Today the runner resolves only the fault PC — one nearest-symbol lookup formatted as `[RSX] Location: MODULE!SYMBOL + off (Line N)` / `[RSX] Source: path:N`. The traceback is *the same resolver call, once per stack
frame* — the machinery is already there; it just needs the frame list, which
only the PMD provides (the live trap stream gives SP+PC, not the walked
stack).

Pipeline:

1. **Frames come from `pmd.py`.** The dump's `TASK STACK` section plus the
   reconstructed I-space memory feed the JSR-scan from §5a: for each stack
   word that lands inside an instruction-space window and sits just past a
   `JSR PC` (`004767` / `004777` / `004737`) or an `EMT`/`TRAP` (`104xxx`),
   emit a frame. `pmd.py backtrace --json` returns an ordered list of
   **call-site** addresses (return address minus the operand, so the line is
   the calling statement — §5b), innermost first, each tagged I/D space.
2. **Resolve each frame with the existing resolver.** The runner loops the
   frame list through `findNearestSymbol` — the exact function it already uses
   for the single PC — so module/symbol/offset/line/sourceFile come out in the
   same shape and the source links stay clickable.
3. **Render as an ordered, indented traceback** in the `crashed` status
   `output` (and a compact form in `message`). Frame `#0` is the fault
   (`crash.pc` from the stream, cross-checked against the PMD header PC);
   frames `#1..n` are the walk. Proposed format, consistent with the current
   lines:

   ```
   [RSX] Crashed: OD at 000001 (wild branch — PC not in any task segment)
   [RSX] Stack traceback (innermost first):
   [RSX]  #0 000001  <unmapped>                         (jump through near-null pointer)
   [RSX]  #1 137640  SSHPKT!RCVENC + 10   sshpkt.mac:207
   [RSX]  #2 136106  SSHSES!RCVSES        sshses.mac:518
   [RSX]  #3 135744  SSHSES!READOUT + 20  sshses.mac:483
   [RSX]  #4 133450  SSHSES!DOSES + 774   sshses.mac:107
   [RSX]  #5 104714  SSHMAIN!DOCN2 + 1736 sshmain.mac:1206
   ```

   (Real values from the `ssh.pmd`/`SSH.symbol-table.json` trial, §5b.) Each
   `file:line` is emitted as the same clickable `Source:` link the single-PC
   path already produces.

Robustness rules, carried from §5a/§5b:

- **Heuristic, so mark confidence.** A stack-scan traceback can include a
  stale word that merely *looks* like a return address. Tag low-confidence
  frames (e.g. no `JSR` at `addr-4`, or target not a symbol boundary) rather
  than dropping them, and never let a bad frame abort the report.
- **I- vs D-space.** Resolve instruction addresses against instruction-space
  modules (the dump is split I/D); a data word that passes the range test but
  is really data should be filtered or flagged.
- **Overlays.** For overlaid tasks, resolve each frame against the segment the
  PMD overlay table says was resident (the pending overlay-fixture TODO
  exercises this).
- **Graceful degradation.** No symbol table → addresses-only traceback (still
  the call chain). No PMD (e.g. ODT-only run) → keep today's single-PC line;
  optionally a lightweight ODT stack read is a later enhancement, but the PMD
  is the reliable source.

This is the concrete win the user asked for: the test log shows *how the task
got to the fault*, not just where it died — the same jump from a bare address
to a named, source-linked call chain that a modern debugger gives, delivered
inline in the RSX test output.

## 5a. Trial analysis (fixture `ssh.pmd`)

A throwaway parser run against a real dump of an SSH client task (`TT31`,
an `SSH11_02.00` port) confirmed the design and surfaced concrete skill
requirements. What a ~120-line prototype extracted with no target access
and no symbols:

- **Header + fault**: task `TT31`, `T BIT TRAP OR BPT EXECUTION`, PC
  `000001`. Decoding `PS=154026` is high-value and belongs in `pmd.py regs`:
  current mode **user**, previous **super**, priority 0, **T-bit set**,
  condition codes `0110`. PC=1 (odd, ~null) with the T-bit set is a coherent
  signature — control dispatched through a zeroed/corrupt pointer — and the
  PS decode is what makes that legible. *Lesson: always decode PS to mode /
  priority / T-bit / CC; it is often the crux.*
- **Four memory windows** parsed cleanly, including M-PLUS split I/D space:
  I `0-477` + `100000-161777`, D `0-131377` + `160000-171377`. *Lesson: the
  parser must treat I and D as separate address spaces and handle multiple
  windows per space — a single flat map is wrong for M-PLUS tasks.*
- **Backtrace by JSR heuristic worked.** Scanning the dumped stack for even
  words landing inside an I-space window, then checking for a
  `JSR PC,dst` (`004767`) two bytes before each, yielded a clean 5-frame
  call chain (returns `137644 → 136112 → 135750 → 133454 → 104720`, with
  computed call targets). *Lesson: a stack-scan backtrace is viable and
  should be a first-class `pmd.py` feature, not left to the symbolication
  layer. Refinements to add: recognize `JSR PC,@(SP)+`/`004737` and
  `EMT`/`TRAP` (`104xxx`) return sites; rank candidates; stop at the initial
  SP / `H.ISP`.*
- **Reconstructed memory is a rich evidence source even without a MAP.**
  Extracting ASCII strings from the flattened D-space immediately identified
  the task and its live state: `SSH-2.0-SSH11_02.00`, the peer banner
  `SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u9`, the cipher/KEX offer
  (`chacha20-poly1305@openssh.com`, `sntrup761x25519-sha512`,
  `curve25519-sha256`), `known_hosts` entries, and a UI state string
  `Version exchange... Reading server... KEXINIT... Algorithms...` pinning
  the protocol phase at crash time. *Lesson: ship a `pmd.py strings` command
  (both spaces, ASCII and RAD50) — for hand-rolled/ported tasks the strings
  in memory frequently name the failing subsystem faster than a symbol
  lookup would.*
- **Register-pointed memory** (`R4→'expand 3…'`) dereferenced straight out
  of the reconstructed D-space. *Lesson: `regs` should optionally show a few
  words at each register that points into a dumped window, with ASCII/RAD50.*

Prototype bug to avoid in the real tool: re-expanding a `DUPLICATE THROUGH`
run that is the **last** block of a window needs the window's declared high
limit as the terminator; naive text-region trimming left a few words short
at window ends (e.g. 104/160 words in the first I window). Drive
re-expansion off the `VIRTUAL LIMITS`, not off the next section header.

Net: the four `pmd.py` capabilities the skill leans on — PS/status decode,
multi-window I/D reconstruction, JSR-scan backtrace, and string/RAD50
extraction — are all validated against a genuine dump. Symbolication
against the TKB MAP (§4) then upgrades the backtrace from addresses to
names, but the address-level analysis is already useful on its own.

## 5b. Symbolication trial (`SSH.MAP` + `SSH.symbol-table.json`)

The companion fixtures turn the address-level backtrace from §5a into a
named, source-line one — and the key finding is that **no new symbolication
code is needed**: `SSH.symbol-table.json` is exactly the artifact the symbol-table builder already emits and `rsx11m_find_pc` already consumes (it is built from the `.MAP`, and an address is resolved against it keyed on the per-module `lineMap`). PMD analysis just feeds addresses into the same
path.

Format facts established by cross-checking against the dump:

- `modules[]` each carry `baseAddressWord` (a *byte* address despite the
  name), `lengthWords` (a *byte* length — the module's task span is
  `[base, base+lengthWords)`), the source/OBJ/LST file names, and a
  `lineMap` whose **keys are task-absolute byte addresses (decimal)** mapping
  to LST line numbers. Verified: symbol `CHKPUB` at task address `140620`
  resolves through SSHPKT's lineMap to `SSHPKT.LST:372`, matching its
  `lstSource.declaration.lineNumber`.
- `symbols[]` (1,558 here) give named code/data locations with both task and
  module-relative offsets, `moduleId`, overlay info, and `resolution.status`.
- `taskMetadata.addressModel: "splitID"` flags an I/D task — the analyzer
  must resolve instruction addresses against instruction-space modules
  (a plain-`0o1000` address is ambiguous otherwise).

Feeding the §5a stack backtrace through this resolver:

```
what           addr    module   source            line   symbol
crash PC        000001  (unmapped — jump through a near-null pointer)
frame 0 call    137640  SSHPKT   ssh/sshpkt.mac    207    RCVENC+10
frame 1 call    136106  SSHSES   ssh/sshses.mac    518    RCVSES
frame 2 call    135744  SSHSES   ssh/sshses.mac    483    READOUT+20
frame 3 call    133450  SSHSES   ssh/sshses.mac    107    DOSES+774
frame 4 call    104714  SSHMAIN  ssh/sshmain.mac   1206   DOCN2+1736
```

That is a complete, source-anchored story: `SSHMAIN:DOCN2` (connect) →
`SSHSES:DOSES` → `READOUT` → `RCVSES` → `SSHPKT:RCVENC` (receive encrypted
packet), which then transferred control to PC=1 — a call/return through a
zeroed pointer in the encrypted-receive path. This corroborates and sharpens
the §5a string evidence (crash during the SSH session/receive phase) and
points a developer straight at `sshpkt.mac:207`.

Refinements this makes concrete for the skill / `pmd.py` + tools:

- **Reuse `rsx11m_find_pc`, don't reinvent.** `rsx11m_pmd_analyze` resolves
  the crash PC *and every backtrace frame* by calling the existing resolver
  per address. The only PMD-specific logic is producing the frame address
  list (the JSR scan from §5a) and choosing I- vs D-space per frame.
- **Resolve call sites, not raw return addresses.** A stack return address
  points just past the `JSR PC,x` operand; subtract to land on the call
  instruction so the line number is the calling statement (done above:
  `ra` → `ra-4` for `JSR PC,rel`). Handle the `@abs`/`(SP)+` JSR forms too.
- **Symbol + offset even without a line.** The unmapped PC=1 still gets
  characterized ("not in any task module → wild branch"); every mapped frame
  gets `name+offset` and, where the `lineMap` covers it, a source line.
- **Overlay awareness.** The resolver already carries overlay membership; for
  overlaid tasks the analyzer must match the frame against the overlay
  segment actually resident (the PMD overlay-segment table, §2 item 11, says
  which was loaded) before trusting a name.
- **Auto-locate the table.** `find_pc` scans the target debug directories for `*.symbol-table.json` by task name, so once
  a task is built with symbol output the PMD analyzer finds its table with no
  extra config — the same artifact serves live ODT debugging and post-mortem
  analysis.

## 5d. Automatic fault root-cause (ported from CDA §2.8)

The crash-dump analyzer gained an automatic odd-address / NXM root-cause pass
(`cda.py fault`, cda doc §2.8) that goes a level deeper than "symbolicate the
fault PC." On the SMDRV/SMBACP crash it ran unaided from the raw image to a
named field — `SM0: UCB U.PTCB (offset 40) = 1, the driver's private extension
overlays this exec field` — by chaining five steps. Every input that chain
needs, a PMD already has (registers, reconstructed I-space memory, a symbol
table), so the same pass belongs in the task path as `pmd.py fault` /
`rsx11m_pmd_fault`:

1. **Back the PC up to the faulting instruction.** The saved PC has already
   advanced past the instruction that trapped (the observation that motivated
   the CDA disassembler). Land on the real faulting instruction and
   disassemble it — but do it by *forward* alignment from the nearest known
   symbol, not naive backward disassembly, which index/immediate operand words
   derail (exactly the bug CDA hit and fixed by switching to a forward scan).
2. **Compute the effective address.** Feed the saved registers into the shared
   PDP-11 EA computation to reproduce the odd/invalid reference (CDA:
   `4(R1)` with `R1=1` → EA 5, odd). This turns "T-4 trap somewhere" into
   "*this* operand, *this* address."
3. **Trace register provenance.** Identify the register the bad EA came from
   and find where it was last loaded, so the report names the *source* of the
   bad value — a corrupt link, a stale pointer — not just the trap site (CDA:
   `MOV 40(R1),R1`, a dereference of a corrupted offset-40 link).
4. **Name the corrupted structure via *data* symbols.** CDA named `U.PTCB` by
   walking the device list and matching the STB field offset. The task analog:
   resolve the bad pointer's value (and the faulting EA) against the symbol
   table's **data** symbols — `SSH.symbol-table.json` already carries named
   data locations with module-relative offsets (§5b) — so a wild pointer that
   lands in the task's impure area, an FDB, or a buffer header is reported as
   `symbol+offset`, not a bare octal address. The `ssh.pmd` PC=1 case is the
   degenerate form ("not in any module → wild branch through a near-null
   pointer"); a pointer into a *real* structure is where the naming pays off.
5. **Report, don't assert.** A stack/provenance scan can follow a stale word;
   tag confidence and never let a doubtful step abort the report (§5a/§5b
   robustness rules apply unchanged).

**Shared infrastructure, not a reimplementation.** The PDP-11 disassembler and
EA computation now live in one place (used by `cda.py`, exposed as the `rsx11m_disassemble` tool). `pmd.py fault` is the *same* analysis fed task
registers + task I-space instead of kernel registers + kernel space — so the
two paths stay in lockstep and a decoder fix helps both. `pmd.py regs` already
decodes PS to mode/priority/T-bit/CC (§5a); the fault pass consumes that same
decode to know which space and mode the fault occurred in.

**Overlay resolution ≡ CDA's windowed symbolication.** The hardest part of the
CDA fault analysis was symbolicating an instruction in an APR5-*windowed*
directive image: every directive image builds at virtual 120000, so the fault
PC could not be resolved by address alone — the analyzer had to pick the image
the *saved PAR* said was mapped (disambiguated by cumulative image layout,
confirmed byte-exact against the `.TSK`). A PMD overlaid task is the identical
problem one level up: overlay segments share virtual addresses, and a frame
must be resolved against the segment the PMD **overlay-segment table** says was
resident (§2 item 11, §5b overlay note), never by address alone. The pending
overlaid-task fixture (§3 TODO) is precisely what exercises this shared
"same VA, many images, disambiguate by the saved mapping state" technique on
the PMD side.

**Test template.** `test_fault_analysis` and `test_fault_finds_corrupted_ucb_
field` in `tests/test_cda.py` are the pattern for the PMD fault tests — pin the
faulting-instruction text, the computed EA, the register provenance, and the
named structure. The ideal companion fixture to capture (alongside the
overlaid-task TODO) is an access-violation / odd-address task dump whose bad
pointer resolves into a *named* data structure, so step 4 is tested on a
non-degenerate case rather than only the PC=1 wild branch.

## 5e. Processor mode & supervisor-mode libraries

RSX-11M-PLUS runs code in **kernel / supervisor / user** modes, each with its
own instruction- and data-space APRs. A supervisor-mode library (`SUPLIB` /
`RESSUP`) is mapped through the *supervisor* I-space APRs, and a call into it
context-switches user→supervisor (TKB §3.1.8, App. B). So a PC that was
executing in supervisor mode must be resolved against **that library's** image,
not the task's user I-space — resolving a supervisor PC against the user map
silently lands on the wrong module.

**The PS is the flag.** The saved processor status carries current mode (bits
15-14) and previous mode (bits 13-12); `pmd.py regs`/`fault` already decode
both. When either is `super`, the fault touched supervisor mode. (The `ssh.pmd`
fixture is exactly this: `PS=154026` → cur `user`, prev `super` — the task maps
a supervisor-mode library, though this particular crash resolves cleanly in
user space, so the mode flag is advisory, not a redirect.)

**Does the PMD carry what's needed to follow the mode? Partly — and `pmd.py`
now surfaces it:**

- **Yes, the mapping is in the dump.** The listing's *OVERLAY SEGMENTS LOADED
  AND RESIDENT LIBRARIES MAPPED* section lists every mapped resident library
  with **name + base + length** (TKB Fig. 8-1 item 12: "For resident libraries,
  the library name is also displayed"), and the *TASK IMAGE* section dumps
  **all address windows in use** on an abort (item 14) — so a supervisor-mode
  library's code is physically present and its virtual range is known. `pmd.py`
  parses these as `overlays`/`segments`; `find_pc` matches a PC against them and
  now tags a named hit `kind: "resident-library"`. With the library name in
  hand you go straight to *that* library's `.STB`/`.MAP` to symbolicate.
- **What the listing does *not* give** is an explicit *supervisor* tag on the
  window: the *TASK IMAGE* header distinguishes only user `I-SPACE` / `D-SPACE`.
  So a supervisor PC is correlated by matching its address to the *RESIDENT
  LIBRARIES MAPPED* base/length + name, not by a mode label on the window.
- **`pmd.py fault` now emits a `mode` block** (`mode_context()`): `ps_decode`,
  `supervisor_involved`, the `mapped_libraries` (name/base/length), and a note
  directing supervisor-PC resolution to the right library — including the honest
  case where **no** RESIDENT LIBRARIES MAPPED section is present in the dump (as
  in `ssh.pmd`), so the range simply isn't recoverable from that file.

**Worked example — the `ssh.pmd` task actually links two supervisor-mode
libraries.** Its label block (`tin ...SSH`) shows two *Read-Only SUP PIC*
libraries, and `SSH.MAP` gives the exact layout:

| Library | Mode | Virtual range | Role |
|---------|------|---------------|------|
| `FCSRES` | supervisor | `140000–177777` | FCS file system |
| `CRPSSH` | supervisor | `000000–067077` | SSH crypto |

Two facts fall out, and both are load-bearing:

1. **The supervisor libraries alias the task's user I-space.** `SSH.MAP`'s R-O
   code is user I-space `100000–161777`, so user code and `FCSRES`
   (`140000–177777`) occupy the *same* virtual addresses in different mode APR
   sets — **mode, not address, selects the image.** The map's `.R.SUP 153536`
   (the supervisor transition vector) is a concrete alias point: `pmd.py
   find 153536 --suplib FCSRES:140000-177777` now reports *both* the user
   I-space window (SSH app code) and `FCSRES+013536`, exactly the ambiguity a
   mode-blind resolver would silently get wrong. This is the same "same VA,
   many images, disambiguate by saved mapping state" pattern as the directive
   windowing (§5d) and overlays — here the disambiguator is the PS mode.
2. **The library code is not in the dump.** A PMD dumps the task's private
   image; read-only *shared* library commons are not part of it. Verified: the
   dump's I-space windows (`0–477`, `100000–161777`) cover neither `CRPSSH`
   (`0–67077`) nor the `FCSRES` tail (`162000–177777`). And `ssh.pmd` has no
   RESIDENT LIBRARIES MAPPED section at all. So a supervisor PC can be *placed*
   only with the mapping supplied from the build side, and *symbolicated* only
   against the library's own `.STB`/`.MAP`.

Because of #2, `pmd.py` takes the library mapping externally: `--suplib
NAME:LOW-HIGH[:mode]` (from the label block or `.MAP`, repeatable). `find_pc`
then identifies a supervisor-library hit (`kind: "supervisor-library"`,
name+offset), and `fault`'s `mode` block lists the mapped libraries with the
caveat that their code needs separate artifacts. `rsx11m_pmd_analyze` will feed
these from the build model automatically — the label block / `.MAP` are already
in hand there.

This also sharpens the crash story: the innermost user frame is `RCVENC`
(receive-encrypted), which dispatches into the `CRPSSH` crypto supervisor
library; `PC=1` with `prev_mode=super` reads as a null/again-corrupt dispatch on
that crypto path — a far more specific lead than "user wild branch."

**Locating the library's symbols by name.** Once a supervisor PC is *placed* in
a named library, the natural next step — the user's question — is to find that
library's own symbols and resolve it. `pmd.py` does this two ways, both reusing the existing artifacts:

- **`--maps-dir DIR`** indexes every `.MAP` (via `cda.MapSymbols`) and
  `*.symbol-table.json` in a directory by region **name** — both the artifact's
  internal name and its file stem, since a library's file is usually named for
  the library (`FCSRES.symbol-table.json`) while its internal task name may
  differ. A `--suplib` library is then looked up by name and its PC resolved
  against that artifact: `find 137640 --suplib FCSRES:100000-161777 --maps-dir
  libs/` → `FCSRES: SSHPKT!RCVENC+10  SSHPKT.LST:207`. Resolution tries the
  address directly (library linked at its mapped base — FCSRES, CRPSSH) then
  library-relative (a PIC library linked at 0 but mapped elsewhere).
- **`--symbols FILE`** points at the *task's own* `.MAP`/`symbol-table.json` and
  resolves the **backtrace** call sites and the **fault** PC inline — the §5b
  result without leaving `pmd.py`:

  ```
  #0 137640  SSHPKT!RCVENC+10   SSHPKT.LST:207
  #1 136106  SSHSES!RCVSES      SSHSES.LST:518
  #2 135744  SSHSES!READOUT+20  SSHSES.LST:483
  #3 133450  SSHSES!DOSES+774   SSHSES.LST:107
  #4 104714  SSHMAIN!DOCN2+1736 SSHMAIN.LST:1206
  ```

  `JsonSymbols` reads the same `symbol-table.json` `rsx11m_find_pc` consumes
  (instruction-space code symbols for name+offset; the per-module `lineMap` for
  the source line), so `rsx11m_pmd_analyze` gets this for free by pointing at the
  build's `debug/*.symbol-table.json`.

**Fixture gap (feeds the §6 open item).** The resolution *mechanism* is proven
end-to-end (`SSH.symbol-table.json` stands in for a library artifact in the
tests), but a *validated* supervisor resolution still needs a captured dump plus
the real `FCSRES`/`CRPSSH` `.MAP`/`symbol-table.json`, so a supervisor PC lands
on a named library routine (the same shape as the pending overlaid-task
fixture).

## 6. Open questions / risks

1. **Listing variants**: 11M vs M-PLUS wording (`VIRTUAL LIMITS` vs
   `I-SPACE`/`D-SPACE`), supervisor-mode library sections (see §5e — the
   window header carries no supervisor tag; correlate via RESIDENT LIBRARIES
   MAPPED base/length/name), EAE vs FPU blocks. The parser is section-driven
   and skips unknown sections with a warning rather than failing.
2. **Spooler race**: a print spooler deletes `.PMD` after printing. The
   fetch workflow treats absence as "already printed" and says so; disabling
   spooling of `[1,4]` on dev systems is the documented workaround.
3. **File naming** (resolved — see §4 step 3): the `.PMD` basename is the
   *running task name*, which for interactively-run tasks is the terminal
   name `TTnn`, not the `.TSK`/build target. `ssh.pmd` is a `TT31` dump of
   `SSH.TSK`; `NTNNS.PMD` is the network task's installed name. `rsx11m_pmd_
   fetch` selects by running name (default: caller's TI:) and recovers the
   build target from the parsed `.MAP`/symbol table, not the file name.
4. **Snapshot control-block introspection**: `SB.*` offsets are in the STB /
   EXEMC harvest if we ever need to read a task's `..SPBK` from a CDA dump —
   a nice cross-over (find pending snapshot state in a system crash) but not
   in scope.
