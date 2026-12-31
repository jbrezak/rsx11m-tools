// tsk.cpp: the label block group and the task header of an RSX-11M-PLUS task image (--target=rsx11m).
//
// The layout follows the Task Builder (HEADR.MAC, TABLS.MAC) and Appendix B of the Task Builder manual:
//   label block 0      task and library data
//   label block 1(+2)  the LUN assignments (4 bytes per LUN: device name, unit)
//   task header        at virtual address 0 of the I-space image, below the bottom address
//   I image, then the D image of an ID task
//
// Offsets are octal in the comments, as in the manual.

#include "buildtime.h"
#include "main.h"
#include "ovl.h"
#include "filespec.h"
#include "tkberror.h"

#include <ctime>

TaskMapInfo TaskInfo;
std::map<string, TaskSymbol> TaskSymbols;
TaskOptions TaskOpt;
string TaskNameOption;
int TaskUnitsOption = -1;
std::vector<TaskLibrary> TaskLibraries;

namespace
{

const int DefaultUnits = 6;       // STOPT: DFUNT
const int LabelBlockSize = 512;
const int IdLabelShift = 0340;    // L$BXLN: the label's variable part moves down by this much for an ID task

// DNSUPD-style automatic LUN symbols (P4MAL LUNTBL): a symbol found in the task gets the next LUN number
// patched in, and the LUN is assigned to the device
struct AutoLun { const char* symbol; const char* device; };
const AutoLun AutoLuns[] =
{
    { ".NLUNS", nullptr },
    { ".MOLUN", "TI" },
    { ".MBLUN", "SY" },   // RMS multiple-buffer LUN
    { ".USLU2", "SY" },   // a LUN TKB provides that the program does not otherwise use (TCP/IP documentation 13.2.3, RESLUN); DNSUPD: LUN 5 = SY
    { ".NOVLY", "OV" },   // P4MAL: the LUN used to read disk overlays
    { ".ODTL1", "TI" },
    { ".ODTL2", "CL" },
    { ".TRLUN", "CL" },
};

bool has_disk_overlay_runtime()
{
    int index;
    return ovl_active() && symbol_table_lookup("$$OVDT", SY_SEC, (uint16_t)~(SY_SEC | SY_SEG), &index);
}

bool auto_lun_enabled(const AutoLun& lun)
{
    // A root-only tree or a synthetic task without OVDAT has no overlay I/O.
    return strcmp(lun.symbol, ".NOVLY") != 0 || has_disk_overlay_runtime();
}

struct DefaultAssign { const char* device; int lun; };
const DefaultAssign DefaultAssigns[] =   // TABLS: $DFASG
{
    { "SY", 1 }, { "SY", 2 }, { "SY", 3 }, { "SY", 4 }, { "TI", 5 }, { "CL", 6 },
};

void put16(std::vector<uint8_t>& b, size_t off, uint16_t v)
{
    if (off + 2 > b.size())
        return;
    b[off] = (uint8_t)(v & 0xff);  b[off + 1] = (uint8_t)(v >> 8);
}

void put16(uint8_t* b, size_t off, uint16_t v)
{
    b[off] = (uint8_t)(v & 0xff);  b[off + 1] = (uint8_t)(v >> 8);
}

uint16_t symval(const char* name, bool* dspace = nullptr)
{
    auto it = TaskSymbols.find(name);
    if (it == TaskSymbols.end())
        return 0;
    if (dspace != nullptr)
        *dspace = it->second.dspace;
    return it->second.value;
}

bool symdef(const char* name)
{
    return TaskSymbols.find(name) != TaskSymbols.end();
}

uint16_t asciipair(const char* dev)
{
    return (uint16_t)((uint8_t)dev[0] | ((uint8_t)dev[1] << 8));
}

}  // namespace

uint16_t tsk_stack_bytes()
{
    return (uint16_t)(TaskOpt.stackwords < 0 ? 01000 : TaskOpt.stackwords * 2);
}

// The first address of the task image proper: the header (HEADR: 076 + 4 per LUN + 16 per window + 20) and, with /FP, the 25 word
// floating point save area; the stack starts there (checked against tstcmk, tstsesu, tstlfile and tstrgn).
static int segment_descriptor_extra();

