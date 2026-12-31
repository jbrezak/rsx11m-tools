// The overlay images and tables of a task: one image per segment, the autoload vectors and the segment descriptors the overlay
// run-time system reads (oracle P5EOS, DSALO; the layouts are those of the native tasks).
#include <cstdlib>
#include <cstring>
#include "main.h"
#include "ovl.h"

namespace
{
std::vector<uint8_t*> g_img[2];            // the image of each segment above the root, I and D

uint16_t sect_address(const char* name, int seg)
{
    for (const MapSection& section : MapSections)
        if (section.seg == seg && section.name == name)
            return section.base;
    return 0;
}

void put(uint8_t* buf, uint16_t addr, uint16_t value)
{
    buf[addr] = (uint8_t)(value & 0xff);
    buf[addr + 1] = (uint8_t)(value >> 8);
}

uint16_t get(const uint8_t* buf, uint16_t addr)
{
    return (uint16_t)(buf[addr] | (buf[addr + 1] << 8));
}

uint16_t up4(uint16_t v) { return (uint16_t)((v + 3) & ~3u); }
}

uint8_t* ovl_buffer(int seg, int space)
{
    if (!Globals.FlagID)
        space = 0;
    if (seg <= 0)
        return space == 1 ? OutputBufferD : OutputBuffer;
    std::vector<uint8_t*>& v = g_img[space];
    if ((int)v.size() <= seg)
        v.resize((size_t)seg + 1, nullptr);
    if (v[(size_t)seg] == nullptr)
        v[(size_t)seg] = (uint8_t*)calloc(65536, 1);
    return v[(size_t)seg];
}

uint16_t ovl_vector_address(const OvlVector& v)
{
    return ovl_vector_address(v.seg, v.index);
}

uint16_t ovl_vector_address(int seg, int index)
{
    if (seg == 0)
        index += OvlResidentVectorCount;
    return (uint16_t)((Globals.FlagID ? sect_address("$$ALVI", seg) : sect_address("$$ALVC", seg)) + 8 * index);
}

int ovl_blocks(int seg, int space)
{
    if (space == 1 && !Globals.FlagID)
        return 0;
    if (seg <= 0)
        return TaskInfo.blocks[space];
    const OvlSegment& s = OvlSegments[(size_t)seg];
    return s.top[space] > s.base[space] ? (s.top[space] - s.base[space] + 511) / 512 : 0;
}

