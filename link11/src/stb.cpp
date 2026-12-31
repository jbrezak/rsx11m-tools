// stb.cpp : see stb.h

#include "stb.h"
#include "main.h"
#include "ovl.h"

#include <algorithm>
#include <cstring>
#include <strings.h>

bool stb_is_name(const char* filename)
{
    const char* dot = strrchr(filename, '.');
    if (dot == nullptr)
        return false;
    return strcasecmp(dot, ".stb") == 0;
}

static uint16_t rd16(const uint8_t* p) { return (uint16_t)(p[0] | (p[1] << 8)); }

// GSD items: name (2 words), flags byte, type byte, value word
static void stb_add_items(const uint8_t* p, size_t n, Stb& stb, bool& residentVector)
{
    for (size_t o = 0; o + 8 <= n; o += 8)
    {
        const uint8_t* e = p + o;
        const uint8_t flags = e[4], type = e[5];
        std::string name = unrad50(rd16(e), rd16(e + 2));
        while (!name.empty() && name.back() == ' ')
            name.pop_back();
        if (type == 0)
            stb.module = name;
        else if (type == 5)
        {
            residentVector = name == "$$ALVC";
            if (stb.psectname.empty() && name != ". ABS.")
            {
                stb.psectname = name;
                stb.psectflags = flags;
                stb.psectsize = rd16(e + 6);
            }
        }
        else if (type == 8)
        {
            stb.hascompletion = true;
            stb.completion = rd16(e + 6);
        }
        else if (type == 4 && (flags & 010) != 0)  // a global definition
            stb.symbols.push_back({ name, rd16(e + 6), (flags & 040) != 0, residentVector });
        else if (type == 4)                        // a global reference, from GBLINC=
            stb.references.push_back(name);
    }
}

bool stb_parse(const uint8_t* data, size_t size, Stb& stb, std::string& err)
{
    stb = Stb();
    if (size < 12 || rd16(data) != 1)
    {
        err = "not a GSD";
        return false;
    }

    // Formatted binary: 01 00, len (counting the 4 header bytes), block type, items, checksum; the next record follows
    const size_t len0 = rd16(data + 2);
    bool residentVector = false;
    if (len0 >= 14 && (len0 - 6) % 8 == 0 && len0 + 1 + 2 <= size && rd16(data + len0 + 1) == 1)
    {
        size_t pos = 0;
        while (pos + 6 <= size)
        {
            const uint16_t type = rd16(data + pos + 4);
            const size_t len = rd16(data + pos + 2);
            if (rd16(data + pos) != 1 || len < 6 || pos + len + 1 > size)
            {
                err = "damaged record";
                return false;
            }
            if (type == 1)
                stb_add_items(data + pos + 6, len - 6, stb, residentVector);
            if (type == 3 || type == 4)
                stb.overlays.push_back({ type, { data + pos + 6, data + pos + len } });
            pos += len + 1;
            if (type == 6)
                break;
        }
        return true;
    }

    // Mount form: record types with the counts removed: 1 = GSD items follow, 2 = ENDGSD, 6 = ENDMOD
    size_t pos = 0;
    while (pos + 2 <= size)
    {
        const uint16_t w = rd16(data + pos);
        if (w == 1)
            pos += 2;
        else if (w == 2 || w == 6)
            break;
        else if (pos + 8 <= size)
        {
            stb_add_items(data + pos, 8, stb, residentVector);
            pos += 8;
        }
        else
            break;
    }
    return true;
}

static void put_word(std::vector<uint8_t>& v, uint16_t w) { v.push_back((uint8_t)(w & 0xff)); v.push_back((uint8_t)(w >> 8)); }

static void put_record(std::vector<uint8_t>& out, uint16_t type, const std::vector<uint8_t>& body)
{
    std::vector<uint8_t> rec;
    put_word(rec, 1);                              // formatted binary record: 01 00, length, block type, data, checksum
    put_word(rec, (uint16_t)(body.size() + 6));
    put_word(rec, type);
    rec.insert(rec.end(), body.begin(), body.end());
    uint8_t sum = 0;
    for (uint8_t b : rec)
        sum = (uint8_t)(sum + b);
    rec.push_back((uint8_t)(-(int)sum));
    out.insert(out.end(), rec.begin(), rec.end());
}

static void put_item(std::vector<uint8_t>& body, const std::string& name, uint8_t flags, uint8_t type, uint16_t value)
{
    std::string n = (name + "      ").substr(0, 6);
    put_word(body, rad50(n.c_str(), nullptr));
    put_word(body, rad50(n.c_str() + 3, nullptr));
    body.push_back(flags);
    body.push_back(type);
    put_word(body, value);
}

