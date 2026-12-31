// rsx::Terminal::probe: the driver's idea of the terminal (SF.GMC: TC.TTP, TC.WID, TC.LPP, TC.RGS).
#include <rsx/terminal.h>

namespace rsx {

namespace { const unsigned char TC_WID = 1, TC_LPP = 2, TC_TTP = 010, TC_RGS = 0126; }

Terminal::~Terminal() {}
const char *Vt52::name() const { return "VT52"; }
const char *Vt100::name() const { return name_; }
bool Vt200::eightBit() const { return true; }
const char *Unknown::name() const { return "UNKNOWN"; }

Terminal *Terminal::probe(Tty &tty)
{
    unsigned char pairs[8] = { TC_TTP, 0, TC_WID, 0, TC_LPP, 0, TC_RGS, 0 };
    Terminal *t;

    if (!tty.getCharacteristics(pairs, sizeof(pairs))) { t = new Unknown; return t; }
    switch (pairs[1]) {                       // the terminal type
    case 011:                                 t = new Vt52; break;
    case 015: case 024: case 025: case 026:   t = new Vt100; break;          // VT100, VT101, VT102, VT105
    case 027:                                 t = new Vt100("VT125"); break;
    case 030:                                 t = new Vt100("VT131"); break;
    case 031:                                 t = new Vt100("VT132"); break;
    case 036: case 046: case 047: case 050:   t = new Vt200; break;           // T.V2XX, T.V3XX, T.V4XX, T.V5XX (ttdat)
    default:                                  t = new Unknown; break;
    }
    if (pairs[3]) t->cols_ = pairs[3];
    if (pairs[5]) t->rows_ = pairs[5];
    t->regis_ = pairs[7] != 0;
    return t;
}

}   // namespace rsx
