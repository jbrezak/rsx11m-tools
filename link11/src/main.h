
#include <stdio.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <algorithm>
#include <functional>
#include <utility>
#include <string>
#include <vector>
#include <set>
#include <map>

using namespace std;


/////////////////////////////////////////////////////////////////////////////
// Type definitions

#define MAKEDWORD(lo, hi)  ((uint32_t)(((uint16_t)((uint32_t)(lo) & 0xffff)) | ((uint32_t)((uint16_t)((uint32_t)(hi) & 0xffff))) << 16))

#define LOWORD(l)          ((uint16_t)(((uint32_t)(l)) & 0xffff))
#define HIWORD(l)          ((uint16_t)((((uint32_t)(l)) >> 16) & 0xffff))
#define LOBYTE(w)          ((uint8_t)(((uint32_t)(w)) & 0xff))
#define HIBYTE(w)          ((uint8_t)((((uint32_t)(w)) >> 8) & 0xff))


/////////////////////////////////////////////////////////////////////////////

#ifdef _DEBUG
#define APP_VERSION_STRING "DEBUG"
#else
#include "version.h"
#endif

// Macros used to mark and detect unimplemented but needed
#define NOTIMPLEMENTED { printf("*** NOT IMPLEMENTED at %s:%d ***\n", __FILE__, __LINE__); }

void println();  // printf("\n");


/////////////////////////////////////////////////////////////////////////////
// util.cpp

const char* unrad50(uint32_t data);
const char* unrad50(uint16_t loword, uint16_t hiword);
void unrad50(uint16_t word, char *cp);

uint16_t rad50(const char *cp, const char **endp);
uint32_t rad50x2(const char *cp);

int rad50name(const char *cp, char *name);

void fatal_error(const char* message, ...);

void warning_message(const char* message, ...);
void trace_println();   // println, only with --verbose
void trace_printf(const char* message, ...);   // printf, only with --verbose


/////////////////////////////////////////////////////////////////////////////

//const uint16_t LINPPG = 60; // NUMBER OF LINES PER PAGE FOR MAP

const int RECSIZ = 128; // MAXIMUM SIZE OF A FORMATTED BINARY RECORD IN BYTES
// DOES NOT COUNT LEADING 1ST WORD OF 1 OR THE CHECKSUM BYTE

// **** OBJECT LIBRARY HEADER DEFINITIONS
enum
{
    F_BRHC = 1,     // FORMATTED BINARY BLOCK FOR LIBRARY
    L_HLEN = 042,   // RECORD LENGTH OF LIBRARY HEADER BLOCK
    L_BR   = 7,     // LIBRARIAN CODE
    L_HVER = 0305,  // LIBRARY VERSION NUMBER (VERSION # = V03.05)
    L_HEPT = 040,   // END OF LBR HEADER (1ST EPT ENTRY SYMBOL NAME)
    L_HX   = 010,   // OFFSET OF /X FLAG IN LIBRARY HEADER
    L_HEAB = 030,   // OFFSET OF EPT SIZE IN LIBRARY HEADER
};

// **** COMMAND STRING SWITCH MASKS
// THE FOLLOWING ARE GLOBAL MASKS FOR THE "SWITCH" WORD IN THE ROOT SEGMENT,
// INDICATING VARIOUS SWITCHES WHICH WERE SPECIFIED IN THE COMMAND STRING.
enum
{
    SW_A =      01, // ALPHABETIZE LOAD MAP ENTRIES
    SW_B =      02, // SPECIFY BOTTOM ADRS (N)
    SW_C =      04, // CONTINUE INPUT LINE
    SW_E =     010, // EXTEND PROGRAM SECTION (NAME & SIZE)
    SW_F =     020, // USE FORTRAN LIBRARY "SY:FORLIB.OBJ"
    SW_I =     040, // INCLUDE SYMBOLS TO BE SEARCHED FROM LIBRARY
    SW_H =    0100, // LINK TO HIGH ADR (N)
    SW_R =    0200, // OUTPUT REL FORMAT & STACK SIZE
    SW_K =    0400, // PUT VALUE (N) IN HEADER BLOCK OF IMAGE FILE
    SW_S =   01000, // MAXIMUM SYMBOL TABLE SIZE
    SW_M =   02000, // USER'S STACK ADR (NUMBER OR NAME)
    SW_T =   04000, // TRANSFER ADR (NUMBER OR NAME)
    SW_U =  010000, // ROUND SECTION (N POWER OF 2)
    SW_X =  020000, // DON'T XMIT BITMAP
    SW_Y =  040000, // START SECTION ON MULTIPLE OF VALUE GIVEN
    SW_L = 0100000, // OUTPUT FILE IN "LDA" FORMAT
};

// THE FOLLOWING ARE GLOBAL MASKS FOR THE "SWIT1" WORD IN THE ROOT SEGMENT,
// INDICATING VARIOUS SWITCHES WHICH WERE SPECIFIED IN THE COMMAND STRING.
const uint16_t SW_D = 1; // DUPLICATE SYMBOL
const uint16_t SW_J = 2; // GENERATE SEPARATED I-D SPACE .SAV IMAGE

