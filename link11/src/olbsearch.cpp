#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// NATIVE OBJECT LIBRARIES (.OLB). Like TKB, a module is taken from a library only when it defines
// a global that is still undefined; taking it can add new undefined globals, so the libraries are
// searched again until nothing more is found. Each module becomes an input entry of its own,
// named LIBRARY(MODULE), after the files given on the command line.
string olb_trim(const string& n)
{
    string t = n;
    while (!t.empty() && t.back() == ' ')
        t.pop_back();
    return t;
}

// RAD50 order of a name (two words, the first the more significant), the order TKB keeps symbols in
static uint32_t olb_sortkey(const string& n)
{
    string t = (n + "      ").substr(0, 6);
    return ((uint32_t)rad50(t.c_str(), nullptr) << 16) | rad50(t.c_str() + 3, nullptr);
}

std::vector<PendingSupervisorVector> PendingSupervisorVectors;
bool SupervisorVectorModule = false;
std::set<int> OverlayVectorDefinitions;

// Is this name a global that is still undefined and wants a library module (not weak, not duplicate-allowed)?
bool olb_is_wanted(const string& name)
{
    for (const PendingSupervisorVector& vector : PendingSupervisorVectors)
        if (vector.symbol.name == name)
            return false;
    for (int index = Globals.UNDLST; index > 0; )
    {
        const SymbolTableEntry* entry = SymbolTable + index;
        index = entry->nextindex();
        if ((entry->status & (SY_WK | SY_DUP)) == 0 && olb_trim(*entry->name) == name)
            return true;
    }
    return false;
}

static bool olb_is_wanted_on_path(const string& name, int librarySegment)
{
    if (!ovl_active() || !Globals.FlagRsx)
        return olb_is_wanted(name);
    const string padded = name.size() < 6 ? name + string(6 - name.size(), ' ') : name;
    auto ref = OverlayReferences.lower_bound({ padded, 0 });
    if (ref == OverlayReferences.end() || ref->first.first != padded)
        return olb_is_wanted(name);
    const bool hasDefinition = OverlayDefinitions.count(padded) != 0;
    if (!hasDefinition && !olb_is_wanted(name))
        return false;
    for (; ref != OverlayReferences.end() && ref->first.first == padded; ++ref)
        if (same_overlay_path(ref->first.second, librarySegment) &&
            (!hasDefinition || overlay_definition(padded, ref->first.second) == 0))
            return true;
    return false;
}

// The undefined globals a module (formatted binary) refers to, in the order of its GSD
static void olb_module_references(const std::vector<uint8_t>& object, std::vector<string>& out)
{
    size_t pos = 0;
    while (pos + 6 <= object.size())
    {
        size_t len = object[pos + 2] | (object[pos + 3] << 8);
        if (object[pos + 4] == OBJ_GSD)
            for (size_t o = pos + 6; o + 8 <= pos + len; o += 8)
            {
                const uint8_t* e = &object[o];
                if (e[5] == 4/*GLOBAL*/ && (e[4] & 010/*DEF*/) == 0)
                    out.push_back(olb_trim(unrad50(e[0] | (e[1] << 8), e[2] | (e[3] << 8))));
            }
        pos += len + 1;
    }
}

// Appends the module as an input entry and runs pass 1 on it
static void olb_take_module(const Olb& olb, SaveStatusEntry* libentry, const OlbEntry& where,
                            std::vector<uint8_t>& object, int segment)
{
    std::string err;
    if (!olb_module_object(olb, where, object, err))
    {
        if (Globals.FlagRsx)
            tkb_error(TKBE_LIB_FORMAT, TKB_FATAL, libentry->filename);   // E$R79
        fatal_error("ERR23: Bad library module in %s: %s\n", libentry->filename, err.c_str());
    }
    if (SaveStatusCount >= SaveStatusCapacity)
        fatal_error("Too many library modules (maximum %d).\n", SaveStatusCapacity - SaveStatusAreaSize);
    SaveStatusEntry* sscur = SaveStatusArea + SaveStatusCount++;
    snprintf(sscur->filename, sizeof(sscur->filename), "%s(%s)", libentry->filename, where.name.c_str());
    sscur->filesize = object.size();
    sscur->data = (uint8_t*)malloc(object.size());
    if (sscur->data == nullptr)
        fatal_error("Failed to allocate memory for library module %s\n", sscur->filename);
    memcpy(sscur->data, object.data(), object.size());
    sscur->islibrary = false;
    sscur->isolb = false;
    sscur->nomap = libentry->nomap;
    sscur->selective = olb_module_selective(olb, where);
    sscur->segnum = segment;
    if (libentry->nmodules > 0)
        sscur->namedLibraryInput = (int)(libentry - SaveStatusArea) + 1;
    process_pass1_file(sscur);
}

