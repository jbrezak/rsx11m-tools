# mkegen.py Design

<!-- toc -->

- [Purpose](#purpose)
- [Scope](#scope)
- [CLI Contract](#cli-contract)
- [Command](#command)
- [Options](#options)
- [Output Defaults](#output-defaults)
- [File Format and Compatibility Rules](#file-format-and-compatibility-rules)
- [MKE parsing assumptions](#mke-parsing-assumptions)
- [Hard line-length policy](#hard-line-length-policy)
- [Long dependency strategy](#long-dependency-strategy)
- [Shared include lists](#shared-include-lists)
- [Several makefiles](#several-makefiles)
- [Data Mapping from rsx11m.build.json](#data-mapping-from-rsx11mbuildjson)
- [Targets](#targets)
- [Source rules](#source-rules)
- [Libraries](#libraries)
- [Dependencies](#dependencies)
- [Config overlay behavior](#config-overlay-behavior)
- [Generated Structure](#generated-structure)
- [Clean rule](#clean-rule)
- [Determinism and Validation](#determinism-and-validation)
- [Python Implementation Sketch](#python-implementation-sketch)
- [File layout](#file-layout)
- [Core functions](#core-functions)
- [CLI parsing](#cli-parsing)
- [Exit codes](#exit-codes)
- [Test Plan](#test-plan)
- [Review Checklist](#review-checklist)

<!-- /toc -->
## Purpose

`tools/mkegen.py` is a standalone Python utility that reads `rsx11m.build.json` and generates an RSX-11M MKE-compatible makefile.

The generator is self-contained and needs only Python 3.

## Scope

- Input: project `rsx11m.build.json`
- Output: MKE makefile text
- Build config awareness: selects config overlays by name (for example `DBG`, `PROD`, `REL`)
- Dependency graph emission for all model targets by default
- MKE-safe line formatting and variable chunking for long dependency lists

## CLI Contract

## Command

`python tools/mkegen.py [options]`

## Options

- `--model <file>`
  - Path to build model JSON.
  - Default: `./rsx11m.build.json`

- `--config <name>`
  - Build config name to apply (case-insensitive).
  - Examples: `DBG`, `PROD`, `REL`.
  - Default: no config override.

- `--workspace-root <dir>`
  - Optional workspace root used for resolving relative references when needed.
  - Default: current directory.

- `--outputRoot <dir>`
  - Output root for per-remoteRoot makefiles.
  - Writes each makefile as `<outputRoot>/<remoteRootName>/makefile`.

- `--stdout`
  - Print generated makefile to stdout instead of writing a file.

- `--target <name>` (or `--targets <name1,name2,...>`; may be repeated)
  - Emit only the named targets and everything they depend on, through
    `dependsOn`, into one self-contained `<first name>.mke` (no `clean`).
    Build it with `MKE/MAKEFILE:<name>.MKE`.
  - A target's `makefile` field is ignored here.
  - If omitted, emit all model targets.

- `--strict`
  - Fail on warnings that are normally non-fatal.

## Output Defaults

- Default output files are `makefile.<remoteRootName>` in the current working directory.
- If `--outputRoot <dir>` is supplied, write one makefile per remoteRoot under that directory.

## File Format and Compatibility Rules

## MKE parsing assumptions

Based on current project behavior and `docs/MKE.DOC`:

- Non-command lines start in column 1.
- Command lines are whitespace-indented.
- Backslash continuation is supported.
- `$(VAR)` substitutions are supported.

## Hard line-length policy

- Non-command physical lines must be `<= 72` characters.
- Command lines are not line-limited by this policy.
- For long dependency lists, generator must use variable chunking (`ALLn`, `DEPn`) to stay within limits.

## Long dependency strategy

For a long dependency rule, emit variables first, then the rule with references.

Example pattern:

```makefile
DEP1 = A.OBJ B.OBJ C.OBJ
DEP2 = D.OBJ E.OBJ

MYLIB.OLB: $(DEP1) $(DEP2)
	LBR MYLIB.OLB/CR
```

This avoids overlong raw dependency lines and reduces parser issues seen on target MKE runs.

## Shared include lists

A target's `includeFiles` apply to every one of its objects.  A list of four or
more files that more than one rule depends on is written once, as `INCn`
variables, and each rule names the variables.  This keeps the makefile small:
MKE fails with "No virtual storage available" on a large one.

## Several makefiles

A target may name a makefile: `"makefile": "tests"`.  Its rules then go to
`tests.mke` (in the `--outputRoot` directory if one is given), and the other
targets stay in the default makefile.  Only the default makefile has `clean`.
A file has rules only for its own targets, so what they depend on from another
file must be built first; then:

    MKE
    MKE/MAKEFILE:TESTS.MKE

`mkegen.py` is the only MKE generator.

## Data Mapping from rsx11m.build.json

## Targets

Each model target contributes one primary artifact rule:

- `task`/`common` -> `.TSK`
- `olb` -> `.OLB`
- `mlb` -> `.MLB`
- `bundle` -> no primary artifact rule

## Source rules

For each source file:

- `.MAC` and macro-like sources -> `MAC`
- `.B2S`/`.BAS`/`.BP2` -> `BP2`
- `.C` -> `CC`
- `.F`/`.FOR`/`.F77` -> `FOR`

Object naming behavior follows existing model conventions:

- source base name -> `<BASE>.OBJ`
- special single-source task/common mapping may use target-based object naming if consistent with existing behavior

## Libraries

- `libraries[].type == "mlb"` -> emit `LBR <file>/CR::::MAC` and replacement commands
- `libraries[].type == "olb"` -> emit `LBR <file>/CR` and replacement commands

## Dependencies

- Include explicit `dependsOn`
- Resolve dependency names to target outputs or library outputs
- Dedupe case-insensitively while preserving first-seen order

## Config overlay behavior

When `--config <name>` is provided:

- Apply per-target `configs[NAME]` overrides where present
- Overlay target-level defaults with config-level values
- Keep behavior deterministic regardless of input order

## Generated Structure

1. Banner comment
2. `ALLn` variable definitions (as needed)
3. `all:` rule
4. Object/source rules
5. Library rules
6. Task/common rules
7. `clean:` rule

## Clean rule

Emit cleanup of common intermediates:

- `*.OBJ`
- `*.LST`
- `*.MAP`

## Determinism and Validation

Generator output must be deterministic for the same inputs.

Validation checks:

- JSON parse and schema-shape checks
- Duplicate target names rejected
- Duplicate library names rejected
- Non-command line length `<= 72`
- No unresolved dependency references when in strict mode

## Python Implementation Sketch

## File layout

- `tools/mkegen.py` (single-file first implementation)
- optional refactor later: split into model, render and resolve modules

## Core functions

- `load_model(path) -> dict`
- `select_config(target, config_name) -> dict`
- `resolve_outputs(model) -> maps`
- `emit_rules(model, config_name) -> list[str]`
- `wrap_header_with_deps(header, deps, max_len=72) -> list[str]`
- `chunk_deps_as_vars(prefix, deps, max_len=72) -> (var_lines, refs)`
- `write_output(path, content)`

## CLI parsing

Use `argparse`.

Pseudo:

```python
parser = argparse.ArgumentParser()
parser.add_argument("--model", default="rsx11m.build.json")
parser.add_argument("--config")
parser.add_argument("--workspace-root", default=".")
parser.add_argument("--outputRoot")
parser.add_argument("--stdout", action="store_true")
parser.add_argument("--targets")
parser.add_argument("--strict", action="store_true")
args = parser.parse_args()

if args.outputRoot:
  out_path = f"{args.outputRoot}/<remoteRootName>/makefile"
else:
  out_path = "makefile.<remoteRootName>"
```

## Exit codes

- `0`: success
- `1`: runtime/generation error
- `2`: invalid input/model/schema

## Test Plan

- Unit tests for line wrapping and var chunking
- Fixture tests using existing model fixtures
- Regression test for long KRB5-style dependency chains
- Verify default output path behavior (`makefile.<remoteRootName>`)
- Verify `--outputRoot` directory output behavior

## Review Checklist

- Python-only implementation (no TS runtime dependency)
- Default output files are `makefile.<remoteRootName>` in cwd
- `--outputRoot <dir>` writes per-remoteRoot makefiles under named subdirectories
- Config selection (`DBG`/`PROD`/`REL`) is applied consistently
- Produced MKE file is accepted by target MKE parser
