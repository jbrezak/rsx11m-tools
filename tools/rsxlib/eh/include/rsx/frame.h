/* Frame chain for structured exception handling (design: doc/RSXTL-design.md, section 15).
 *
 * A frame lives on the stack of the function that protects code.  Frames form a task-private chain, newest first.
 * rsx_uw(target, code) leaves every frame above TARGET, newest first, running each frame's cleanup, and then
 * continues at TARGET's rsx_sj as if that call had returned CODE (nonzero).
 *
 * Object names are six characters, so the names are short: rsx_ph push, rsx_pp pop, rsx_pc push a cleanup frame, rsx_uw unwind,
 * rsx_sj/rsx_lj setjmp/longjmp.  C and C++ both use this header.  RSX_SJ must be called directly from the function that owns the frame.
 */
#ifndef _RSX_FRAME_H
#define _RSX_FRAME_H

#ifdef __cplusplus
extern "C" {
#endif

struct RsxExc;
/* The first fields are GCC's SjLj_Function_Context (libgcc unwind-sjlj.c) for a 16-bit target: a function compiled with
 * -fexceptions on the SJLJ compiler registers one of these (_Unwind_SjLj_Register) for each function that has cleanups.  An
 * SEH or cleanup frame made here has the same head, so one chain holds both and an unwind visits them in stack order.  A
 * frame made by rsx_ph has personality == &rsx_sp; any other frame is the compiler's. */
typedef struct RsxFrame {
    struct RsxFrame *prev;              /* the frame that was newest when this one was registered */
    int call_site;                      /* compiler frames: the call being made (1-based index into the LSDA call sites) */
    int data[4];                        /* compiler frames: exception pointer and selector for the landing pad */
    void *personality;
    void *lsda;
    int jbuf[3];                        /* compiler frames: __builtin_setjmp buffer (fp, landing pad, sp) */
    /* ours */
    int jb[6];                          /* R2 R3 R4 R5 SP PC, written by rsx_sj; unused by a cleanup-only frame */
    void (*cleanup)(void *);            /* run when an unwind leaves this frame; 0 for a catching frame */
    void *arg;
    int (*filter)(struct RsxExc *);     /* SEH filter of a catching frame (seh.h); 0 for the others */
} RsxFrame;

extern char rsx_sp;                     /* its address is the personality of every frame made by rsx_ph */

extern RsxFrame *rsx_top;               /* newest frame of the task; 0 when none */

/* Saves the registers the caller needs into JB and returns 0; a later rsx_lj(JB, v) makes this call return v again
 * (1 if v is 0).  Callee-saved registers, SP and the return address are what is saved: it is setjmp for the GCC ABI. */
int rsx_sj(int *jb) __attribute__((returns_twice));
void rsx_lj(int *jb, int value) __attribute__((noreturn));

void rsx_ph(RsxFrame *f);                                     /* f becomes the newest frame */
void rsx_pp(RsxFrame *f);                                      /* f must be the newest frame */
void rsx_pc(RsxFrame *f, void (*fn)(void *), void *arg);
int rsx_uw(RsxFrame *target, int code) __attribute__((noreturn)); /* never returns to its caller */
/* Unwind to a frame of the compiler (a C++ catch): cleanups of the frames before it run, then its landing pad PAD (from
 * rsx_lk) gets EXC and the selector SEL. */
void rsx_uh(RsxFrame *target, int pad, void *exc, int sel) __attribute__((noreturn));
/* What a C++ exception looks for in one compiler frame at its current call: 0 nothing, 1 a cleanup, 2 a handler (*sel
 * is its selector).  MATCH(ttype, ctx) says whether the catch type TTYPE (0: catch (...)) takes the exception. */
int rsx_lk(RsxFrame *f, int (*match)(const void *, void *), void *ctx, int *pad, int *sel);
/* Set the state of the unwind in progress again (a destructor that threw and caught during it overwrote it). */
void rsx_us(void *exc, RsxFrame *target, int pad, int sel);

/* The application (or the SEH runtime, from S1) supplies this: report CODE and end the task.  It is called before any
 * cleanup runs when the frame chain is not consistent. */
void rsx_fatal(int code) __attribute__((noreturn));
#define RSX_FATAL_NOTARGET 1
#define RSX_FATAL_ABORT 5
#define RSX_FATAL_UNCAUGHT 6            /* a C++ exception no frame handles */
#define RSX_FATAL_NOEXC 7               /* no room for another exception object in flight */
#define RSX_FATAL_TERMINATE 8           /* std::terminate, an exception specification or noexcept violated */

#define RSX_SJ(f) rsx_sj((f)->jb)

#ifdef __cplusplus
}
#endif
#endif
