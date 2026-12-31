//! The RSX-11M/PDP-11 target core subset (handoff R2: "genuine no_std
//! hello + cprobe using target core subset").
//!
//! Compiled with `--crate-name core`, so downstream crates are genuine
//! `#![no_std]` crates: rustc's implicit `extern crate core` resolves to
//! this crate's rmeta and `core::` paths type-check against the subset.
//! The code itself is the exported C (rsx11m-tools pipeline links it);
//! the rmeta is retained on the host per handoff section 3 ("retain crate
//! metadata separate from RSX object production").
//!
//! This is the minicore pattern (rust tests/auxiliary/minicore.rs) scaled
//! to what the R2 hello/cprobe crates use.  Full library/core
//! qualification - i128, fmt, atomics, staged_api - is R3 territory.
//!
//! Lang-item rules:
//!   - this crate owns every lang item it defines; downstream crates must
//!     not redefine them (E0152 duplicate lang item);
//!   - operator traits use the blanket-generic dummy-impl shape R1
//!     established: concrete impls are codegen'd even when never called
//!     (the C backend emits every concrete function), while blanket
//!     generics monomorphize only on use and never reach C.  Primitive
//!     arithmetic lowers to MIR binops and never calls through these
//!     traits; the traits exist to satisfy typeck (E0369 without them).
//!   - operator traits take exactly one generic argument (E0718 shape).

#![no_core]
#![feature(no_core, lang_items, auto_traits, intrinsics, rustc_attrs)]
#![allow(internal_features)]

// R3 additions: the minicore intrinsic-declaration pattern
// (tests/auxiliary/minicore.rs) for the handful of intrinsics the
// subset itself needs (fat-pointer transmute in the slice-access
// helpers below).  Bodyless #[rustc_intrinsic] fns - the compiler
// supplies the operation; nothing here is codegen'd from the subset.
pub mod mem {
    #[rustc_nounwind]
    #[rustc_intrinsic]
    pub unsafe fn transmute<Src, Dst>(src: Src) -> Dst;

    #[rustc_nounwind]
    #[rustc_intrinsic]
    pub const fn size_of<T>() -> usize;

    // R4 addition: align_of joins size_of in the intrinsic-declaration
    // set (the SizedTypeProperties pattern below needs both).
    #[rustc_nounwind]
    #[rustc_intrinsic]
    pub const fn align_of<T>() -> usize;
}

// R4 addition: the SizedTypeProperties lang-item path - the same shape
// real core carries (library/core/src/mem/mod.rs) and the codegen-gcc
// minicore example (rustc_codegen_gcc/example/mini_core.rs).  rustc's
// layout machinery resolves size_of/align_of through the
// mem_size_const/mem_align_const lang items, not through the
// intrinsic-declared fns above: a downstream crate whose MIR build
// queries alignment (any memory operation in a crate with a
// #[panic_handler], measured at R4) fails with "requires
// mem_align_const lang_item" without this.  The private trait + blanket
// impl is the minicore pattern; nothing here is codegen'd.
trait SizedTypeProperties: Sized {
    #[lang = "mem_size_const"]
    const SIZE: usize = mem::size_of::<Self>();

    #[lang = "mem_align_const"]
    const ALIGN: usize = mem::align_of::<Self>();
}

impl<T> SizedTypeProperties for T {}

// --- sized chain (mirrors core::marker; the PointeeSized lang item must
//     exist because bounds lowering requires it even though the bound is
//     stripped during lowering) ---

#[lang = "pointee_sized"]
pub trait PointeeSized {}

#[lang = "meta_sized"]
pub trait MetaSized: PointeeSized {}

#[lang = "sized"]
pub trait Sized: MetaSized {}

// --- unsizing (R7a): the `&dyn Trait` coercion machinery, the
//     minicore pattern (rustc_codegen_gcc's example/mini_core.rs:37-58,
//     rust tests/auxiliary/minicore.rs:258-264).  The Unsize/
//     CoerceUnsized lang items plus the reference impl are what rustc's
//     coercion pass resolves for `&T -> &dyn Trait`; PointeeSized (the
//     sized chain above) is the bound both reference.  The bodies are
//     empty markers - nothing here is codegen'd; the compiler supplies
//     the vtable and the fat-pointer construction. ---

#[lang = "unsize"]
pub trait Unsize<T: PointeeSized>: PointeeSized {}

#[lang = "coerce_unsized"]
pub trait CoerceUnsized<T: PointeeSized> {}

impl<'a, 'b: 'a, T: PointeeSized + Unsize<U>, U: PointeeSized> CoerceUnsized<&'a U> for &'b T {}
impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized> CoerceUnsized<&'a mut U> for &'a mut T {}