// Searches one library the way TKB does (P3LBS): the reference list is the undefined globals in RAD50
// order; each one found in the entry point table brings in its module, and the globals that module
// leaves undefined join the end of the list in the order of its GSD. Order of modules in the task
// follows from this, so it matters for the image.
// Called before each symbol of a library search is looked up: the supervisor-mode libraries come first for what a module just
// pulled in refers to (the .GCML of SYSLIB refers to .CSI1 of FCSRES)
std::function<void()> olb_before_symbol;

// A library that comes before every object in the command (TKB: LB:[1,1]SYSLIB/LB first) is searched where it stands for what the
// options already refer to; CMPRT=sym brings in the completion routine's module there, ahead of the objects (map: CRPSSH, CMPAL first).
bool olb_take_early(SaveStatusEntry* libentry, const std::string& symbol)
{
    Olb olb;
    std::string err;
    if (!olb_open(olb, libentry->data, libentry->filesize, err))
        return false;
    const OlbEntry* ept = olb_find_global(olb, symbol);
    if (ept == nullptr)
        return false;
    const OlbEntry* mod = olb_find_module(olb, ept->vbn, ept->byte);
    OlbEntry where = mod != nullptr ? *mod : *ept;
    std::vector<uint8_t> object;
    olb_take_module(olb, libentry, where, object, libentry->segnum);
    trace_printf("    '%s' found early in %s\n", symbol.c_str(), SaveStatusArea[SaveStatusCount - 1].filename);
    // the module is an input of its own right where the library stands (pass 2 takes the inputs in order): the last entry goes before the library
    const int at = (int)(libentry - SaveStatusArea);
    std::rotate(SaveStatusArea + at, SaveStatusArea + SaveStatusCount - 1, SaveStatusArea + SaveStatusCount);
    if (SaveStatusArea[at].namedLibraryInput > 0)
        SaveStatusArea[at].namedLibraryInput = at + 2;
    return true;
}