// **** IDSWIT BIT MASKS
// THE FOLLOWING ARE BIT ASSIGNMENTS FOR VARIOUS FLAGS IN IDSWIT.
// IDSWIT IS ONLY USED IF /J IS USED.
// IDSWIT LOW BYTE IS FOR D-SPACE
enum
{
    D_SWB =  01,    // /B SWITCH FOR D-SPACE
    D_SWE =  02,    // /E SWITCH FOR D-SPACE
    D_SWH =  04,    // /H SWITCH FOR D-SPACE
    D_SWU = 010,    // /U SWITCH FOR D-SPACE
    D_SWY = 020,    // /Y SWITCH FOR D-SPACE
    D_SWZ = 040,    // /Z SWITCH FOR D-SPACE
};
// IDSWIT HI BYTE IS FOR I-SPACE
enum
{
    I_SWB =   0400, // /B SWITCH FOR I-SPACE
    I_SWE =  01000, // /E SWITCH FOR I-SPACE
    I_SWH =  02000, // /H SWITCH FOR I-SPACE
    I_SWU =  04000, // /U SWITCH FOR I-SPACE
    I_SWY = 010000, // /Y SWITCH FOR I-SPACE
    I_SWZ = 020000, // /Z SWITCH FOR I-SPACE
};

// **** ADDITIONAL FLAG WORD BIT MASKS
// THE FOLLOWING ARE BIT ASSIGNMENTS FOR VARIOUS FLAGS IN "FLGWD" WORD.
enum  // THE FOLLOWING ARE BIT ASSIGNMENTS FOR VARIOUS FLAGS IN "FLGWD" WORD.
{
    XM_OVR =      01,   // SET IF /V OVERLAYS ARE USED
    SW_V   =      02,   // SET IF /XM OR /V ON FIRST LINE ONLY
    HD_EPT =      04,   // SET IF EPT HEADER IS NOT CURRENTLY IN CORE
    LB_OBJ =     010,   // SET WHEN PROCESSING A LIBRARY FILE
    AD_LML =     020,   // SET TO ADD TO LML LATER
    FG_LIB =     040,   // SET WHEN FORLIB OR SYSLIB ENTERED IN SAVESTATUS AREA
    NO_SYS =    0100,   // SET WHEN SYSLIB NOT FOUND
    FG_OVR =    0200,   // INDICATE PROGRAM IS OVERLAYED *** MUST BE BIT 7 ***
    FG_NWM =    0400,   // SET SO NO WARNING MSG FOR FILE NOT FOUND ON SYSLIB
    //FG_STB =   01000,   // STB FILE REQUESTED (use Globals.FlagSTB instead)
    FG_XX  =   02000,   // DO NOT DUMP CCB (USED WITH /X SWITCH)
    FG_TT  =   04000,   // MAP OUTPUT IS TO TT:
    FG_IP  =  010000,   // /I LIBRARY PASS INDICATOR
    PA_SS2 = 0100000,   // SET WHEN DOING PASS 2  *** MUST BE BIT 15 ***
};

// OFFSETS INTO JOB'S SYSTEM COMMUNICATION AREA, see LINK1
enum
{
    SysCom_BEGIN  = 040,  // JOB STARTING ADDRESS
    SysCom_STACK  = 042,  // INITIAL VALUE OF STACK POINTER
    SysCom_JSW    = 044,  // JOB STATUS WORD
    SysCom_HIGH   = 050,  // PROGRAM'S HIGHEST AVAILABLE LOCATION(ROOT+/O OVERLAYS)
    SysCom_ERRBYT = 052,  // MONITOR ERROR INDICATOR
    SysCom_USERRB = 053,  // SYSTEM USER ERROR BYTE
    SysCom_RMON   = 054,  // CONTAINS THE START OF THE RESIDENT MONITOR
    SysCom_IDS    = 060,  // RAD50 IDS - I-D SPACE IDENTIFIER IN I-SPACE CCB
    SysCom_STOTAB = 064,  // START OF OVERLAY TABLE ($OTABL)

    SysCom_BITMAP = 0360,  // START OF CORE USE BITMAP OF IMAGE FILE
};

