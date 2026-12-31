
#define _CRT_SECURE_NO_WARNINGS

#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <ctype.h>
#include <assert.h>
#include <stdarg.h>
#include <time.h>
#include <errno.h>

#include <algorithm>
#include "main.h"
#include "tkberror.h"
#include "odl.h"
#include "ovl.h"
#ifndef _WIN32
#include <sys/wait.h>
#include <unistd.h>
#endif
#include "olb.h"
#include "filespec.h"
#include "tkbcmd.h"
#include "stb.h"

#if defined(_DEBUG) && defined(_MSC_VER)
#include <crtdbg.h>
#endif


/////////////////////////////////////////////////////////////////////////////


uint8_t* OutputBuffer = nullptr;
size_t OutputBufferSize = 0;
uint8_t* OutputWritten = nullptr;
int OutputBlockCount = 0;
uint8_t* OutputBufferD = nullptr;
uint8_t* OutputWrittenD = nullptr;
int OutputBlockCountD = 0;

FILE* outfileobj = nullptr;
FILE* mapfileobj = nullptr;
FILE* stbfileobj = nullptr;

struct tagGlobals Globals;

char savfilename[4096] = { 0 };

void println()
{
    putchar('\n');
}

void trace_println()
{
    if (Globals.FlagVerbose)
        putchar('\n');
}


/////////////////////////////////////////////////////////////////////////////


const uint32_t RAD50_ABS = rad50x2(". ABS.");  // ASECT


/////////////////////////////////////////////////////////////////////////////


// Initialize arrays and variables
void initialize()
{
    Globals = tagGlobals();   // value-initialise: zero the plain members, construct the std::string ones (a memset leaks them)

    free(SaveStatusArea);
    SaveStatusArea = (SaveStatusEntry*) ::calloc(SaveStatusCapacity, sizeof(SaveStatusEntry));
    SaveStatusCount = 0;

    SymbolTable = (SymbolTableEntry*) ::calloc(SymbolTableSize, sizeof(SymbolTableEntry));
    SymbolTableCount = 0;

    memset(LibraryModuleList, 0, LibraryModuleListSize * sizeof(LibraryModuleEntry));

    // Set globals defaults, see LINK1\START1
    Globals.NUMCOL = 3; // 3-COLUMN MAP IS NORMAL
    Globals.NUMBUF = 3; // NUMBER OF AVAILABLE CACHING BLOCKS (DEF=3)
    Globals.BEGBLK.symbol = RAD50_ABS;
    Globals.BEGBLK.code = 5;
    Globals.BEGBLK.flags = 0100/*CS$GBL*/ | 04/*CS$ALO*/;
    Globals.BEGBLK.value = 000001;  // INITIAL TRANSFER ADR TO 1
    Globals.ODTBLK = Globals.BEGBLK;
    //TODO
    Globals.DBOTTM = 01000;  // INITIAL BOTTOM ADR
    Globals.BOTTOM = 01000;  // INITIAL D-SPACE BOTTOM ADR
    Globals.KSWVAL = 128/*RELSTK*/;  // DEFAULT REL FILE STACK SIZE

    Globals.MINADDR = 0xFFFF;

    Globals.MODNAM = new string("");
    Globals.IDENT = new string("");
}

// Free all memory, close all files
void finalize()
{
    //printf("Finalization\n");

    if (SymbolTable != nullptr)
    {
        free(SymbolTable);  SymbolTable = nullptr;
    }

    for (int i = 0; i < SaveStatusCount; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;
        if (sscur->data != nullptr)
        {
            free(sscur->data);  sscur->data = nullptr;
        }
    }

    if (OutputBuffer != nullptr)
    {
        free(OutputBuffer);  OutputBuffer = nullptr;  OutputBufferSize = 0;
    }
    if (OutputWritten != nullptr)
    {
        free(OutputWritten);  OutputWritten = nullptr;
        free(OutputBufferD);  OutputBufferD = nullptr;
        free(OutputWrittenD);  OutputWrittenD = nullptr;
    }

    if (outfileobj != nullptr)
    {
        fclose(outfileobj);  outfileobj = nullptr;
    }
    if (mapfileobj != nullptr)
    {
        fclose(mapfileobj);  mapfileobj = nullptr;
    }
    if (stbfileobj != nullptr)
    {
        fclose(stbfileobj);  stbfileobj = nullptr;
    }
}

// Read all input files into memory
void prepare_read_files()
{
    const size_t MAX_INPUTFILE_SIZE = 64 * 1024 * 1024;  // sanity limit for one object or library file

    for (int i = 0; i < SaveStatusCount; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;
        assert(sscur->filename[0] != 0);
        if (sscur->data != nullptr)       // a module made here (GBLDEF)
            continue;

        FILE* file = filespec_fopen(sscur->filename);
        if (file == nullptr)
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_LOOKUP_FAILURE, TKB_FATAL, sscur->filename);   // E$R57
            fatal_error("ERR2: Failed to open input file: %s, error %d: %s.\n", sscur->filename, errno, strerror(errno));
        }

        fseek(file, 0L, SEEK_END);
        size_t filesize = ftell(file);
        if (filesize > MAX_INPUTFILE_SIZE)
            fatal_error("Input file %s too long.\n", sscur->filename);
        sscur->filesize = filesize;

        sscur->data = (uint8_t*)malloc(filesize);
        if (sscur->data == nullptr)
            fatal_error("Failed to allocate memory for input file %s\n", sscur->filename);

        fseek(file, 0L, SEEK_SET);
        size_t bytesread = fread(sscur->data, 1, filesize, file);
        if (bytesread != filesize)
            fatal_error("ERR2: Failed to read input file %s\n", sscur->filename);
        //printf("  File read %s, %d bytes.\n", sscur->filename, bytesread);

        fclose(file);

        // An object copied as blocks from an RSX volume has counted records, not formatted binary
        if (olb_is_record_file(sscur->data, sscur->filesize))
        {
            std::vector<uint8_t> converted;
            std::string err;
            if (!olb_record_file_to_object(sscur->data, sscur->filesize, converted, err))
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_ILLEGAL_FORMAT, TKB_FATAL, sscur->filename);   // E$R14
                else
                    fatal_error("ERR2: Bad object file %s: %s\n", sscur->filename, err.c_str());
            }
            free(sscur->data);
            sscur->filesize = converted.size();
            sscur->data = (uint8_t*)malloc(converted.size());
            memcpy(sscur->data, converted.data(), converted.size());
        }
    }
}

