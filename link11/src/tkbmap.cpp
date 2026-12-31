// The memory allocation map of an RSX-11M-PLUS task, in the layout of the V4.6 task builder (TKB H49.00) listing.
// Lines end with CR LF, a page is 60 lines with a 5-line heading, and the global symbols are in blocks of 7 columns
// filled column by column. See doc/link11-design.md and tools/compare_maps.py.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <stdarg.h>
#include <time.h>
#include <algorithm>

#include "buildtime.h"
#include "main.h"
#include "tkberror.h"
#include "ovl.h"

std::vector<MapModule> MapModules;
std::vector<MapContribution> MapContributions;
std::vector<MapSection> MapSections;
std::vector<MapSymbol> MapSymbols;
std::vector<MapSymbol> MapExtraSymbols;
std::vector<MapSymbol> StbSymbols;
string StbFileName;
string StbFileOverride;
string out_name(const char* path)
{
    string p = path;
    if (!Globals.FlagRsx)
        return p;
    size_t slash = p.find_last_of("/\\");
    for (size_t i = (slash == string::npos ? 0 : slash + 1); i < p.size(); i++)
        p[i] = (char)tolower((unsigned char)p[i]);
    return p;
}
std::map<string, std::vector<MapRef>> MapXref;
std::set<int> MapHidden;
std::set<int> MapSystemAbsolute;
std::set<int> MapReferenced;