// **** INTERNAL SYMBOL TABLE FLAGS BIT ASSIGNMENT
const uint16_t SY_UDF = 0100000; // SET TO DECLARE SYMBOL IS UNDEFINED (PSECT NEVER UNDEFINED)
const uint16_t SY_DUP =  040000; // SET TO ALLOW DUPLICATE LIBRARY SYMBOLS
const uint16_t SY_IND =  020000; // SET TO PUT SYMBOL IN OVERLAY HANDLER TABLE
const uint16_t SY_WK  =  010000; // SET TO INDICATE SYMBOL IS WEAK
const uint16_t SY_SAV =   SY_WK; // SET TO INDICATE PSECT HAS SAV ATTRIBUTE
const uint16_t SY_ENB = 0170000; // MASK TO ISOLATE SYMBOL ENTRY NUMBER PTR
const uint16_t SY_SEC =   04000; // CS$NU POSITION IN PSECT FLAGS INDICATING SYMBOL IS A SECTION
const uint16_t SY_SPA = 0100000; // CS$TYP POSITION IN PSECT FLAGS INDICATING SYMBOL IS I OR D
// SPACE - 1 IF D PSECT, 0 IF I PSECT.  SY.SEC MUST ALSO BE
// SET IF THIS BIT IS USED.  NOTE SY.UDF IS NEVER USED FOR
// A PSECT
const uint16_t SY_SWI =  010000; // (CS$ACC)SET IF THIS SYMBOL PUT IN SYMBOL TABLE BY /I UNDEF SYMBOL
const uint16_t SY_SEG =   01777; // SEGMENT NUMBER BITS IN FLAGS WORD

#define MAX_SYM_LEN 64

/////////////////////////////////////////////////////////////////////////////


// **** GSD ENTRY STRUCTURE
struct GSDentry
{
    string      symbol;     // SYMBOL CHARS 1-6(RAD50)
    uint8_t     flags;      // FLAGS
    uint8_t     code;       // CODE BYTE
    uint16_t    value;      // SIZE OR OFFSET
};

struct SaveStatusEntry
{
    char     filename[4096];
    size_t   filesize;
    bool     islibrary;     // RT-11 object library (LIBHDR record)
    bool     isolb;         // native RSX-11M-PLUS object library, see olb.h
    bool     isstb;         // task builder symbol file (.STB), see stb.h
    bool     selective;     // --ss: only the symbols that are still undefined
    bool     stbrefs;       // the references of a symbol file have been given to the task
    bool     mapsyms;       // the module made from a /SS symbol file: the map lists its symbols
    bool     nomap;         // the default library, and the modules taken from it: not in the map unless --map-all (SW$MA)
    int      nmodules;      // /LB:mod:mod...: the modules taken from this library whether or not they are needed (at most 8)
    char     modules[8][8];
    int      segnum;        // the overlay segment the file belongs to (0: the root)
    int      suplib;        // 1 + the index in SupLibs when the file is the symbol file of a RESSUP/SUPLIB library, else 0
    uint16_t libraryBias;   // relocation bias for resident overlay records
    int      namedLibraryInput; // 1 + the input index for a module named explicitly by /LB
    uint8_t* data;
};
const int SaveStatusAreaSize = 255;  // input files on the command line; library file numbers are 8 bits (1-255)
const int SaveStatusCapacity = SaveStatusAreaSize + 16384;  // plus modules pulled from native libraries
extern SaveStatusEntry* SaveStatusArea;
extern int SaveStatusCount;

// **** SYMBOL TABLE STRUCTURE
struct SymbolTableEntry
{
    string      *name;       // 2 WD RAD50 NAME
    uint16_t    flagseg;    // PSECT FLAGS !  SEG #
    uint16_t    value;      // VALUE WORD
    uint16_t    status;     // A!B!C!D!  ENTRY # PTR
    uint16_t    next;       // next index

    const char* unrad50name() const { return name->c_str(); }
    uint8_t flags() const { return (flagseg >> 8); }
    uint8_t seg() const { return flagseg & 0xff; }
//    uint16_t nextindex() const { return status & 07777; }
    uint16_t nextindex() const { return next; }
};
const int SymbolTableSize = 65521;  // STSIZE: largest prime below the 16-bit symbol index range
extern SymbolTableEntry* SymbolTable;
extern SymbolTableEntry* ASECTentry;
extern int SymbolTableCount;  // STCNT -- SYMBOL TBL ENTRIES COUNTER


struct LibraryModuleEntry
{
    uint8_t  libfileno;     // LIBRARY FILE # (8 BITS) 1-255
    uint16_t relblockno;    // REL BLK # (15 BITS)
    uint16_t byteoffset;    // BYTE OFFSET (9 BITS)
    uint8_t  passno;        // Pass 0 - not passed yet
    uint16_t segmentno;     // SEGMENT NUMBER FOR THIS MODULE

    size_t offset() const { return relblockno * 512 + byteoffset; }
};
const int LibraryModuleListSize = 16384; // NUMBER OF LIBRARY MOD LIST ENTRIES (0252 DEFAULT, 0525 FOR RSTS)
extern LibraryModuleEntry LibraryModuleList[];
extern int LibraryModuleCount;  // Count of records in LibraryModuleList, see LMLPTR