uint16_t tsk_first_free()
{
    int nunit = (TaskUnitsOption >= 0) ? TaskUnitsOption : DefaultUnits;
    for (const AutoLun& a : AutoLuns)
    {
        int index;
        if (a.device != nullptr && auto_lun_enabled(a) && symbol_table_lookup(a.symbol, 0, (uint16_t)~SY_SEC, &index) && (SymbolTable[index].status & SY_UDF) == 0)
            nunit++;
    }
    int windows = (1 + (Globals.FlagID ? 1 : 0)) * (TaskOpt.mu ? 2 : 1) + TaskOpt.wndws;   // /MU: a read-only window too
    for (const TaskLibrary& lib : TaskLibraries)
        windows += lib.windows & 0xff;
    uint16_t first = tsk_base();
    if (!TaskOpt.nohdr)
        first = (uint16_t)(first + 076 + 4 * nunit + 16 * windows + 20 + segment_descriptor_extra() + (TaskOpt.nofp ? 0 : 062));
    return first;
}

// A library with resident overlays has bigger segment descriptors (P2LBR: $SZSEG is the largest the libraries ask for, S$ZSEG+2 and up),
// which the task header carries (tstrms with DAPRES: 4 bytes)
static int segment_descriptor_extra()
{
    int most = 0;
    for (const TaskLibrary& lib : TaskLibraries)
        most = lib.seg > most ? lib.seg : most;
    const int standard = (Globals.FlagID && ovl_active()) || OvlResidentLibraries ? 022 : 016;
    return std::max(0, most - standard);
}

uint32_t tsk_mapped_array_bytes()
{
    uint32_t total = 0;
    for (const TaskOptions::VSect& vs : TaskOpt.vsects)
        total += (vs.phys * 64 + 511) / 512 * 512;
    return total;
}

uint16_t tsk_base()
{
    // PAR=name:base:length: the base is the virtual address of a headerless common (PTYCOM, PAR=GEN:140000:4000).  A task with a
    // header that is /PR or /AC is mapped from APR n whatever its PAR says (WRMD: /PR:5 and PAR=GEN:0:0 is based at 120000, as the native TKB).
    if (TaskOpt.parbase >= 0 && (TaskOpt.nohdr || !(TaskOpt.pr || TaskOpt.ac)))
        return (uint16_t)TaskOpt.parbase;
    if (TaskOpt.pr || TaskOpt.ac)
        return (uint16_t)(TaskOpt.apr * 020000);
    return 0;
}

