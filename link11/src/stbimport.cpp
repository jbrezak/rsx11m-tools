#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// Is the global defined (not merely referenced)?
bool stb_is_defined(const string& name)
{
    int index;
    if (!symbol_table_lookup(name, 0, (uint16_t)~SY_SEC, &index))
        return false;
    return (SymbolTable[index].status & SY_UDF) == 0;
}

// An STB: the definitions of its symbols become an absolute module. With --ss only the symbols that are
// still undefined are taken (the search is like that of a library), otherwise all that are not yet defined.
bool stb_take_symbols(SaveStatusEntry* stbentry)
{
    Stb stb;
    std::string err;
    if (!stb_parse(stbentry->data, stbentry->filesize, stb, err))
        FATAL_FORMAT(stbentry->filename, "ERR23: Bad symbol file %s: %s\n", stbentry->filename, err.c_str());
    std::vector<const StbSymbol*> wanted;
    const bool supervisor = stbentry->suplib > 0;
    if (supervisor)
    {
        SupLib& lib = SupLibs[stbentry->suplib - 1];
        lib.psect = stb.psectname;
        lib.psectflags = stb.psectflags;
        lib.psectsize = stb.psectsize;
    }
    for (const StbSymbol& sym : stb.symbols)
    {
        if (stbentry->selective || supervisor ? olb_is_wanted(sym.name) : !stb_is_defined(sym.name))
            wanted.push_back(&sym);
    }
    if (wanted.empty())
    {
        if (Globals.FlagCR && ovl_active() && !supervisor && !stb.module.empty())
        {
            MapModule module;
            module.name = stb.module;
            module.file = stbentry->filename;
            module.seg = stbentry->segnum;
            module.explicitStb = true;
            MapModules.push_back(std::move(module));
        }
        return false;
    }
    if (supervisor && Globals.FlagMA)   // the extended map lists all the symbols of the library, at its address
    {
        const SupLib& mlib = SupLibs[stbentry->suplib - 1];
        for (const StbSymbol& sym : stb.symbols)
            MapExtraSymbols.push_back({ sym.name, (uint16_t)(sym.value + (sym.relocatable ? mlib.base : 0)), sym.relocatable });
    }
    if (supervisor)
    {
        // the vectors are in the order the task's modules refer to the symbols; the undefined list has the last one first
        std::vector<string> order;
        for (int index = Globals.UNDLST; index > 0; )
        {
            const SymbolTableEntry* entry = SymbolTable + index;
            index = entry->nextindex();
            order.push_back(olb_trim(*entry->name));
        }
        std::stable_sort(wanted.begin(), wanted.end(), [&](const StbSymbol* a, const StbSymbol* b)
                         { return std::find(order.begin(), order.end(), a->name) > std::find(order.begin(), order.end(), b->name); });
    }
    std::vector<uint8_t> object;
    if (supervisor)
    {
        const SupLib& lib = SupLibs[stbentry->suplib - 1];
        stb_make_vectors(stb, wanted, lib.base, lib.vectors, object, !stbentry->stbrefs);
    }
    else
        stb_make_object(stb, wanted, object, !stbentry->stbrefs);
    stbentry->stbrefs = true;
    if (SaveStatusCount >= SaveStatusCapacity)
        fatal_error("Too many library modules (maximum %d).\n", SaveStatusCapacity - SaveStatusAreaSize);
    SaveStatusEntry* sscur = SaveStatusArea + SaveStatusCount++;
    snprintf(sscur->filename, sizeof(sscur->filename), "%s(%s)", stbentry->filename, stb.module.c_str());
    sscur->filesize = object.size();
    sscur->data = (uint8_t*)malloc(object.size());
    if (sscur->data == nullptr)
        fatal_error("Failed to allocate memory for symbol file %s\n", sscur->filename);
    memcpy(sscur->data, object.data(), object.size());
    sscur->islibrary = false;
    sscur->isolb = false;
    sscur->isstb = false;
    sscur->selective = false;
    sscur->mapsyms = stbentry->selective && !supervisor;
    sscur->suplib = 0;
    sscur->segnum = stbentry->segnum;
    trace_printf("    %u symbols from %s\n", (unsigned)wanted.size(), stbentry->filename);
    process_pass1_file(sscur);
    if (!supervisor)
        MapModules.back().explicitStb = true;
    return true;
}