// What the RSX task builder map lists (src/tkbmap.cpp): each module, what it contributes to each section, the
// sections and the global symbols with their final addresses.
struct MapModule
{
    string name, ident, file;
    int    seg = 0;
    bool   listsyms = false;  // an STB module whose symbols the map lists (a /SS input file)
    bool   hidden = false;  // from the default library: the map lists neither its contributions nor its symbols (/MA does)
    bool   explicitStb = false;  // named symbol file listed in the segment cross-reference
};
struct MapContribution
{
    int      stindex;   // section, SymbolTable index
    int      module;    // MapModules index
    uint16_t offset;    // from the start of the section
    uint16_t size;
};
struct MapSection
{
    string   name;
    uint8_t  flags;
    uint16_t base, size;
    int      stindex;
    int      seg;           // the overlay segment it is allocated in
    bool     shared;        // allocated once for contributions on an overlay path
};
struct MapSymbol
{
    string   name;
    uint16_t value;
    bool     relocatable;
    int      section;       // the program section it is defined in (the order of the symbol file of a task)
    int      seg;           // the overlay segment it is defined in
    bool     crefOnly;      // cross-reference entry omitted from the allocation synopsis
    bool     supervisorVector;
    bool     systemConstant;           // an absolute symbol of the system library (its symbol file entry has the low flag bit)
};
extern std::vector<MapModule> MapModules;
extern std::vector<MapContribution> MapContributions;
extern std::vector<MapSection> MapSections;
extern std::vector<MapSymbol> MapSymbols;
extern std::vector<MapSymbol> MapExtraSymbols;   // /MA: the symbols of the supervisor-mode libraries the task does not use
extern std::set<int> MapReferenced;  // symbol table indexes of the symbols some module (not the ODT) refers to
inline bool map_is_stb_file(const string& file) { return file.size() > 6 && file.compare(file.size() - 6, 6, ".STB;1") == 0; }
// The global cross reference (/CR): which modules define and refer to each global symbol, in the order they were read
struct MapRef
{
    int  module;  // MapModules index
    bool def;
};
extern std::map<string, std::vector<MapRef>> MapXref;
extern std::set<int> MapHidden;  // symbols of a symbol file (.STB): the task map does not list them
extern std::set<int> MapSystemAbsolute;  // the absolute symbols defined by the system library
// The map of a task built with --target=rsx11m
struct TaskMapInfo
{
    uint16_t stacklow, stackhigh;
    uint16_t prgxfr, odtxfr;
    uint16_t high[2];   // end of the allocated I and D space
    int      blocks[2];
    uint16_t robase[2]; // /MU: the base and size (bytes, a multiple of 512) of the read-only region of each space
    uint32_t rosize[2];
};
void tkbmap_write(FILE* f, const TaskMapInfo& info);
std::string tkbmap_root_name(const std::string& fallback);   // the name of the root segment
// The symbol table file of a task (NAME.STB): a GSD-only formatted binary module (module name, ident, the absolute section, the
// symbols). The relocatable symbols come first in the order they were defined, then the absolute ones in RAD50 order.
extern std::vector<MapSymbol> StbSymbols;
void tkbmap_write_stb(const char* path);
extern string StbFileName;
string out_name(const char* path);   // the host name of an output file: RSX names are case-less, so in RSX (TKB) mode the file name is lower case
extern string StbFileOverride;   // --stb: the symbol file's name when it is not the task's

