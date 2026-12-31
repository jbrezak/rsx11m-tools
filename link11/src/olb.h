// olb.h : reader for native RSX-11M-PLUS object libraries (LBR format, .OLB)
//
// Modelled on the macro library reader in MACRO11 (mlb.c): open the file image, read the
// directory tables, then hand out one module at a time. Layout per LBRDF.MAC:
//   block 1 header: L$TYP(0)=0 object, L$ID(1)=2, L$ES(18) EPT entry size, L$ET(20) EPT VBN,
//   L$EI(22) EPT slots, L$MS(26) MNT entry size, L$MT(28) MNT VBN, L$MI(30) MNT slots.
//   Table entries are 8 bytes: two RAD50 words, module header VBN, byte offset in the block.
//   Unused slots hold 0177777 0177777. A module is an 18 byte header (word 0 = 16, total size at +6)
//   followed by length-prefixed records padded to a word. (The header is itself a record: count
//   word 16, then status, attributes, size, date and the module IDENT, 18 bytes in all.)
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

struct OlbEntry
{
    std::string name;    // symbol or module name, trailing blanks removed
    uint16_t    vbn;     // one-based block of the module header
    uint16_t    byte;    // byte offset of the module header within that block
    size_t      offset() const { return (size_t)(vbn - 1) * 512 + byte; }
};

struct Olb
{
    const uint8_t*        data = nullptr;  // the file image, not owned
    size_t                size = 0;
    std::vector<OlbEntry> ept;             // entry points (may be empty, TKB.OLB has none)
    std::vector<OlbEntry> mnt;             // modules, in file order
};

// True if the image looks like an object library (not a macro library, not an RT-11 library)
bool olb_detect(const uint8_t* data, size_t size);

// Parses the header and both tables. Returns false and sets err when the image is not usable.
bool olb_open(Olb& olb, const uint8_t* data, size_t size, std::string& err);

// The EPT entry for a global name, or nullptr
const OlbEntry* olb_find_global(const Olb& olb, const std::string& name);

// The MNT entry whose module header is at the given position, or nullptr
const OlbEntry* olb_find_module(const Olb& olb, uint16_t vbn, uint16_t byte);

// MH$SS marks a module that only defines symbols already in the task's symbol table.
bool olb_module_selective(const Olb& olb, const OlbEntry& entry);

// A native object file as a block copy (records with 2-byte counts, padded to a word, as RSX
// stores an R.VAR file): true if the image has that form rather than formatted binary.
bool olb_is_record_file(const uint8_t* data, size_t size);

// Converts such a file, all of its modules, to formatted binary. A count of 0177777 ends the
// usable part of a block (FD.BLK); zero fill after the last record is ignored.
bool olb_record_file_to_object(const uint8_t* data, size_t size, std::vector<uint8_t>& out, std::string& err);

// Rebuilds one module as formatted-binary object records (01 00 len data checksum), the form
// the linker reads from a macro11 object file. Returns false and sets err on a damaged module.
bool olb_module_object(const Olb& olb, const OlbEntry& entry, std::vector<uint8_t>& out, std::string& err);