// DispatchFromDyn: rustc's dyn-compatibility check (rustc_trait_selection
// src/traits/dyn_compatibility.rs:594) requires the `unsize` AND
// `dispatch_from_dyn` lang items to exist before it will accept a `&self`/
// `&mut self` receiver as dispatchable - without it every method reads
// "self parameter cannot be dispatched on" (E0038), measured at R7a.  The
// obligation it discharges is `Receiver: DispatchFromDyn<Receiver[Self => U]>`
// under `Self: Unsize<U>`, so the reference impls below are the ones that
// must resolve (mini_core.rs:48-58).
#[lang = "dispatch_from_dyn"]
pub trait DispatchFromDyn<T> {}

impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized> DispatchFromDyn<&'a U> for &'a T {}
impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized> DispatchFromDyn<&'a mut U> for &'a mut T {}

// Reference receivers (&self/&mut T trait methods, e.g. PartialEq::eq)
// require this lang item in the minicore pattern (rustc's receiver
// handling); minicore.rs carries the same two impls.
#[lang = "legacy_receiver"]
pub trait LegacyReceiver {}

impl<T: PointeeSized> LegacyReceiver for &T {}
impl<T: PointeeSized> LegacyReceiver for &mut T {}

// --- copy: the current rustc's builtin copy rules deliberately exclude
//     integers ("Implementations provided in libcore"), so each integer
//     type the probes pass around gets an explicit impl ---

#[lang = "copy"]
pub trait Copy: Sized {}

impl Copy for i8 {}
impl Copy for u8 {}
impl Copy for i16 {}
impl Copy for u16 {}
impl Copy for i32 {}
impl Copy for u32 {}
impl Copy for i64 {}
impl Copy for u64 {}
impl Copy for isize {}
impl Copy for usize {}
impl Copy for bool {}

// arrays of Copy types are Copy (library/core/src/array/mod.rs carries
// the same impl - it is not a builtin rule)
impl<T: Copy, const N: usize> Copy for [T; N] {}

// raw pointers are Copy (minicore carries the same impls; the R3
// helpers copy pointers between locals freely)
impl<T: PointeeSized> Copy for *const T {}
impl<T: PointeeSized> Copy for *mut T {}

// Drop glue for any type that needs it (minicore carries the same empty
// generic fn; it monomorphizes only where drop glue actually calls it -
// the R2 crates are Copy/pointer-only and never do, but rustc requires
// the lang item to exist once any drop glue is generated).
#[lang = "drop_in_place"]
pub fn drop_in_place<T>(_: *mut T) {}

// --- sync: statics must be Sync (the static check requires the lang
//     item); core declares it an auto trait so every type whose parts
//     are Sync is Sync structurally - u8/i16 statics need no explicit
//     impls.  auto_traits is unstable in this rustc, hence the feature
//     gate above (the subset compiles under RUSTC_BOOTSTRAP=1 anyway). ---

#[lang = "sync"]
pub unsafe auto trait Sync {}

// --- freeze: the transmute validity check (rustc_transmute's
//     Condition::Immutable for reference-shaped transmutes) resolves
//     this via require_lang_item, so a minicore that offers transmute
//     must carry it too.  Upstream core declares it the same way ---

#[lang = "freeze"]
pub unsafe auto trait Freeze {}

// --- Option: the real core defines it in core::option; the subset
//     defines it at the crate root (PartialOrd::partial_cmp returns it,
//     and the downstream checked-operation helpers use it).  A plain
//     enum - no lang item - so match behavior is the compiler's builtin
//     enum rules. ---

pub enum Option<T> {
    Some(T),
    None,
}
impl<T: Copy> Copy for Option<T> {}

// --- Result (stackrs/M1 addition, gap 1): a plain enum, same shape as
//     Option above - no lang item.  The `?` operator is deliberately
//     absent: it lowers through the Try lang-item family (try,
//     from_residual, residual, plus ControlFlow), which this subset does
//     not carry yet; downstream code propagates with explicit match.
//     The methods are inherent on the enum and generic, so they
//     monomorphize only where a downstream crate uses them - nothing
//     here reaches the subset's exported C on its own.  Result is not
//     re-exported through the prelude (the v1 module stays empty);
//     downstream crates import it as core::Result::{self, Ok, Err}. ---

pub enum Result<T, E> {
    Ok(T),
    Err(E),
}
impl<T: Copy, E: Copy> Copy for Result<T, E> {}