// tsk.cpp: the RSX-11M-PLUS task image label and header (TKB HEADR / Appendix B of the Task Builder manual)
struct TaskSymbol { uint16_t value; bool dspace; };
extern TaskMapInfo TaskInfo;                           // filled by the map pass (RSX target)
extern std::map<string, TaskSymbol> TaskSymbols;       // every global symbol, final value
struct TaskOptions
{
    bool     explicitIdent = false;     // IDENT= overrides the first root module's identification
    bool     pr = false, ac = false;     // /PR, /AC: privileged; ancillary control processor
    int      apr = 5;                    // /PR:n, /AC:n: the first APR (0, 4 or 5); the base address of the task is n*020000
    bool     nocheckpoint = false;       // /-CP
    bool     nosend = false;             // /-SE
    bool     pic = false, pm = false;    // /PI, /PM
    bool     nohdr = false;              // /-HD: no task header (drivers, libraries)
    int      priority = 0;               // PRI=
    int      extsk = 0;                  // EXTTSK= (words)
    string   partition;                  // PAR=name[:base:size]
    int      stackwords = -1;            // STACK=n (words); -1 = the TKB default, 256
    int      wndws = 0;                  // WNDWS=n: windows in addition to those the task image needs
    struct Asg { string device; int unit; int lun; };
    std::vector<Asg> asg;                // ASG=dev[n]:lun...
    std::vector<std::pair<string, uint16_t>> gbldef;   // GBLDEF=symbol:value (octal)
    struct VSect { string name; uint16_t base, window; uint32_t phys; };   // VSECT=psect:base:window[:physical], all octal; phys in 64-byte units
    std::vector<VSect> vsects;           // VSECT=: virtual program sections (the names are PSECT names)
    std::vector<string> gblxcl;          // GBLXCL=: the symbols left out of the symbol file
    std::vector<string> gblref;          // GBLREF=: global symbol references from the root
    std::vector<std::pair<string, uint32_t>> extscts;   // EXTSCT=, FMTBUF=, MAXBUF=: the program sections to extend and by how much (bytes)
    int      actfil = 4;                 // ACTFIL=: the number of active files
    string   ropar;                      // ROPAR=: the partition of the read-only region of a /MU task
    struct Patch { string segment, symbol; int32_t address = 0; std::vector<uint16_t> values; };   // ABSPAT=, GBLPAT= (the address is the offset for a symbol)
    std::vector<Patch> patches;
    string   cmprt;                      // CMPRT=: the completion routine of a supervisor-mode library
    bool     mu = false, nomm = false, library = false;   // /MU, /-MM, /LI
    string   odl;                        // the overlay description file (--odl, /MP)
    bool     noip = false;               // /-IP: the I/O page is not mapped (TS$IOP, no 0200 in the APR map)
    bool     nofp = false, slave = false, compat = false;   // /-FP, /SL, /CM
    string   odtv, tskv;                 // ODTV=, TSKV=: the symbol of the SST vector
    int      odtvsize = 0, tskvsize = 0; // and its size in words
    uint16_t uic = 0401;                 // UIC=[g,m]: H.CUIC and H.DUIC
    int      parbase = -1, parsize = 0;  // the base address and size (bytes) given by PAR
};
extern TaskOptions TaskOpt;
uint16_t tsk_base();
uint32_t tsk_mapped_array_bytes();   // the physical memory VSECT= asks for: each section rounded up to 256 words, below the task image
uint16_t tsk_first_free();                            // the address after the header and the floating point save area (the default bottom)
uint16_t tsk_stack_bytes();                           // STACK=n words, else the TKB default of 256 words                                   // the virtual address of the task image's first byte
extern string TaskNameOption;                          // --task, else the output file name
extern int TaskUnitsOption;                            // --units, -1 = TKB default
// A resident library or common the task is linked to: one 14-word request entry in the label (L$BLIB, manual Table B-2)
struct TaskLibrary
{
    uint16_t name[2];             // R$LNAM
    uint16_t sa, hgv, mxv;        // R$LSA, R$LHGV, R$LMXV
    uint16_t ldz, mxz, off;       // R$LLDZ, R$LMXZ, R$LOFF (64-byte blocks)
    uint16_t windows;             // R$LWND: low byte = number of library windows, high byte = system id
    uint16_t seg, flags;          // R$LSEG, R$LFLG (LD$SUP 010, LD$REL 004, LD$ACC 0100000)
    uint16_t date[3];             // R$LDAT
};
extern std::vector<TaskLibrary> TaskLibraries;
// RESSUP= and SUPLIB=: a supervisor-mode library the task calls. The symbols come from the library's .STB, the
// request entry from its .TSK label.
struct SupLib
{
    string   stbpath;
    bool     vectors = true;   // /SV (supervisor vectors), not /-SV
    uint16_t base = 0;         // the address the library is mapped at
    string   psect;            // its program section as the symbol file names it: the map lists it
    uint8_t  psectflags = 0;
    uint16_t psectsize = 0;
    // the placement, decided when all the options are known (tsk_assign_library_aprs)
    bool     system = false;   // SUPLIB: system-owned; RESSUP libraries are placed first
    bool     supervisor = true;   // else LIBR/COMMON/RESLIB/RESCOM: a shared region of the task's own mode
    bool     rw = false;       // /RW access
    int      apr = -1;         // the first APR, if the option gave one
    int      napr = 0;         // the APRs it needs
    bool     pic = false;
    uint16_t rawsa = 0, rawhgv = 0, rawmxv = 0;   // the library's own addresses (its label)
};
extern std::vector<SupLib> SupLibs;
// spec is file-specification/[-]SV[:apr]; fills TaskLibraries and SupLibs, and says where the symbol file is.
void tsk_add_library(const char* spec, bool system, bool supervisor = true, bool sysowned = false, bool common = false);
void tsk_assign_library_aprs();   // places the supervisor-mode libraries: RESSUP ones from the top APR, SUPLIB ones below them
void tsk_build(uint8_t* ibuf, uint8_t* dbuf, const char* outname, std::vector<uint8_t>& label);

struct ModuleSectionEntry
{
    uint16_t stindex;        // SymbolTable index
    uint16_t size;           // Section size
};
const int ModuleSectionTableSize = 256;  // section numbers in complex relocation are one byte: architectural limit
extern ModuleSectionEntry ModuleSectionTable[];
extern int ModuleSectionCount;


struct tagGlobals
{
    //uint16_t    ODBLK[15]; // BLOCK TO HOLD BINOUT SPEC
    // LNKOV1->STORE TIME TO ROLL OVER DATE
    //uint16_t    TEMP; // TEMPORARY STORAGE
    uint8_t     TXTBLK[RECSIZ * 128];  // SPACE FOR A FORMATTED BINARY RECORD

