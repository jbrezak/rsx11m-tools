# releasegen.py Design

<!-- toc -->

- [Purpose](#purpose)
- [Behaviour](#behaviour)
- [CLI Contract](#cli-contract)
- [Command](#command)
- [Options](#options)
- [Exit codes](#exit-codes)
- [Data Model Mapping](#data-model-mapping)
- [Release tree layout](#release-tree-layout)
- [File collection and copy rules](#file-collection-and-copy-rules)
- [Makefile handling](#makefile-handling)
- [Post-process behavior](#post-process-behavior)
- [Logging and summary](#logging-and-summary)
- [Python module layout](#python-module-layout)
- [Core functions](#core-functions)
- [Test Plan](#test-plan)
- [Unit tests](#unit-tests)
- [Integration tests](#integration-tests)
- [Review Checklist](#review-checklist)

<!-- /toc -->
## Purpose

`tools/releasegen.py` is a standalone Python utility that builds the release snapshot (without makefile emission).

Given a project `rsx11m.build.json`, it creates a local release snapshot tree that mirrors RSX remote-root grouping and contains:

- copied local build inputs (renamed to RSX-compatible lowercase filenames)
- outputs of target `hostBuild` commands (run before input collection, e.g. bundle targets that convert `README.md` to `readme.txt`)
- no generated or copied makefiles
- optional post-process command execution

## Behaviour



Semantics:

1. Group targets by normalized `remoteRoot`.
2. Create one subdirectory per group under release root.
3. Copy only local file inputs (skip RSX-resident paths containing `[` or `:`).
4. Rename copied files to `rsx_basename + lowercased extension`.
5. Do not generate or copy `makefile` in release output.
6. Run `targets[].hostBuild.command` (workspace root cwd) before collecting inputs, so `hostBuild.outputs` exist when copied; skippable with `--skip-hostbuild`.
7. Optionally run `model.release.postProcess` in release root.

## CLI Contract

## Command

`python tools/releasegen.py [options]`

## Options

- `--model <file>`
  - Path to build model JSON.
  - Default: `./rsx11m.build.json`

- `--workspace-root <dir>`
  - Workspace root for resolving relative model paths.
  - Default: current directory.

- `--release-root <dir>`
  - Output release directory root.
  - Default: `./.vscode/rsx11m/targets/release`

- `--run-postprocess`
  - Execute `model.release.postProcess` command after snapshot generation.
  - Default: false.

- `--skip-hostbuild`
  - Do not run target `hostBuild` commands before collecting inputs.
  - Default: false (hostBuild commands run).

- `--hostbuild-timeout <seconds>`
  - Per-target hostBuild timeout.
  - Default: 300.

- `--strict`
  - Fail on warnings (missing files, malformed entries).

- `--json`
  - Emit machine-readable JSON summary to stdout.

## Exit codes

- `0`: success
- `1`: runtime failure
- `2`: input/model validation failure

## Data Model Mapping

Use `rsx11m.build.json` fields relevant to release snapshot generation:

- `targets[].remoteRoot`
- `targets[].sources`
- `targets[].includeFiles`
- `targets[].additionalFiles`
- `targets[].hostBuild.command` (executed, cwd = workspace root)
- `targets[].hostBuild.outputs`
- `targets[].tkb.commandFile`
- `targets[].tkb.overlay`
- `release.postProcess`

## Release tree layout

Default root:

`./.vscode/rsx11m/targets/release`

Subdirectory naming from remote root:

- Extract bracket content from `DEVICE:[UIC]...` style roots.
- Lowercase and sanitize to `[a-z0-9._-]`, others replaced with `_`.
- Fallback if no brackets: remove device prefix and sanitize similarly.
- Empty result -> `root`.

Examples:

- `SY:[1,54]` -> `1_54`
- `DK0:[200,200]SRC` -> `200_200`

## File collection and copy rules

For each target in group, collect candidate file paths:

- `sources` (string entries only; ignore inline source-config objects)
- `includeFiles`
- `additionalFiles`
- `hostBuild.outputs`
- `tkb.commandFile`
- `tkb.overlay`

Filtering:

- Skip entries containing `[` or `:` (treated as RSX-resident, not local files).
- Resolve relative entries against workspace root.
- Dedupe by original spec (preserve order by first occurrence).

Copy destination name:

- `destName = lower(rsx_basename(src)) + lower(ext(src))`
- Example: `src/Hello.MAC` -> `<group>/hello.mac`

Missing file behavior:

- Record warning and continue.
- In `--strict`, treat as fatal.

## Makefile handling

`releasegen.py` must not generate or copy `makefile` files.

Makefile generation is owned by `tools/mkegen.py` and should be run as a separate workflow step when needed.

Implications:

- release snapshots from `releasegen.py` include release directories and copied input files only.
- no `<groupDir>/makefile` should be emitted by `releasegen.py`.
- no existing `makefile` should be copied into release directories by `releasegen.py`.

## Post-process behavior

If `--run-postprocess` and `model.release.postProcess` is non-empty:

- Execute command with cwd=`releaseRoot`
- Capture stdout/stderr
- Non-zero exit fails command
- Timeout configurable (default 5 minutes)

If `--run-postprocess` is not passed:

- Do not execute postprocess command
- Include skipped status in summary

## Logging and summary

Human-readable summary:

- release root path
- subdirectories created
- files copied count
- warnings count
- postprocess status

Optional JSON (`--json`):

```json
{
  "releaseRoot": "...",
  "subdirs": ["1_54", "200_200"],
  "files": [{"src":"src/hello.mac","dst":"1_54/hello.mac"}],
  "warnings": ["Local file not found: ..."],
  "hostBuilds": [
    {"target": "readme.txt", "command": "python3 tools/md2txt.py README.md build/host/readme.txt", "executed": true, "exitCode": 0, "timedOut": false}
  ],
  "postProcess": {
    "configured": true,
    "executed": true,
    "exitCode": 0
  }
}
```

## Python module layout

Preferred:

- `tools/releasegen.py` as a single self-contained script (CLI + core logic in one file).
- `tools/mkegen.py` remains a separate tool, invoked independently when makefile output is required.

Implementation note:

- Keep helper functions in the same file for maintainability, but do not split into additional `releasegen_*` modules.

## Core functions

- `remote_root_to_unix_name(remote_root: str) -> str`
- `collect_local_inputs(target: dict) -> list[str]`
- `build_release_tree(model: dict, release_root: Path, workspace_root: Path, strict: bool, config: str, run_host_builds: bool, host_build_timeout: int) -> ReleaseResult`
- `run_target_host_build(target: dict, workspace_root: Path, result: ReleaseResult, timeout_sec: int) -> None`
- `run_postprocess(cmd: str, cwd: Path, timeout_sec: int) -> CommandResult`

## Test Plan

## Unit tests

- remote root conversion/sanitization
- local-input filtering (`[`/`:` detection)
- destination filename derivation
- missing-file handling in normal vs strict mode

## Integration tests

1. Fixture model release snapshot:
   - verify directory creation and copied files
  - verify per-group `makefile` does not exist

2. Layout test:
   - check produced subdir names and the copied filename set for a fixed model

3. rsx11m-krb scenario:
   - run releasegen against the build model of a project that uses it
  - verify key artifact files are present and no makefiles are emitted

4. Postprocess execution:
   - success path with harmless command
   - failure path with non-zero command

## Review Checklist

- Uses Python only.
- Works from workspace root with defaults.
- Produces the documented release tree for directory and file copy behaviour.
- Does not generate or copy makefiles.
- Leaves makefile generation to `tools/mkegen.py`.
- Includes strict mode and machine-readable summary.
