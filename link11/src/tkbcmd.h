// tkbcmd.h : TKB command files (.TKB, .CMD) as link11 arguments, see tkbcmd.cpp
#pragma once

#include <string>
#include <vector>

// Reads one task of the file (the first, or task n counted from 0) and gives the equivalent link11 arguments (starting with --target=rsx11m).
// False and err set if the file cannot be read or uses something that is not supported.
// The TKB error number of the last failure (-1 if none); the err text of that failure is the %s of its message.
int tkb_command_file_error();
bool tkb_command_file_args(const char* path, std::vector<std::string>& args, std::string& err, int task = 0);
// The number of tasks the file builds ("//" ends one); 0 if it cannot be read.
int tkb_command_file_tasks(const char* path);
