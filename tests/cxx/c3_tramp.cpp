// C3: the resident AST code (rsxast.mac, ast.cpp) run for real on the PDP-11 under a small emulated executive (tests/ast/astemu.mac):
// the directive wrappers build the DPBs the macros define, the AST entry points keep the registers, drop the source word, hand
// the key to the registry and leave through ASTX$S.  main returns 0 or the failing check.
#include "support.h"
#include <rsx/ast.h>

extern "C" {
extern unsigned short EMU_ON __asm__("EMU.ON"), EMU_DP[16] __asm__("EMU.DP"), EMU_RF[4] __asm__("EMU.RF"), EMU_SF __asm__("EMU.SF");
extern unsigned short EMU_N __asm__("EMU.N");
extern short DSW __asm__("$DSW");
void ast_dq(const void *) __asm__("AST.DQ");
void ast_dm(const void *) __asm__("AST.DM");
int ast_rg(const void *) __asm__("AST.RG");
int ast_rm(const void *) __asm__("AST.RM");
int rsx_ds(void); int rsx_en(void);
int rsx_qa(short fn, short lun, short efn, short *iosb, void (*ast)(), short *prm);
int rsx_ma(short efn, short ticks, void (*ast)());
int rsx_wl(short group, unsigned short mask);
int rsx_ra(unsigned short *four);
int rsx_sf(short efn);
void rsx_aq(void) __asm__("RSX.AQ");
void rsx_am(void) __asm__("RSX.AM");
}

using namespace rsx;

static int calls, insideIa;
static const void *gotKey, *gotCtx;
static void routine(void *ctx, const void *key)
{
    calls++;
    insideIa = rsx_ia;
    gotKey = key;
    gotCtx = ctx;
    volatile int churn = 0;                   // use the registers the way compiled code does
    for (int i = 0; i < 7; i++) churn += i * 3;
    rsx_ds();                                  // a directive inside the AST: it changes $DSW, which ASTX must put back
}

int main()
{
    EMU_ON = 1;
    // the wrappers
    if (rsx_ds() != 1 || EMU_ON != 0 || EMU_DP[0] != ((1 << 8) | 99)) return 1;
    if (rsx_ds() != -8 || EMU_ON != 0) return 2;                         // already off: the emulated IE.ITS
    if (rsx_en() != 1 || EMU_ON != 1 || (EMU_DP[0] & 0xff) != 101) return 3;
    { AstGuard g; if (!g.active() || EMU_ON != 0) return 4; { AstGuard h; if (h.active()) return 5; } if (EMU_ON != 0) return 6; }
    if (EMU_ON != 1) return 7;

    static short iosb[2];
    static short prm[6] = {0111, 0222, 0333, 0444, 0555, 0666};
    if (rsx_qa(01010, 5, 3, iosb, rsx_aq, prm) != 1) return 8;
    // DPB: DIC/size, function, LUN, flag (priority byte 0), I/O status block, AST, six parameters
    if (EMU_DP[0] != ((12 << 8) | 1) || EMU_DP[1] != 01010 || EMU_DP[2] != 5 || EMU_DP[3] != 3) return 9;
    if (EMU_DP[4] != (unsigned short)(unsigned)iosb || EMU_DP[5] != (unsigned short)(unsigned)rsx_aq) return 10;
    for (int i = 0; i < 6; i++) if (EMU_DP[6 + i] != prm[i]) return 11;
    if (rsx_ma(9, 120, rsx_am) != 1) return 12;
    if (EMU_DP[0] != ((5 << 8) | 23) || EMU_DP[1] != 9 || EMU_DP[2] != 120 || EMU_DP[3] != 1 || EMU_DP[4] != (unsigned short)(unsigned)rsx_am) return 13;
    if (rsx_wl(1, 0x0005) != 1 || EMU_DP[0] != ((3 << 8) | 43) || EMU_DP[1] != 1 || EMU_DP[2] != 5) return 14;
    EMU_RF[0] = 1; EMU_RF[1] = 2; EMU_RF[2] = 3; EMU_RF[3] = 0x8000;
    unsigned short flags[4] = {0, 0, 0, 0};
    if (rsx_ra(flags) != 1 || flags[0] != 1 || flags[1] != 2 || flags[2] != 3 || flags[3] != 0x8000) return 15;
    if (EMU_DP[0] != ((2 << 8) | 39)) return 16;
    if (rsx_sf(7) != 1 || EMU_SF != 7 || EMU_DP[0] != ((2 << 8) | 33)) return 17;

    // the entry points
    int ctx = 0;
    if (rsx_ar(AstQio, iosb, routine, &ctx) != 0) return 20;
    DSW = 77;
    ast_dq(iosb);
    if (calls != 1 || gotKey != iosb || gotCtx != &ctx || insideIa != 1 || rsx_ia != 0) return 21;
    if (DSW != 77) return 22;                                            // ASTX$ gave the interrupted task its DSW back
    if (ast_rg(iosb) != 0) return 23;                                    // R0-R5 and SP the same afterwards
    if (calls != 2) return 24;
    // a mark: the source word is the flag number
    if (rsx_ar(AstMark, reinterpret_cast<const void *>(9), routine, &ctx) != 0) return 25;
    ast_dm(reinterpret_cast<const void *>(9));
    if (calls != 3 || gotKey != reinterpret_cast<const void *>(9)) return 26;
    if (ast_rm(reinterpret_cast<const void *>(9)) != 0 || calls != 4) return 27;
    // an AST for a key nobody holds: nothing runs, the entry still leaves cleanly
    rsx_ao();
    ast_dq(&ctx);
    if (calls != 4 || rsx_ao() != 1) return 28;
    if (ast_rg(&ctx) != 0) return 29;
    rsx_au(AstQio, iosb);
    rsx_au(AstMark, reinterpret_cast<const void *>(9));
    ast_dq(iosb);
    if (calls != 4) return 30;                                           // disarmed
    return 0;
}
