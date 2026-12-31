// beta.rs - the probe's verify module (codegen side B).  score/score2
// are main -> beta known-answer shapes; round2/truncate16 are the back
// direction (beta -> alpha), the cross-module calls a split partition
// has to link.

use crate::alpha;

/// The fused multiply-add score: (a * b + c) ^ x, the abi_mix3 shape
/// with an extra xor fold.
pub fn score(a: u32, b: u32, c: u32, x: u32) -> u32 {
    (a * b + c) ^ x
}

/// The signed-argument score: a negative i16 sign-extended to u32,
/// scaled, decremented (the truncation/extension boundary).
pub fn score2(a: i16, b: u32, c: u32) -> u32 {
    (a as u32) * b - c
}

/// The back direction: alpha::mix applied twice (main -> beta ->
/// alpha; the second call is the cross-unit one when the partition
/// splits mix and this function apart).
pub fn round2(seed: u32) -> u32 {
    alpha::mix(alpha::mix(seed))
}

/// The back direction at the i16 boundary: alpha::mix's high word
/// truncated to i16 (beta -> alpha -> the truncation cast).
pub fn truncate16(seed: u32) -> i16 {
    (alpha::mix(seed) >> 16) as i16
}