// Command line, Unix style (GNU conventions): -o FILE, -oFILE, --output=FILE, --output FILE,
// A module the options make (GBLDEF, GBLREF): the first input, not listed in the map
static void prepend_synthetic_module(const char* name, const std::vector<uint8_t>& object)
{
    if (SaveStatusCount >= SaveStatusAreaSize)
        fatal_error("Too many files specified (maximum %d).\n", SaveStatusAreaSize);
    memmove(SaveStatusArea + 1, SaveStatusArea, sizeof(SaveStatusEntry) * (size_t)SaveStatusCount);
    SaveStatusCount++;
    SaveStatusEntry* e = SaveStatusArea;
    memset(e, 0, sizeof(*e));
    snprintf(e->filename, sizeof(e->filename), "%s", name);
    e->filesize = object.size();
    e->data = (uint8_t*)malloc(object.size());
    memcpy(e->data, object.data(), object.size());
    e->nomap = true;
}

// bundled short flags (-mxw), "--" ends the options. The options are the LINK (RT-11)
// switches translated one to one, see doc/link11-user-guide.md for the table.

enum OptionId
{
    OPT_OUTPUT, OPT_MAP, OPT_SYMBOL_TABLE, OPT_STB_FILE, OPT_NO_BITMAP, OPT_WIDE, OPT_ALPHABETIZE,
    OPT_FOREGROUND, OPT_BIN, OPT_LDA, OPT_TRANSFER, OPT_STACK, OPT_BOTTOM, OPT_HIGH,
    OPT_ALLOW_UNDEFINED, OPT_ID, OPT_DA, OPT_TASK, OPT_UNITS, OPT_PR, OPT_AC, OPT_APR, OPT_NOCHK, OPT_NOSEND, OPT_PIC, OPT_PM, OPT_NOHDR, OPT_PRIORITY, OPT_EXTSK, OPT_STACKSIZE, OPT_WNDWS, OPT_ASG, OPT_GBLDEF, OPT_GBLXCL, OPT_VSECT, OPT_ABORT, OPT_ACTFIL, OPT_EXTSCT, OPT_FMTBUF, OPT_MAXBUF, OPT_GBLREF, OPT_GBLPAT, OPT_ABSPAT, OPT_ROPAR, OPT_CMPRT, OPT_IDENT, OPT_MU, OPT_NOMM, OPT_LIBRARY, OPT_ODL, OPT_TKB, OPT_TKBTASK, OPT_NOIP, OPT_IP, OPT_NOFP, OPT_SLAVE, OPT_COMPAT, OPT_ODTV, OPT_TSKV, OPT_UIC, OPT_PAR, OPT_CR, OPT_MA, OPT_DL, OPT_SS, OPT_RESSUP, OPT_SUPLIB, OPT_LIBR, OPT_RESLIB, OPT_COMMON, OPT_RESCOM, OPT_TARGET, OPT_HELP, OPT_VERSION, OPT_VERBOSE
};

struct OptionDescriptor
{
    const char* longname;
    char shortname;      // 0 if none
    bool hasvalue;
    OptionId id;
    const char* linkname;  // the LINK switch this replaces
};

