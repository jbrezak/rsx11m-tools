// odl.h : the Overlay Description Language of the task builder (TKB manual, chapter 4), read into a tree of segments
#pragma once

#include <string>
#include <vector>

// A thing a segment is made of: an input file (with its /LB[:module...] and /SS switches) or a program section
// named by a .PSECT directive.
struct OdlOperand
{
    enum Kind { FILE, PSECT };
    Kind        kind = FILE;
    std::string text;                    // the file specification as written (device, UIC, name, switches), or the program section name
    std::string attributes;              // .PSECT: the attributes (RW,GBL,REL,OVR ...)
};

// A segment: the operands concatenated in virtual address space, and the segments that overlay one another after it.
struct OdlSegment
{
    std::string             name;        // from .NAME, else made from the first operand
    bool                    gbl = false;     // .NAME attribute GBL
    bool                    nodsk = false;   // .NAME attribute NODSK
    bool                    autoload = false;   // the * operator
    bool                    resident = false;   // the ! operator: a memory-resident overlay
    int                     parent = -1;
    int                     tree = 0;        // 0 for the main tree, 1.. for the co-trees
    std::vector<OdlOperand> operands;
    std::vector<int>        children;
};

struct OdlTree
{
    std::vector<OdlSegment> segments;    // [roots[0]] is the root of the main tree
    std::vector<int>        roots;
    bool                    ended = false;   // a .END directive was read
    bool overlaid() const { return segments.size() > 1; }
};

// What was wrong: the TKB error number (E$R35 .. E$R46) and the line
struct OdlError
{
    int         code = 0;
    std::string line;
};

// Parses the text of an overlay description. False and err set if it is wrong.
bool odl_parse(const std::string& text, OdlTree& tree, OdlError& err);

// Reads the file (the extension defaults to .ODL, an @file in it too); a mistake is a fatal TKB error.
bool odl_read(const std::string& path, OdlTree& tree);
