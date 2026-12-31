// Overlay structure of a task (TKB.txt ch. 4, oracle MLSG2/SEGDF/PCTRL): the segments numbered in the order the task builder
// walks them (a segment, its children, its next sibling), the root of the main tree being 0.
#pragma once
#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>
#include "odl.h"

struct OvlSegment
{
    std::string name;
    int         parent = -1;        // segment number of S$GDWN; -1 for a root
    int         tree = 0;           // 0 main tree, 1.. co-trees
    bool        autoload = false;
    bool        resident = false;
    bool        gbl = false;
    bool        nodsk = false;
    int         odl = -1;           // index in the OdlTree
    std::vector<int> children;      // segment numbers
    int         level = 0;          // distance from the root of its tree
    uint16_t    base[2] = { 0, 0 }; // the first address of the segment, I and D space (after the allocation)
    uint16_t    top[2] = { 0, 0 };  // the first free address above it
};

extern std::vector<OvlSegment> OvlSegments;   // empty for a task without overlays
extern bool OvlNamedDescriptors;             // OVIDL uses the descriptor name words
// A task without an overlay tree that links a same-mode resident library built with overlays (DAPRES): the native task
// builder gives it the overlay run-time tables ($$ALVC, $$RGDS, $$SGD1, $$WNDS) as for a one-segment overlaid task, but
// nothing else of an overlaid task (no segment table in the map, no autoload).  OvlSegments then holds the root alone.
extern bool OvlResidentLibraries;

// Numbers the segments of the tree in PCTRL order (the roots of the co-trees follow the main tree)
void ovl_number(const OdlTree& tree);
bool ovl_active();
// the overlay tables are synthesized, imported and written: an overlaid task, or the one above
bool ovl_tables_active();
// the root segment of a task without an ODL (the name is the task's)
void ovl_root_only(const std::string& name);
constexpr int ovl_descriptor_bytes(bool id) { return id ? 26 : 12; }
// true if segment `anc` is `seg` or one of its ancestors
bool ovl_on_path_up(int seg, int anc);

// ---- autoload vectors (oracle PRCLM: SYMDCL sets SY$ATL for a definition in an instruction section of an autoloadable segment;
// SYMSRC/SYMDEF make an indirect entry, LNKATL, in the segment that refers to such a symbol from above) ----
struct OvlVector
{
    std::string name;
    int         seg = 0;        // the segment that refers to the symbol: it holds the vector
    int         defseg = 0;     // the segment that defines it
    int         index = 0;      // the number of the vector in its segment
    std::size_t defseq = 0;     // GSD definition order within the defining segment
};
extern std::vector<OvlVector> OvlVectors;     // in the order the references were resolved

void ovl_reset_symbols();
// true if some module of the segment defines the symbol (an absolute symbol is listed in each segment that defines it)
bool ovl_defined_in(const std::string& name, int seg);
std::vector<int> ovl_reference_segments(const std::string& name);   // where a supervisor-library vector goes
std::size_t ovl_reference_order(const std::string& name, int seg);
// the segment that defines a global symbol, or -1
int  ovl_defining_segment(const std::string& name);
bool ovl_autoload_definition(const std::string& name, int seg);
// a global symbol is defined in a segment (atl: it is in an instruction section of an autoloadable segment)
extern int OvlInputOrder;   // the position in the task's input list of the file or library being read: vectors follow the ODL order
void ovl_define(const std::string& name, int seg, bool atl);
// a global symbol is referred to from a segment
void ovl_refer(const std::string& name, int seg);
int  ovl_vector_count(int seg);
// Number vectors by defining segment and GSD definition order.
void ovl_number_vectors();
// the vector of the symbol for the segment, or -1
int  ovl_find_vector(const std::string& name, int seg);
// true if a module of segment seg reaches the symbol through a vector
bool ovl_uses_vector(const std::string& name, int seg);

// the image of a segment (64 KB per address space): the root's is the task image itself; space 1 is the D space of an ID task
uint8_t* ovl_buffer(int seg, int space);
// writes the autoload vectors and the segment descriptors into the images (oracle P5EOS)
void ovl_write_tables();
extern uint16_t OvlResidentDescriptorBytes;
extern uint16_t OvlResidentVectorCount;
struct OvlResidentTable
{
    uint16_t offset;
    uint16_t size;
    uint16_t stride;
};
extern std::vector<OvlResidentTable> OvlResidentTables;
extern std::map<std::string, uint16_t> OvlResidentEntries;
// the number of 512-byte blocks of a segment in a space (the root's are those of the task header and image)
int  ovl_blocks(int seg, int space);
// the address of the autoload vector (after the allocation)
uint16_t ovl_vector_address(const OvlVector& v);
uint16_t ovl_vector_address(int seg, int index);