    int         UNDLST; // START OF UNDEFINED SYMBOL LIST
    uint16_t    SYEN0;  // ADR OF SYMBOL TABLE ENTRY NUMBER 0
    // REL PTR + THIS = ABS ADDR OF SYMBOL NODE
    int         CSECT;  // PTR TO LATEST SECTION (PASS1)

    //uint16_t    PA2LML; // START OF LML BUFR
    // LNKOV1->TEMP. SEGMENT POINTER
    //uint16_t    LMLPTR; // CURRENT PTR TO LIBRARY MOD LIST
    //uint16_t    STLML;  // CURRENT START OF LMLPTR IF MULTI-LIBR FILES
    //uint16_t    ENDLML; // END OF LIB MOD LIST
    //uint16_t    ESZRBA; // SIZE OF CURRENT LIBRARY EPT
    // RELOCATION INFO OUTPUT BUFR ADR
    //uint16_t    OVCOUN; // NO. OF OVERLAY ENTRY PTS.
    //uint16_t    OVSPTR; // PTR TO OVERLAY SEGMENT BLK
    uint8_t     PAS1_5; // PASS 1.5 SWITCH(0 ON PASS1, 1 IF TO DO LIBRARY,
    // BIT 7 SET IF DOING LIBRARIES
    uint8_t     DUPMOD; // 1 IF LIB MOD IS DUP
    // 0 IF LIB MOD IS NOT DUP
    uint8_t     NUMCOL; // NUMBER OF COLUMNS WIDE FOR MAP
    // IND + OR - RELOCATION DURING PASS 2
    uint8_t     LIBNB;  // LIBRARY FILE NUMBER FOR LML

    uint16_t    SWITCH; // SWITCHES FROM CSI (SEE "LINK1" FOR DETAILS)
    uint16_t    SWIT1;  // Switches
    //uint16_t    FILPT1; // START OF SAVESTATUS AREA -4

    // VARIABLES FOR PROGRAM BEING LINKED
    uint16_t    HGHLIM; // MAX # OF SECTIONS IN ANY MODULE PROCESSED
    // HIGHEST LOCATION USED BY PROGRAM (I-SPACE)
    uint16_t    DHGHLM; // MAX # OF SECTIONS IN ANY MODULE PROCESSED
    // HIGHEST LOCATION USED BY PROGRAM (D-SPACE)

    GSDentry BEGBLK; // TRANSFER ADDRESS BLOCK (4 WD GSD ENTRY)
    GSDentry ODTBLK; // the same for the ODT module (--da, RSX map)
    //   TRANS ADDR OR REL OFFSET FROM PSECT

    struct    {
        string symbol;
        uint16_t value;
    } STKBLK; // USER STACK ADDRESS BLOCK(SYMBOL & VALUE)
    // LNKSAV->TEMP 4 WORD STORAGE FOR GSD RECORD

    uint16_t    HSWVAL; // /H SWITCH VALUE - I-SPACE
    uint16_t    DHSWVL; // /H SWITCH VALUE - D-SPACE

    //uint16_t    ESWVAL; // /E SWITCH VALUE - I-SPACE
    //uint32_t    ESWNAM; // /E SWITCH NAME - I-SPACE
    //uint16_t    DESWVL; // /E SWITCH VALUE - D-SPACE
    //uint32_t    DESWNM; // /E SWITCH NAME - D-SPACE
    uint16_t    KSWVAL; // /K SWITCH VALUE OR STACK SIZE FOR REL FILE
    //uint16_t    YSWNAM[25]; // /Y SECTION NAME ARRAY(TEMP OVERLAY # IN OV1 & SAV)
    // +2 NEXT ASSIGNABLE OUTPUT BLK(LNKMAP)
    //    RELOCATION INFO BLOCK #(LNKSAV) - I-SPACE
    // YSWVAL==YSWNAM+4
    //uint16_t    DYSWNM[25];
    // DYSWVL==DYSWNM+4
    //uint8_t     YSWT;   // SAY WE ARE USING /Y
    //uint8_t     YCNT;   // NUMBER OF TIMES TO PROMPT FOR /Y (SET IN LINK2)
    uint16_t    DEFALT; // DEFAULT BOUNDARY VALUE FOR /Y (SET IN LINK2)
    //uint16_t    USWVAL; // /U SWITCH VALUE - I-SPACE
    //uint32_t    USWNAM; // /U SWITCH NAME - I-SPACE
    //uint16_t    DUSWVL; // /U SWITCH VALUE - D-SPACE
    //uint32_t    DUSWNM; // /U SWITCH NAME - D-SPACE
    //uint16_t    QSWVAL; // /Q BUFFER POINTER
    //uint16_t    ZSWVAL; // /Z SWITCH VALUE - I-SPACE
    //uint16_t    DZSWVL; // /Z SWITCH VALUE - D-SPACE
    uint16_t    LRUNUM; // USED TO COUNT MAX # OF SECTIONS AND AS
    //  TIME STAMP FOR SAV FILE CACHING
    //uint16_t    BITBAD; // -> START OF BITMAP TABLE (D-SPACE IF /J USED)
    //uint16_t    IBITBD; // -> START OF I-SPACE BITMAP TABLE
    uint8_t     BITMAP[16]; // CONTAINS BITMAP OR IBITBD (IF /J USED)
    //uint16_t    CACHER; // -> CACHE CONTROL BLOCKS
    uint16_t    NUMBUF; // NUMBER OF AVAILABLE CACHING BLOCKS (DEF=3)
    uint16_t    BASE;   // BASE OF CURRENT SECTION
    uint16_t    CKSUM;  // CHECKSUM FOR STB & LDA OUTPUT
    // LNKOV1->TEMP LINK POINTER TO NEW REGION BLK
    // CURRENT REL BLK OVERLAY NUM
    //uint16_t    ENDRT;  // END OF ROOT SYMBOL TBL LIST
    uint16_t    VIRSIZ; // LARGEST REGION IN A PARTITION
    //uint16_t    REGION; // XM REGION NUMBER
    //uint16_t    WDBCNT; // WDB TABLE SIZE ( 14. * NUMBER OF PARTITIONS)
    uint16_t    HIPHYS; // HIGH LIMIT FOR EXTENDED MEMORY (96K MAX)
    uint16_t    SVLML;  // START OF LML LIST FOR WHOLE LIBRARY
    uint16_t    SW_LML; // LML INTO OVERLAY SWITCH, AND PASS INDICATOR
    //uint16_t    LOC0;   // USED FOR CONTENTS OF LOC 0 IN SAV HEADER
    //uint16_t    LOC66;  // # /O SEGMENTS SAVED FOR CONVERSION TO ADDR OF
    //  /V SEGS IN OVERLAY HANLDER TABLE
    //uint16_t    LSTFMT; // CREF LISTING FORMAT (0=80COL, -1=132COL)