static const OptionDescriptor g_Options[] =
{
    { "output",       'o', true,  OPT_OUTPUT,       "/EXECUTE:file" },
    { "map",          'm', false, OPT_MAP,          "/MAP" },
    { "symbol-table", 's', false, OPT_SYMBOL_TABLE, "/SYMBOLTABLE /STB" },
    { "stb", 0, true, OPT_STB_FILE, "FILE.STB (the symbol file is written under this name instead of the task's; implies --symbol-table)" },
    { "no-bitmap",    'x', false, OPT_NO_BITMAP,    "/NOBITMAP /X" },
    { "wide",         'w', false, OPT_WIDE,         "/WIDE /W" },
    { "alphabetize",  'a', false, OPT_ALPHABETIZE,  "/ALPHABETIZE /A" },
    { "foreground",   'r', false, OPT_FOREGROUND,   "/FOREGROUND /R" },
    { "bin",          0,   false, OPT_BIN,          "/BIN" },
    { "lda",          0,   false, OPT_LDA,          "/LDA" },
    { "transfer",     't', true,  OPT_TRANSFER,     "/T:addr" },
    { "stack",        0,   true,  OPT_STACK,        "/M:addr" },
    { "bottom",       'b', true,  OPT_BOTTOM,       "/B:addr" },
    { "high",         0,   true,  OPT_HIGH,         "/H:addr" },
    { "allow-undefined", 0, false, OPT_ALLOW_UNDEFINED, "(none: LINK always accepted them)" },
    { "id", 0, false, OPT_ID, "(none: TKB /ID, separate instruction and data space; --target=rsx11m)" },
    { "da", 0, false, OPT_DA, "(none: TKB /DA, task with the debugging aid: LB:[1,1]ODT.OBJ, or an input named ODT*, gives the start address; --target=rsx11m)" },
    { "pr", 0, false, OPT_PR, "/PR (privileged; --target=rsx11m)" },
    { "ac", 0, false, OPT_AC, "/AC (ancillary control processor; --target=rsx11m)" },
    { "apr", 0, true, OPT_APR, "the n of /PR:n, /AC:n: 0, 4 or 5 (default 5)" },
    { "no-checkpoint", 0, false, OPT_NOCHK, "/-CP" },
    { "no-send", 0, false, OPT_NOSEND, "/-SE" },
    { "pic", 0, false, OPT_PIC, "/PI" },
    { "pm", 0, false, OPT_PM, "/PM" },
    { "no-header", 0, false, OPT_NOHDR, "/-HD" },
    { "priority", 0, true, OPT_PRIORITY, "PRI=n" },
    { "extsk", 0, true, OPT_EXTSK, "EXTTSK=n (words)" },
    { "stack-size", 0, true, OPT_STACKSIZE, "STACK=n (decimal words; 256 if not given)" },
    { "wndws", 0, true, OPT_WNDWS, "WNDWS=n (address windows in addition to the task's own)" },
    { "asg", 0, true, OPT_ASG, "ASG=dev[n]:lun (decimal LUN, repeatable)" },
    { "gbldef", 0, true, OPT_GBLDEF, "GBLDEF=symbol:value (octal, repeatable)" },
    { "abort", 0, true, OPT_ABORT, "ABORT=n: stop the task build (the value is ignored)" },
    { "actfil", 0, true, OPT_ACTFIL, "ACTFIL=n: the number of files open at the same time (default 4): extends $$FSR1" },
    { "extsct", 0, true, OPT_EXTSCT, "EXTSCT=psect:bytes (octal, repeatable): extend a program section (an OVR one only if bigger)" },
    { "fmtbuf", 0, true, OPT_FMTBUF, "FMTBUF=n: the longest FORTRAN format (default 132): extends $$OBF1" },
    { "maxbuf", 0, true, OPT_MAXBUF, "MAXBUF=n: the longest record (default 132): extends $$IOB1" },
    { "gblref", 0, true, OPT_GBLREF, "GBLREF=sym[:sym...]: global symbol references from the root" },
    { "gblpat", 0, true, OPT_GBLPAT, "GBLPAT=seg:sym[+/-offset]:val[:val...] (octal, repeatable): patch relative to a global symbol" },
    { "abspat", 0, true, OPT_ABSPAT, "ABSPAT=seg:address:val[:val...] (octal, repeatable): patch at an address" },
    { "ropar", 0, true, OPT_ROPAR, "ROPAR=name: the partition of the read-only part of a /MU task (not stored in the image)" },
    { "vsect", 0, true, OPT_VSECT, "VSECT=psect:base:window[:physical] (octal; repeatable): a virtual program section, named by its PSECT" },
    { "gblxcl", 0, true, OPT_GBLXCL, "GBLXCL=symbol (repeatable): left out of the symbol file" },
    { "cmprt", 0, true, OPT_CMPRT, "CMPRT=symbol: the completion routine of a supervisor-mode library" },
    { "ident", 0, true, OPT_IDENT, "IDENT=name (the task identification, 6 characters)" },
    { "mu", 0, false, OPT_MU, "/MU (accepted; the read-only split it implies is not done yet)" },
    { "no-mm", 0, false, OPT_NOMM, "/-MM (unmapped system: the addresses in the header are real addresses)" },
    { "library", 0, false, OPT_LIBRARY, "/LI (a shared region: accepted, not done yet)" },
    { "odl", 0, true, OPT_ODL, "FILE.ODL: the overlay description (/MP); the disk overlay tree is built and its run-time modules are taken from the system library" },
    { "tkb-task", 0, true, OPT_TKBTASK, "N (with --tkb: the task N of the command file, from 0)" },
    { "tkb", 0, true, OPT_TKB, "FILE.TKB or FILE.CMD: a TKB command file (the first task in it) is read as if its options were given here" },
    { "io-page", 0, false, OPT_IP, "/IP: map the I/O page (the default; undoes --no-io-page)" },
    { "no-io-page", 0, false, OPT_NOIP, "/-IP: a /PR or /AC task over 12K that does not map the I/O page" },
    { "no-fp", 0, false, OPT_NOFP, "/-FP: no floating point save area in the header" },
    { "slave", 0, false, OPT_SLAVE, "/SL: the task is slaveable (TS$SLV)" },
    { "compat", 0, false, OPT_COMPAT, "/CM: built in compatibility mode (TS$CMP)" },
    { "odtv", 0, true, OPT_ODTV, "ODTV=symbol:size (words, 1-31): the ODT SST vector" },
    { "tskv", 0, true, OPT_TSKV, "TSKV=symbol:size (words, 1-31): the task SST vector" },
    { "uic", 0, true, OPT_UIC, "UIC=[g,m] (octal): the task UIC" },
    { "par", 0, true, OPT_PAR, "PAR=name[:base:size]" },
    { "cross-reference", 0, false, OPT_CR, "append a global cross reference to the map (/CR)" },
    { "map-all", 0, false, OPT_MA, "list the default library (SYSLIB) modules and symbols in the map too [/MA]" },
    { "dl", 0, true, OPT_DL, "FILE.OLB (the default library, searched last for what is still undefined; else LB:[1,1]SYSLIB.OLB if LB is set) [/DL]" },
    { "ressup", 0, true, OPT_RESSUP, "FILE[/-SV][:APR] (user-owned supervisor-mode library; symbols from FILE.STB, label from FILE.TSK)" },
    { "libr", 0, true, OPT_LIBR, "NAME/RO|RW[:APR] (system-owned shared region, LB:[1,1]NAME.TSK and .STB)" },
    { "reslib", 0, true, OPT_RESLIB, "FILE/RO|RW[:APR] (user-owned shared region)" },
    { "common", 0, true, OPT_COMMON, "NAME/RO|RW[:APR] (system-owned resident common)" },
    { "rescom", 0, true, OPT_RESCOM, "FILE/RO|RW[:APR] (user-owned resident common)" },
    { "suplib", 0, true, OPT_SUPLIB, "FILE[/-SV][:APR] (system-owned supervisor-mode library)" },
    { "ss", 0, true, OPT_SS, "FILE.STB/SS (selective symbol search of a symbol file)" },
    { "task", 0, true, OPT_TASK, "TASK=name (default: the output file name; --target=rsx11m)" },
    { "units", 0, true, OPT_UNITS, "UNITS=n (default 6; --target=rsx11m)" },
    { "target",       0,   true,  OPT_TARGET,       "rt11 (default) or rsx11m: the allocation rules" },
    { "help",         0,   false, OPT_HELP,         "show this help" },
    { "version",      0,   false, OPT_VERSION,      "show the version" },
    { "verbose",      'v', false, OPT_VERBOSE,      "trace the input blocks, GSD items, relocations and library modules" },
};

bool g_okHelpRequested = false;
OdlTree OverlayTree;   // the overlay description (--odl, /MP)
static int g_tkbtask = 0;   // --tkb-task: the task of a command file with several
bool g_okVersionRequested = false;

// Address/number value: octal by default as in RT-11; "0x" prefix for hex, trailing "." for decimal
static uint16_t parse_value(const char* optname, const char* text)
{
    if (text == nullptr || *text == 0)
        fatal_error("Option %s needs a value\n", optname);
    int base = 8;
    if (text[0] == '0' && (text[1] == 'x' || text[1] == 'X'))
        base = 16;
    char* end = nullptr;
    errno = 0;
    unsigned long value = strtoul(text, &end, base);
    if (end == text || errno != 0)
        fatal_error("Invalid value '%s' for option %s\n", text, optname);
    if (*end == '.' && end[1] == 0 && base == 8)
    {
        value = strtoul(text, nullptr, 10);
        end++;
    }
    if (*end != 0 || value > 0xFFFF)
        fatal_error("Invalid value '%s' for option %s\n", text, optname);
    return (uint16_t)value;
}

static uint16_t parse_even_address(const char* optname, const char* text)
{
    uint16_t value = parse_value(optname, text);
    if (value & 1)
        fatal_error("Invalid %s value, use even address\n", optname);
    return value;
}

