// alpha.rs - the probe's compute module (codegen side A).  Everything
// here is pure computation on the qualified u32 surface (abiprobe's
// vocabulary); the cross-module calls are the point: main reaches in,
// and beta reaches back (round2/truncate16), so a split partition must
// link these calls cross-unit to run at all.

/// The mix chain: wrapping u32 mul/xor/logical-shr (the abiprobe
/// vocabulary - the operators with -Coverflow-checks=off).
pub fn mix(seed: u32) -> u32 {
    let mut a = seed * 3 ^ 0x9E3779B9;
    a = a ^ (a >> 4);
    a = a * 0x85EBCA6B;
    a ^ (a >> 7)
}

/// The byte fold: a pointer walk over `n` bytes at word address `p`
/// (no inherent pointer methods on this subset - the stackrs poff
/// pattern, usize arithmetic), each byte extended to u32 and folded
/// in through a wrapping multiply-add.
pub fn fold(p: *const u8, n: i32) -> u32 {
    let mut s: u32 = 0;
    let mut i: i32 = 0;
    while i < n {
        let b = unsafe { *((p as usize + i as usize) as *const u8) };
        s = s + b as u32 * 0x01010101;
        i += 1;
    }
    s
}