namespace
{
const time_t StartTime = time(nullptr);   // (the elapsed time is real time; the dates below are build_time())

const int PageLines = 60;
const int HeadingLines = 5;

std::string format(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
std::string format(const char* fmt, ...)
{
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    return buf;
}

class Pager
{
public:
    Pager(FILE* f, const std::string& title, const std::string& name, const std::string& date)
        : f_(f), title_(title), name_(name), date_(date) {}

    void line(const std::string& s)
    {
        if (page_ == 0 || used_ >= PageLines)
            newpage();
        fputs(s.c_str(), f_);
        fputs("\r\n", f_);
        used_++;
    }
    void blank(int n = 1) { while (n-- > 0) line(""); }
    // starts a new page (the next line is the first of it); the second heading line has the name of the segment from there on
    void page(const std::string& name) { name_ = name; used_ = PageLines; }
    // Lines left on the current page after the heading
    int left() const { return (page_ == 0 || used_ >= PageLines) ? PageLines - HeadingLines : PageLines - used_; }

private:
    void newpage()
    {
        page_++;
        fputc('\f', f_);
        fprintf(f_, "%s%d\r\n", title_.c_str(), page_);
        fprintf(f_, "%-21s%s\r\n", page_ == 1 ? "" : name_.c_str(), date_.c_str());
        fputs("\r\n\r\n\r\n", f_);
        used_ = HeadingLines;
    }

    FILE* f_;
    std::string title_, name_, date_;
    int page_ = 0;
    int used_ = 0;
};

// The order of the RAD50 characters: space, A-Z, $, ., %, 0-9
int rad50_rank(char c)
{
    static const char alphabet[] = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789";
    const char* p = strchr(alphabet, toupper((unsigned char)c));
    return (c != 0 && p != nullptr) ? (int)(p - alphabet) : 0;
}

bool rad50_less(const std::string& a, const std::string& b)
{
    for (size_t i = 0; i < 6; i++)
    {
        int ra = rad50_rank(i < a.size() ? a[i] : ' ');
        int rb = rad50_rank(i < b.size() ? b[i] : ' ');
        if (ra != rb)
            return ra < rb;
    }
    return false;
}

std::string upper(std::string s)
{
    for (char& c : s) c = (char)toupper((unsigned char)c);
    return s;
}

std::string sizes(uint16_t addr, uint16_t size)
{
    return format("%06o %06o %05u.", addr, size, size);
}

// the limits of one space: R/W memory or disk blocks, the address and the size in octal and in decimal
std::string limits(uint32_t lo, uint32_t hi, uint32_t size)
{
    return format("%06o %06o %06o %05u.", lo, hi, size, size);
}
}

// The name of the root segment: the first 6 characters of the name of the first input file (TKB names the root after it)
std::string tkbmap_root_name(const std::string& fallback)
{
    for (const MapModule& m : MapModules)
    {
        if (m.hidden || map_is_stb_file(m.file) || m.name == "GBLREF" || m.name == "GBLDEF")   // (the modules the options make are not inputs)
            continue;
        std::string n = m.file.substr(0, m.file.find('.'));
        n = n.substr(0, 6);
        return n.empty() ? m.name : n;
    }
    return fallback;
}

void tkbmap_write(FILE* f, const TaskMapInfo& info)
{
    // names: the map is NAME.MAP for the task NAME.TSK; the task name is its first 6 characters
    std::string outname = upper(savfilename);
    size_t slash = outname.find_last_of("/\\");
    if (slash != std::string::npos) outname.erase(0, slash + 1);
    std::string base = outname.substr(0, outname.find_last_of('.'));
    std::string taskname = base.substr(0, 6);
    if (!TaskNameOption.empty())
        taskname = upper(TaskNameOption).substr(0, 6);
    std::string rootname = tkbmap_root_name(taskname);
    const bool ovl = ovl_active();
    if (ovl)
    {
        rootname = upper(OvlSegments[0].name).substr(0, 6);
        while (!rootname.empty() && rootname.back() == ' ') rootname.pop_back();
    }

    static const char* months[] = { "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC" };
    time_t now = build_time();
    struct tm* tm = build_localtime(&now);
    std::string date = format("%02d-%s-%02d   %02d:%02d", tm->tm_mday, months[tm->tm_mon], tm->tm_year % 100, tm->tm_hour, tm->tm_min);

    Pager out(f, base + ".TSK;1   Memory allocation map  LINK11 " APP_VERSION_STRING "      Page ", rootname, date);

    // spaces: 0 is the instruction space (or the only one), 1 the data space of an ID task
    const int nspaces = Globals.FlagID ? 2 : 1;
    const char* spacename[2] = { Globals.FlagID ? " I-Space" : "", " D-Space" };
    uint32_t end[2] = { info.high[0], info.high[1] };
    const uint32_t tbase = tsk_base();   // the virtual address of the first byte of the image
    uint32_t firstblock[2] = { 2, 2 + (uint32_t)info.blocks[0] };
    uint32_t totalblocks = info.blocks[0] + (nspaces > 1 ? info.blocks[1] : 0);
    // overlays: the extent of each segment (the root's is that of the task as it stands), the disk blocks in the order of the tree
    struct SegExt { uint32_t base[2], top[2], first[2], blocks[2]; };
    std::vector<SegExt> ext;
    if (ovl)
    {
        uint32_t next = 2;
        for (size_t sg = 0; sg < OvlSegments.size(); sg++)
        {
            SegExt e = {};
            for (int sp = 0; sp < nspaces; sp++)
            {
                e.base[sp] = sg == 0 ? tbase : OvlSegments[sg].base[sp];
                e.top[sp] = sg == 0 ? end[sp] : OvlSegments[sg].top[sp];
                e.blocks[sp] = (uint32_t)ovl_blocks((int)sg, sp);
                e.first[sp] = next;
                next += e.blocks[sp];
            }
            ext.push_back(e);
        }
        totalblocks = next - 2;
        for (size_t sg = 1; sg < ext.size(); sg++)       // the task as a whole reaches as far as its highest segment
            for (int sp = 0; sp < nspaces; sp++)
                end[sp] = std::max(end[sp], ext[sg].top[sp]);
    }

    // the attributes in the order TKB lists them (from the native maps of the smb and crypto tasks; ID is always last)
    std::string attributes;
    int nattr = 0;
    auto attr = [&](bool on, const char* name)
    {
        if (!on)
            return;
        attributes += std::string(attributes.empty() ? "" : ",") + name;
        nattr++;
    };
    attr(TaskOpt.ac, "AC");
    attr(TaskOpt.nocheckpoint, "-CP");
    attr(Globals.FlagDA, "DA");
    attr(TaskOpt.nohdr, "-HD");
    attr(TaskOpt.pic, "PI");
    attr(TaskOpt.pm, "PM");
    attr(TaskOpt.pr || TaskOpt.ac, "PR");
    attr(TaskOpt.slave, "SL");
    attr(TaskOpt.compat, "CM");
    attr(TaskOpt.nosend, "-SE");
    attr(TaskOpt.mu, "MU");
    attr(Globals.FlagID, "ID");

    if (!(TaskOpt.library && TaskNameOption.empty()))
        out.line("Task    name   : " + taskname + std::string(taskname.size() < 6 ? 6 - taskname.size() : 0, ' '));
    std::string partname = TaskOpt.partition.empty() ? "GEN" : upper(TaskOpt.partition.substr(0, TaskOpt.partition.find(':')));
    out.line("Partition name : " + partname + std::string(partname.size() < 6 ? 6 - partname.size() : 0, ' '));
    out.line("Identification : " + *Globals.IDENT);
    out.line("Task  UIC      : [1,1]");
    if (tsk_stack_bytes() > 0)
        out.line("Stack    limits: " + format("%06o %06o %06o %05d.", info.stacklow, info.stackhigh, tsk_stack_bytes(), tsk_stack_bytes()));
    if (Globals.FlagDA && info.odtxfr != 0)
        out.line(format("ODT xfr address: %06o", info.odtxfr));
    if (!TaskOpt.nohdr)
        out.line(format("PRG xfr address: %06o", info.prgxfr));
    if (nattr > 0)   // (a task without attributes has no such line: tnc2)
        out.line("Task attributes: " + attributes + std::string(16 - nattr, ' '));
    int windows = nspaces * (TaskOpt.mu ? 2 : 1) + TaskOpt.wndws;
    for (const TaskLibrary& lib : TaskLibraries)
        windows += lib.windows & 0xff;
    out.line(format("Total address windows: %d.", windows));
    const uint32_t arraywords = tsk_mapped_array_bytes() / 2;
    const uint32_t extwords = (uint32_t)TaskOpt.extsk;
    if (extwords > 0)
        out.line(format("Task   extension   : %u. words", extwords));
    if (arraywords > 0)
        out.line(format("Mapped  array  area: %u. words", arraywords));
    // Siblings reuse virtual memory. The image sizes describe the largest
    // mapped extent, while the disk block counts include each sibling.
    const uint32_t imagebytes[2] = { end[0] - tbase, end[1] - tbase };
    for (int s = 0; s < nspaces; s++)
    {
        uint32_t words = (imagebytes[s] + 63) / 64 * 32;
        out.line(format("%s%u. words%s", s == 0 ? "Task  image  size  : " : "                     ", words, nspaces > 1 ? (s == 0 ? ", I-Space" : ", D-Space") : ""));
    }
    if (extwords > 0 || arraywords > 0)   // the total includes the extension and the mapped array, in the D space of an ID task
        for (int s = 0; s < nspaces; s++)
        {
            uint32_t words = (imagebytes[s] + 63) / 64 * 32 + (s == nspaces - 1 ? extwords + arraywords : 0);
            out.line(format("%s%u. words%s", s == 0 ? "Total  task  size  : " : "                     ", words,
                            nspaces > 1 ? (s == 0 ? ", I-Space" : ", D-Space") : ""));
        }
    for (int s = 0; s < nspaces; s++)
    {
        const uint32_t shared = !ovl && s == 0 ? info.rosize[0] : 0;
        uint32_t high = ((end[s] + shared + 3) & ~3u) - 1;
        out.line(format("%s%06o %06o%s", s == 0 ? (nspaces > 1 ? "Task Address limits: " : "Task address limits: ") : "                     ",
                        tbase, high, nspaces > 1 ? spacename[s] : ""));
    }
    out.line("R-W disk blk limits: " + format("%06o %06o %06o %05u.", 2, 2 + totalblocks - 1, totalblocks, totalblocks));
    uint32_t roblocks = 0;
    if (TaskOpt.mu)
    {
        roblocks = (info.rosize[0] + 511) / 512 + (info.rosize[1] + 511) / 512;
        out.line("R-O disk blk limits: " + format("%06o %06o %06o %05u.", 2 + totalblocks, 2 + totalblocks + roblocks - 1, roblocks, roblocks));
    }
    if (ovl)
    {
        out.blank(4);
        out.line(base + ".TSK;1 Overlay description:");
        out.blank();
        out.line("Base    Top        Length");
        out.line("----    ---        ------");
        for (size_t sg = 0; sg < OvlSegments.size(); sg++)
        {
            const std::string n = upper(OvlSegments[sg].name).substr(0, 6) + std::string(6 - std::min<size_t>(6, upper(OvlSegments[sg].name).size()), ' ');
            for (int sp = 0; sp < nspaces; sp++)
            {
                const uint32_t lo = ext[sg].base[sp];
                const uint32_t len = ext[sg].top[sp] - lo;     // (the root's top is that of the root alone)
                const uint32_t hi = sg == 0 ? info.high[sp] - 1 : lo + len - 1;
                const uint32_t rlen = sg == 0 ? info.high[sp] - lo : len;
                out.line(format("%06o  %06o  %06o  %05u. %s", lo, hi, rlen, rlen, nspaces == 1 ? "I" : (sp == 0 ? "I" : "D")) +
                         (sp == 0 ? std::string((size_t)(7 + 5 * OvlSegments[sg].level), ' ') + n : std::string()));
            }
            out.blank();
        }
    }
    else
        out.blank();
    uint16_t sect_root_rts_base = 0;
    for (const MapSection& x : MapSections)
        if (x.seg == 0 && x.name.compare(0, 5, "$$RTS") == 0)
            sect_root_rts_base = x.base;
    auto segment_part = [&](int sg)
    {
    uint32_t sbase[2] = { tbase, tbase }, send[2] = { end[0], end[1] }, sfirst[2] = { firstblock[0], firstblock[1] }, sblocks[2] = { (uint32_t)info.blocks[0], (uint32_t)info.blocks[1] };
    if (ovl)
        for (int sp = 0; sp < nspaces; sp++)
        {
            sbase[sp] = ext[(size_t)sg].base[sp];
            send[sp] = sg == 0 ? info.high[sp] : ext[(size_t)sg].top[sp];
            sfirst[sp] = ext[(size_t)sg].first[sp];
            sblocks[sp] = ext[(size_t)sg].blocks[sp];
        }
    if (sg == 0)
        out.line("*** Root segment: " + rootname);
    else
    {
        std::string n = upper(OvlSegments[(size_t)sg].name).substr(0, 6);
        out.line("*** Segment: " + n + " ");
    }
    out.blank(2);
    for (int s = 0; s < nspaces; s++)
        out.line(std::string(s == 0 ? "R/W mem  limits: " : "                 ") + limits(sbase[s], send[s] - 1, send[s] - sbase[s]) + (nspaces > 1 ? spacename[s] : ""));
    if (nspaces > 1 || TaskOpt.mu)   // (only an ID task has the blank line)
        out.blank();
    if (TaskOpt.mu && sg == 0)
    {
        for (int s = 0; s < nspaces; s++)
            out.line(std::string(s == 0 ? "R-O mem  limits: " : "                 ") +
                     limits(info.robase[s], info.robase[s] + info.rosize[s] - 1, info.rosize[s]) + (nspaces > 1 ? spacename[s] : ""));
        if (nspaces > 1)
            out.blank();
    }
    for (int s = 0; s < nspaces; s++)
        out.line(std::string(s == 0 ? "Disk blk limits: " : "                 ") +
                 limits(sfirst[s], sblocks[s] > 0 ? sfirst[s] + sblocks[s] - 1 : sfirst[s], sblocks[s]) + (nspaces > 1 ? spacename[s] : ""));
    out.blank(2);
    out.line("Memory allocation synopsis:");
    out.blank();
    out.line("Section                                            Title  Ident  File");
    out.line("-------                                            -----  -----  ----");

    // the supervisor-mode libraries are sections of the task too (the symbol file names them), mapped at their APR
    std::vector<MapSection> sections = MapSections;
    for (const SupLib& lib : SupLibs)
        if (!lib.psect.empty())
        {
            MapSection s = {};
            s.name = lib.psect;
            s.flags = lib.psectflags;
            s.base = (lib.psectflags & 0040) != 0 ? lib.base : 0;
            s.size = lib.psectsize;
            s.stindex = -1;
            bool merged = false;       // TKB lists the last library declaration of a shared section name
            for (MapSection& o : sections)
                if (o.stindex == -1 && o.name == s.name)
                {
                    o = s;
                    merged = true;
                }
            if (!merged)
                sections.push_back(s);
        }
    std::stable_sort(sections.begin(), sections.end(), [](const MapSection& a, const MapSection& b)
                     { return a.name.empty() != b.name.empty() ? a.name.empty() : rad50_less(a.name, b.name); });

    if (ovl && sg > 0)       // every segment has the return point of the segment calls ($$RTS of the root)
    {
        MapSection rts = {};
        rts.name = "$$RTS ";
        rts.flags = 0164;
        rts.base = sect_root_rts_base;
        rts.size = 2;
        rts.stindex = -2;
        rts.seg = sg;
        sections.push_back(rts);
        std::stable_sort(sections.begin(), sections.end(), [](const MapSection& a, const MapSection& b)
                         { return a.name.empty() != b.name.empty() ? a.name.empty() : rad50_less(a.name, b.name); });
    }
    for (const MapSection& sec : sections)
    {
        const bool shared = sec.shared;
        if (ovl && sec.seg != sg && !(shared &&
            std::any_of(MapContributions.begin(), MapContributions.end(), [&](const MapContribution& c)
            {
                return c.stindex == sec.stindex && MapModules[c.module].seg == sg;
            })))
            continue;
        std::string name = sec.name;
        while (!name.empty() && name.back() == ' ') name.pop_back();
        if (name == ". ABS.")
            continue;  // the absolute section is not listed (a named absolute one is: $$OVRS)
        bool blank = name.empty();
        if (blank) name = ". BLK.";
        out.line(format("%-6s:(%s,%s,%s,%s,%s)     ", name.c_str(), (sec.flags & 0020) ? "RO" : "RW", (sec.flags & 0200) ? "D" : "I",
                        (sec.flags & 0100) ? "GBL" : "LCL", (sec.flags & 0040) ? "REL" : "ABS", (sec.flags & 0004) ? "OVR" : "CON") + sizes(sec.base, sec.size));
        for (const MapContribution& c : MapContributions)
        {
            if (c.stindex != sec.stindex || (blank && c.size == 0))  // (an empty contribution to the unnamed section is not listed)
                continue;
            const MapModule& m = MapModules[c.module];
            if (shared && m.seg != sg)
                continue;
            if (map_is_stb_file(m.file) || m.hidden)
                continue;  // the vectors made from a library's symbol file are not a module of any file
            out.line(std::string(30, ' ') + sizes((uint16_t)(sec.base + c.offset), c.size) +
                     format(" %-6s %-6s %s", m.name.c_str(), m.ident.c_str(), m.file.c_str()));
        }
    }
    out.blank(3);

    out.line("Global symbols:");
    out.blank();
    std::vector<MapSymbol> symbols;
    for (const MapSymbol& x : MapSymbols)
    {
        if (x.crefOnly)
            continue;
        std::string tn = x.name;
        while (!tn.empty() && tn.back() == ' ') tn.pop_back();
        if (!ovl || x.seg == sg || (!x.relocatable && ovl_defined_in(tn, sg) && x.seg != sg))
            symbols.push_back(x);
    }
    if (ovl)       // the autoload vectors of the segment stand for the symbols of the segments below it
        for (const OvlVector& v : OvlVectors)
            if (v.seg == sg)
            {
                MapSymbol vs = {};
                vs.name = (v.name + "      ").substr(0, 6);
                vs.value = ovl_vector_address(v);
                vs.relocatable = true;
                vs.section = 0;
                vs.seg = sg;
                symbols.push_back(vs);
            }
    for (const MapSymbol& x : MapExtraSymbols)    // (/MA: all of the library's symbols; those the task uses are in the list already)
    {
        auto trim = [](std::string t) { while (!t.empty() && t.back() == ' ') t.pop_back(); return t; };
        bool have = false;
        for (const MapSymbol& s : symbols)
            if (trim(s.name) == trim(x.name)) { have = true; break; }
        if (!have)
            symbols.push_back(x);
    }
    std::stable_sort(symbols.begin(), symbols.end(), [](const MapSymbol& a, const MapSymbol& b) { return rad50_less(a.name, b.name); });
    const size_t columns = 7;
    size_t next = 0;
    while (next < symbols.size())
    {
        size_t remaining = symbols.size() - next;
        size_t rows = (remaining + columns - 1) / columns;
        if ((size_t)out.left() < rows)
            rows = (size_t)out.left();
        for (size_t r = 0; r < rows; r++)
        {
            std::string text;
            for (size_t c = 0; c < columns; c++)
            {
                size_t i = next + c * rows + r;
                if (i >= symbols.size() || c * rows + r >= remaining)
                    break;
                const MapSymbol& s = symbols[i];
                text += format("%-6s %06o%s  ", s.name.c_str(), s.value, s.relocatable ? "-R" : "  ");
            }
            out.line(text);
        }
        next += std::min(remaining, rows * columns);
    }
    };
    if (!ovl)
        segment_part(0);
    else
        for (size_t sg = 0; sg < OvlSegments.size(); sg++)
        {
            if (sg > 0)
                out.blank(4);
            out.page(sg == 0 ? rootname : upper(OvlSegments[sg].name).substr(0, 6));
            segment_part((int)sg);
        }
    out.blank(4);
    out.line("*** Task builder statistics:");
    out.blank();
    long elapsed = (long)difftime(time(nullptr), StartTime);
    out.line(format("    Elapsed time:%02ld:%02ld:%02ld", elapsed / 3600, elapsed / 60 % 60, elapsed % 60));

    if (Globals.FlagCR)
    {
        std::vector<MapSymbol> symbols = MapSymbols;
        for (const MapSymbol& x : MapExtraSymbols)
        {
            auto trim = [](std::string t) { while (!t.empty() && t.back() == ' ') t.pop_back(); return t; };
            bool have = false;
            for (const MapSymbol& y : symbols)
                if (trim(y.name) == trim(x.name)) { have = true; break; }
            if (!have)
                symbols.push_back(x);
        }
        std::stable_sort(symbols.begin(), symbols.end(), [](const MapSymbol& a, const MapSymbol& b) { return rad50_less(a.name, b.name); });
        if (ovl)
        {
            // TKB 6.1.6 uses the last segment's value when several
            // segments define the same symbol, including default libraries.
            std::vector<MapSymbol> combined;
            for (const MapSymbol& symbol : symbols)
                if (combined.empty() || combined.back().name != symbol.name)
                    combined.push_back(symbol);
                else if (combined.back().seg <= symbol.seg)
                    combined.back() = symbol;
            symbols.swap(combined);
        }
        // The cross reference processor (CREF 05.00) listing, appended to the map: 52 symbols a page, in the order of the
        // map's symbols; each is followed by the modules that define (#) or refer to it, by module name
        std::string stamp = format("%02d-%s-%02d AT %02d:%02d", tm->tm_mday, months[tm->tm_mon], tm->tm_year % 100, tm->tm_hour, tm->tm_min);
        const size_t perpage = 52;
        for (size_t first = 0, page = 1; first < symbols.size() || page == 1; first += perpage, page++)
        {
            fputc('\f', f);
            fprintf(f, "%-11sCREATED BY  TKB    ON %s\tPAGE %zu\r\n\r\n", base.c_str(), stamp.c_str(), page);
            fputs("GLOBAL CROSS REFERENCE                                  CREF   05.00 \r\n\r\n", f);
            fputs("SYMBOL\tVALUE\t   REFERENCES...\r\n\r\n", f);
            for (size_t i = first; i < symbols.size() && i < first + perpage; i++)
            {
                const MapSymbol& s = symbols[i];
                std::string name = s.name;
                while (!name.empty() && name.back() == ' ') name.pop_back();
                const auto resident = OvlResidentEntries.find(name);
                const bool residentVector = ovl && resident != OvlResidentEntries.end();
                const uint16_t value = residentVector ? resident->second : s.value;
                std::string text = format("%-6s\t%06o%s  ", s.name.c_str(), value,
                                          s.relocatable && !s.crefOnly && !s.supervisorVector && !residentVector ? "-R" : "  ");
                struct Cell { int module; char marker; };
                std::vector<Cell> cells;
                std::set<int> vectorReferences;
                auto it = MapXref.find(s.name);
                if (it != MapXref.end())
                    for (const MapRef& r : it->second)
                    {
                        const MapModule& module = MapModules[r.module];
                        if (ovl && ((s.supervisorVector && r.def) || map_is_stb_file(module.file) || module.hidden))
                            continue;
                        char marker = r.def ? (ovl && ovl_autoload_definition(name, module.seg) ? '*' : '#') : ' ';
                        if (ovl && !r.def)
                        {
                            if ((s.supervisorVector && module.seg == s.seg) ||
                                ((residentVector || ovl_uses_vector(name, module.seg)) && vectorReferences.insert(module.seg).second))
                                marker = '@';
                            else if (s.relocatable && !residentVector && !ovl_uses_vector(name, module.seg) &&
                                     module.seg != s.seg && ovl_on_path_up(s.seg, module.seg))
                            {
                                bool above = false;
                                for (int seg = module.seg; seg >= 0 && !above; seg = OvlSegments[seg].parent)
                                    above = ovl_defined_in(name, seg);
                                if (!above)
                                    marker = '^';
                            }
                        }
                        bool seen = false;
                        for (Cell& c : cells)
                            if (c.module == r.module)
                            {
                                if (c.marker == ' ' || r.def)
                                    c.marker = marker;
                                seen = true;
                            }
                        if (!seen)
                            cells.push_back({ r.module, marker });
                    }
                std::stable_sort(cells.begin(), cells.end(), [](const Cell& a, const Cell& b)
                                 { return rad50_less(MapModules[a.module].name, MapModules[b.module].name); });
                for (size_t c = 0; c < cells.size(); c++)
                {
                    if (ovl && c != 0 && c % 11 == 0)
                        text += "\r\n                ";
                    text += format("%s%c %-6s", c > 0 ? "  " : "", cells[c].marker, MapModules[cells[c].module].name.c_str());
                }
                fputs(text.c_str(), f);
                fputs("\r\n", f);
            }
            if (symbols.empty())
                break;
        }
        if (ovl)
        {
            std::vector<size_t> segments(OvlSegments.size());
            for (size_t i = 0; i < segments.size(); i++)
                segments[i] = i;
            std::stable_sort(segments.begin(), segments.end(), [](size_t a, size_t b)
            {
                return rad50_less(OvlSegments[a].name, OvlSegments[b].name);
            });
            fputc('\f', f);
            const size_t pages = std::max<size_t>(1, (symbols.size() + perpage - 1) / perpage);
            fprintf(f, "%-11sCREATED BY  TKB    ON %s\tPAGE %zu\r\n\r\n", base.c_str(), stamp.c_str(), pages + 1);
            fputs("SEGMENT CROSS REFERENCE                                 CREF   05.00 \r\n\r\n", f);
            fputs("SEGMENT NAME\tRESIDENT MODULES\r\n\r\n", f);
            for (size_t seg : segments)
            {
                std::vector<std::string> modules;
                for (const MapModule& module : MapModules)
                    if ((size_t)module.seg == seg && !module.hidden &&
                        (module.explicitStb || !map_is_stb_file(module.file)) &&
                        module.name != "GBLREF" && module.name != "GBLDEF")
                        modules.push_back(module.name);
                if (modules.empty())
                    continue;
                std::stable_sort(modules.begin(), modules.end(), rad50_less);
                fprintf(f, "%-6s\t\t", upper(OvlSegments[seg].name).substr(0, 6).c_str());
                for (size_t i = 0; i < modules.size(); i++)
                {
                    if (i != 0 && i % 13 == 0)
                        fputs("\r\n                ", f);
                    fprintf(f, "%-6s\t", modules[i].c_str());
                }
                fputs("\r\n", f);
            }
        }
    }
}

void tkbmap_write_stb(const char* path)
{
    // A library (/LI) has a program section of its own, the symbols in it are offsets from its base, and all of them are in RAD50
    // order (native sshcom.stb, fcsfsl.stb). A task has the relocatable symbols in the order defined, then the absolute ones sorted.
    const uint16_t libbase = tsk_base();
    // a library at a fixed base address that is not position independent (ptycom, PAR=GEN:140000:4000) has absolute symbols, the
    // absolute program section first and the library's program section (flags 0132) after the symbols (native ptycom.stb)
    const bool fixedLib = TaskOpt.library && libbase != 0 && !TaskOpt.pic;
    std::vector<MapSymbol> symbols;
    // a library has the relocatable symbols (sorted) before the absolute ones (sorted); a task has them in the order defined
    std::vector<MapSymbol> absolute;
    for (const MapSymbol& s : StbSymbols)
    {
        // GBLXCL=: the symbols left out of the symbol file (the completion routine of a library stays, as an item of its own)
        bool excluded = false;
        for (const std::string& x : TaskOpt.gblxcl)
            if (upper(x) == s.name.substr(0, s.name.find_last_not_of(' ') + 1))
                excluded = true;
        if (!excluded)
            (s.relocatable ? symbols : absolute).push_back(s);
    }
    auto bynam = [](const MapSymbol& a, const MapSymbol& b) { return rad50_less(a.name, b.name); };
    // the program sections in order, the symbols of each in RAD50 order (native smdrv, crpssh: $CMPAL of . BLK. before CODE)
    std::stable_sort(symbols.begin(), symbols.end(), [&](const MapSymbol& a, const MapSymbol& b)
                     { return a.section != b.section ? a.section < b.section : bynam(a, b); });
    std::stable_sort(absolute.begin(), absolute.end(), bynam);
    symbols.insert(symbols.end(), absolute.begin(), absolute.end());

    std::vector<uint8_t> out;
    auto word = [&](std::vector<uint8_t>& v, uint16_t w) { v.push_back((uint8_t)w); v.push_back((uint8_t)(w >> 8)); };
    auto item = [&](std::vector<uint8_t>& v, const std::string& name, uint8_t flags, uint8_t type, uint16_t value)
    {
        std::string n = (name + "      ").substr(0, 6);
        word(v, rad50(n.c_str(), nullptr));
        word(v, rad50(n.c_str() + 3, nullptr));
        v.push_back(flags);
        v.push_back(type);
        word(v, value);
    };
    auto record = [&](uint16_t type, const std::vector<uint8_t>& body)
    {
        word(out, (uint16_t)(body.size() + 2));
        word(out, type);
        out.insert(out.end(), body.begin(), body.end());
    };
    std::string taskname = StbFileName.empty() ? "" : StbFileName;
    {
        std::string base = upper(taskname);
        size_t slash = base.find_last_of("/\\");
        if (slash != std::string::npos) base.erase(0, slash + 1);
        taskname = base.substr(0, base.find_last_of('.')).substr(0, 6);
        if (!TaskNameOption.empty())
            taskname = upper(TaskNameOption).substr(0, 6);
    }
    // the module name (and the library's program section) is the name of the root segment: the task name, or that of the first input
    // (the library tasks that name SYSLIB/LB first are SYSLIB)
    if (!ovl_active())
        taskname = tkbmap_root_name(taskname);
    std::vector<uint8_t> body;
    item(body, taskname, 0, 0, 0);
    if (!Globals.IDENT->empty())
        item(body, *Globals.IDENT, 0, 6, 0);        // the task identification
    if (TaskOpt.library && !fixedLib)
    {
        if (!TaskOpt.cmprt.empty())                 // the completion routine of a supervisor-mode library: an item of type 8
            for (const MapSymbol& s : StbSymbols)
                if (s.name == TaskOpt.cmprt)
                    item(body, s.name, 0, 8, (uint16_t)(s.value - (s.relocatable ? libbase : 0)));
        item(body, taskname, 0162, 5, (uint16_t)(TaskInfo.high[0] - libbase));   // the library's program section: GBL,REL,RO
    }
    if (!TaskOpt.library || fixedLib)
        item(body, ". ABS.", 0104, 5, 0);           // the symbols are absolute: the final address in the task
    int count = (int)body.size() / 8;
    for (const MapSymbol& s : symbols)
    {
        if (count == 15)
        {
            record(1, body);
            body.clear();
            count = 0;
        }
        if (TaskOpt.library && !fixedLib && s.relocatable)
            item(body, s.name, 0150, 4, (uint16_t)(s.value - libbase));
        else
            item(body, s.name, s.systemConstant && TaskOpt.library ? 0111 : 0110, 4, s.value);   // (native crpsmb.stb: IO.RVB, IS.SUC of SYSLIB)
        count++;
    }
    if (fixedLib)
    {
        if (count == 15)
        {
            record(1, body);
            body.clear();
        }
        item(body, taskname, 0132, 5, (uint16_t)(TaskInfo.high[0] - libbase));
    }
    if (!body.empty())
        record(1, body);
    record(2, {});   // ENDGSD
    record(6, {});   // ENDMOD
    FILE* f = fopen(out_name(path).c_str(), "wb");
    if (f == nullptr)
    {
        tkb_error(TKBE_OPEN_FAILURE, TKB_FATAL, path);   // E$R11
        return;
    }
    fwrite(out.data(), 1, out.size(), f);
    fclose(f);
}