static void add_input_file(const char* name);
static void parse_arguments(int argc, char** argv);
static std::string g_defaultlibrary;  // --dl: the library searched last

static void apply_option(const OptionDescriptor& opt, const char* optname, const char* value)
{
    switch (opt.id)
    {
    case OPT_OUTPUT:
        if (value == nullptr || *value == 0)
            fatal_error("Option %s needs a file name\n", optname);
        if (strlen(value) >= sizeof(savfilename))
            fatal_error("Too long filename: %s\n", value);
        strcpy(savfilename, value);
        break;
    case OPT_MAP:          Globals.FlagMAP = true;  break;
    case OPT_SYMBOL_TABLE: Globals.FlagSTB = true;  break;
    case OPT_STB_FILE:
        if (value == nullptr || *value == 0)
            fatal_error("Option %s needs a file name\n", optname);
        StbFileOverride = value;
        Globals.FlagSTB = true;
        break;
    case OPT_NO_BITMAP:    Globals.SWITCH |= SW_X;  break;
    case OPT_WIDE:         Globals.NUMCOL = 6;  break;  // 6 columns
    case OPT_ALPHABETIZE:  Globals.SWITCH |= SW_A;  break;
    case OPT_FOREGROUND:   Globals.SWITCH |= SW_R;  break;  //TODO: stack size
    case OPT_BIN:          Globals.FlagBIN = true;  break;
    case OPT_LDA:          Globals.FlagLDA = true;  break;
    case OPT_ALLOW_UNDEFINED: Globals.FlagAllowUndef = true;  break;
    case OPT_ID:              Globals.FlagID = true;  break;
    case OPT_DA:              Globals.FlagDA = true;  break;
    case OPT_TASK:            TaskNameOption = value;  break;
    case OPT_CR:              Globals.FlagCR = true;  Globals.FlagMAP = true;  break;
    case OPT_MA:              Globals.FlagMA = true;  break;
    case OPT_DL:              g_defaultlibrary = value;  break;
    case OPT_RESSUP:
    case OPT_SUPLIB:
    case OPT_LIBR:
    case OPT_RESLIB:
    case OPT_COMMON:
    case OPT_RESCOM:
        tsk_add_library(value, opt.id == OPT_SUPLIB, opt.id == OPT_RESSUP || opt.id == OPT_SUPLIB,
                        opt.id == OPT_LIBR || opt.id == OPT_COMMON, opt.id == OPT_COMMON || opt.id == OPT_RESCOM);
        add_input_file(SupLibs.back().stbpath.c_str());
        SaveStatusArea[SaveStatusCount - 1].suplib = (int)SupLibs.size();
        break;
    case OPT_SS:
        add_input_file(value);
        SaveStatusArea[SaveStatusCount - 1].selective = true;
        break;
    case OPT_PR:              TaskOpt.pr = true;  break;
    case OPT_AC:              TaskOpt.ac = true;  break;
    case OPT_APR:
        TaskOpt.apr = (int)parse_value(optname, value);
        if (TaskOpt.apr != 0 && (TaskOpt.apr < 4 || TaskOpt.apr > 7))   // INITL/BLDSG: the first APR is 0 or 4 and up (E$R3)
            tkb_error(TKBE_ILLEGAL_SWITCH, TKB_FATAL, (string("/PR:") + value).c_str());
        break;
    case OPT_NOCHK:           TaskOpt.nocheckpoint = true;  break;
    case OPT_NOSEND:          TaskOpt.nosend = true;  break;
    case OPT_PIC:             TaskOpt.pic = true;  break;
    case OPT_PM:              TaskOpt.pm = true;  break;
    case OPT_NOHDR:           TaskOpt.nohdr = true;  break;
    case OPT_PRIORITY:
        TaskOpt.priority = (int)strtol(value, nullptr, 10);
        if (TaskOpt.priority < 0 || TaskOpt.priority > 250)   // E$R53
            tkb_error(TKBE_ILLEGAL_PRIORITY, TKB_FATAL, (string("PRI=") + value).c_str());
        break;
    case OPT_STACKSIZE:       TaskOpt.stackwords = (int)strtol(value, nullptr, 10);  break;
    case OPT_WNDWS:
        TaskOpt.wndws = (int)strtol(value, nullptr, 10);
        if (TaskOpt.wndws < 0 || TaskOpt.wndws > 15)   // E$R85: at most 15 extra windows on RSX-11M-PLUS (7 on RSX-11M)
            tkb_error(TKBE_INVALID_WINDOW, TKB_FATAL, (string("WNDWS=") + value).c_str());
        break;
    case OPT_ASG:
    {
        // dev[n]:lun[:lun...]  (the unit n is decimal, so is each LUN)
        string v = value;
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        size_t colon = v.find(':');
        if (colon == string::npos || colon < 2)
            tkb_error(TKBE_OPTION_SYNTAX, TKB_FATAL, (string("ASG=") + value).c_str());
        string dev = v.substr(0, 2);
        int unit = colon > 2 ? atoi(v.c_str() + 2) : 0;
        for (size_t p = colon; p != string::npos; )
        {
            size_t q = v.find(':', p + 1);
            int lun = atoi(v.substr(p + 1, q == string::npos ? string::npos : q - p - 1).c_str());
            if (lun < 1 || lun > 250)
                tkb_error(TKBE_ILLEGAL_LUN, TKB_FATAL, (string("ASG=") + value).c_str());
            TaskOpt.asg.push_back({ dev, unit, lun });
            p = q;
        }
        break;
    }
    case OPT_GBLDEF:
    {
        string v = value;
        size_t colon = v.find(':');
        if (colon == string::npos || colon == 0 || colon > 6)
            tkb_error(TKBE_OPTION_SYNTAX, TKB_FATAL, (string("GBLDEF=") + value).c_str());
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        TaskOpt.gbldef.push_back({ v.substr(0, colon), parse_value(optname, v.c_str() + colon + 1) });
        break;
    }
    case OPT_GBLXCL:          TaskOpt.gblxcl.push_back(value);  break;
    case OPT_VSECT:
    {
        // psect:base:window[:physical], octal
        string v = value;
        vector<string> f;
        size_t from = 0;
        for (;;)
        {
            size_t c = v.find(':', from);
            f.push_back(v.substr(from, c == string::npos ? string::npos : c - from));
            if (c == string::npos) break;
            from = c + 1;
        }
        if (f.size() < 3)
            tkb_error(TKBE_INSUFFICIENT_PARAMETERS, TKB_FATAL, (string("VSECT=") + value).c_str());
        if (f.size() > 4)
            tkb_error(TKBE_TOO_MANY_PARAMETERS, TKB_FATAL, (string("VSECT=") + value).c_str());
        if (f[0].empty() || f[0].size() > 6)
            tkb_error(TKBE_OPTION_SYNTAX, TKB_FATAL, (string("VSECT=") + value).c_str());
        TaskOptions::VSect vs;
        vs.name = f[0];
        for (char& c : vs.name) c = (char)toupper((unsigned char)c);
        const unsigned long base = strtoul(f[1].c_str(), nullptr, 8), window = strtoul(f[2].c_str(), nullptr, 8);
        if (base > 0177777 || window > 0200000 || base + window > 0200000)   // (the last byte is 177777)
            tkb_error(TKBE_VSECT_LIMITS, TKB_DIAG, (string("VSECT=") + value).c_str());   // E$R90: a diagnostic
        vs.base = (uint16_t)base;
        vs.window = (uint16_t)window;
        vs.phys = f.size() > 3 ? (uint32_t)strtoul(f[3].c_str(), nullptr, 8) : 0;
        TaskOpt.vsects.push_back(vs);
        break;
    }
    case OPT_ABORT:
        tkb_error(TKBE_ABORTED, TKB_FATAL, (string("ABORT=") + value).c_str());
        break;
    case OPT_ACTFIL:          TaskOpt.actfil = (int)strtol(value, nullptr, 10);  break;
    case OPT_FMTBUF:          TaskOpt.extscts.push_back({ "$$OBF1", (uint32_t)strtoul(value, nullptr, 10) });  break;
    case OPT_MAXBUF:          TaskOpt.extscts.push_back({ "$$IOB1", (uint32_t)strtoul(value, nullptr, 10) });  break;
    case OPT_EXTSCT:
    {
        string v = value;
        size_t colon = v.find(':');
        if (colon == string::npos || colon == 0 || colon > 6)
            tkb_error(TKBE_INSUFFICIENT_PARAMETERS, TKB_FATAL, (string("EXTSCT=") + value).c_str());
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        TaskOpt.extscts.push_back({ v.substr(0, colon), (uint32_t)strtoul(v.c_str() + colon + 1, nullptr, 8) });
        break;
    }
    case OPT_GBLREF:
    {
        string v = value;
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        size_t from = 0;
        for (;;)
        {
            size_t c = v.find(':', from);
            string name = v.substr(from, c == string::npos ? string::npos : c - from);
            if (name.empty() || name.size() > 6)
                tkb_error(TKBE_OPTION_SYNTAX, TKB_FATAL, (string("GBLREF=") + value).c_str());
            TaskOpt.gblref.push_back(name);
            if (c == string::npos) break;
            from = c + 1;
        }
        break;
    }
    case OPT_GBLPAT:
    case OPT_ABSPAT:
    {
        // seg:address:val... or seg:sym[+/-offset]:val...; the values and the address are octal
        const bool global = opt.id == OPT_GBLPAT;
        string v = value;
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        vector<string> f;
        size_t from = 0;
        for (;;)
        {
            size_t c = v.find(':', from);
            f.push_back(v.substr(from, c == string::npos ? string::npos : c - from));
            if (c == string::npos) break;
            from = c + 1;
        }
        const string line = string(global ? "GBLPAT=" : "ABSPAT=") + value;
        if (f.size() < 3)
            tkb_error(TKBE_INSUFFICIENT_PARAMETERS, TKB_FATAL, line.c_str());
        if (f.size() > 10)
            tkb_error(TKBE_TOO_MANY_PARAMETERS, TKB_FATAL, line.c_str());
        TaskOptions::Patch p;
        p.segment = f[0];
        if (global)
        {
            size_t sign = f[1].find_first_of("+-");
            p.symbol = f[1].substr(0, sign);
            if (sign != string::npos)
                p.address = (int32_t)strtol(f[1].c_str() + sign + (f[1][sign] == '+' ? 1 : 0), nullptr, 8);
        }
        else
            p.address = (int32_t)strtol(f[1].c_str(), nullptr, 8);
        for (size_t i = 2; i < f.size(); i++)
        {
            const unsigned long val = strtoul(f[i].c_str(), nullptr, 8);
            if (val > 0177777)
                tkb_error(TKBE_OPTION_SYNTAX, TKB_FATAL, line.c_str());
            p.values.push_back((uint16_t)val);
        }
        TaskOpt.patches.push_back(p);
        break;
    }
    case OPT_ROPAR:           TaskOpt.ropar = value;  break;
    case OPT_CMPRT:           TaskOpt.cmprt = value;  break;
    case OPT_IDENT:           *Globals.IDENT = value; TaskOpt.explicitIdent = true; break;
    case OPT_MU:              TaskOpt.mu = true;  break;
    case OPT_NOMM:            TaskOpt.nomm = true;  break;
    case OPT_LIBRARY:         TaskOpt.library = true;  break;
    case OPT_ODL:             TaskOpt.odl = value;  break;
    case OPT_TKBTASK:         g_tkbtask = atoi(value);  break;
    case OPT_TKB:
    {
        std::vector<string> a;
        string err;
        if (!tkb_command_file_args(value, a, err, g_tkbtask))
        {
            if (tkb_command_file_error() >= 0)
                tkb_error((TkbError)tkb_command_file_error(), TKB_FATAL, err.c_str());
            fatal_error("%s: %s\n", value, err.c_str());
        }
        std::vector<char*> av;
        av.push_back((char*)"link11");
        for (string& s : a)
            av.push_back((char*)s.c_str());
        parse_arguments((int)av.size(), av.data());
        break;
    }
    case OPT_NOIP:            TaskOpt.noip = true;  break;
    case OPT_IP:              TaskOpt.noip = false; break;
    case OPT_NOFP:            TaskOpt.nofp = true;  break;
    case OPT_SLAVE:           TaskOpt.slave = true;  break;
    case OPT_COMPAT:          TaskOpt.compat = true;  break;
    case OPT_ODTV:
    case OPT_TSKV:
    {
        string v = value;      // symbol:size, the size in words
        size_t colon = v.find(':');
        int size = (colon == string::npos) ? 0 : (int)strtol(v.c_str() + colon + 1, nullptr, 10);
        if (size <= 0 || size >= 32)
            tkb_error(TKBE_ILLEGAL_VECTOR, TKB_FATAL);   // P2OPT: E$R54
        for (char& c : v)
            c = (char)toupper((unsigned char)c);
        (opt.id == OPT_ODTV ? TaskOpt.odtv : TaskOpt.tskv) = v.substr(0, colon);
        (opt.id == OPT_ODTV ? TaskOpt.odtvsize : TaskOpt.tskvsize) = size;
        break;
    }
    case OPT_UIC:
    {
        unsigned g = 0, m = 0;
        if (sscanf(value, "[%o,%o]", &g, &m) != 2 || g > 0377 || m > 0377)
            fatal_error("Illegal UIC %s\n", value);
        TaskOpt.uic = (uint16_t)((g << 8) | m);
        break;
    }
    case OPT_EXTSK:           TaskOpt.extsk = (int)strtol(value, nullptr, 10);  break;
    case OPT_PAR:
        {
            TaskOpt.partition = value;
            const char* c1 = strchr(value, ':');
            const char* c2 = (c1 != nullptr) ? strchr(c1 + 1, ':') : nullptr;
            if (c2 != nullptr)
            {
                TaskOpt.parbase = parse_value(optname, string(c1 + 1, c2).c_str());
                TaskOpt.parsize = parse_value(optname, c2 + 1);
            }
        }
        break;
    case OPT_UNITS:
        TaskUnitsOption = (int)strtol(value, nullptr, 10);
        if (TaskUnitsOption < 0 || TaskUnitsOption > 250)   // E$R49
            tkb_error(TKBE_ILLEGAL_UNITS, TKB_FATAL, (string("UNITS=") + value).c_str());
        break;
    case OPT_TARGET:
        if (value != nullptr && strcmp(value, "rt11") == 0)
            Globals.FlagRsx = false;
        else if (value != nullptr && strcmp(value, "rsx11m") == 0)
            Globals.FlagRsx = true;
        else
            fatal_error("Invalid --target value '%s', use rt11 or rsx11m\n", value != nullptr ? value : "");
        break;
    case OPT_TRANSFER:
        Globals.BEGBLK.value = parse_value(optname, value);
        Globals.SWITCH |= SW_T;
        break;
    case OPT_STACK:  // Initial stack address
        //TODO: Ability to assign a symbol
        Globals.STKBLK.value = parse_even_address(optname, value);
        Globals.SWITCH |= SW_M;
        break;
    case OPT_BOTTOM:  // Lowest address for the link
    {
        uint16_t addr = parse_even_address(optname, value);
        Globals.SWITCH |= SW_B;
        Globals.BOTTOM = addr;
        Globals.DBOTTM = addr;
        break;
    }
    case OPT_HIGH:  // Highest address for the link
    {
        uint16_t addr = parse_even_address(optname, value);
        Globals.SWITCH |= SW_H;
        Globals.HSWVAL = addr;
        Globals.DHSWVL = addr;
        break;
    }
    case OPT_HELP:    g_okHelpRequested = true;  break;
    case OPT_VERSION: g_okVersionRequested = true;  break;
    case OPT_VERBOSE: Globals.FlagVerbose = true;  break;
    }
}