    // I-D SPACE VARIABLES

    //uint16_t    IDSWIT; // BITMASK WORD FOR WHICH SWITCHES USE SEPARATED
    // I-D SPACE
    // D-SPACE, LOW BYTE, I-SPACE, HI BYTE
    //uint16_t    ILEN;   // TOTAL LENGTH OF I-SPACE PSECTS IN WORDS
    //uint16_t    DLEN;   // TOTAL LENGTH OF D-SPACE PSECTS IN WORDS
    //uint16_t    IBLK;   // TOTAL LENGTH OF I-SPACE PSECTS IN BLOCKS
    //uint16_t    DBLK;   // TOTAL LENGTH OF D-SPACE PSECTS IN BLOCKS
    //uint16_t    IROOT;  // SIZE OF THE I-SPACE ROOT IN WORDS
    //uint16_t    DROOT;  // SIZE OF THE D-SPACE ROOT IN WORDS
    //uint16_t    IBASE;  // START OF THE I BASE (BLOCKS)
    //uint16_t    DBASE;  // START OF THE D BASE (BLOCKS)
    //uint16_t    ILOC40; // CONTENTS OF LOC 40 FOR I-SPACE CCB
    //uint16_t    IFLG;   // NON-ZERO MEANS WRITING I-SPACE BITMAP
    //uint16_t    IDSTRT; // I-D SPACE ENTRY POINT ($OVRHZ)
    //uint16_t    ZTAB;   // I-D SPACE START ADDRESS OF PSECT $ZTABL
    //uint16_t    OVRCNT; // # OF OVERLAY SEGMENTS, USED FOR COMPUTING $OVDF6
    //uint16_t    DSGBAS; // PASS 2 BASE ADR OF D-SPACE OVERLAY SEGMENT
    //uint16_t    DSGBLK; // PASS 2 BASE BLK OF D-SPACE OVERLAY SEGMENT

    string    *MODNAM; // MODULE NAME, RAD50
    // LDA OUTPUT BUFR PTR OR REL INFO BUFR PTR
    string    *IDENT;  // PROGRAM IDENTIFICATION
    // "RELADR" ADR OF RELOCATION CODE IN TEXT OF REL FILE
    // +2 "RELOVL" NEXT REL BLK OVERLAY #

    //uint16_t    ASECT[8];

    //uint16_t    DHLRT;  // D-SPACE HIGH ADDR LIMIT OF REGION (R.GHLD)
    uint16_t    DBOTTM; // ST ADDR OF REGION AREA - D-SPACE (R.GSAD)
    //uint16_t    DBOTTM_2; // REGION NUMBER (R.GNB)
    //uint16_t    OVRG1;  // -> NEXT ORDB (R.GNXP)
    //uint16_t    OVRG1_2; // -> OSDB THIS REGION (R.GSGP)
    //uint16_t    HLRT;   // HIGH LIMIT OF AREA (R.GHL)
    uint16_t    BOTTOM; // ST ADDR OF REGION AREA - (I-SPACE IF /J USED)

    //uint16_t    CBUF;   // START OF CREF BUFFER
    //uint16_t    CBEND;  // CBUF + 512. BYTES FOR A 1 BLOCK CREF BUFFER
    //uint16_t    QAREA[10]; // EXTRA QUEUE ELEMENT
    //uint16_t    PRAREA[5]; // AREA FOR PROGRAMMED REQUESTS