void stb_make_object(const Stb& stb, const std::vector<const StbSymbol*>& symbols, std::vector<uint8_t>& out, bool references)
{
    out.clear();
    // one GSD record per 15 items, as TKB writes the STB
    std::vector<uint8_t> body;
    put_item(body, stb.module.empty() ? "STB" : stb.module, 0, 0, 0);       // module name
    put_item(body, ". ABS.", 0104, 5, 0);                                  // the absolute section
    int count = 2;
    for (const StbSymbol* s : symbols)
    {
        put_item(body, s->name, 0110, 4, s->value);                        // an absolute definition
        if (++count == 15)
        {
            put_record(out, 1, body);
            body.clear();
            count = 0;
        }
    }
    if (references)
        for (const std::string& r : stb.references)
        {
            put_item(body, r, 0100, 4, 0);                                 // a global reference
            if (++count == 15)
            {
                put_record(out, 1, body);
                body.clear();
                count = 0;
            }
        }
    if (!body.empty())
        put_record(out, 1, body);
    put_record(out, 2, std::vector<uint8_t>());                            // ENDGSD
    put_record(out, 6, std::vector<uint8_t>());                            // ENDMOD
}

void stb_make_vectors(const Stb& stb, const std::vector<const StbSymbol*>& symbols, uint16_t base, bool vectors,
                      std::vector<uint8_t>& out, bool references)
{
    std::vector<StbVec> items;
    for (const StbSymbol* s : symbols)
        items.push_back({ &stb, s, base, vectors });
    stb_make_vectors_multi(items, references ? stb.references : std::vector<std::string>(), out);
}

void stb_make_vectors_multi(const std::vector<StbVec>& items, const std::vector<std::string>& references, std::vector<uint8_t>& out)
{
    out.clear();
    std::vector<const StbVec*> direct, vec;
    for (const StbVec& v : items)
        (v.sym->relocatable && v.vectors ? vec : direct).push_back(&v);

    std::vector<uint8_t> body;
    int count = 0;
    auto flush = [&](bool force)
    {
        if (!body.empty() && (count == 15 || force))
        {
            put_record(out, 1, body);
            body.clear();
            count = 0;
        }
    };
    auto item = [&](const std::string& name, uint8_t flags, uint8_t type, uint16_t value)
    {
        put_item(body, name, flags, type, value);
        count++;
        flush(false);
    };
    const std::string module = (!items.empty() && !items[0].stb->module.empty()) ? items[0].stb->module : "STB";
    item(module, 0, 0, 0);                                                        // module name
    item(". ABS.", 0104, 5, 0);
    for (const StbVec* v : direct)
        item(v->sym->name, 0110, 4, (uint16_t)(v->sym->value + (v->sym->relocatable ? v->base : 0)));
    if (!vec.empty())
    {
        item("$$SLVC", 060, 5, (uint16_t)(8 * vec.size()));                       // RO,I,LCL,REL,CON
        for (size_t i = 0; i < vec.size(); i++)
            item(vec[i]->sym->name, 0150, 4, (uint16_t)(8 * i));                  // relocatable definition in $$SLVC
    }
    for (const std::string& r : references)
        item(r, 0100, 4, 0);                                                      // a global reference
    flush(true);
    put_record(out, 2, std::vector<uint8_t>());                                   // ENDGSD

    if (!vec.empty())
    {
        std::vector<uint8_t> rld;                                                 // location counter definition: $$SLVC+0
        rld.push_back(7);
        rld.push_back(0);
        std::string n = "$$SLVC ";
        put_word(rld, rad50(n.c_str(), nullptr));
        put_word(rld, rad50(n.c_str() + 3, nullptr));
        put_word(rld, 0);
        put_record(out, 4, rld);
        std::vector<uint8_t> txt;
        put_word(txt, 0);                                                         // load address
        for (const StbVec* v : vec)
        {
            put_word(txt, 012746);                                                // MOV #completion,-(SP)
            put_word(txt, (uint16_t)(v->stb->completion + v->base));
            put_word(txt, 007027);                                                // CSM #entry
            put_word(txt, (uint16_t)(v->sym->value + v->base));
        }
        put_record(out, 3, txt);
    }
    put_record(out, 6, std::vector<uint8_t>());                                   // ENDMOD
}