// Parses "--name", "--name=value"; returns number of extra argv entries consumed (0 or 1)
static int parse_long_option(const char* arg, const char* next)
{
    const char* name = arg + 2;
    const char* eq = strchr(name, '=');
    size_t namelen = eq != nullptr ? (size_t)(eq - name) : strlen(name);
    for (const OptionDescriptor& opt : g_Options)
    {
        if (strlen(opt.longname) != namelen || strncmp(opt.longname, name, namelen) != 0)
            continue;
        char optname[40];
        snprintf(optname, sizeof(optname), "--%s", opt.longname);
        if (!opt.hasvalue)
        {
            if (eq != nullptr)
                fatal_error("Option %s does not take a value\n", optname);
            apply_option(opt, optname, nullptr);
            return 0;
        }
        if (eq != nullptr)
        {
            apply_option(opt, optname, eq + 1);
            return 0;
        }
        apply_option(opt, optname, next);  // value in the next argument
        return next != nullptr ? 1 : 0;
    }
    fatal_error("Unknown command line option '%s'\n", arg);
    return 0;
}

// Parses "-abc", "-ovalue", "-o value"; returns number of extra argv entries consumed (0 or 1)
static int parse_short_options(const char* arg, const char* next)
{
    for (const char* cur = arg + 1; *cur != 0; cur++)
    {
        const OptionDescriptor* found = nullptr;
        for (const OptionDescriptor& opt : g_Options)
            if (opt.shortname != 0 && opt.shortname == *cur)
                found = &opt;
        if (found == nullptr)
            fatal_error("Unknown command line option '-%c'\n", *cur);
        char optname[3] = { '-', *cur, 0 };
        if (!found->hasvalue)
        {
            apply_option(*found, optname, nullptr);
            continue;
        }
        if (cur[1] != 0)  // value attached
        {
            apply_option(*found, optname, cur + 1);
            return 0;
        }
        apply_option(*found, optname, next);
        return next != nullptr ? 1 : 0;
    }
    return 0;
}

