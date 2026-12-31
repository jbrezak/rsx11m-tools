#define _CRT_SECURE_NO_WARNINGS

#include "objformat.h"

using std::string;

extern const string RAD50_ABS    = ". ABS.";  // ASECT
extern const string RAD50_VSEC   = ". VIR.";  // VIRTUAL SECTION SYMBOL NAME
extern const string RAD50_VIRSZ  = "$VIRSZ";  // GLOBAL SYMBOL NAME FOR SIZE OF VIRTUAL SECTION
extern const string RAD50_PHNDL  = "$OHAND";  // OVERLAY HANDLER PSECT
extern const string RAD50_ODATA  = "$ODATA";  // OVERLAY DATA TABLE PSECT
extern const string RAD50_PTBL   = "$OTABL";  // OVERLAY TABLE PSECT
extern const string RAD50_GHNDL  = "$OVRH";   // /O OVERLAY HANDLER GBL ENTRY
extern const string RAD50_GVHNDL = "$OVRHV";  // /V OVERLAY HANDLER GBL ENTRY
extern const string RAD50_GZHNDL = "$OVRHZ";  // I-D SPACE OVERLAY HANDLER GBL ENTRY
extern const string RAD50_ZTABL  = "$ZTABL";  // I-D SPACE OVERLAY HANDLER PSECT

const char* GSDItemTypeNames[] =
{
    /*0*/ "MODULE NAME",
    /*1*/ "CSECT NAME",
    /*2*/ "ISD ENTRY",
    /*3*/ "TRANSFER ADDR",
    /*4*/ "GLOBAL SYMBOL",
    /*5*/ "PSECT NAME",
    /*6*/ "IDENT DEFINITION",
    /*7*/ "VIRTUAL SECTION"
};

const char* RLDCommandNames[] =
{
    /*000*/ "NOT USED",
    /*001*/ "INTERNAL RELOCATION",
    /*002*/ "GLOBAL",
    /*003*/ "INTERNAL DISPLACED",
    /*004*/ "GLOBAL DISPLACED",
    /*005*/ "GLOBAL ADDITIVE",
    /*006*/ "GLOBAL ADDITIVE DISPLACED",
    /*007*/ "LOCATION COUNTER DEFINITION",
    /*010*/ "LOCATION COUNTER MODIFICATION",
    /*011*/ "SET PROGRAM LIMITS",
    /*012*/ "PSECT",
    /*013*/ "NOT USED",
    /*014*/ "PSECT DISPLACED",
    /*015*/ "PSECT ADDITIVE",
    /*016*/ "PSECT ADDITIVE DISPLACED",
    /*017*/ "COMPLEX",
    /*020*/ "RESIDENT LIBRARY ADDITIVE",
};

const char* CPXCommandNames[] =
{
    /*000*/ "NOP",
    /*001*/ "ADD",
    /*002*/ "SUB",
    /*003*/ "MUL",
    /*004*/ "DIV",
    /*005*/ "AND",
    /*006*/ "OR",
    /*007*/ "XOR",
    /*010*/ "NEG",
    /*011*/ "COM",
    /*012*/ "STORE",
    /*013*/ "STORED",
    /*014*/ "ILLFMT",
    /*015*/ "ILLFMT",
    /*016*/ "PUSHGLO",
    /*017*/ "PUSHREL",
    /*020*/ "PUSHVAL",
    /*021*/ "PUSHLIB",
};

const char* weekday_names[] =
{ "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday" };
const char month_names[][4] =
{ "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" };