bool stb_make_resident(const Stb& stb, const std::vector<std::string>& wanted, bool id,
                       std::vector<uint8_t>& out, StbResidentLayout& layout)
{
    layout = {};
    struct Vector
    {
        std::string name;
        uint16_t descriptor, target;
    };
    std::vector<Vector> vectors;
    std::vector<StbOverlayRecord> tables;
    uint16_t regions = 0, windows = 0;
    std::string section;
    const StbOverlayRecord* lastText = nullptr;
    for (const StbOverlayRecord& record : stb.overlays)
    {
        const auto& body = record.body;
        const uint8_t* data = body.data();
        if (record.type == 4 && body.size() == 8 && rd16(data) == 7)
        {
            section = unrad50(rd16(data + 2), rd16(data + 4));
            lastText = nullptr;
        }
        if (section == "$$SGD1" || section == "$$RGDS" || section == "$$WNDS")
        {
            tables.push_back(record);
            if (record.type != 3 || body.size() < 2)
                continue;
            uint16_t& size = section == "$$SGD1" ? layout.descriptors : section == "$$RGDS" ? regions : windows;
            const size_t end = rd16(data) + body.size() - 2;
            if (end > 0xffff)
                return false;
            if (end > size)
                size = (uint16_t)end;
        }
        if (section != "$$ALVC")
            continue;
        if (record.type == 3 && body.size() == 10)
            lastText = &record;
        // A same-mode library target uses LIBADD after the descriptor's SECADD.
        if (record.type != 4 || !lastText || body.size() != 18 ||
            data[6] != 015 || data[14] != 020 ||
            std::string(unrad50(rd16(data + 8), rd16(data + 10))) != "$$SGD1")
            continue;
        const uint16_t offset = rd16(lastText->body.data());
        for (const StbSymbol& symbol : stb.symbols)
            if (symbol.residentVector && symbol.relocatable && symbol.value == offset &&
                std::find(wanted.begin(), wanted.end(), symbol.name) != wanted.end())
                vectors.push_back({ symbol.name, rd16(data + 12), rd16(data + 16) });
        lastText = nullptr;
    }
    if (layout.descriptors == 0 || vectors.size() != wanted.size())
        return false;

    auto relocate = [](std::vector<uint8_t>& body, uint8_t code, uint8_t offset,
                       const char* name, uint16_t addend)
    {
        body.push_back(code);
        body.push_back(offset);
        if (name)
        {
            put_word(body, rad50(name, nullptr));
            put_word(body, rad50(name + 3, nullptr));
        }
        put_word(body, addend);
    };
    out.clear();
    std::vector<uint8_t> body;
    put_item(body, stb.module, 0, 0, 0);
    put_item(body, "$$RGDS", 0240, 5, regions);
    put_item(body, "$$SGD1", 0240, 5, layout.descriptors);
    put_item(body, "$$WNDS", 0240, 5, windows);
    for (const Vector& vector : vectors)
        layout.entries.emplace_back(vector.name, vector.target);
    const char* codeSection = id ? "$$ALVI" : "$$ALVC";
    if (!vectors.empty())
    {
        put_item(body, codeSection, id || !ovl_active() ? 0060 : 0240, 5, (uint16_t)(8 * vectors.size()));   // RO,I; a task with no overlay tree keeps the vectors in I space
        for (size_t i = 0; i < vectors.size(); i++)
            put_item(body, vectors[i].name, 0150, 4, (uint16_t)(8 * i));
        if (id)
            put_item(body, "$$ALVD", 0260, 5, (uint16_t)(4 * vectors.size()));
    }
    // Keep the object GSD within TKB's normal 15-item record size.
    for (size_t start = 0; start < body.size(); start += 15 * 8)
        put_record(out, 1, { body.begin() + start, body.begin() + std::min(start + 15 * 8, body.size()) });
    put_record(out, 2, {});
    for (const StbOverlayRecord& record : tables)
        put_record(out, record.type, record.body);

    auto locate = [&](const char* name)
    {
        body.clear();
        relocate(body, 7, 0, name, 0);
        put_record(out, 4, body);
    };
    for (size_t i = 0; i < vectors.size(); i++)
    {
        const Vector& vector = vectors[i];
        locate(codeSection);
        body.clear();
        put_word(body, (uint16_t)(8 * i));
        put_word(body, id ? 012746 : 004777);
        put_word(body, 0);
        put_word(body, id ? 000177 : 0);
        put_word(body, 0);
        put_record(out, 3, body);
        body.clear();
        if (id)
        {
            relocate(body, 015, 6, "$$ALVD", (uint16_t)(4 * i));
            relocate(body, 016, 10, "$$OVDT", 022);
            put_record(out, 4, body);
            locate("$$ALVD");
            body.clear();
            put_word(body, (uint16_t)(4 * i));
            put_word(body, 0);
            put_word(body, 0);
            put_record(out, 3, body);
            body.clear();
        }
        else
            relocate(body, 016, 6, "$$OVDT", 022);
        relocate(body, 015, id ? 4 : 8, "$$SGD1", vector.descriptor);
        relocate(body, 020, id ? 6 : 10, nullptr, vector.target);
        put_record(out, 4, body);
    }
    put_record(out, 6, {});
    return true;
}
