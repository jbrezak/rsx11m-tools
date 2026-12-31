// olb.cpp : reader for native RSX-11M-PLUS object libraries, see olb.h

#include "olb.h"

#include <cstring>

static const size_t BLOCK = 512;
static const size_t ENTRY = 8;
static const size_t HEADER = 18;  // the record count word (16) plus the 16 byte module header

static uint16_t word(const uint8_t* d, size_t at)
{
    return (uint16_t)(d[at] | (d[at + 1] << 8));
}

static std::string rad50_name(uint16_t w0, uint16_t w1)
{
    static const char set[] = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789";
    std::string s;
    for (uint16_t w : { w0, w1 })
    {
        s += set[w / 1600];
        s += set[(w / 40) % 40];
        s += set[w % 40];
    }
    while (!s.empty() && s.back() == ' ')
        s.pop_back();
    return s;
}

bool olb_detect(const uint8_t* data, size_t size)
{
    // L$TYP = 0 (object), L$ID = 2; a macro library has L$TYP = 1 and RT-11 libraries start 01 00
    return size >= BLOCK && data[0] == 0 && data[1] == 2;
}

static bool read_table(const Olb& olb, size_t firstfield, size_t countfield, size_t stridefield,
                       const char* kind, std::vector<OlbEntry>& out, std::string& err)
{
    const uint8_t* d = olb.data;
    unsigned count = word(d, countfield);
    if (count == 0)
        return true;  // a library may carry no EPT at all
    if (d[stridefield] != ENTRY)
    {
        err = std::string("unsupported ") + kind + " entry size " + std::to_string(d[stridefield]);
        return false;
    }
    unsigned first = word(d, firstfield);
    if (first < 2)
    {
        err = std::string("invalid ") + kind + " block number";
        return false;
    }
    size_t base = (size_t)(first - 1) * BLOCK;
    if (base + (size_t)count * ENTRY > olb.size)
    {
        err = std::string("truncated ") + kind + " table";
        return false;
    }
    for (unsigned i = 0; i < count; i++)
    {
        const uint8_t* e = d + base + (size_t)i * ENTRY;
        uint16_t w0 = word(e, 0), w1 = word(e, 2);
        if (w0 == 0177777 && w1 == 0177777)
            continue;  // unused slot
        if (w0 >= 64000 || w1 >= 64000)
        {
            err = std::string("invalid RAD50 name in ") + kind;
            return false;
        }
        OlbEntry entry;
        entry.name = rad50_name(w0, w1);
        entry.vbn = word(e, 4);
        entry.byte = word(e, 6);
        if (entry.name.empty())
            continue;
        out.push_back(entry);
    }
    return true;
}

bool olb_open(Olb& olb, const uint8_t* data, size_t size, std::string& err)
{
    olb = Olb();
    olb.data = data;
    olb.size = size;
    if (size < BLOCK || data[1] != 2)
    {
        err = "not an LBR library";
        return false;
    }
    if (data[0] != 0)
    {
        err = "not an object library (type " + std::to_string(data[0]) + ")";
        return false;
    }
    // L$MT 28, L$MI 30, L$MS 26; L$ET 20, L$EI 22, L$ES 18
    if (!read_table(olb, 28, 30, 26, "MNT", olb.mnt, err))
        return false;
    if (!read_table(olb, 20, 22, 18, "EPT", olb.ept, err))
        return false;
    return true;
}

const OlbEntry* olb_find_global(const Olb& olb, const std::string& name)
{
    for (const OlbEntry& e : olb.ept)
        if (e.name == name)
            return &e;
    return nullptr;
}

const OlbEntry* olb_find_module(const Olb& olb, uint16_t vbn, uint16_t byte)
{
    for (const OlbEntry& e : olb.mnt)
        if (e.vbn == vbn && e.byte == byte)
            return &e;
    return nullptr;
}

bool olb_is_record_file(const uint8_t* data, size_t size)
{
    // Formatted binary starts 01 00 <length>; a record file starts <count> then the GSD type word 1
    return size >= 6 && word(data, 0) != 1 && word(data, 0) >= 2 && word(data, 2) == 1;
}

static void append_record(std::vector<uint8_t>& out, const uint8_t* payload, size_t len)
{
    size_t at = out.size();
    out.push_back(1);
    out.push_back(0);
    out.push_back((uint8_t)((len + 4) & 0xff));
    out.push_back((uint8_t)((len + 4) >> 8));
    out.insert(out.end(), payload, payload + len);
    unsigned sum = 0;
    for (size_t i = at; i < out.size(); i++)
        sum += out[i];
    out.push_back((uint8_t)(-(int)sum));
}

bool olb_record_file_to_object(const uint8_t* data, size_t size, std::vector<uint8_t>& out, std::string& err)
{
    out.clear();
    size_t pos = 0;
    while (pos + 2 <= size)
    {
        size_t len = word(data, pos);
        if (len == 0177777)  // the rest of this block is dead
        {
            pos = (pos + BLOCK) & ~(BLOCK - 1);
            continue;
        }
        if (len == 0)
        {
            for (size_t i = pos; i < size; i++)
                if (data[i] != 0)
                {
                    err = "bad record count at " + std::to_string(pos);
                    return false;
                }
            break;  // zero fill at the end
        }
        if (len < 2 || pos + 2 + len > size)
        {
            err = "bad record length at " + std::to_string(pos);
            return false;
        }
        append_record(out, data + pos + 2, len);
        pos += 2 + len + (len & 1);
    }
    return !out.empty();
}

bool olb_module_selective(const Olb& olb, const OlbEntry& entry)
{
    const size_t offset = entry.offset();
    return entry.vbn >= 1 && offset < olb.size && olb.size - offset >= HEADER &&
           (olb.data[offset + 3] & 1) != 0;
}

bool olb_module_object(const Olb& olb, const OlbEntry& entry, std::vector<uint8_t>& out, std::string& err)
{
    out.clear();
    size_t off = entry.offset();
    if (entry.vbn < 1 || off + HEADER > olb.size || word(olb.data, off) != HEADER - 2)
    {
        err = "invalid module header for " + entry.name;
        return false;
    }
    // The size is a longword at +4 whose significant half is at +6 (PDP-11 middle-endian)
    size_t total = word(olb.data, off + 6);
    if (total < HEADER || off + total > olb.size)
    {
        err = "truncated module " + entry.name;
        return false;
    }
    const uint8_t* body = olb.data + off + HEADER;
    size_t n = total - HEADER, pos = 0;
    while (pos < n)
    {
        if (pos + 2 > n)
        {
            err = "truncated record in module " + entry.name;
            return false;
        }
        size_t len = word(body, pos);
        if (len < 2 || pos + 2 + len > n)
        {
            err = "bad record length in module " + entry.name;
            return false;
        }
        size_t at = out.size();
        out.push_back(1);
        out.push_back(0);
        out.push_back((uint8_t)((len + 4) & 0xff));
        out.push_back((uint8_t)((len + 4) >> 8));
        out.insert(out.end(), body + pos + 2, body + pos + 2 + len);
        unsigned sum = 0;
        for (size_t i = at; i < out.size(); i++)
            sum += out[i];
        out.push_back((uint8_t)(-(int)sum));
        pos += 2 + len + (len & 1);  // records are padded to a word
    }
    return true;
}
