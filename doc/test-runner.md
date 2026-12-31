# Target test runner (design and as-built)

`tools/rsxtest.py` runs the `tests` of an `rsx11m.build.json` model on a live RSX-11M-PLUS system and reports JUnit XML.
The models carry about 600 tests (smb 337, httpd 95, crypto 72, krb5 61, ssh 47, rmd 3, x11 1). The same runner is the
acceptance test for the native MKE makefiles (section 7).

<!-- toc -->

- [1. Requirements](#1-requirements)
- [2. Model](#2-model)
- [3. Design](#3-design)
  - [3.1 Structure](#31-structure)
  - [3.2 Decisions](#32-decisions)
  - [3.3 Staging](#33-staging)
  - [3.4 Failure handling](#34-failure-handling)
- [4. Usage](#4-usage)
- [5. Host-side driver suites](#5-host-side-driver-suites)
- [6. Verification and results (2026-12-23)](#6-verification-and-results-2026-12-23)
- [7. MKE acceptance test](#7-mke-acceptance-test)
- [8. Open items](#8-open-items)

<!-- /toc -->

## 1. Requirements

* Run a test from a model without any editor: selected by `TARGET[.TEST]` globs, serial, with a result per test.
* Stage the built tasks and the data files a test names onto the system, run the command, match output, clean up.
* Never put a secret on a command line or in a log.
* Results usable by CI and other tools (JUnit XML), with a log and a status file for each run.
* Reusable for host-side drivers (Python scripts) and for ctest.

## 2. Model

`targets[].tests[]` in `rsx11m.build.json`:

| Field | Meaning |
|---|---|
| `command` | what to run on the system (MCR or DCL) |
| `inputs` | files to stage with the test |
| `expect`, `failIf` | text that must or must not appear in the output |
| `expectHost` | host-side check run after the command |
| `timeoutMs` | per-test limit |
| `expectInput` | scripted interaction: `sendString`, `sendValue`, `hostCommand` |
| `setupHost`, `setupTarget`, `cleanupTarget`, `cleanupHost` | host and target steps before and after |

Model `variables` (with `secure`) are substituted into commands.

## 3. Design

### 3.1 Structure

* `rsxtest.py`: model reader, selection, serial runner, variables and secrets, interactions, JUnit and status reports,
  `--list`.
* `rsxtelnet.py`: telnet transport (login `hel user/pwd`, prompt detection, idle wait) and the crash recognizer
  (`parse_crash_output`).
* FTP transport for staging; `file://` copies when the volume is mounted on the host.
* `rsxhost.py` (also `rsxtest.py --scripts DIR`): host-side driver suites.

### 3.2 Decisions

* **Results: JUnit XML.** One `<testsuite>` per target, one `<testcase>` per test (`classname` is the target, `name` the
  test), `<failure>` with expected and actual text, `<system-out>` with the session log (secrets redacted). A
  `status.json` is written while a run is in progress, for live state; JUnit is the final record.
* **One session at a time.** The runner is serial; tests share the remote system's state and parallel logins overload
  telnetd.
* **Secrets and target configuration come from the environment**: `TARGET_HOST`, `TARGET_USER`, `TARGET_PASSWORD`,
  `TARGET_TELNET_PORT`, `TARGET_COMMAND_TIMEOUT`, `TARGET_TRANSPORT`, `TARGET_FILES`, `TARGET_RESULTS_DIR`, `TARGET_TESTDIR`,
  and `TARGET_VAR_<NAME>` for the model's secure variables. A mode-600, gitignored `target.env` in the project's root or
  its parent is the usual source (refused if group or world readable); a variable already in the environment wins.
  Secrets are masked by whole word in logs and reports.
* **Transports by URL scheme**, per target or test: command channel `telnet://host:port` (an `ssh://` form is reserved);
  file copy `ftp://host`, or `file:///mount/point` when the volume is mounted. The runner maps `SY:[DIR]NAME.EXT` to the
  URL by the same lower-case, six-digit-UIC rules as `mktree.py`.
* **No unmount for `file://`:** the runner calls `sync()` after the setup copies and before the command.
* **Results directory** `<root>/test-results/` (gitignored with `target.env`): `junit/<target>.xml`, `logs/run-<stamp>.log`,
  `status/run.status.json`, `artifacts/<target>.<test>/` (files fetched from the target, crash dumps).

### 3.3 Staging

Each target's task, and the `.cmd`/`.dat` files its tests name, are copied from the build tree into `LB:[TESTME]` (over the
mount, or FTP with `bin` and `quote block` when the mount fails), then copied contiguous on the system
(`PIP x.tsk/co/nv=x.tsk;1`): a file written through the mount or FTP is not contiguous and `RUN` refuses it. Command files
that a test names are searched in the build tree and the project sources, and `@file` references inside them are followed.
Staging happens before `setupTarget`. Paths that name an installed copy (`SY:[CRYPTO]DNSUPD`) are redirected to the staged
one. The scratch directory is emptied after each target and removed at the end. A binary upload leaves FTP in BLOCK mode,
so `STRU F` is sent before any text file. A tree with nothing to stage is refused.

### 3.4 Failure handling

"Task active" is retried; MCR error lines are detected; the error line reported is the system's, not the echoed command.
A failed or crashed test fetches new `.PMD` files from `[1,4]` into the artifacts directory. A dropped telnet session is
retried once by the host-driver runner.

## 4. Usage

```
rsxtest.py [--model M] [--root R] [--env-file F] [--results D] [--tree T] [--testdir D] [--keep] [--list] [TARGET[.TEST] ...]
```

A build root can wrap this with scripts of its own (`xtest`, `xresults`: latest run, `--history`, `--failed`).

## 5. Host-side driver suites

`tools/rsxhost.py` runs a directory of Python drivers one at a time (`rsxtest.py --scripts DIR` is the same
entry point). It finds the scripts that print `RESULT:`, maps
`TARGET_*` to the `TARGET_*`/`XCAP_*` variables they read (the display host is detected from this machine's address as the
target sees it), kills only an overrunning driver's own process group, notes a change to the X resource database, and
reports the way `rsxtest.py` does, so the extension shows GUI runs and model runs alike:

* **the target lock** (`target.lock` next to the results directory, shared with `xtest`): taken before the first session,
  released on every exit path; a held lock stops the run with exit status 3 and names the holder (`--wait SECONDS` waits);
* **`junit/<dir>.xml`** per directory, `status/run.status.json` (state, current target and test, `startedAt`, the runner's
  identity), `summary.json` and the session log;
* **cancel**: SIGINT or SIGTERM stops the running driver (its process group), writes the files with state `cancelled`
  and `interrupted: true`, and releases the lock;
* **preconditions**: `defaults.requires.mounted` in `suite.json` lists devices that must be mounted on the target. The
  runner checks them (`DEV dev:`) before the first driver and refuses the run with exit status 2 if one is missing, naming it;
  it never mounts anything.

`suite.json` in the scripts directory tunes the run:

```json
{"defaults": {"timeoutSec": 560, "retries": 1, "requires": {"mounted": ["DU0:", "DU1:", "SM0:"]}},
 "scripts": {"rsxterm/vt-screens": {"skip": "needs a directory argument"},
             "rsxterm/snap": {"knownFailure": "depends on the monitor layout"},
             "xfv/content": {"timeoutSec": 900}}}
```

A driver marked `knownFailure` is reported as skipped when it fails (and noted when it unexpectedly passes). A driver
that needs a position check on a multi-monitor display compares the position the program asked for (`WM_NORMAL_HINTS`), not
the window manager's placement.

## 6. Verification and results (2026-12-23)

* `tests/test_rsxtest.py` runs the runner against a fake transport.
* crypto 72/72 with link11-built tasks; ssh `test*`/`tst*` 11/11; smb host-less `test*`/`tst*` 51 of 61 (`tstrms` passes
  after link11 learned the overlay run-time tables for a non-overlaid task that links an overlaid resident library);
  httpd BP2 tasks all pass, including the 35 wwwd/wwsd tests.
* Not run: ssh and sshd targets (password needed) and the smb groups that disturb the mount or need another host
  (`smbd`, `smbacp` loop, `tstslt`, `tstohld`, `tstlbn`, `tstlbu`, `tstsesk`).

## 7. MKE acceptance test

Load the tree on an RSX system, run `MKE` per split, then compare outputs with the cross build: a test with `setupHost`
(stage and upload), `command` (`MKE ...`) and a host-side compare in `expectHost`. It is a model entry, not a new tool.

## 8. Open items

* Symbol resolution of a crash address in the report, and ODT bootstrap (`g`).
* An `ssh` command transport.
* Tests that need a particular remote state (installed packages, running tasks) should declare it, not assume it.
* A retention policy for JUnit files and logs.
* A ctest generator that calls `rsxtest.py` directly.