void tsk_build(uint8_t* ibuf, uint8_t* dbuf, const char* outname, std::vector<uint8_t>& label)
{
    const bool id = Globals.FlagID;
    const int taskwindows = (1 + (id ? 1 : 0)) * (TaskOpt.mu ? 2 : 1) + TaskOpt.wndws;   // WNDWS=n adds to the windows the image needs
    int libwindows = 0;                       // the windows the libraries need are part of the header allocation
    for (const TaskLibrary& lib : TaskLibraries)
        libwindows += lib.windows & 0xff;
    const int windows = taskwindows + libwindows;   // $MXWND + $NUMWN: header window blocks and the count word
    // P2OPT sets the system id to M+ (4) for CMPRT=, SUPLIB=, RESSUP= and WNDWS= above 7; an ID task is an M+ task as well
    const bool extended = id || !TaskOpt.cmprt.empty() || TaskOpt.wndws > 7 ||
                          std::any_of(SupLibs.begin(), SupLibs.end(), [](const SupLib& lib) { return lib.supervisor; });
    const uint16_t systm = extended ? 4 : 1;
    if (Globals.FlagRsx && windows > (systm == 4 ? 16 : 8))   // P2POP: at most 8 window blocks, 16 for an extended (M+) task
        tkb_error(TKBE_TOO_MANY_WINDOWS, TKB_FATAL);   // E$R86

    // --- the task name: --task, else the output file name, at most six characters of RAD50
    string name = TaskNameOption;
    if (name.empty() && !TaskOpt.library)   // (a library, /LI, has no name unless TASK= gives one)
    {
        const char* base = strrchr(outname, '/');
        base = (base != nullptr) ? base + 1 : outname;
        for (const char* p = base; *p != 0 && *p != '.' && name.size() < 6; p++)
            name += (char)toupper((unsigned char)*p);
    }
    string padded = name.substr(0, 6);
    while (padded.size() < 6)
        padded += ' ';
    const uint16_t name1 = rad50(padded.c_str(), nullptr);
    const uint16_t name2 = rad50(padded.c_str() + 3, nullptr);
    string partname = "GEN";
    if (!TaskOpt.partition.empty())
        partname = TaskOpt.partition.substr(0, TaskOpt.partition.find(':'));
    while (partname.size() < 6)
        partname += ' ';
    const uint16_t part1 = rad50(partname.c_str(), nullptr);
    const uint16_t part2 = rad50(partname.c_str() + 3, nullptr);
    const uint16_t sa = tsk_base();          // the virtual address of the first byte of the image

    // --- the task identification (the map's "Identification"), two RAD50 words
    string ident = (Globals.IDENT != nullptr) ? *Globals.IDENT : string();
    while (ident.size() < 6)
        ident += ' ';
    const uint16_t ident1 = rad50(ident.c_str(), nullptr);
    const uint16_t ident2 = rad50(ident.c_str() + 3, nullptr);

    // --- LUN assignments: the defaults up to UNITS, then the automatic ones for the symbols the task refers to
    int nunit = (TaskUnitsOption >= 0) ? TaskUnitsOption : DefaultUnits;
    std::vector<std::string> luns((size_t)nunit + 1);   // 1-based
    std::vector<int> lununit((size_t)nunit + 1, 0);    // the unit number of the device
    for (const DefaultAssign& a : DefaultAssigns)
        if (a.lun <= nunit)
            luns[(size_t)a.lun] = a.device;
    for (const TaskOptions::Asg& a : TaskOpt.asg)       // ASG= replaces the default for the LUN
        if (a.lun <= nunit)
        {
            luns[(size_t)a.lun] = a.device;
            lununit[(size_t)a.lun] = a.unit;
        }
    for (const AutoLun& a : AutoLuns)
    {
        if (!auto_lun_enabled(a) || !symdef(a.symbol))
            continue;
        if (a.device != nullptr)
        {
            nunit++;
            luns.resize((size_t)nunit + 1);
            lununit.resize((size_t)nunit + 1, 0);
            luns[(size_t)nunit] = a.device;
        }
        bool dsp = false;
        const uint16_t addr = symval(a.symbol, &dsp);
        put16(dsp ? dbuf : ibuf, addr, (uint16_t)nunit);   // the symbol addresses the word that gets the LUN
    }
    // P4MAL PLST patches the overlay runtime with the descriptor format.
    const uint16_t segmentFormat = (ovl_active() && id) || OvlResidentLibraries ? 022 : 014;   // the largest descriptor a resident library asks for
    if ((has_disk_overlay_runtime() || OvlResidentLibraries) && symdef(".NSZSG"))
    {
        bool dspace = false;
        const uint16_t address = symval(".NSZSG", &dspace);
        put16(dspace ? dbuf : ibuf, address, segmentFormat);
    }

    // --- sizes
    const uint16_t hdrsize = (uint16_t)(076 + 4 * nunit + 8 * (2 * windows) + 20 + segment_descriptor_extra());
    const uint16_t start = TaskInfo.prgxfr;
    if (Globals.FlagDA && TaskInfo.odtxfr == 0)
        fprintf(stderr, "link11: warning: /DA but no ODT module was linked (LB:[1,1]ODT.OBJ not found); the task starts at the program transfer address\n");
    const uint16_t entry = (Globals.FlagDA && TaskInfo.odtxfr != 0) ? TaskInfo.odtxfr : start;
    uint16_t ihigh = TaskInfo.high[0];       // (the size of PAR=name:base:size is the partition's, not the task's: native smdrv and sshcom)
    const uint16_t dhigh = TaskInfo.high[1];
    const int iblocks = TaskInfo.blocks[0], dblocks = TaskInfo.blocks[1];
    const int lblocks = 2;       // the label: block 0 and the LUN table (up to 128 LUNs)

    // --- the task header at virtual address 0
    std::vector<uint8_t> hbuf((size_t)hdrsize + 2, 0);
    uint8_t* h = hbuf.data();
    put16(h, 002, hdrsize);                  // H$DSIZ
    put16(h, 004, ident1);                   // H$EFLM: the ident words
    put16(h, 006, ident2);
    put16(h, 010, TaskOpt.uic);              // H$CUIC
    put16(h, 012, TaskOpt.uic);              // H$DUIC
    put16(h, 014, 0174017);                  // H$IPS
    put16(h, 016, entry);                    // H$IPC
    put16(h, 020, (uint16_t)(TaskInfo.stackhigh + 1));  // H$ISP
    // the SST vectors: the symbol's address and the length in bytes; both stay zero if the symbol is not defined (HEADR)
    if (!TaskOpt.odtv.empty() && symdef(TaskOpt.odtv.c_str()))
    {
        put16(h, 022, symval(TaskOpt.odtv.c_str()));   // H$ODVA, H$ODVL
        put16(h, 024, (uint16_t)(TaskOpt.odtvsize * 2));
    }
    if (!TaskOpt.tskv.empty() && symdef(TaskOpt.tskv.c_str()))
    {
        put16(h, 026, symval(TaskOpt.tskv.c_str()));   // H$TKVA, H$TKVL
        put16(h, 030, (uint16_t)(TaskOpt.tskvsize * 2));
    }
    if (!TaskOpt.nofp)                       // HEADR: the save area pointer is only set for /FP or /EA, and /FP is the default
        put16(h, 042, (uint16_t)((TaskOpt.nomm ? sa : 0140000) + hdrsize));   // H$FPSA (/-MM: the real address, not that in APR 6; HEADR)
    const uint16_t wnd = (uint16_t)(076 + 4 * nunit);
    put16(h, 044, (uint16_t)(wnd + (TaskOpt.nomm ? sa : 0)));   // H$WND
    if (symdef(".FSRCB"))  put16(h, 050, symval(".FSRCB"));   // H$FSR
    if (symdef("$OTSVA"))  put16(h, 052, symval("$OTSVA"));   // H$FOT
    if (symdef(".NOVLY"))  put16(h, 054, symval(".NOVLY"));   // H$OVLY
    if (symdef("$VEXTA"))  put16(h, 056, symval("$VEXTA"));   // H$VEXT
    put16(h, 072, (uint16_t)(hdrsize - 2 + (TaskOpt.nomm ? sa : 0)));  // H$GARD
    put16(h, 074, (uint16_t)nunit);          // H$NLUN
    put16(h, wnd, (uint16_t)windows);        // the number of window blocks; the blocks are set by INSTALL
    const int save = hdrsize - 14;           // R5..R0 and the guard word: 14. bytes
    put16(h, (size_t)save + 0, (uint16_t)lblocks);   // R5: the header's relative block
    put16(h, (size_t)save + 2, ident2);               // R4, R3: the ident
    put16(h, (size_t)save + 4, ident1);
    if (Globals.FlagDA)  // R0-R2 are only set when a debugging aid is in the task (Task Builder manual, B.3)
    {
        put16(h, (size_t)save + 6, name2);            // R2, R1: the task name
        put16(h, (size_t)save + 8, name1);
        put16(h, (size_t)save + 10, start);           // R0: the program's transfer address
    }

    // --- label block 0 and the LUN table
    label.assign((size_t)lblocks * LabelBlockSize, 0);
    put16(label, 000, name1);  put16(label, 002, name2);   // L$BTSK
    put16(label, 004, part1);                              // L$BPAR
    put16(label, 006, part2);
    put16(label, 010, sa);                                 // L$BSA
    // The root determines load size. The highest overlay determines maximum
    // virtual size, since sibling overlays reuse the same address range.
    uint16_t maxhigh = ihigh;
    uint16_t dmax = dhigh;
    int rwblocks = iblocks + dblocks;
    if (ovl_active())
    {
        for (size_t sg = 1; sg < OvlSegments.size(); sg++)
        {
            maxhigh = std::max<uint16_t>(maxhigh, OvlSegments[sg].top[0]);
            dmax = std::max<uint16_t>(dmax, OvlSegments[sg].top[1]);
            rwblocks += ovl_blocks((int)sg, 0) + ovl_blocks((int)sg, 1);
        }
    }
    const uint16_t ilim = (uint16_t)(((maxhigh + 63) & ~63) - 1);
    put16(label, 012, ilim);                               // L$BHGV
    put16(label, 014, TaskOpt.mu && !ovl_active() ? (uint16_t)(((ihigh + 3) & ~3u) - 1 + TaskInfo.rosize[0]) : ilim);   // L$BMXV
    put16(label, 016, (uint16_t)((ihigh - sa + 63) / 64)); // L$BLDZ
    put16(label, 020, (uint16_t)((maxhigh - sa + 63) / 64));   // L$BMXZ
    put16(label, 022, (uint16_t)(tsk_mapped_array_bytes() / 64));   // L$BOFF: the task is after the mapped array area of VSECT=
    put16(label, 024, (uint16_t)(taskwindows | (systm << 8))); // L$BWND, L$BSYS
    put16(label, 026, segmentFormat);                       // L$BSEG
    uint16_t flags = 1;                                    // L$BFLG: the TS$ bits of the switches
    if (TaskOpt.ac)           flags |= 020000 | 0400;      // TS$ACP, TS$PRV
    if (TaskOpt.pr)           flags |= 0400;
    if (TaskOpt.nocheckpoint) flags |= 0100;               // TS$CHK
    if (!TaskOpt.cmprt.empty()) flags |= 010;              // TS$SUP: built as a supervisor-mode library (HEADR1)
    if (TaskOpt.nosend)       flags |= 02000;              // TS$NSD
    if (TaskOpt.noip)         flags |= 020;                // TS$IOP: /-IP
    if (TaskOpt.slave)        flags |= 04000;              // TS$SLV
    if (TaskOpt.compat)       flags |= 0200;               // TS$CMP
    if (TaskOpt.pic)          flags |= 0100000;            // TS$PIC
    if (TaskOpt.pm)           flags |= 010000;             // TS$PMD
    if (TaskOpt.nohdr)        flags |= 040000;             // TS$NHD
    put16(label, 030, flags);
    time_t now = build_time();
    struct tm* tmv = build_localtime(&now);
    put16(label, 032, (uint16_t)(tmv->tm_year));           // L$BDAT: year since 1900, month, day
    put16(label, 034, (uint16_t)(tmv->tm_mon + 1));
    put16(label, 036, (uint16_t)tmv->tm_mday);

    // L$BLIB: 14. words per request. A /MU task has the descriptors of its read-only regions first (I space, D space), no name
    std::vector<TaskLibrary> requests;
    if (TaskOpt.mu)
        for (int sp = 0; sp < (id ? 2 : 1); sp++)
        {
            TaskLibrary r = {};
            r.sa = TaskInfo.robase[sp];
            r.hgv = (uint16_t)(TaskInfo.robase[sp] + TaskInfo.rosize[sp] - 1);
            r.ldz = r.mxz = (uint16_t)(TaskInfo.rosize[sp] / 64);
            r.date[0] = (uint16_t)tmv->tm_year;  r.date[1] = (uint16_t)(tmv->tm_mon + 1);  r.date[2] = (uint16_t)tmv->tm_mday;
            requests.push_back(r);
        }
    requests.insert(requests.end(), TaskLibraries.begin(), TaskLibraries.end());
    for (size_t i = 0; i < requests.size() && i < 7; i++)
    {
        const TaskLibrary& l = requests[i];
        const uint16_t e[14] = { l.name[0], l.name[1], l.sa, l.hgv, l.mxv, l.ldz, l.mxz, l.off, l.windows, l.seg,
                                 l.flags, l.date[0], l.date[1], l.date[2] };
        for (int k = 0; k < 14; k++)
            put16(label, 040 + i * 28 + (size_t)k * 2, e[k]);
    }

    const int s = extended ? IdLabelShift : 0;
    put16(label, (size_t)(0346 + s), (uint16_t)TaskOpt.priority);  // L$BPRI
    put16(label, (size_t)(0350 + s), TaskOpt.nohdr ? (uint16_t)1 : entry);  // L$BXFR
    const uint16_t extensionBlocks = (uint16_t)((TaskOpt.extsk + 31) / 32);
    put16(label, (size_t)(0352 + s), extensionBlocks);       // L$BEXT (P2OPT EXTTSK rounds up)
    put16(label, (size_t)(0356 + s), (uint16_t)lblocks);   // L$BHRB
    put16(label, (size_t)(0360 + s), (uint16_t)lblocks);   // L$BBLK
    put16(label, (size_t)(0362 + s), (uint16_t)nunit);     // L$BLUN
    put16(label, (size_t)(0364 + s), (uint16_t)(lblocks + rwblocks + 1));  // L$BROB, after all disk overlays
    if (TaskOpt.mu)
    {
        put16(label, (size_t)(0366 + s), (uint16_t)(TaskInfo.rosize[0] / 64));      // L$BROL: the load size of the read-only region
        if (id)
            put16(label, 0730, (uint16_t)(TaskInfo.rosize[1] / 64));                // (and of its D space)
    }
    if (id)
    {
        put16(label, 0732, (uint16_t)(lblocks + iblocks));            // the first D block
        put16(label, 0734, (uint16_t)(((dmax + 63) & ~63) - 1));      // the D space limits
        put16(label, 0736, (uint16_t)(((dmax + 3) & ~3) - 1));   // the D address limit of the map: rounded up to a double word
        put16(label, 0740, (uint16_t)((dhigh - sa + 63) / 64));      // the D size (from the base of the task)
        put16(label, 0742, (uint16_t)((dmax - sa + 63) / 64));
    }
    // $APRMP: the task's APR bitmap, one bit per 8 KB of the D space (or of the I space if there is none)
    const int aprbytes = (id && dmax != 0) ? dmax : maxhigh - sa;
    const int aprs = (aprbytes + 8191) / 8192;
    unsigned aprmap = (1u << aprs) - 1;
    if ((TaskOpt.pr || TaskOpt.ac) && TaskOpt.apr >= 4)    // the task is mapped from APR n: APRs 0..n, and the I/O page for /PR
        aprmap = ((1u << (TaskOpt.apr + 1)) - 1) | (TaskOpt.noip ? 0u : 0200u);   // P2POP: the exec APR set and the I/O page, for /PR and /AC
    else if (TaskOpt.nohdr && !TaskOpt.pic && sa != 0)     // a common without a header (ptycom, -PI, PAR=GEN:140000): only the APRs it is in
        // (a position independent one, sshcom with -HD and PI, takes the next branch: the native TKB adds APR 0 to it: 041, not 040)
        aprmap = ((1u << aprs) - 1) << (sa >> 13);
    else if (TaskOpt.pic && sa != 0)                       // a position independent task at a base address (sshcom): its APRs too
        aprmap |= ((1u << aprs) - 1) << (sa >> 13);
    // $APRSP, the byte after $APRMP: the supervisor-mode APRs of the libraries (P2POP APRAL). A library takes the APRs from
    // the one its base address is in up to the one of its top address (CVAPR of MXV-SA, plus one). The samples with an ID task have none.
    for (size_t i = 0; i < TaskLibraries.size(); i++)
    {
        const TaskLibrary& lib = TaskLibraries[i];
        const unsigned top = (unsigned)(uint16_t)(lib.mxv - lib.sa) >> 13;
        const unsigned mask = ((1u << (top + 1)) - 1) << (lib.sa >> 13);
        if (!SupLibs[i].supervisor)
            aprmap |= mask;
        else if (!id)
            aprmap |= mask << 8;
    }
    for (const TaskOptions::VSect& vs : TaskOpt.vsects)    // the APRs the windows of the virtual sections are in
        if (vs.window > 0)
            for (unsigned a = vs.base >> 13; a <= (unsigned)(vs.base + vs.window - 1) >> 13 && a < 8; a++)
                aprmap |= 1u << a;
    if (TaskOpt.mu)   // the APRs of the read-only region (the D space of an ID task, else the I space)
    {
        const int sp = id ? 1 : 0;
        const unsigned count = (TaskInfo.rosize[sp] + 017777) / 020000;
        aprmap |= ((1u << count) - 1) << (TaskInfo.robase[sp] >> 13);
    }
    put16(label, (size_t)(0404 + s), (uint16_t)aprmap);
    if (symdef("$TSKP"))
    {
        bool dspace = false;
        const uint16_t address = symval("$TSKP", &dspace);
        uint8_t* const image = dspace ? dbuf : ibuf;
        const uint16_t params[] = { (uint16_t)(aprmap & 0377), (uint16_t)(tsk_mapped_array_bytes() / 64),
                                     (uint16_t)((ihigh - sa + 63) / 64), (uint16_t)(TaskInfo.rosize[0] / 64),
                                     extensionBlocks, 0 };
        for (const MapSection& section : MapSections)
            if (section.seg == 0 && section.name == "$$TSKP" && address >= section.base &&
                (unsigned)address + sizeof(params) <= (unsigned)section.base + section.size)
            {
                for (size_t word = 0; word < sizeof(params) / sizeof(params[0]); word++)
                    put16(image, address + 2 * word, params[word]);
                break;
            }
    }
    put16(label, 0774, 0401);

    if (!TaskOpt.nohdr)                      // the header goes at the bottom of the I image, and of the D image of an ID task
    {
        // a /MU task has the same header as any other: TKB writes the register set bit in the PS and no LUN assignments, and
        // INSTALL rewrites the PS, the LUNs and the windows in the file it installs (a fresh native SMSRES, /MU, shows it)
        memcpy(ibuf + sa, hbuf.data(), hdrsize);
        if (id && dbuf != nullptr)
            memcpy(dbuf + sa, hbuf.data(), hdrsize);
        // TKB leaves the second ident word and 2 at the top of the stack: what the task start pops into R4 and R5
        // (HEADR: only if the task has a stack)
        if (tsk_stack_bytes() >= 8)
        {
        uint8_t* stack = (id && dbuf != nullptr) ? dbuf : ibuf;
        const uint16_t isp = (uint16_t)(TaskInfo.stackhigh + 1);
        put16(stack, (size_t)isp - 8, ident2);
        put16(stack, (size_t)isp - 6, 2);
        }
    }

    // block 1: the LUN assignments
    for (int i = 1; i <= nunit; i++)
        if (!luns[(size_t)i].empty())
        {
            put16(label, (size_t)LabelBlockSize + (size_t)(i - 1) * 4, asciipair(luns[(size_t)i].c_str()));
            put16(label, (size_t)LabelBlockSize + (size_t)(i - 1) * 4 + 2, (uint16_t)lununit[(size_t)i]);
        }
}

