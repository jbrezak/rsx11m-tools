#include "ovl.h"
#include <algorithm>
#include <cctype>

std::vector<OvlSegment> OvlSegments;
bool OvlNamedDescriptors;
bool OvlResidentLibraries;
uint16_t OvlResidentDescriptorBytes;
uint16_t OvlResidentVectorCount;
std::vector<OvlResidentTable> OvlResidentTables;
std::map<std::string, uint16_t> OvlResidentEntries;

static void number_from(const OdlTree& tree, int odl, int parent, int treeno, int level)
{
    const OdlSegment& s = tree.segments[(size_t)odl];
    const int me = (int)OvlSegments.size();
    OvlSegment seg;
    seg.name = s.name;
    if (seg.name.empty())      // the name of the first file (TKB.txt 4.2.1: a segment without .NAME is named for its first file)
        for (const OdlOperand& op : s.operands)
            if (op.kind == OdlOperand::FILE)
            {
                std::string t = op.text;
                for (char& ch : t)
                    ch = (char)toupper((unsigned char)ch);
                const size_t modules = t.find("/LB:");
                if (modules != std::string::npos)
                {
                    const size_t first = modules + 4;
                    seg.name = t.substr(first, std::min<size_t>(6, t.find_first_of(":/", first) - first));
                    break;
                }
                size_t c = t.find_last_of(":]");
                if (c != std::string::npos)
                    t.erase(0, c + 1);
                size_t e = t.find_first_of("./;[ ");
                if (e != std::string::npos)
                    t.erase(e);
                seg.name = t;
                break;
            }
    seg.parent = parent;
    seg.tree = treeno;
    seg.autoload = s.autoload;
    seg.resident = s.resident;
    seg.gbl = s.gbl;
    seg.nodsk = s.nodsk;
    seg.odl = odl;
    seg.level = level;
    OvlSegments.push_back(seg);
    if (parent >= 0)
        OvlSegments[(size_t)parent].children.push_back(me);
    for (int c : s.children)
        number_from(tree, c, me, treeno, level + 1);
}

void ovl_number(const OdlTree& tree)
{
    OvlSegments.clear();
    OvlResidentLibraries = false;
    OvlNamedDescriptors = false;
    OvlResidentDescriptorBytes = OvlResidentVectorCount = 0;
    OvlResidentTables.clear();
    OvlResidentEntries.clear();
    ovl_reset_symbols();
    for (size_t t = 0; t < tree.roots.size(); t++)
        number_from(tree, tree.roots[t], -1, (int)t, 0);
}

bool ovl_active()
{
    return OvlSegments.size() > 1;
}

bool ovl_tables_active()
{
    return ovl_active() || OvlResidentLibraries;
}

void ovl_root_only(const std::string& name)
{
    if (!OvlSegments.empty())
        return;
    OvlSegment root;
    root.name = name;
    OvlSegments.push_back(root);
    OvlResidentLibraries = true;
}

bool ovl_on_path_up(int seg, int anc)
{
    for (int s = seg; s >= 0; s = OvlSegments[(size_t)s].parent)
        if (s == anc)
            return true;
    return false;
}

#include <map>
#include <set>

std::vector<OvlVector> OvlVectors;
int OvlInputOrder = 0;

namespace
{
struct Def { int seg; bool atl; size_t sequence; };
std::map<std::string, std::vector<Def>> g_defs;
size_t g_definitionCount = 0;
std::set<std::pair<std::string, int>> g_defsegs;
std::map<std::pair<std::string, int>, size_t> g_seen;  // (symbol, segment) -> first reference order
std::map<std::pair<std::string, int>, int> g_vec;      // (symbol, segment) -> index in OvlVectors

void resolve(const std::string& name, int refseg)
{
    const auto definitions = g_defs.find(name);
    if (definitions == g_defs.end())
        return;
    const Def* match = nullptr;
    for (const Def& definition : definitions->second)
        if (ovl_on_path_up(definition.seg, refseg) || ovl_on_path_up(refseg, definition.seg))
        {
            if (match != nullptr)
                return;  // an ambiguous reference has no vector
            match = &definition;
        }
    if (match == nullptr || match->seg == refseg || !match->atl || !ovl_on_path_up(match->seg, refseg))
        return;
    const auto key = std::make_pair(name, refseg);
    if (g_vec.count(key))
        return;
    OvlVector v;
    v.name = name;
    v.seg = refseg;
    v.defseg = match->seg;
    v.defseq = match->sequence;
    g_vec[key] = (int)OvlVectors.size();
    OvlVectors.push_back(v);
}
}

