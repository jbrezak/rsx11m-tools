#pragma once
// Internal header of the linker passes (pass1.cpp .. pass2done.cpp): the shared includes and the state and
// helpers the passes use between files.

#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <ctype.h>
#include <assert.h>
#include <stdarg.h>
#include <time.h>
#include <errno.h>

#include <algorithm>
#include "main.h"
#include "ovl.h"
#include "tkberror.h"

// A damaged object, library or symbol file: E14 (FILE %s HAS ILLEGAL FORMAT) for the RSX target, the old text for RT-11.
#define FATAL_FORMAT(file, ...) do { if (Globals.FlagRsx) tkb_error(TKBE_ILLEGAL_FORMAT, TKB_FATAL, (file)); fatal_error(__VA_ARGS__); } while (0)
#include <functional>
#include "olb.h"
#include "stb.h"
#include "objformat.h"

// ---- state shared by the passes (passstate.cpp)
// The module being processed (TKB messages name it)
extern string CurrentModuleName;
extern std::set<int> RootReferencedSymbols;
// Relocatable globals can have one definition on each disjoint overlay path.
extern std::map<string, std::vector<int>> OverlayDefinitions;
extern std::map<std::pair<string, int>, string> OverlayReferences;
extern std::map<std::pair<string, int>, int> OverlayReferenceInputs;
extern std::map<const uint8_t*, size_t> OverlayPsectRecords;
extern std::map<int, size_t> OverlaySymbolContributions;
extern std::map<GSDentry*, size_t> OverlayTransferContributions;
extern std::map<int, uint16_t> OverlaySectionBases;
extern int CurrentImageSegment;
extern int TextImageSegment;
const char* module_name();
bool same_overlay_path(int a, int b);
int overlay_definition(const string& name, int segment);

// ---- shared between the pass files
typedef struct {
    string name;
    uint16_t type;
    uint16_t flags;
    uint16_t value;
} gsd_item_t;
int read_gsd_item(const u_int8_t *itemw, gsd_item_t *gsd_item);
bool stb_is_defined(const string& name);
extern bool SynthSection;   // a section the task builder makes itself (overlay tables): no module contributes to it
struct PendingSupervisorVector
{
    Stb library;
    StbSymbol symbol;
    uint16_t base;
};
extern std::vector<PendingSupervisorVector> PendingSupervisorVectors;
extern std::set<int> OverlayVectorDefinitions;   // the symbol table entries defined by a segment's supervisor vectors
extern bool SupervisorVectorModule;   // the module being read is a segment's supervisor vectors: a segment below another has its own copies
extern std::function<void()> olb_before_symbol;

string olb_trim(const string& n);
bool olb_take_early(SaveStatusEntry* libentry, const std::string& symbol);
bool olb_search_library(const Olb& olb, SaveStatusEntry* libentry, std::vector<uint32_t>& pulled,
                               int requestSegment = -1);
bool olb_is_wanted(const string& name);
void process_pass1_gsd_item_psecnm(const string &sectname, int itemflags, uint16_t sectsize);
void process_pass1_gsd_item_psecnm(const gsd_item_t* item, int itemflags);
void process_pass1_file(SaveStatusEntry* sscur);
uint16_t section_extension(const SymbolTableEntry* entry, uint16_t size);
void process_pass1_gsd_block(const SaveStatusEntry* sscur, const uint8_t* data);
void pass1_insert_entry_into_ordered_list(int index, SymbolTableEntry* entry, bool absrel);
bool is_task_header_symbol(const string& name);
void process_pass_map_output_sectionline(const SymbolTableEntry* entry, uint16_t baseaddr, uint16_t sectsize);
void process_pass_map_output_print_undefined_globals();
void process_pass_map_output_headers();
void process_pass_map_fbseg(const SymbolTableEntry * entry);
void process_pass_map_fbgsd(const SymbolTableEntry * entry);
void process_pass2_rld(const SaveStatusEntry* sscur, const uint8_t* data);
bool stb_take_supervisors(const std::vector<int>& entries);
bool stb_take_symbols(SaveStatusEntry* stbentry);
void stb_import_resident(const SaveStatusEntry& input, const SupLib& library, const TaskLibrary& label);
void stb_detect_resident(const std::vector<int>& entries);
void stb_emit_supervisors(const std::vector<StbVec>& items, const std::vector<std::string>& refs,
                                 const char* filename, const char* module, int segment);