void stb_emit_supervisors(const std::vector<StbVec>& items, const std::vector<std::string>& refs,
                                 const char* filename, const char* module, int segment)
{
    std::vector<uint8_t> object;
    stb_make_vectors_multi(items, refs, object);
    if (SaveStatusCount >= SaveStatusCapacity)
        fatal_error("Too many library modules (maximum %d).\n", SaveStatusCapacity - SaveStatusAreaSize);
    SaveStatusEntry* sscur = SaveStatusArea + SaveStatusCount++;
    snprintf(sscur->filename, sizeof(sscur->filename), "%s(%s)", filename, module);
    sscur->filesize = object.size();
    sscur->data = (uint8_t*)malloc(object.size());
    if (sscur->data == nullptr)
        fatal_error("Failed to allocate memory for symbol file %s\n", sscur->filename);
    memcpy(sscur->data, object.data(), object.size());
    sscur->islibrary = false;
    sscur->isolb = false;
    sscur->isstb = false;
    sscur->selective = false;
    sscur->mapsyms = segment != 0;
    sscur->suplib = 0;
    trace_printf("    %u symbols from the supervisor-mode libraries\n", (unsigned)items.size());
    sscur->segnum = segment;
    SupervisorVectorModule = true;
    process_pass1_file(sscur);
    SupervisorVectorModule = false;
}

// The supervisor-mode libraries together: one module with the vectors for the symbols the task refers to, in the order of the first
// reference across all the libraries (native sshitest). True if there was any.
bool stb_take_supervisors(const std::vector<int>& entries)
{
    if (entries.empty())
        return false;
    // Use one snapshot of the undefined list both for membership and for
    // first-reference order. No symbols are emitted until after this scan.
    std::map<string, size_t> order;
    size_t position = 0;
    for (int index = Globals.UNDLST; index > 0; index = SymbolTable[index].nextindex(), ++position)
    {
        const SymbolTableEntry& entry = SymbolTable[index];
        if ((entry.status & (SY_WK | SY_DUP)) == 0)
            order.emplace(olb_trim(*entry.name), position);
    }
    for (const PendingSupervisorVector& vector : PendingSupervisorVectors)
        order.erase(vector.symbol.name);
    std::vector<Stb> stbs(entries.size());
    std::vector<StbVec> items;
    std::vector<std::string> refs;
    for (size_t k = 0; k < entries.size(); k++)
    {
        SaveStatusEntry* e = SaveStatusArea + entries[k];
        std::string err;
        if (!stb_parse(e->data, e->filesize, stbs[k], err))
            FATAL_FORMAT(e->filename, "ERR23: Bad symbol file %s: %s\n", e->filename, err.c_str());
        SupLib& lib = SupLibs[e->suplib - 1];
        lib.psect = stbs[k].psectname;
        lib.psectflags = stbs[k].psectflags;
        lib.psectsize = stbs[k].psectsize;

    }
    for (size_t k = 0; k < entries.size(); k++)
    {
        SaveStatusEntry* e = SaveStatusArea + entries[k];
        const SupLib& lib = SupLibs[e->suplib - 1];
        const bool resident = ovl_tables_active() && !lib.supervisor && !stbs[k].overlays.empty();
        bool any = resident;
        for (const StbSymbol& sym : stbs[k].symbols)
            if (order.count(sym.name) != 0 && !(resident && sym.residentVector))
            {
                items.push_back({ &stbs[k], &sym, lib.base, lib.vectors });
                any = true;
            }
        if (any && !e->stbrefs)
        {
            refs.insert(refs.end(), stbs[k].references.begin(), stbs[k].references.end());
            e->stbrefs = true;
        }
        if (any && Globals.FlagMA)   // the extended map lists all the symbols of the library, at its address
            for (const StbSymbol& sym : stbs[k].symbols)
                MapExtraSymbols.push_back({ sym.name, (uint16_t)(sym.value + (sym.relocatable ? lib.base : 0)), sym.relocatable });
    }
    if (items.empty() && refs.empty())
        return false;
    std::stable_sort(items.begin(), items.end(), [&](const StbVec& a, const StbVec& b)
                     { return order.at(a.sym->name) > order.at(b.sym->name); });
    if (ovl_active())
    {
        // Reserve the library definitions now. Modules extracted later can
        // add references and change which segment must contain the vector.
        auto direct = std::stable_partition(items.begin(), items.end(), [](const StbVec& item)
        {
            return !item.vectors || !item.sym->relocatable;
        });
        for (auto it = direct; it != items.end(); ++it)
        {
            Stb library;
            library.module = it->stb->module;
            library.completion = it->stb->completion;
            PendingSupervisorVectors.push_back({ std::move(library), *it->sym, it->base });
        }
        items.erase(direct, items.end());
    }
    if (!items.empty() || !refs.empty())
        stb_emit_supervisors(items, refs, SaveStatusArea[entries[0]].filename, stbs[0].module.c_str(), 0);
    return true;
}