// Variant paths are qualified throughout, the subset's Option idiom
// (a #![no_core] crate has no prelude to bring Some/None/Ok/Err into
// scope; real core's result.rs leans on its own prelude import).
impl<T, E> Result<T, E> {
    pub fn is_ok(&self) -> bool {
        match self {
            Result::Ok(_) => true,
            Result::Err(_) => false,
        }
    }
    pub fn is_err(&self) -> bool {
        match self {
            Result::Ok(_) => false,
            Result::Err(_) => true,
        }
    }
    pub fn ok(self) -> Option<T> {
        match self {
            Result::Ok(v) => Option::Some(v),
            Result::Err(_) => Option::None,
        }
    }
    pub fn err(self) -> Option<E> {
        match self {
            Result::Ok(_) => Option::None,
            Result::Err(e) => Option::Some(e),
        }
    }
    pub fn unwrap_or(self, default: T) -> T {
        match self {
            Result::Ok(v) => v,
            Result::Err(_) => default,
        }
    }
    pub fn map<U>(self, f: fn(T) -> U) -> Result<U, E> {
        match self {
            Result::Ok(v) => Result::Ok(f(v)),
            Result::Err(e) => Result::Err(e),
        }
    }
    pub fn and_then<U>(self, f: fn(T) -> Result<U, E>) -> Result<U, E> {
        match self {
            Result::Ok(v) => f(v),
            Result::Err(e) => Result::Err(e),
        }
    }
}

// --- equality: `==`/`!=` on primitives type-check through the PartialEq
//     lang item (rustc_hir_typeck op resolution), exactly like the
//     arithmetic operators; primitive comparisons lower to MIR binops
//     and never call through the trait ---

#[lang = "eq"]
pub trait PartialEq<Rhs = Self> {
    fn eq(&self, other: &Rhs) -> bool;
    fn ne(&self, other: &Rhs) -> bool {
        !self.eq(other)
    }
}

impl<T> PartialEq<T> for T {
    fn eq(&self, _other: &T) -> bool {
        true
    }
    fn ne(&self, _other: &T) -> bool {
        false
    }
}

// --- ordering: `<`/`>`/`<=`/`>=` on primitives type-check through the
//     PartialOrd lang item exactly like the arithmetic operators;
//     primitive comparisons lower to MIR binops and never call through
//     the trait.  Ordering's lang name is "Ordering" (capital O, per
//     minicore and library/core) and its discriminants match core's
//     repr(i8) layout.  The blanket dummy bodies are never called. ---

#[lang = "Ordering"]
#[repr(i8)]
pub enum Ordering {
    Less = -1,
    Equal = 0,
    Greater = 1,
}

impl Copy for Ordering {}

#[lang = "partial_ord"]
pub trait PartialOrd<Rhs = Self>: PartialEq<Rhs> {
    fn partial_cmp(&self, other: &Rhs) -> Option<Ordering>;
    fn lt(&self, other: &Rhs) -> bool;
    fn le(&self, other: &Rhs) -> bool;
    fn gt(&self, other: &Rhs) -> bool;
    fn ge(&self, other: &Rhs) -> bool;
}

impl<T> PartialOrd<T> for T {
    fn partial_cmp(&self, _other: &T) -> Option<Ordering> {
        Option::None
    }
    fn lt(&self, _other: &T) -> bool {
        false
    }
    fn le(&self, _other: &T) -> bool {
        false
    }
    fn gt(&self, _other: &T) -> bool {
        false
    }
    fn ge(&self, _other: &T) -> bool {
        false
    }
}

// --- operator traits (minicore shape) ---

#[lang = "add"]
pub trait Add<Rhs = Self> {
    type Output;
    fn add(self, rhs: Rhs) -> Self::Output;
}

