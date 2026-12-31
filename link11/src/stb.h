// stb.h : reader for task builder symbol table files (.STB)
//
// An STB is an object module with a GSD: the module name, the ident, the psect the task lives in and
// one global definition per symbol (flags 0110 absolute, 0150 relocatable; the value is the final address in
// the task). TKB reads one given on the command line as a source of symbol definitions (/SS: only for
// symbols that are still undefined, searched like a library). A copy through the SMB mount has lost the
// record counts (a record is then its type word followed by the 8-byte items), the formatted binary form
// has them; both are accepted. Resident overlay libraries also carry TEXT and RLD records.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

struct StbSymbol
{
    std::string name;      // trailing blanks removed
    uint16_t    value;
    bool        relocatable;
    bool        residentVector;
};

struct StbOverlayRecord
{
    uint16_t type;
    std::vector<uint8_t> body;
};

struct Stb
{
    std::string            module;   // the module name, normally the task name
    std::vector<StbSymbol> symbols;
    std::vector<std::string> references;           // global references: symbols the library needs in the task (GBLINC=, as .FSRCA of FCSFSL)
    std::string            psectname;              // the program section the library lives in (SYSLIB), its flags and size
    uint8_t                psectflags = 0;
    uint16_t               psectsize = 0;
    bool                   hascompletion = false;  // a supervisor-mode library: the $CMPCS item (type 8)
    uint16_t               completion = 0;         // its completion routine, an offset in the library
    std::vector<StbOverlayRecord> overlays;        // TEXT and RLD records for a resident overlay library
};

// The file extension is .STB (any case)
bool stb_is_name(const char* filename);

// Parses the image; false and err if it is not a GSD-only module
bool stb_parse(const uint8_t* data, size_t size, Stb& stb, std::string& err);

struct StbResidentLayout
{
    uint16_t descriptors = 0;
    std::vector<std::pair<std::string, uint16_t>> entries;
};

// Import the resident library's serialized tables and the selected autoload entries.
bool stb_make_resident(const Stb& stb, const std::vector<std::string>& wanted, bool id,
                       std::vector<uint8_t>& out, StbResidentLayout& layout);

// The vectors a task calls a supervisor-mode library through (TKB manual B.4.5): one per entry the task refers to, 4 words in
// the program section $$SLVC: MOV #completion,-(SP) / CSM #entry. base is the address the library is mapped at (its APR);
// the symbols given are defined at their vector, in $$SLVC. Absolute symbols of the library are defined as they are.
// With vectors false (RESSUP=name/-SV) every symbol is defined directly, at base plus its value.
void stb_make_vectors(const Stb& stb, const std::vector<const StbSymbol*>& symbols, uint16_t base, bool vectors,
                      std::vector<uint8_t>& out, bool references = false);

// The vectors for the symbols of several supervisor-mode libraries in one module, in the order given (TKB numbers them in the order the
// task's modules first refer to the symbols, across the libraries); references are declared in the module as undefined globals.
struct StbVec
{
    const Stb*       stb;
    const StbSymbol* sym;
    uint16_t         base;      // the address its library is mapped at
    bool             vectors;   // /SV
};
void stb_make_vectors_multi(const std::vector<StbVec>& items, const std::vector<std::string>& references, std::vector<uint8_t>& out);

// A formatted binary object module that defines the given symbols as absolute globals (module name = stb.module)
void stb_make_object(const Stb& stb, const std::vector<const StbSymbol*>& symbols, std::vector<uint8_t>& out, bool references = false);