// A task without an overlay tree that links a same-mode resident library built with overlays still gets the overlay run-time
// tables (the library's vectors, region, segment and window descriptors): the root alone is its overlay structure.
void stb_detect_resident(const std::vector<int>& entries)
{
    if (!OvlSegments.empty())
        return;
    for (int i : entries)
    {
        const SaveStatusEntry& input = SaveStatusArea[i];
        if (SupLibs[input.suplib - 1].supervisor)
            continue;
        Stb stb;
        std::string err;
        if (stb_parse(input.data, input.filesize, stb, err) && !stb.overlays.empty())
        {
            ovl_root_only("ROOT");
            return;
        }
    }
}

void stb_import_resident(const SaveStatusEntry& input, const SupLib& library, const TaskLibrary& label)
{
    Stb stb;
    std::string err;
    if (!stb_parse(input.data, input.filesize, stb, err))
        FATAL_FORMAT(input.filename, "ERR23: Bad symbol file %s: %s\n", input.filename, err.c_str());
    if (stb.overlays.empty())
        return;
    std::vector<std::string> wanted;
    for (const StbSymbol& symbol : stb.symbols)
        if (symbol.residentVector && olb_is_wanted(symbol.name))
            wanted.push_back(symbol.name);
    std::vector<uint8_t> object;
    StbResidentLayout layout;
    if (!stb_make_resident(stb, wanted, Globals.FlagID, object, layout))
        FATAL_FORMAT(input.filename, "ERR23: Invalid resident overlay records in %s\n", input.filename);
    if (SaveStatusCount >= SaveStatusCapacity)
        fatal_error("Too many library modules (maximum %d).\n", SaveStatusCapacity - SaveStatusAreaSize);
    SaveStatusEntry& module = SaveStatusArea[SaveStatusCount++];
    snprintf(module.filename, sizeof(module.filename), "%s(%s)", input.filename, stb.module.c_str());
    module.filesize = object.size();
    module.data = (uint8_t*)malloc(object.size());
    if (module.data == nullptr)
        fatal_error("Failed to allocate resident overlay module for %s\n", input.filename);
    memcpy(module.data, object.data(), object.size());
    module.libraryBias = library.base;
    module.mapsyms = true;
    OvlResidentTables.push_back({ OvlResidentDescriptorBytes, layout.descriptors, label.seg });
    OvlResidentDescriptorBytes += layout.descriptors;
    OvlResidentVectorCount += (uint16_t)layout.entries.size();
    for (const auto& entry : layout.entries)
        OvlResidentEntries.emplace(entry.first, (uint16_t)(library.base + entry.second));
    process_pass1_file(&module);
}