std::vector<SupLib> SupLibs;

// RESSUP=file-specification/[-]SV[:apr], SUPLIB= the same for a library the system owns. The library's label (its .TSK)
// gives the request entry the task carries; the first APR is the one given, else the next free one below the
// libraries before it (the first library is allocated from APR 7 down).
void tsk_add_library(const char* spec, bool system, bool supervisor, bool sysowned, bool common)
{
    string arg = spec;
    string path = arg, sw;
    size_t slash = arg.find('/');
    if (slash != string::npos)
    {
        path = arg.substr(0, slash);
        sw = arg.substr(slash);
        for (char& c : sw)
            c = (char)toupper((unsigned char)c);
    }
    SupLib lib;
    lib.supervisor = supervisor;
    lib.vectors = supervisor && sw.find("/-SV") == string::npos;   // (a region of the task's own mode: the symbols are direct)
    lib.rw = sw.find("RW") != string::npos;
    int apr = -1;
    size_t sv = sw.rfind(':');
    if (sv != string::npos)
        apr = atoi(sw.c_str() + sv + 1);
    if (sysowned && !filespec_is_rsx(path) && path.find_first_of("/:]") == string::npos)
        path = "LB:[1,1]" + path;   // LIBR=, COMMON=: under [1,1] of LB:

    // an RSX specification is resolved through the logical names; a plain host path gets the extension, in either case
    auto find = [&](const char* ext, FileSpec& fs)
    {
        if (filespec_is_rsx(path))
            return filespec_resolve(path, ext, fs);
        string lower = ext;
        for (char& c : lower)
            c = (char)tolower((unsigned char)c);
        for (const string& cand : { path + ext, path + lower, path })
        {
            FILE* t = filespec_fopen(cand);
            if (t != nullptr)
            {
                fclose(t);
                fs.path = cand;
                return true;
            }
        }
        fs.path = path + ext;
        return false;
    };
    FileSpec tsk, stb;
    if (!find(".TSK", tsk))
        tkb_error(TKBE_LIB_LOOKUP, TKB_FATAL, tsk.path.c_str());   // E$R62
    if (!find(".STB", stb))
        tkb_error(TKBE_LOOKUP_FAILURE, TKB_FATAL, stb.path.c_str());
    lib.stbpath = stb.path;

    FILE* f = filespec_fopen(tsk.path);
    uint8_t lab[0100];
    if (f == nullptr || fread(lab, 1, sizeof(lab), f) != sizeof(lab))
        fatal_error("Cannot read the label of %s\n", tsk.path.c_str());
    fclose(f);
    auto w = [&](size_t off) { return (uint16_t)(lab[off] | (lab[off + 1] << 8)); };

    const uint16_t libsa = w(010), libhgv = w(012), libmxv = w(014);
    const bool pic = (w(030) & 0100000) != 0;
    // The APR allocation includes the overlay windows beyond the root.
    const uint16_t libtop = std::max(libhgv, libmxv);
    const unsigned size = (unsigned)(libtop - libsa) + 1;
    const int napr = (int)((size + 017777) / 020000);
    lib.system = system;
    lib.apr = apr;
    lib.napr = napr;
    lib.pic = pic;
    lib.rawsa = libsa;
    lib.rawhgv = libhgv;
    lib.rawmxv = libmxv;
    lib.base = pic ? (uint16_t)0 : libsa;   // (set by tsk_assign_library_aprs)

    TaskLibrary t;
    t.name[0] = w(0);
    t.name[1] = w(2);
    if (common || (t.name[0] == 0 && t.name[1] == 0))
    {
        // the FCSFSL on the mount has no name in its label; the descriptors of native tasks call it FCSRES (FCSFSL is merged into FCSRES)
        string base = path;
        size_t sl = base.find_last_of("/:]");
        if (sl != string::npos) base.erase(0, sl + 1);
        for (char& c : base) c = (char)toupper((unsigned char)c);
        if (common)
        {
            base = base.substr(0, base.find_first_of(".;"));
            base = (base + "      ").substr(0, 6);
            t.name[0] = rad50(base.c_str(), nullptr);
            t.name[1] = rad50(base.c_str() + 3, nullptr);
        }
        else if (base.compare(0, 6, "FCSFSL") == 0)
        {
            t.name[0] = rad50("FCS", nullptr);
            t.name[1] = rad50("RES", nullptr);
        }
        else if (w(4) == rad50("GEN", nullptr) && w(6) == 0)   // PAR=GEN: the generic partition names no library; the file name does
        {
            base = base.substr(0, base.find_first_of(".;"));
            base = (base + "      ").substr(0, 6);
            t.name[0] = rad50(base.c_str(), nullptr);
            t.name[1] = rad50(base.c_str() + 3, nullptr);
        }
        else   // a library without a task name is known by its partition name
        {
            t.name[0] = w(4);
            t.name[1] = w(6);
        }
    }
    t.ldz = w(016);
    t.mxz = w(020);
    t.off = w(022);
    t.windows = w(024);
    t.seg = w(026);
    t.flags = 014;                       // LD$SUP, LD$REL
    if (!supervisor)                     // the access, the PIC flag and (observed) the resident overlays flag of the library
        t.flags = (uint16_t)((pic ? 004 : 0) | (common ? 002 : 0) | (lib.rw ? 0100000 : 0) | (w(030) & 040));
    t.date[0] = w(032);
    t.date[1] = w(034);
    t.date[2] = w(036);
    TaskLibraries.push_back(t);
    SupLibs.push_back(lib);
    tsk_assign_library_aprs();   // (again when the next one is added)
}

