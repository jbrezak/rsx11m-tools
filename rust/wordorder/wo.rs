// Known-answer test for the approach-2 native scalar layout re-encode
// (rustc_codegen_c consts.rs, README open item 6): multi-word statics
// must emit the native xgcc image (high word first, LE within word),
// single-word/byte data must stay positional.
#![no_std]

pub static T32: u32 = 0x1234_5678;
pub static T64: u64 = 0x1122_3344_5566_7788;
pub static ARR32: [u32; 2] = [0x1234_5678, 0x9abc_def0];
pub static ARR16: [u16; 2] = [0x1234, 0x5678];
pub static BYTES: [u8; 4] = [1, 2, 3, 4];
pub static CH: char = 'A';
pub static NEG: i32 = -2;
pub static TUPLE: (u32, u16) = (0x1234_5678, 0x9abc);

static B: u8 = 7;
pub static REF: (u32, &'static u8) = (0x1234_5678, &B);

pub struct P {
    pub a: u32,
    pub b: u16,
}
pub static STRUCT: P = P {
    a: 0x1234_5678,
    b: 0x9abc,
};