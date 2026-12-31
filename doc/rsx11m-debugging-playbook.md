# RSX-11M Task Debugging Playbook

A practitioner's guide (and the basis for a `rsx11m-debug` skill) to debugging
MACRO-11 tasks on an RSX-11M/M-PLUS target with these tools. It ties the individual capabilities — tracing, snapshot dumps, post-mortem dumps, live ODT, and kernel XDT — into a single decision path, and says which tool or design covers each.

<!-- toc -->

- [The debugging matrix](#the-debugging-matrix)
- [1. Tracing with .MSG (lightest weight)](#1-tracing-with-msg-lightest-weight)
- [2. Snapshot dumps (SNAP$) — structured, on-demand](#2-snapshot-dumps-snap--structured-on-demand)
  - [Snapshot vs. ODT breakpoint](#snapshot-vs-odt-breakpoint)
- [3. Post-mortem dumps (PMD) — the task already died](#3-post-mortem-dumps-pmd--the-task-already-died)
- [4. Live ODT — interactive task debugging](#4-live-odt--interactive-task-debugging)
- [5. XDT — kernel / privileged / driver](#5-xdt--kernel--privileged--driver)
- [6. Generating a system crash dump under SIMH](#6-generating-a-system-crash-dump-under-simh)
- [Skill wiring](#skill-wiring)

<!-- /toc -->

## The debugging matrix

|            | Live / interactive        | After-the-fact (dump)          |
|------------|---------------------------|--------------------------------|
| **Task**   | ODT (DAP adapter)         | PMD — `doc/pmd.md`  |
| **System** | XDT (`cda.md` §4.4) | CDA — `doc/cda.md` |
| **Any**    | tracing (`.MSG`) · SNAP$ snapshots (this doc) |                |

Rule of thumb:

- **Reproducible and you can stop at the spot** → live **ODT** (set a
  breakpoint, inspect, step).
- **Reproducible but timing-sensitive / can't stop the world** → **SNAP$
  snapshot** dumps at chosen points, or **`.MSG` tracing** for a light touch.
- **Intermittent / already crashed** → **PMD** post-mortem (task) or **CDA**
  crash dump (whole system).
- **Fault is in privileged/kernel code or a driver** → **XDT** live, then `X`
  → CDA post-mortem.

## 1. Tracing with `.MSG` (lightest weight)

The current practice: emit short messages at chosen points (a `.MSG`
convention wrapping a terminal/`QIO` write) to trace control flow and values.
Cheap, always available, and safe in timing-sensitive code — but low
fidelity: you see only what you thought to print, and heavy tracing perturbs
timing.

Good for: confirming a path is/ isn't taken, watching a loop counter or state
variable, first-pass "where does it get to".

Reach for something richer when you need the *contents* of a structure, the
stack, or memory at a point — that's what SNAP$ gives you without hand-coding
a formatter.

## 2. Snapshot dumps (`SNAP$`) — structured, on-demand

A **Snapshot Dump** is a PMD-format listing produced *on demand from a running
task* (TKB manual §8.2). Same rich output as a post-mortem — header,
registers, task status, LUNs, overlays, stack, and up to four memory ranges —
but the task **continues running** afterward. It's the middle ground between a
`.MSG` line and a full crash: structured, symbolicatable (same
`.MAP`/symbol-table path as PMD, `doc/pmd.md` §5b), and selective.

Three macros (from `RSXMAC.SML`):

- `SNPDF$` — defines the control-block offsets (`SB.*`) and the `SC.*` control
  bits. Pulled in automatically by the other two.
- `SNPBK$ dev,unit,ctl,efn,id,L1,H1,L2,H2,L3,H3,L4,H4` — allocates the one
  Snapshot Dump Control Block (global `..SPBK`). All args except `dev` must be
  valid `.WORD`/`.BYTE` operands.
- `SNAP$ ctl,efn,id,L1,H1,L2,H2,L3,H3,L4,H4` — triggers a dump. Issues a
  Wait-For-Single-Event-Flag on `efn` to synchronize with PMD.

Control flags (`ctl`, OR them together):

| Flag     | Section printed |
|----------|-----------------|
| `SC.HDR` | header (task, PC, registers, status, DSW, priority — items 1–10) |
| `SC.LUN` | logical unit table (with **open file names** — PMD can't show these) |
| `SC.OVL` | loaded overlay segments / mapped resident libraries |
| `SC.STK` | user stack |
| `SC.WRD` | requested memory as octal words + RAD50 |
| `SC.BYT` | requested memory as octal bytes + ASCII |

Memory ranges `L1..H4` (0 = unused). The `id` distinguishes call sites in the
listing, so multiple SNAP$ points are tellable apart.

Requirements: PMD installed, UFD `[1,4]` present (dumps land at
`[1,4]<runname>.PMD`, then spool). Same fetch/parse/symbolicate pipeline as
PMD — `rsx11m_pmd_fetch`/`rsx11m_pmd_analyze` handle snapshots identically
(the analyzer keys off the `id` and dump type in the header).

Worked example: `snap-example.mac` instruments the SSH task's
KEX phase — a `SNPBK$` control block plus a `SNAP$` that dumps the header,
stack, and the KEX state buffer in both word and byte form when entering key
exchange. Build it into a task the normal way; the resulting
`[1,4]TTnn.PMD` snapshot feeds straight into the PMD tooling.

### Snapshot vs. ODT breakpoint

- SNAP$ **doesn't stop** the task — right for real-time / protocol code (e.g.
  the SSH handshake) where halting at a breakpoint would blow a timeout or
  desync a peer.
- SNAP$ output is **archived and symbolicatable** (a file you can re-analyze),
  where an ODT session is ephemeral.
- ODT is **interactive** — you decide what to look at next based on what you
  see. SNAP$ is committed at build time.

## 3. Post-mortem dumps (PMD) — the task already died

Covered in full by `doc/pmd.md`. Enable with `/PM` at task-build
(or `INS /PMD=YES`, or `ABO /PMD`); the dump lands at `[1,4]<runname>.PMD`
where **`<runname>` is the running task name — the terminal name `TTnn` for an
interactively-run task**, not the `.TSK` name. Fetch → `pmd.py` → symbolicate
against the task's `.MAP`/`symbol-table.json`. The §5a/§5b trials show the
full path: fault reason + PS decode + a source-line backtrace via the JSR
stack scan and the existing `rsx11m_find_pc` resolver.

## 4. Live ODT — interactive task debugging

The DAP adapter and the `rsx11m_odt_*` tools. Launch under ODT (`MCR DEBUG TASK`), set
breakpoints, read/write registers and memory, single-step. Best when the
failure is reproducible and you can afford to halt at the point of interest.
Use the same `symbol-table.json` to translate addresses ↔ source.

## 5. XDT — kernel / privileged / driver

Faults in system-state code don't reach ODT. `doc/cda.md` §4.4
designs an XDT mode of the DAP adapter over the console (proxy-telnet)
transport, with the `X` → crash-dump → `cda.py` hand-off for post-mortem.

## 6. Generating a system crash dump under SIMH

To capture a whole-system dump (for `cda.py`, or as a fixture), attach a
scratch disk as the crash device — **not** the system disk — and drive the
crash driver. Verified end-to-end against the BL87 system:

1. **Attach a scratch crash volume** in the SIMH `.ini` (RL02 = `DL:`, holds
   the memory image with room to spare):

   ```
   set rl enable
   set rl3 rl02
   attach rl3 CRASH.dsk
   ```

2. **Arm the crash driver** in RSX, pointed at that unit (must not be the
   system disk):

   ```
   >SET /CRASHDEV=DL3:
   SET -- Crash device DL003: has been successfully loaded
   ```

3. **Trigger the crash** — e.g. drop to XDT and exit to the dump routine:

   ```
   XDT>x
   CRASH -- CONT WITH SCRATCH MEDIA ON DL003
   ```

4. **Continue past the driver's HALT — the step that's easy to miss.** That
   message is followed by a `HALT`; the dump only writes when you resume.
   Under an interactive SIMH console type `continue` (`c`) at `sim>`; under a
   non-interactive/buffered console (a container harness), the sim exits at the
   halt instead of waiting, so script the continuation right after `boot` in
   the `.ini`:

   ```
   boot rq0
   continue          ; runs when boot returns at the crash HALT -> writes the dump
   detach rl3        ; flush CRASH.dsk to the host file
   ```

   The driver dumps memory, then HALTs a second time = done.

5. **Verify** it's a real dump (not blank media):

   ```
   python3 -c "d=open('CRASH.dsk','rb').read(); print('nonzero KB:', sum(1 for b in d if b)//1024)"
   ```

   0 → the `continue` was missed; hundreds of KB → good.

6. **Fetch the matching `RSX11M.STB`** — mandatory for symbolication, and it
   must come over in **block mode** or the GSD won't parse (ASCII/record mode
   strips the FCS record-length words):

   ```
   ftp> cd [1,54]        ; the system UIC where RSX11M.STB lives
   ftp> bin              ; image type
   ftp> quote block      ; RSX block record mode — preserves FCS framing
   ftp> pas              ; passive data connection
   ftp> get rsx11m.stb
   ```

7. **Validate / analyze**: `python3 tools/cda.py CRASH.dsk info --stb rsx11m.stb`
   (or the `verify_dump.py` helper for the quick preflight). A valid dump
   reports `$CRDMP=1`, checksum OK, and `R5==$TKTCB`.

## Skill wiring

The `rsx11m-debug` skill selects a technique from the symptom and drives the
matching tools:

- *"add a trace"* → `.MSG` line, or a `SNAP$` point (offer the snippet).
- *"dump state at X without stopping"* → `SNAP$` instrumentation +
  build + fetch/analyze.
- *"it aborted"* → `rsx11m_pmd_fetch` (by TI: terminal / running name) →
  `rsx11m_pmd_analyze`.
- *"let me step through it"* → ODT launch.
- *"it crashed the system / it's a driver"* → XDT / CDA.

Snippets to ship alongside the existing Macro-11 set: `SNPBK$`, `SNAP$`, and a
`.MSG` trace line, so instrumenting a task is one completion away.