void tsk_assign_library_aprs()
{
    // The native TKB (P2POP, APRAL) places the libraries in two passes. First those that have an address: an APR in the option, or
    // an absolute library at its own address. Then the position-independent ones, the largest first (the later one of equal
    // sizes), each at the highest free APRs. Supervisor instruction APRs and the caller's APRs are separate maps.
    unsigned used[2] = {};
    if ((TaskOpt.pr || TaskOpt.ac) && TaskOpt.apr >= 4)
        used[0] = ((1u << (TaskOpt.apr + 1)) - 1) | (TaskOpt.noip ? 0u : 0200u);
    std::vector<int> aprs(SupLibs.size(), -1);
    std::vector<size_t> pending;
    for (size_t i = 0; i < SupLibs.size(); i++)
    {
        const SupLib& l = SupLibs[i];
        int apr = l.apr;
        if (apr < 0 && !l.pic)
            apr = (int)(l.rawsa >> 13);     // an absolute library keeps its address
        if (apr >= 0)
            used[l.supervisor] |= (((1u << l.napr) - 1) << apr);
        else
            pending.push_back(i);
        aprs[i] = apr;
    }
    while (!pending.empty())
    {
        size_t best = 0;
        for (size_t k = 0; k < pending.size(); k++)
        {
            const SupLib& c = SupLibs[pending[k]];
            const SupLib& m = SupLibs[pending[best]];
            if ((unsigned)(std::max(c.rawhgv, c.rawmxv) - c.rawsa) >= (unsigned)(std::max(m.rawhgv, m.rawmxv) - m.rawsa))
                best = k;
        }
        const size_t i = pending[best];
        pending.erase(pending.begin() + (long)best);
        const SupLib& lib = SupLibs[i];
        const int napr = lib.napr;
        unsigned& modeMap = used[lib.supervisor];
        int found = -1;
        for (int a = 8 - napr; a >= 0 && found < 0; a--)
            if ((modeMap & (((1u << napr) - 1) << a)) == 0)
                found = a;
        if (found < 0)
            fatal_error("No APRs left for a %s library\n", lib.supervisor ? "supervisor-mode" : "resident");
        modeMap |= ((1u << napr) - 1) << found;
        aprs[i] = found;
    }
    for (size_t i = 0; i < SupLibs.size(); i++)
    {
        SupLib& l = SupLibs[i];
        l.base = l.pic ? (uint16_t)(aprs[i] * 020000) : l.rawsa;
        TaskLibrary& t = TaskLibraries[i];
        t.sa = l.base;
        t.hgv = (uint16_t)(l.rawhgv - l.rawsa + l.base);
        t.mxv = (uint16_t)(l.rawmxv - l.rawsa + l.base);
    }
}
