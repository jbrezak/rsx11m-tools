# Rustic compiler patches

Two patches on top of `rustic-compiler/rust`, branch `rustic-1.94.1`
(commit `eb91ef4252f`). `tools/build-rustic-rsx.sh` applies them with
`git am` when the checkout sits at that commit, so no fork of the Rust
compiler is needed.

| Patch | Change |
|---|---|
| `0001-...pdp11-C-ABI-lowering...` | `callconv/pdp11.rs` and its dispatch arm: the C-ABI lowering for the pdp11 target |
| `0002-...no-host-link-dependencies...` | `dependency_format.rs`: pdp11 targets report no host link dependencies |

Apply by hand: `git am rust/rustic-patches/*.patch` in the rust checkout.