static void add_input_file(const char* name)
{
    if (SaveStatusCount == SaveStatusAreaSize)
        fatal_error("Too many files specified (maximum %d).\n", SaveStatusAreaSize);
    SaveStatusEntry* sscur = SaveStatusArea + SaveStatusCount;
    FileSpec spec;
    if (!filespec_resolve(name, ".OBJ", spec))
        fatal_error("Cannot find %s (logical names are looked up as environment variables)\n", name);
    if (strlen(spec.path.c_str()) >= sizeof(sscur->filename))
        fatal_error("Too long filename: %s\n", name);
    strcpy(sscur->filename, spec.path.c_str());
    sscur->selective = spec.selective;
    sscur->nmodules = 0;
    for (const string& m : spec.modules)
        if (sscur->nmodules < 8)
            snprintf(sscur->modules[sscur->nmodules++], sizeof(sscur->modules[0]), "%s", m.c_str());
    SaveStatusCount++;
    //TODO: Options associated with the file
}

// PROCESS COMMAND STRING SWITCHES, see LINK1\SWLOOP
static void parse_arguments(int argc, char** argv)
{
    bool optionsended = false;
    for (int arg = 1; arg < argc; arg++)
    {
        const char* argvcur = argv[arg];
        const char* next = arg + 1 < argc ? argv[arg + 1] : nullptr;

        if (!optionsended && strcmp(argvcur, "--") == 0)
            optionsended = true;
        else if (!optionsended && argvcur[0] == '-' && argvcur[1] == '-')
            arg += parse_long_option(argvcur, next);
        else if (!optionsended && argvcur[0] == '-' && argvcur[1] != 0)
            arg += parse_short_options(argvcur, next);
        else
            add_input_file(argvcur);

        if (g_okHelpRequested || g_okVersionRequested)
            return;
    }
}