void ovl_write_tables()
{
    if (!ovl_tables_active() || !Globals.FlagRsx)
        return;
    const bool id = Globals.FlagID;
    const int nseg = (int)OvlSegments.size();
    const int sgdbytes = ovl_descriptor_bytes(id);
    const uint16_t table = sect_address("$$SGD1", 0);
    const uint16_t sgd1 = table + OvlResidentDescriptorBytes;
    auto desc = [&](int seg) { return (uint16_t)(sgd1 + sgdbytes * seg); };

    // --- the autoload vectors of each segment
    const uint16_t ovdt = sect_address("$$OVDT", 0);
    for (const OvlVector& v : OvlVectors)
    {
        const uint16_t a = ovl_vector_address(v);
        uint16_t real = 0;
        int index;
        const std::string name = v.name.size() < 6 ? v.name + std::string(6 - v.name.size(), ' ') : v.name;
        if (symbol_table_lookup(name, (uint16_t)v.defseg, (uint16_t)~(SY_SEC | SY_SEG), &index))
            real = SymbolTable[index].value;
        uint8_t* ibuf = ovl_buffer(v.seg, 0);
        if (id)
        {
            const int index = v.index + (v.seg == 0 ? OvlResidentVectorCount : 0);
            const uint16_t d = (uint16_t)(sect_address("$$ALVD", v.seg) + 4 * index);
            put(ibuf, a, 012746);                       // MOV #the entry of $$ALVD,-(SP)
            put(ibuf, (uint16_t)(a + 2), d);
            put(ibuf, (uint16_t)(a + 4), 000177);       // JMP @disp(PC): $AUTO's address is in $$OVDT
            put(ibuf, (uint16_t)(a + 6), (uint16_t)(ovdt + 022 - (a + 8)));
            uint8_t* dbuf = ovl_buffer(v.seg, 1);
            put(dbuf, d, desc(v.defseg));
            put(dbuf, (uint16_t)(d + 2), real);
        }
        else
        {
            put(ibuf, a, 004777);                       // JSR PC,@disp(PC), through .NAUTO (native PIP/DMP/BRU)
            put(ibuf, (uint16_t)(a + 2), (uint16_t)(ovdt + 022 - (a + 4)));
            put(ibuf, (uint16_t)(a + 4), desc(v.defseg));
            put(ibuf, (uint16_t)(a + 6), real);
        }
    }

    // --- the segment descriptors, in the D space of the root
    uint8_t* sbuf = ovl_buffer(0, id ? 1 : 0);
    if (id)
        for (const OvlResidentTable& library : OvlResidentTables)
        {
            if (library.stride != 022)
                continue;
            const uint16_t first = table + library.offset;
            // OVFIDR uses the two name words for the library root link
            // and the APR of the resident window.
            put(sbuf, first, get(sbuf, first) & 077777);
            for (unsigned offset = 0; offset + library.stride <= library.size; offset += library.stride)
            {
                const uint16_t address = first + offset;
                const uint16_t apr = get(sbuf, address + 2) >> 13;
                put(sbuf, address + 12, first);
                put(sbuf, address + 14, apr | (get(sbuf, address + 4) != 0 ? 020 : 0));
            }
        }
    if (!ovl_active())            // a library's tables only: there is no segment descriptor of the task to write
        return;
    const int rootblocks = ovl_blocks(0, 0) + ovl_blocks(0, 1);
    int next = rootblocks;
    std::vector<int> roots;
    for (int s = 0; s < nseg; s++)
        if (OvlSegments[(size_t)s].parent < 0)
            roots.push_back(s);
    for (int s = 0; s < nseg; s++)
    {
        OvlSegment os = OvlSegments[(size_t)s];
        if (s == 0)
            os.base[0] = os.base[1] = tsk_base();
        const int iblk = s == 0 ? 0 : next;
        const int dblk = s == 0 ? ovl_blocks(0, 0) : next + ovl_blocks(s, 0);
        if (s > 0)
            next += ovl_blocks(s, 0) + ovl_blocks(s, 1);
        const uint16_t d = desc(s);
        // H49 leaves SG$MEM set but clears SG$DES on a null co-tree root.
        const bool nullCotree = s > 0 && os.parent < 0 && os.children.empty() &&
                                ovl_blocks(s, 0) == 0 && ovl_blocks(s, 1) == 0;
        const uint16_t flags = (s == 0 ? 040 : (nullCotree ? 020 : 0220)) |
                               (OvlNamedDescriptors ? 0200 : 0);
        const auto& siblings = os.parent < 0 ? roots : OvlSegments[(size_t)os.parent].children;
        size_t siblingIndex = 0;
        while (siblingIndex < siblings.size() && siblings[siblingIndex] != s)
            ++siblingIndex;
        const bool residentNullRoot = id && nullCotree && !OvlResidentTables.empty();
        const uint16_t sibling = desc(siblings[(siblingIndex + 1) % siblings.size()]);  // TKB B.4.2
        put(sbuf, d, (uint16_t)((flags << 8) | (iblk & 07777)));  // four status bits, twelve block-number bits
        put(sbuf, (uint16_t)(d + 2), (uint16_t)(os.base[0] | (id ? 1 : 0)));
        put(sbuf, (uint16_t)(d + 4), (uint16_t)(up4(os.top[0]) - os.base[0]));
        put(sbuf, (uint16_t)(d + 6), os.children.empty() ? 0 : desc(os.children[0]));
        put(sbuf, (uint16_t)(d + 8), os.parent < 0 ? 0 : desc(os.parent));
        put(sbuf, (uint16_t)(d + 10), sibling);
        if (id)
        {
            if (OvlNamedDescriptors)
            {
                const std::string name = (os.name + "      ").substr(0, 6);
                put(sbuf, (uint16_t)(d + 12), rad50(name.c_str(), nullptr));
                put(sbuf, (uint16_t)(d + 14), rad50(name.c_str() + 3, nullptr));
            }
            else
                put(sbuf, (uint16_t)(d + 12), residentNullRoot ? d : desc(0));
            put(sbuf, (uint16_t)(d + 18), (uint16_t)dblk);
            put(sbuf, (uint16_t)(d + 20), os.base[1]);
            put(sbuf, (uint16_t)(d + 22), (uint16_t)(up4(os.top[1]) - os.base[1]));
        }
    }
}
