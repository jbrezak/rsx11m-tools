#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"
#include "ovl.h"


// The module being processed (TKB messages name it)
string CurrentModuleName;
std::set<int> RootReferencedSymbols;
// Relocatable globals can have one definition on each disjoint overlay path.
std::map<string, std::vector<int>> OverlayDefinitions;
std::map<std::pair<string, int>, string> OverlayReferences;
std::map<std::pair<string, int>, int> OverlayReferenceInputs;
std::map<const uint8_t*, size_t> OverlayPsectRecords;
std::map<int, size_t> OverlaySymbolContributions;
std::map<GSDentry*, size_t> OverlayTransferContributions;
std::map<int, uint16_t> OverlaySectionBases;
int CurrentImageSegment;
int TextImageSegment;
const char* module_name() { return CurrentModuleName.c_str(); }

bool same_overlay_path(int a, int b)
{
    return ovl_on_path_up(a, b) || ovl_on_path_up(b, a);
}

int overlay_definition(const string& name, int segment)
{
    const auto definitions = OverlayDefinitions.find(name);
    if (definitions == OverlayDefinitions.end())
        return 0;
    int match = 0;
    for (int index : definitions->second)
        if (same_overlay_path(SymbolTable[index].flagseg & SY_SEG, segment))
        {
            if (match != 0)
            {
                // the vectors of a segment and of one below it: the nearest to the reference is used
                if (OverlayVectorDefinitions.count(index) == 0 || OverlayVectorDefinitions.count(match) == 0)
                    return -1;
                // (the vectors on the way up from the reference, not those of the segments below it)
                const int a = SymbolTable[match].flagseg & SY_SEG, b = SymbolTable[index].flagseg & SY_SEG;
                const bool aUp = ovl_on_path_up(segment, a), bUp = ovl_on_path_up(segment, b);
                if ((bUp && !aUp) || (aUp == bUp && ovl_on_path_up(b, a)))
                    match = index;
                continue;
            }
            match = index;
        }
    if (match == 0)
        for (int index : definitions->second)
            if (OvlSegments[SymbolTable[index].flagseg & SY_SEG].tree != OvlSegments[(size_t)segment].tree)
            {
                if (match != 0)
                    return -1;
                match = index;
            }
    return match;
}