impl<T> Add<T> for T {
    type Output = T;
    fn add(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "sub"]
pub trait Sub<Rhs = Self> {
    type Output;
    fn sub(self, rhs: Rhs) -> Self::Output;
}

impl<T> Sub<T> for T {
    type Output = T;
    fn sub(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "mul"]
pub trait Mul<Rhs = Self> {
    type Output;
    fn mul(self, rhs: Rhs) -> Self::Output;
}

impl<T> Mul<T> for T {
    type Output = T;
    fn mul(self, _rhs: T) -> T {
        loop {}
    }
}

// Unary `!` on bool (PartialEq::ne's default body and any probe check)
// and unary `-` on signed integers (negative literals, e.g. the QIO
// no-DPB sentinel); GenericRequirement::Exact(0) - no generic argument
// (lang_items.rs).
#[lang = "not"]
pub trait Not {
    type Output;
    fn not(self) -> Self::Output;
}

impl<T> Not for T {
    type Output = T;
    fn not(self) -> T {
        loop {}
    }
}

#[lang = "neg"]
pub trait Neg {
    type Output;
    fn neg(self) -> Self::Output;
}

impl<T> Neg for T {
    type Output = T;
    fn neg(self) -> T {
        loop {}
    }
}

// --- bitwise and shift operators (same minicore shape as the
//     arithmetic traits: one generic argument, blanket dummy impls -
//     primitive operators lower to MIR binops and never call through
//     these traits).  The real core's shift traits take a u32 RHS on
//     primitives; the blanket impl here lets the shift literal unify
//     with the operand type, which is all typeck needs (the MIR binop
//     carries the value). ---

#[lang = "bitand"]
pub trait BitAnd<Rhs = Self> {
    type Output;
    fn bitand(self, rhs: Rhs) -> Self::Output;
}

impl<T> BitAnd<T> for T {
    type Output = T;
    fn bitand(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "bitor"]
pub trait BitOr<Rhs = Self> {
    type Output;
    fn bitor(self, rhs: Rhs) -> Self::Output;
}

impl<T> BitOr<T> for T {
    type Output = T;
    fn bitor(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "bitxor"]
pub trait BitXor<Rhs = Self> {
    type Output;
    fn bitxor(self, rhs: Rhs) -> Self::Output;
}

impl<T> BitXor<T> for T {
    type Output = T;
    fn bitxor(self, _rhs: T) -> T {
        loop {}
    }
}

// Method names are typeck's canonical operator symbols
// (rustc_hir_typeck/src/op.rs: sym::shl / sym::shr), not library/core's
// shift_left/shift_right: operator resolution looks the method up by the
// canonical name and bugs out ("expected associated item for operator
// trait") when it is absent.
#[lang = "shl"]
pub trait Shl<Rhs = Self> {
    type Output;
    fn shl(self, rhs: Rhs) -> Self::Output;
}

impl<T> Shl<T> for T {
    type Output = T;
    fn shl(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "shr"]
pub trait Shr<Rhs = Self> {
    type Output;
    fn shr(self, rhs: Rhs) -> Self::Output;
}

impl<T> Shr<T> for T {
    type Output = T;
    fn shr(self, _rhs: T) -> T {
        loop {}
    }
}

// --- division and remainder (typeck canonical names div/rem; the
//     generated C's `/` and `%` resolve through GCC.OLB's rsxlib
//     libgcc helpers - __udivhi3 & co - on this target) ---

#[lang = "div"]
pub trait Div<Rhs = Self> {
    type Output;
    fn div(self, rhs: Rhs) -> Self::Output;
}

impl<T> Div<T> for T {
    type Output = T;
    fn div(self, _rhs: T) -> T {
        loop {}
    }
}

#[lang = "rem"]
pub trait Rem<Rhs = Self> {
    type Output;
    fn rem(self, rhs: Rhs) -> Self::Output;
}

impl<T> Rem<T> for T {
    type Output = T;
    fn rem(self, _rhs: T) -> T {
        loop {}
    }
}

// --- compound assignment (typeck canonical names *_assign; the MIR
//     lowers primitive += to Assign(BinOp) and never calls through
//     these traits - they exist for operator resolution, same shape
//     as library/core's) ---

macro_rules! assign_op {
    ($trait:ident, $lang:literal, $method:ident) => {
        #[lang = $lang]
        pub trait $trait<Rhs = Self> {
            fn $method(&mut self, rhs: Rhs);
        }
        impl<T> $trait<T> for T {
            fn $method(&mut self, _rhs: T) {
                loop {}
            }
        }
    };
}

assign_op!(AddAssign, "add_assign", add_assign);
assign_op!(SubAssign, "sub_assign", sub_assign);
assign_op!(MulAssign, "mul_assign", mul_assign);
assign_op!(DivAssign, "div_assign", div_assign);
assign_op!(RemAssign, "rem_assign", rem_assign);
assign_op!(BitXorAssign, "bitxor_assign", bitxor_assign);
assign_op!(BitAndAssign, "bitand_assign", bitand_assign);
assign_op!(BitOrAssign, "bitor_assign", bitor_assign);
assign_op!(ShlAssign, "shl_assign", shl_assign);
assign_op!(ShrAssign, "shr_assign", shr_assign);

// --- panic helpers for compiler-generated assertions (the
//     overflow-checks=on Assert branches and div/rem-by-zero checks).
//     library/core defines these via the panic_const! macro as
//     argument-less `const fn ... -> !`; the subset's bodies diverge -
//     a clean panic/exit path is R4's rsx11m-rt work.  The R3 probe
//     keeps every checked operation in range, so none of these ever
//     runs on target. ---

// (Written out plainly: stringify! is itself a core macro and does not
// exist inside a #![no_core] crate.)
#[track_caller]
#[lang = "panic_const_add_overflow"]
pub const fn panic_const_add_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_sub_overflow"]
pub const fn panic_const_sub_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_mul_overflow"]
pub const fn panic_const_mul_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_div_overflow"]
pub const fn panic_const_div_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_rem_overflow"]
pub const fn panic_const_rem_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_neg_overflow"]
pub const fn panic_const_neg_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_shl_overflow"]
pub const fn panic_const_shl_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_shr_overflow"]
pub const fn panic_const_shr_overflow() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_div_by_zero"]
pub const fn panic_const_div_by_zero() -> ! {
    loop {}
}

#[track_caller]
#[lang = "panic_const_rem_by_zero"]
pub const fn panic_const_rem_by_zero() -> ! {
    loop {}
}

// R4 additions: the pointer-panic lang items (real core:
// library/core/src/panicking.rs).  With a downstream #[panic_handler]
// present, rustc's CheckAlignment/CheckNull MIR passes instrument raw
// pointer dereferences and resolve these lang items; without them the
// crate fails with "requires panic_misaligned_pointer_dereference
// lang_item" (measured at R4).  The bodies diverge like the
// panic_const_* set above - in the R4 profile every dereference is
// word-aligned by construction, so none can run on target.
// Attributes mirror real core: track_caller throughout, nounwind on
// the two the MIR passes call (they require no-unwind).

#[track_caller]
#[lang = "panic_bounds_check"]
pub fn panic_bounds_check(_index: usize, _len: usize) -> ! {
    loop {}
}

#[track_caller]
#[rustc_nounwind]
#[lang = "panic_misaligned_pointer_dereference"]
pub fn panic_misaligned_pointer_dereference(_required: usize, _found: usize) -> ! {
    loop {}
}

#[track_caller]
#[rustc_nounwind]
#[lang = "panic_null_pointer_dereference"]
pub fn panic_null_pointer_dereference() -> ! {
    loop {}
}

// --- panic plumbing (panic = abort, no unwinding) ---

// PhantomData and Location support the panic_location lang item below:
// with -Coverflow-checks=on every checked arithmetic op lowers to a MIR
// Assert whose panic path constructs a Location (file/line/col) - the
// lang item must exist even though the subset's panic bodies diverge.
// Shapes follow minicore (PhantomData) and library/core/src/panic/
// location.rs + ptr/non_null.rs (Location, NonNull).
#[lang = "phantom_data"]
pub struct PhantomData<T: PointeeSized>;
impl<T: PointeeSized> Copy for PhantomData<T> {}

pub struct NonNull<T: PointeeSized> {
    pointer: *const T,
}

#[lang = "panic_location"]
pub struct Location<'a> {
    filename: NonNull<str>,
    line: u32,
    col: u32,
    _filename: PhantomData<&'a str>,
}

pub mod panic {
    /// The lang-item struct `#[panic_handler]` signatures are checked
    /// against (rustc_hir_typeck::check::check_panic_info_fn builds
    /// `fn(&PanicInfo<'_>) -> !` from it): exactly one lifetime
    /// parameter.  The field only keeps the lifetime used; no handler
    /// inspects it, and nothing in the subset constructs it - the
    /// downstream crate's `#[panic_handler]` is the whole panic path
    /// (handoff section 5: minimal diagnosis, then RSX exit/abort).
    #[lang = "panic_info"]
    pub struct PanicInfo<'b> {
        _priv: &'b (),
    }
}

// --- prelude: #![no_std] injects `use core::prelude::<edition>::*`
//     (rustc_builtin_macros standard_library_imports: the module name is
//     edition-keyed - rust_2015/rust_2018/rust_2021/rust_2024/rust_future -
//     not v1).  The R2 crates use no prelude items, so every edition
//     module is deliberately empty; content added later goes in v1 and
//     flows through the aliases, mirroring library/core's structure ---

pub mod prelude {
    pub mod v1 {}

    #[allow(unused_imports)]
    pub mod rust_2015 {
        pub use super::v1::*;
    }
    #[allow(unused_imports)]
    pub mod rust_2018 {
        pub use super::v1::*;
    }
    #[allow(unused_imports)]
    pub mod rust_2021 {
        pub use super::v1::*;
    }
    #[allow(unused_imports)]
    pub mod rust_2024 {
        pub use super::v1::*;
    }
    #[allow(unused_imports)]
    pub mod rust_future {
        pub use super::v1::*;
    }
}