void parse_commandline(int argc, char **argv)
{
    assert(argv != nullptr);

    parse_arguments(argc, argv);
    if (g_okHelpRequested || g_okVersionRequested)
        return;

    // CMPRT=sym: the completion routine of a supervisor-mode library is referred to from the root, so it is searched for in the libraries
    if (Globals.FlagRsx && !TaskOpt.cmprt.empty())
        TaskOpt.gblref.push_back(TaskOpt.cmprt);
    if (!TaskOpt.odl.empty())
    {
        odl_read(TaskOpt.odl, OverlayTree);
        ovl_number(OverlayTree);
        // an overlaid task refers to the overlay run-time system (MLSG2): .NOVLY, and $AUTO if a segment is loaded automatically
        TaskOpt.gblref.push_back(".NOVLY");
        for (const OdlSegment& seg : OverlayTree.segments)
            if (seg.autoload)
            {
                TaskOpt.gblref.push_back("$AUTO");
                break;
            }
        // the files of the segments in the order the task builder walks the tree; each file knows its segment
        // (TKB selects the segments farthest from the root first, TKB.txt 4.2.2: the references of a segment are resolved when its
        // definitions are read, so the segments farthest from the root come first)
        std::vector<size_t> walk;
        for (size_t sn = 0; sn < OvlSegments.size(); sn++)
            walk.push_back(sn);
        std::stable_sort(walk.begin(), walk.end(), [](size_t a, size_t b) { return OvlSegments[a].level > OvlSegments[b].level; });
        for (size_t sn : walk)
            for (const OdlOperand& op : OverlayTree.segments[(size_t)OvlSegments[sn].odl].operands)
                if (op.kind == OdlOperand::FILE)
                {
                    string name = op.text;
                    for (char& ch : name)      // an ODL operand is an RSX specification, whatever case it is written in:
                        ch = (char)toupper((unsigned char)ch);      // krb5/lb is the library KRB5, not a host path
                    if (!filespec_is_rsx(name) && name.find('.') == string::npos)
                        name += ".OBJ";                       // the default type of an input file
                    add_input_file(name.c_str());
                    SaveStatusArea[SaveStatusCount - 1].segnum = (int)sn;
                }
    }

    // GBLDEF: an absolute module with the definitions, first, so that they are there before the modules that refer to them
    if (!TaskOpt.gbldef.empty())
    {
        if (SaveStatusCount >= SaveStatusAreaSize)
            fatal_error("Too many files specified (maximum %d).\n", SaveStatusAreaSize);
        Stb stb;
        stb.module = "GBLDEF";
        std::vector<StbSymbol> defs;
        for (const auto& d : TaskOpt.gbldef)
        {
            StbSymbol s;
            s.name = d.first;
            s.value = d.second;
            s.relocatable = false;
            defs.push_back(s);
        }
        std::vector<const StbSymbol*> ptrs;
        for (const StbSymbol& s : defs)
            ptrs.push_back(&s);
        std::vector<uint8_t> object;
        stb_make_object(stb, ptrs, object);
        prepend_synthetic_module("GBLDEF", object);
    }

    // GBLREF: references from the root, as a module of their own (the symbols are searched for in the libraries)
    if (!TaskOpt.gblref.empty())
    {
        Stb stb;
        stb.module = "GBLREF";
        stb.references = TaskOpt.gblref;
        std::vector<const StbSymbol*> none;
        std::vector<uint8_t> object;
        stb_make_object(stb, none, object, true);
        prepend_synthetic_module("GBLREF", object);
    }

    // /DA: TKB takes the debugging aid, LB:[1,1]ODT.OBJ (ODTID.OBJ for an ID task), unless an ODT module is an input
    if (Globals.FlagRsx && Globals.FlagDA && SaveStatusCount > 0 && SaveStatusCount < SaveStatusAreaSize)
    {
        bool haveodt = false;
        for (int i = 0; i < SaveStatusCount; i++)
        {
            string name = SaveStatusArea[i].filename;
            size_t slash = name.find_last_of("/\\");
            if (slash != string::npos) name.erase(0, slash + 1);
            for (char& c : name) c = (char)toupper((unsigned char)c);
            if (name.compare(0, 3, "ODT") == 0)
                haveodt = true;
        }
        FileSpec odt;
        if (!haveodt && getenv("LB") != nullptr && filespec_resolve(Globals.FlagID ? "LB:[1,1]ODTID.OBJ" : "LB:[1,1]ODT.OBJ", ".OBJ", odt))
            add_input_file(odt.path.c_str());
    }

    // TKB searches the default library once more, after all the files, for the symbols still undefined (manual 4.2.3)
    if (Globals.FlagRsx && SaveStatusCount > 0 && SaveStatusCount < SaveStatusAreaSize)
    {
        FileSpec dl;
        if (!g_defaultlibrary.empty())
            add_input_file(g_defaultlibrary.c_str());
        else if (getenv("LB") != nullptr && filespec_resolve("LB:[1,1]SYSLIB.OLB", ".OLB", dl))
            add_input_file(dl.path.c_str());
        else
            dl.path.clear();
        if (!g_defaultlibrary.empty() || !dl.path.empty())
            SaveStatusArea[SaveStatusCount - 1].nomap = true;
    }

    // Validate command line params
    if (SaveStatusCount == 0)
    {
        if (Globals.FlagRsx)
            tkb_error(TKBE_NO_INPUT, TKB_FATAL);   // E$R2
        fatal_error("Input file not specified.\n");
    }
    if (Globals.FlagRsx)   // ASG=dev:lun with a LUN above UNITS (E$R48; the default is 6 units)
    {
        const int units = (TaskUnitsOption >= 0) ? TaskUnitsOption : 6;
        for (const TaskOptions::Asg& a : TaskOpt.asg)
            if (a.lun > units)
                tkb_error(TKBE_ILLEGAL_LUN, TKB_FATAL, (string("ASG=") + a.device + ":" + std::to_string(a.lun)).c_str());
    }
    if (Globals.FlagBIN && Globals.FlagLDA)
        fatal_error("Options --bin and --lda are mutually exclusive.\n");
}

void print_banner()
{
    printf("PCLINK11  %s  %s\n", APP_VERSION_STRING, __DATE__);
}