    //uint16_t    EIB512; // IBUF + 512. BYTES FOR A 1 BLOCK MAP BUFR
    uint16_t    SEGBAS; // BASE OF OVERLAY SEGMENT
    uint16_t    SEGBLK; // BASE BLK OF OVERLAY SEGMENT
    uint16_t    TXTLEN; // TEMP FOR /V SWITCH
    uint16_t    LINLFT; // NUMBER OF LINES LEFT ON CURRENT MAP PAGE

    // The following globals are defined inside the code

    uint16_t    FLGWD;  // INTERNAL FLAG WORD
    bool        FlagSTB;  // STB FILE REQUESTED
    bool        FlagMAP;  // MAP FILE REQUESTED
    bool        FlagMA;   // /MA: the default library is in the map too
    bool        FlagCR;   // /CR: a global cross reference listing is appended to the map
    bool        FlagBIN;  // BIN file requested
    bool        FlagLDA;  // LDA (absolute loader format) file requested
    bool        FlagRsx;  // --target=rsx11m: RSX-11 task builder rules (see doc/link11-design.md)
    bool        FlagID;  // --id: separate I and D space images (RSX ID task)
    bool        FlagVerbose;  // -v/--verbose: trace the input blocks, symbols and relocations
    bool        FlagDA;  // --da: task has the debugging aid (ODT); the module named ODT* gives the ODT transfer address
    uint8_t     CURSPACE;  // pass 2: space of the current section, 0 = I, 1 = D, 2 = both (absolute)
    uint8_t     TXTSPACE;  // the same, for the text block waiting to be dumped
    bool        FlagAllowUndef;  // accept unresolved globals (warning only, exit status 0)
    //uint16_t    ENDOL;  // USE FOR CONTINUE SWITCHES /C OR //
    uint16_t    SEGNUM; // KEEP TRACK OF INPUT SEGMENT #'S

    // INPUT BUFFER INFORMATION

    uint16_t    IRAREA; // CHANNEL NUMBER AND .READ EMT CODE
    uint16_t    CURBLK; // RELATIVE INPUT BLOCK NUMBER
    //uint16_t    IBUF;   // INPUT BUFR ADR(ALSO END OF OUTPUT BUFR (OBUF+512))
    //uint16_t    IBFSIZ; // INPUT BUFR SIZE (MULTIPLE OF 256) WORD COUNT

    //uint16_t    OBLK;   // RELATIVE OUTPUT BLOCK #
    //uint16_t    OBUF;   // OUTPUT BUFR ADR

    //uint16_t    MBLK;   // OUTPUT BLK # (INIT TO -1 FOR BUMP BEFORE WRITE)
    uint16_t    MBPTR;  // OUTPUT BUFR POINTER (0 MEANS NO MAP OUTPUT)

    //uint16_t    CBLK;   // OUTPUT BLK # (INIT TO -1 FOR BUMP BEFORE WRITE)
    //uint16_t    CBPTR;  // DEFAULT IS NO CREF
    uint16_t MINADDR;  // Lowest TXT addr
    uint16_t MAXADDR;  // Highest TXT addr

};
extern struct tagGlobals Globals;

extern uint8_t* OutputBuffer;
extern size_t OutputBufferSize;
extern uint8_t* OutputBufferD;  // the D-space image of an ID task
extern uint8_t* OutputWrittenD;
extern int OutputBlockCountD;
extern uint8_t* OutputWritten;  // 1 for each OutputBuffer byte filled by a TXT record (for /LDA)
extern int OutputBlockCount;

extern FILE* outfileobj;
extern FILE* mapfileobj;
extern FILE* stbfileobj;

extern char savfilename[4096];


/////////////////////////////////////////////////////////////////////////////


void symbol_table_enter(int* pindex, const string& lkname, uint16_t lkwd);

void symbol_table_delete(int index);

void symbol_table_add_undefined(int index);

void symbol_table_remove_undefined(int index);

bool is_any_undefined();

bool symbol_table_dlooke(const string& lkname, uint16_t lkwd, uint16_t lkmsk, int* pindex);

bool symbol_table_lookup(const string& lkname, uint16_t lkwd, uint16_t lkmsk, int* pindex);

bool symbol_table_looke(const string& lkname, uint16_t lkwd, uint16_t lkmsk, int* pindex);

bool symbol_table_search(const string& lkname, uint16_t lkwd, uint16_t lkmsk, int* pindex);

void print_lml_table();

void print_symbol_table();

void mst_table_clear();

void print_mst_table();


void process_pass1();

void process_pass15();
void process_olb_libraries();

void process_pass1_endp1();

void process_pass_map_init();

void process_pass_map_done();

void process_pass_map_output();

void process_pass2_init();

void process_pass2();

void process_pass2_done();


/////////////////////////////////////////////////////////////////////////////