bool olb_search_library(const Olb& olb, SaveStatusEntry* libentry, std::vector<uint32_t>& pulled,
                        int requestSegment)
{
    bool any = false;
    if (libentry->nmodules > 0)    // /LB:mod:mod: those modules, needed or not, and no search (manual 6.1.13)
    {
        for (int k = 0; k < libentry->nmodules; k++)
        {
            const OlbEntry* mod = nullptr;
            for (const OlbEntry& m : olb.mnt)
                if (olb_trim(m.name) == libentry->modules[k])
                    mod = &m;
            if (mod == nullptr)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_NOT_IN_LIBRARY, TKB_FATAL, libentry->modules[k]);   // E$R77
                fatal_error("ERR23: Module %s not found in %s\n", libentry->modules[k], libentry->filename);
            }
            uint32_t key = ((uint32_t)mod->vbn << 16) | mod->byte;
            if (std::find(pulled.begin(), pulled.end(), key) != pulled.end())
                continue;
            std::vector<uint8_t> object;
            olb_take_module(olb, libentry, *mod, object, libentry->segnum);
            pulled.push_back(key);
            trace_printf("    module '%s' taken from %s\n", libentry->modules[k], SaveStatusArea[SaveStatusCount - 1].filename);
            any = true;
        }
        return any;
    }
    const int loadedSegment = requestSegment >= 0 ? requestSegment : libentry->segnum;
    auto wanted = [&](const string& name)
    {
        if (requestSegment < 0)
            return olb_is_wanted_on_path(name, libentry->segnum);
        const string padded = name.size() < 6 ? name + string(6 - name.size(), ' ') : name;
        if (OverlayReferences.count({ padded, requestSegment }) == 0)
            return false;
        return OverlayDefinitions.count(padded) == 0 ? olb_is_wanted(name) : overlay_definition(padded, requestSegment) == 0;
    };
    std::set<std::pair<uint32_t, string>> selectiveSearches;
    for (bool again = true; again; )
    {
        again = false;
        std::vector<string> list;
        for (int index = Globals.UNDLST; index > 0; )
        {
            const SymbolTableEntry* entry = SymbolTable + index;
            index = entry->nextindex();
            if ((entry->status & (SY_WK | SY_DUP)) == 0)
                list.push_back(olb_trim(*entry->name));
        }
        for (const auto& reference : OverlayReferences)
            if (OverlayDefinitions.count(reference.first.first) != 0 &&
                overlay_definition(reference.first.first, reference.first.second) == 0 &&
                same_overlay_path(reference.first.second, libentry->segnum))
                list.push_back(olb_trim(reference.first.first));
        std::sort(list.begin(), list.end(), [](const string& a, const string& b) { return olb_sortkey(a) < olb_sortkey(b); });
        list.erase(std::unique(list.begin(), list.end()), list.end());

        for (size_t i = 0; i < list.size(); i++)
        {
            if (olb_before_symbol)
                olb_before_symbol();
            if (!wanted(list[i]))
                continue;  // defined by an earlier module
            const OlbEntry* ept = olb_find_global(olb, list[i]);
            // TKB selects the overlay control module through its alternate
            // entry point. The generic $MARKS entry advertises OVCTL.
            if (Globals.FlagRsx && ovl_active() && loadedSegment == 0 &&
                ept != nullptr && (list[i] == "$MARKS" || list[i] == "$RDSEG" || list[i] == "$MARKR"))
            {
                const bool resident = list[i] == "$MARKR" || olb_is_wanted("$MARKR");
                int taskParameters;
                const bool basic = Globals.FlagID && !resident &&
                    symbol_table_lookup("$TSKP ", 0, (uint16_t)~SY_SEC, &taskParameters) &&
                    (SymbolTable[taskParameters].status & SY_UDF) == 0;
                const char* entryName = Globals.FlagID ? (resident ? "$MAFDR" : "$MAFDS")
                                                      : (resident ? "$MAFKR" : "$MAFKS");
                const char* moduleName = Globals.FlagID ? (resident ? "OVFIDR" : "OVFIDL")
                                                       : (resident ? "OVFCTR" : "OVFCTL");
                if (basic)
                {
                    entryName = "$MARDS";
                    moduleName = "OVIDL";
                }
                const OlbEntry* alternate = olb_find_global(olb, entryName);
                const OlbEntry* module = alternate ? olb_find_module(olb, alternate->vbn, alternate->byte) : nullptr;
                if (module != nullptr && module->name == moduleName)
                {
                    ept = alternate;
                    if (basic)
                        OvlNamedDescriptors = true;
                }
            }
            if (ept == nullptr)
                continue;
            uint32_t key = ((uint32_t)ept->vbn << 16) | ept->byte;
            const bool selective = olb_module_selective(olb, *ept);
            if (selective ? !selectiveSearches.emplace(key, list[i]).second
                          : std::find(pulled.begin(), pulled.end(), key) != pulled.end())
                continue;  // that module is in already
            const OlbEntry* mod = olb_find_module(olb, ept->vbn, ept->byte);
            OlbEntry where = mod != nullptr ? *mod : *ept;
            std::vector<uint8_t> object;
            olb_take_module(olb, libentry, where, object, loadedSegment);
            if (!selective)
                pulled.push_back(key);
            trace_printf("    '%s' found in %s\n", list[i].c_str(), SaveStatusArea[SaveStatusCount - 1].filename);
            std::vector<string> refs;
            olb_module_references(object, refs);
            for (const string& r : refs)
                if (wanted(r) && std::find(list.begin(), list.end(), r) == list.end())
                    list.push_back(r);
            any = again = true;
        }
    }
    return any;
}