void print_help()
{
    print_banner();
    printf("\n"
           "Usage: link11 [options] [--] input-file...\n"
           "       link11 --tkb COMMAND-FILE [options]\n"
           "Options (with the LINK switch or TKB option each one replaces, or what it does):\n");
    for (const OptionDescriptor& opt : g_Options)
    {
        string name = opt.shortname != 0 ? string("-") + opt.shortname + ", " : string("    ");
        name += string("--") + opt.longname;
        if (opt.hasvalue)
            name += "=ARG";
        if (opt.linkname != nullptr && opt.linkname[0] != 0)
            printf("  %-28s %s\n", name.c_str(), opt.linkname);
        else
            printf("  %s\n", name.c_str());
    }
    printf("Values are octal; use a 0x prefix for hex or a trailing '.' for decimal.\n"
           "Options may be given as -oFILE, -o FILE, --output=FILE or --output FILE.\n"
           "Use -- before file names that begin with '-'.\n"
           "See doc/link11-user-guide.md and the link11(1) manual page.\n");
}

// A command file with several tasks: each is linked by a run of this program of its own (the linker keeps its state in globals)
static int run_tkb_tasks(int argc, char* argv[])
{
#ifdef _WIN32
    (void)argc; (void)argv;
    return -1;
#else
    string file;
    int at = -1;
    for (int i = 1; i < argc; i++)
        if (string(argv[i]).compare(0, 11, "--tkb-task=") == 0 || string(argv[i]) == "--tkb-task")
            return -1;
    for (int i = 1; i < argc; i++)
    {
        const string a = argv[i];
        if (a == "--tkb" && i + 1 < argc)
            file = argv[at = i + 1];
        else if (a.compare(0, 6, "--tkb=") == 0)
            file = a.substr(6), at = i;
    }
    if (file.empty() || tkb_command_file_tasks(file.c_str()) < 2)
        return -1;
    int status = 0;
    for (int k = 0; k < tkb_command_file_tasks(file.c_str()); k++)
    {
        std::vector<string> cmd;
        for (int i = 0; i < argc; i++)
            cmd.push_back(argv[i]);
        cmd.insert(cmd.begin() + 1, "--tkb-task=" + std::to_string(k));
        std::vector<char*> av;
        for (string& s : cmd)
            av.push_back((char*)s.c_str());
        av.push_back(nullptr);
        fflush(stdout);
        pid_t pid = fork();
        if (pid == 0)
        {
            execv(argv[0], av.data());
            _exit(127);
        }
        int st = 0;
        waitpid(pid, &st, 0);
        const int rc = WIFEXITED(st) ? WEXITSTATUS(st) : 4;
        status = rc > status ? rc : status;
    }
    (void)at;
    return status;
#endif
}

int main(int argc, char *argv[])
{
#if defined(_DEBUG) && defined(_MSC_VER)
    _CrtSetDbgFlag(_CRTDBG_ALLOC_MEM_DF);
    int n = 0;
    _CrtSetBreakAlloc(n);
    _CrtSetReportMode(_CRT_WARN, _CRTDBG_MODE_FILE);
    _CrtSetReportFile(_CRT_WARN, _CRTDBG_FILE_STDOUT);
    _CrtSetReportMode(_CRT_ERROR, _CRTDBG_MODE_FILE);
    _CrtSetReportFile(_CRT_ERROR, _CRTDBG_FILE_STDOUT);
#endif

    assert(sizeof(uint8_t) == 1);
    assert(sizeof(uint16_t) == 2);
    assert(sizeof(uint32_t) == 4);

    if (argc <= 1)
    {
        print_help();
        exit(EXIT_FAILURE);
    }

    {
        const int multi = run_tkb_tasks(argc, argv);
        if (multi >= 0)
            return multi;
    }

    atexit(finalize);

    initialize();

    parse_commandline(argc, argv);
    if (Globals.FlagVerbose)
        print_banner();
    if (g_okHelpRequested)
    {
        print_help();
        exit(EXIT_SUCCESS);
    }
    if (g_okVersionRequested)
    {
        print_banner();
        printf(
            "Cross-linker, porting PDP-11 LINK to C/C++, WIP\n"
            "Ported in 2019-2020 by nzeemin\n"
            "License LGPLv3: GNU Lesser General Public License v3.0 https://www.gnu.org/licenses/lgpl-3.0.html\n"
            "Source code: https://github.com/nzeemin/pclink11\n");
        exit(EXIT_SUCCESS);
    }

    prepare_read_files();

    trace_printf("PASS 1\n");
    Globals.PAS1_5 = 0;  // PASS 1 PHASE INDICATOR
    process_pass1();
    process_olb_libraries();  // native .OLB libraries
    if (Globals.PAS1_5 & 1)  // BIT 0 SET IF TO DO 1.5 (we have library files)
    {
        trace_printf("PASS 1.5\n");
        Globals.PAS1_5 = 128;
        process_pass15();  // SCANS ONLY LIBRARIES
    }
    process_pass1_endp1();

    //print_symbol_table();//DEBUG
    trace_printf("PASS MAP\n");
    assert(mapfileobj == nullptr);
    process_pass_map_init();
    process_pass_map_output();
    process_pass_map_done();
    assert(mapfileobj == nullptr);
    assert(stbfileobj == nullptr);
    assert(outfileobj == nullptr);

    //print_symbol_table();//DEBUG
    trace_printf("PASS 2\n");
    process_pass2_init();
    assert(outfileobj != nullptr);
    Globals.PAS1_5 = 0;
    process_pass2();  // Non-library pass
    if (Globals.PAS1_5 & 1)  // BIT 0 SET IF TO DO 1.5 (we have library files)
    {
        trace_printf("PASS 2.5\n");
        Globals.PAS1_5 |= 128;  // MARK BEGINING OF 2ND HALF OF PASS
        process_pass2();  // Library pass
    }
    process_pass2_done();
    assert(outfileobj == nullptr);

    // Unresolved globals: the image and map are written for diagnosis, but this is not a clean success
    bool undefined = Globals.UNDLST != 0;
    if (undefined && !Globals.FlagAllowUndef)
    {
        printf("ERROR: undefined globals (use --allow-undefined to accept)\n");
        finalize();
        return 2;
    }

    printf(tkb_diagnostic_count() > 0 ? "FINISHED WITH DIAGNOSTICS\n" : undefined ? "SUCCESS (with undefined globals)\n" : "SUCCESS\n");
    finalize();

#if defined(_DEBUG) && defined(_MSC_VER)
    if (_CrtDumpMemoryLeaks())
        printf("ERROR: Memory leak detected\n");
#endif

    return tkb_exit_status();
}


/////////////////////////////////////////////////////////////////////////////