bool ovl_defined_in(const std::string& name, int seg)
{
    return g_defsegs.count({ name, seg }) != 0;
}

std::vector<int> ovl_reference_segments(const std::string& name)
{
    std::vector<int> segments;
    for (auto ref = g_seen.lower_bound({ name, 0 }); ref != g_seen.end() && ref->first.first == name; ++ref)
        segments.push_back(ref->first.second);
    if (!segments.empty() && segments.front() == 0)
        segments.resize(1);   // the root has its own vector, which every segment uses
    return segments;
}

size_t ovl_reference_order(const std::string& name, int seg)
{
    const auto local = g_seen.find({ name, seg });
    if (local != g_seen.end())
        return local->second;
    const auto first = g_seen.lower_bound({ name, 0 });
    return first != g_seen.end() && first->first.first == name ? first->second : g_seen.size();
}

int ovl_defining_segment(const std::string& name)
{
    auto it = g_defs.find(name);
    return it == g_defs.end() ? -1 : it->second.front().seg;
}

bool ovl_autoload_definition(const std::string& name, int seg)
{
    const auto def = g_defs.find(name);
    return def != g_defs.end() && std::any_of(def->second.begin(), def->second.end(), [seg](const Def& item)
    {
        return item.seg == seg && item.atl;
    });
}

void ovl_reset_symbols()
{
    g_defs.clear(); g_defsegs.clear(); g_seen.clear(); g_vec.clear(); OvlVectors.clear(); g_definitionCount = 0;
}

void ovl_define(const std::string& name, int seg, bool atl)
{
    if (ovl_active() && g_defsegs.emplace(name, seg).second)
        g_defs[name].push_back({ seg, atl, ((size_t)OvlInputOrder << 24) | g_definitionCount++ });
}

void ovl_refer(const std::string& name, int seg)
{
    if (ovl_active())
        g_seen.emplace(std::make_pair(name, seg), ((size_t)OvlInputOrder << 24) | g_seen.size());
}

void ovl_number_vectors()
{
    OvlVectors.clear();
    g_vec.clear();
    for (const auto& reference : g_seen)
        resolve(reference.first.first, reference.first.second);
    for (size_t seg = 0; seg < OvlSegments.size(); seg++)
    {
        std::vector<OvlVector*> list;
        for (OvlVector& v : OvlVectors)
            if (v.seg == (int)seg)
                list.push_back(&v);
        // PRCLM appends a vector as its definition is processed. The
        // native scan visits the defining segments in PCTRL order.
        std::sort(list.begin(), list.end(), [](const OvlVector* a, const OvlVector* b)
        {
            return a->defseg != b->defseg ? a->defseg < b->defseg : a->defseq < b->defseq;
        });
        for (size_t i = 0; i < list.size(); i++)
            list[i]->index = (int)i;
    }
}

int ovl_vector_count(int seg)
{
    int n = 0;
    for (const OvlVector& v : OvlVectors)
        if (v.seg == seg)
            n++;
    return n;
}

int ovl_find_vector(const std::string& name, int seg)
{
    auto it = g_vec.find({ name, seg });
    return it == g_vec.end() ? -1 : OvlVectors[(size_t)it->second].index;
}

bool ovl_uses_vector(const std::string& name, int seg)
{
    return ovl_find_vector(name, seg) >= 0;
}
