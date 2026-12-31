// ASTPRB1: the C3 AST layer on the real executive (rsx/ast.h, rsx/reactor.h -> rsxast.mac, ast.cpp).  "info" lines record what the
// executive does where the manuals leave it open, FAIL lines are contract violations.  Ends with "ASTPRB1 done bad=N".
#include <stdio.h>
#include <rsx/ast.h>
#include <rsx/qio.h>
#include <rsx/reactor.h>

using namespace rsx;

static int bad;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", what); if (!ok) bad++; }

struct Hits {
    int mark, qio, inAst, dswOk;
    const void *lastKey;
    void onAst(const void *key) { if (key == lastKey) dswOk++; inAst += rsx_ia; }
    void onMark(const void *) { mark++; inAst += rsx_ia; }
    void onQio(const void *) { qio++; inAst += rsx_ia; }
};

int main()
{
    // DSAR/ENAR: the real status codes
    short d1 = exec::disableAst();
    short d2 = exec::disableAst();
    short e1 = exec::enableAst();
    short e2 = exec::enableAst();
    printf("info DSAR %d, DSAR again %d, ENAR %d, ENAR again %d\n", d1, d2, e1, e2);
    check("DSAR on enabled returns 1", d1 == 1);
    check("DSAR when disabled is not 1", d2 != 1);
    check("ENAR returns success", e1 >= 0 || e1 == 1);
    { AstGuard g; check("guard active", g.active()); { AstGuard h; check("nested guard idle", !h.active()); } }
    check("guard restored", exec::disableAst() == 1);
    exec::enableAst();

    // RDAF: bit order, flag 1 = bit 0 of word 0
    EventFlagPool flags(5, 8);
    Result<EventFlagLease> a = flags.reserve(), b = flags.reserve();
    check("flags", a.ok() && b.ok());
    if (bad) return 1;
    unsigned short f[4];
    exec::clearEf(a.value().efn());
    exec::setEf(a.value().efn());
    short r = exec::readFlags(f);
    int w = (a.value().efn() - 1) / 16, bit = (a.value().efn() - 1) % 16;
    printf("info RDAF rc=%d words %06o %06o %06o %06o (flag %d)\n", r, f[0], f[1], f[2], f[3], a.value().efn());
    check("RDAF shows the set flag in its bit", (f[w] >> bit) & 1);
    exec::clearEf(a.value().efn());
    exec::readFlags(f);
    check("RDAF shows it clear again", !((f[w] >> bit) & 1));

    // a mark whose AST goes through the registry
    Hits h = {};
    AstRegistration reg;
    typedef AstRegistration::Routine R;
    check("arm mark", reg.arm(AstMark, reinterpret_cast<const void *>((long)b.value().efn()), R::method<&Hits::onMark>(&h)).ok());
    exec::clearEf(b.value().efn());
    short m = exec::markAst(b.value().efn(), 20);
    printf("info MRKT with AST rc=%d\n", m);
    check("mark accepted", m == 1);
    Reactor<4> rc;
    struct Seen { int n; void on() { n++; } } seen = {};
    check("reactor add", rc.add(b.value().ref(), Reactor<4>::Callback::method<&Seen::on>(&seen)).ok());
    check("reactor runOnce serves", rc.runOnce(true).ok());
    check("callback ran once", seen.n == 1);
    check("AST ran before the reactor returned", h.mark == 1 && h.inAst == 1);
    check("no orphan ASTs", rsx_ao() == 0);

    // a QIO with an AST: a write to TI:
    LunPool luns(9, 1);
    Result<LunLease> lr = luns.reserve();
    check("lun", lr.ok());
    if (bad) return 1;
    check("assign TI:", lr.value().assign("TI", 0).ok());
    static char msg[] = "ASTPRB1 write ok\r\n";
    static short iosb[2];
    AstRegistration qreg;
    check("arm qio", qreg.arm(AstQio, iosb, R::method<&Hits::onQio>(&h)).ok());
    exec::clearEf(a.value().efn());
    short q = exec::qioAst(io::WAL, lr.value().lun(), a.value().efn(), iosb, msg, (Size)(sizeof msg - 1), 0, 0, 0, 0);
    printf("info QIO with AST rc=%d\n", q);
    check("qio accepted", q == 1);
    exec::waitFor(a.value().efn());
    for (int i = 0; i < 50 && !h.qio; i++) { exec::clearEf(b.value().efn()); exec::mark(b.value().efn(), 2); exec::waitFor(b.value().efn()); }   // ASTs are taken while the task waits
    printf("info iosb %d %d, qio AST count %d\n", iosb[0], iosb[1], h.qio);
    check("qio AST arrived once", h.qio == 1);
    check("qio status block", (iosb[0] & 0xff) == 1);
    check("no orphan ASTs after qio", rsx_ao() == 0);
    printf("ASTPRB1 done bad=%d\n", bad);
    return bad != 0;
}
