// filespec.h : RSX-11 file specifications on the command line, resolved on the host
//
//   DEV:[g,m]NAME.EXT;VER/SWITCH...
//
// Same rules as the cross-build's mkcross.py: the device is a logical name and is looked up as an
// environment variable of that name (upper or lower case), which gives a host directory; a [g,m] UIC
// is a subdirectory with each number padded to three digits ([1,1] is 001001) tried after the
// directory itself; then the current directory. A name with no extension gets the default one, and
// both cases of name and extension are tried. A trailing /LB, /SS ... is returned as a switch.
#pragma once

#include <string>
#include <vector>

struct FileSpec
{
    std::string path;       // the host file
    bool        rsx = false;  // the argument was an RSX specification (had a device or a UIC)
    bool        library = false;    // /LB
    bool        selective = false;  // /SS
    std::vector<std::string> modules;  // /LB:mod:mod...: the modules taken from the library whether or not they are needed
    std::string switches;   // the other switches, as written, with their slash
};

// True if the argument has the shape of an RSX specification: DEV: or [..] at the start (not a host path)
bool filespec_is_rsx(const std::string& arg);

// Resolves the argument. A plain host path is returned as is. defext (with the dot) is used when the spec has none;
// /LB gives .OLB and /SS gives .STB. On failure path is the best guess (the file name alone) and false is returned.
bool filespec_resolve(const std::string& arg, const char* defext, FileSpec& out);

// fopen(path, "rb") that also finds the file when only the case of the name differs.  RSX names have no case, and a build tree on a
// case-sensitive host (Linux) often holds drv.obj for DRV.OBJ.  The exact name is tried first, then the leaf compared without case in its directory.
// Returns nullptr when there is no such file.
#include <cstdio>
FILE* filespec_fopen(const std::string& path);
