// tkbcmd.cpp : TKB command files (.TKB, .CMD: the same thing), read into link11 command line arguments
//
//   TSK[/sw...],MAP[/sw...],STB = input[/sw...],... [/MP overlay description]
//   input lines                          (until a line with only "/")
//   /
//   KEYWORD=args ! KEYWORD=args          (options; ";" starts a comment)
//   //
//
// The manual is chapter 1 of the Task Builder manual (1.1 to 1.8) and chapter 6 for the switches and options. A task command
// line that has an overlay description (/MP) goes straight to the options: there is no "/" line (manual 4.4).
// Only the first task of a file is built (a "/" after the options would start the next one).
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include "filespec.h"

#include "tkbcmd.h"
#include "tkberror.h"

using std::string;
using std::vector;

// The TKB error the last failure of this file stands for (the text in err is its %s).
static int g_cmderror = -1;
int tkb_command_file_error() { return g_cmderror; }

static string upper(string s)
{
    for (char& c : s)
        if (c >= 'a' && c <= 'z')
            c = (char)(c - 'a' + 'A');
    return s;
}

static string trim(const string& s)
{
    size_t b = s.find_first_not_of(" \t\r\n");
    if (b == string::npos)
        return string();
    size_t e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

// Splits at the separator outside [..] (a UIC has a comma in it)
static vector<string> split_top(const string& s, char sep)
{
    vector<string> parts;
    string cur;
    int depth = 0;
    for (char c : s)
    {
        if (c == '[')
            depth++;
        else if (c == ']')
            depth--;
        if (c == sep && depth == 0)
        {
            parts.push_back(cur);
            cur.clear();
        }
        else
            cur += c;
    }
    parts.push_back(cur);
    return parts;
}

// A file specification split into the name and its switches ("/PR:0/ID" -> "/PR:0", "/ID")
static void split_switches(const string& spec, string& name, vector<string>& switches)
{
    size_t slash = spec.find('/');
    name = trim(slash == string::npos ? spec : spec.substr(0, slash));
    switches.clear();
    if (slash == string::npos)
        return;
    size_t pos = slash;
    while (pos < spec.size())
    {
        size_t next = spec.find('/', pos + 1);
        switches.push_back(upper(trim(spec.substr(pos + 1, next == string::npos ? string::npos : next - pos - 1))));
        if (next == string::npos)
            break;
        pos = next;
    }
}

// The host file name of an output: no device, UIC or version, a default extension
static string output_name(const string& name, const char* defext)
{
    string n = name;
    size_t colon = n.rfind(':');
    if (colon != string::npos)
        n = n.substr(colon + 1);
    size_t close = n.rfind(']');
    if (close != string::npos)
        n = n.substr(close + 1);
    size_t semi = n.find(';');
    if (semi != string::npos)
        n = n.substr(0, semi);
    if (n.find('.') == string::npos)
        n += defext;
    return n;
}

static bool task_switch(const string& sw, vector<string>& args, string& err)
{
    string key = sw, val;
    size_t colon = sw.find(':');
    if (colon != string::npos)
    {
        key = sw.substr(0, colon);
        val = sw.substr(colon + 1);
    }
    if (key == "PR" || key == "AC")
    {
        args.push_back(key == "PR" ? "--pr" : "--ac");
        if (!val.empty())
            args.push_back("--apr=" + val);
    }
    else if (key == "ID" || key == "DA")                  args.push_back(key == "ID" ? "--id" : "--da");
    else if (key == "-CP")                                args.push_back("--no-checkpoint");
    else if (key == "-SE")                                args.push_back("--no-send");
    else if (key == "SL")                                 args.push_back("--slave");
    else if (key == "PI")                                 args.push_back("--pic");
    else if (key == "PM")                                 args.push_back("--pm");
    else if (key == "-HD")                                args.push_back("--no-header");
    else if (key == "-FP")                                args.push_back("--no-fp");
    else if (key == "CM")                                 args.push_back("--compat");
    else if (key == "-IP")                                args.push_back("--no-io-page");
    else if (key == "IP")                                 args.push_back("--io-page");
    else if (key == "MU")                                 args.push_back("--mu");
    else if (key == "-MM")                                args.push_back("--no-mm");
    else if (key == "LI")                                 args.push_back("--library");
    else if (key == "CO")
    {
        args.push_back("--no-header");
        args.push_back("--library");
    }
    // the defaults, and the switches that are TKB's own business (doc/link11-user-guide.md, "Native TKB switches link11 does not have")
    else if (key == "CP" || key == "FP" || key == "HD" || key == "MM" || key == "SB" || key == "-SB" || key == "SE" ||
             key == "-SL" || key == "-PI" || key == "-PM" || key == "-PR" || key == "-AC" || key == "-ID" || key == "-DA" ||
             key == "-LI" || key == "-MU" || key == "-CM" || key == "-SP" || key == "SP" ||
             key == "-XH")   // no external task header: the default
        ;
    else
    {
        err = "/" + sw;
        g_cmderror = TKBE_ILLEGAL_SWITCH;
        return false;
    }
    return true;
}

static bool map_switch(const string& sw, vector<string>& args, string& err)
{
    if (sw == "CR")                    args.push_back("--cross-reference");
    else if (sw == "MA")               args.push_back("--map-all");
    else if (sw == "WI")               args.push_back("--wide");
    else if (sw == "-SP" || sw == "SP" || sw == "-WI" || sw == "-CR" || sw == "-MA" || sw == "SH" || sw == "-SH")
        ;   // the map is a host file: spooling does not apply
    else
    {
        err = "/" + sw;
        g_cmderror = TKBE_ILLEGAL_SWITCH;
        return false;
    }
    return true;
}

// ASG=dev:lun[:lun...] -> --asg dev:lun (one per LUN)
static void comma_args(const string& value, const char* flag, vector<string>& args)
{
    for (const string& item : split_top(value, ','))
    {
        string t = trim(item);
        if (!t.empty())
        {
            args.push_back(string("--") + flag + "=" + t);
        }
    }
}

static bool option(const string& text, vector<string>& args, string& err)
{
    size_t eq = text.find('=');
    string key = upper(trim(eq == string::npos ? text : text.substr(0, eq)));
    string value = eq == string::npos ? string() : trim(text.substr(eq + 1));
    if (key.empty())
        return true;
    // P2OPT's keyword table (DFO): the parameters a keyword needs, the most it takes (colon separated) and whether it has several
    // sets (comma separated); the errors are fatal in an indirect file
    struct Arity { const char* key; int min, max; bool multi; };
    static const Arity arities[] = {
        { "ABORT", 1, 1, true }, { "ABSPAT", 3, 10, true }, { "ACTFIL", 1, 1, false }, { "ASG", 2, 9, true }, { "CMPRT", 1, 1, false },
        { "EXTTSK", 1, 1, false }, { "GBLPAT", 3, 10, true }, { "EXTSCT", 2, 2, true }, { "FMTBUF", 1, 1, false }, { "MAXBUF", 1, 1, false },
        { "GBLDEF", 2, 2, true }, { "GBLREF", 1, 99, true }, { "ODTV", 2, 2, false }, { "PRI", 1, 1, false }, { "STACK", 1, 1, false },
        { "ROPAR", 1, 1, false }, { "TASK", 1, 1, false }, { "TSKV", 2, 2, false }, { "UNITS", 1, 1, false }, { "WNDWS", 1, 1, false },
        { "GBLXCL", 1, 1, true }, { "PAR", 1, 3, false }, { "IDENT", 1, 1, false }, { "VSECT", 2, 4, true } };
    for (const Arity& a : arities)
        if (key == a.key)
        {
            const vector<string> sets = split_top(value, ',');
            if (!a.multi && sets.size() > 1)
                tkb_error(TKBE_MULTIPLE_SETS, TKB_FATAL, text.c_str());
            for (const string& set : sets)
            {
                const int n = set.empty() ? 0 : (int)split_top(set, ':').size();
                if (n < a.min)
                    tkb_error(TKBE_INSUFFICIENT_PARAMETERS, TKB_FATAL, text.c_str());
                if (n > a.max)
                    tkb_error(TKBE_TOO_MANY_PARAMETERS, TKB_FATAL, text.c_str());
            }
        }
    auto one = [&](const char* flag) { args.push_back(string("--") + flag + "=" + value); };
    if (key == "TASK")             one("task");
    else if (key == "UNITS")       one("units");
    else if (key == "STACK")       one("stack-size");
    else if (key == "WNDWS")       one("wndws");
    else if (key == "EXTTSK")      one("extsk");
    else if (key == "PRI")         one("priority");
    else if (key == "IDENT")       one("ident");
    else if (key == "PAR")         one("par");
    else if (key == "UIC")         one("uic");
    else if (key == "ODTV")        one("odtv");
    else if (key == "TSKV")        one("tskv");
    else if (key == "CMPRT")       one("cmprt");
    else if (key == "ASG")         comma_args(value, "asg", args);
    else if (key == "GBLDEF")      comma_args(value, "gbldef", args);
    else if (key == "GBLXCL")      comma_args(value, "gblxcl", args);
    else if (key == "VSECT")       one("vsect");
    else if (key == "RESSUP")      comma_args(value, "ressup", args);
    else if (key == "SUPLIB")
    {
        // SUPLIB=name:[-]SV[:apr] (the colon form; RESSUP=name/SV is the slash form)
        string name = value, sw, apr;
        string upperv = value;
        for (char& c : upperv) c = (char)toupper((unsigned char)c);
        size_t colon = upperv.rfind(":SV");
        if (colon == string::npos)
            colon = upperv.rfind(":-SV");
        if (colon != string::npos)
        {
            name = value.substr(0, colon);
            string rest = value.substr(colon + 1);
            size_t second = rest.find(':');
            string svpart = rest.substr(0, second);
            if (second != string::npos)
                apr = rest.substr(second);
            for (char& c : svpart) c = (char)toupper((unsigned char)c);
            if (svpart == "-SV")
                sw = "/-SV";
            else if (svpart != "SV")
            {
                err = "SUPLIB=" + value;
                g_cmderror = TKBE_OPTION_SYNTAX;
                return false;
            }
        }
        if (name.find_first_of(":[/") == string::npos)
            name = "LB:[1,1]" + name;   // a system-owned library is in the system library directory
        args.push_back(string("--suplib=") + name + sw + apr);
    }
    else if (key == "ABORT")       one("abort");
    else if (key == "ACTFIL")      one("actfil");
    else if (key == "FMTBUF")      one("fmtbuf");
    else if (key == "MAXBUF")      one("maxbuf");
    else if (key == "ROPAR")       one("ropar");
    else if (key == "EXTSCT")      comma_args(value, "extsct", args);
    else if (key == "GBLREF")      comma_args(value, "gblref", args);
    else if (key == "GBLPAT")      comma_args(value, "gblpat", args);
    else if (key == "ABSPAT")      comma_args(value, "abspat", args);
    else if (key == "LIBR" || key == "COMMON")   // name:access[:apr], system-owned (LB:[1,1])
    {
        for (const string& set : split_top(value, ','))
        {
            vector<string> p = split_top(set, ':');
            string spec = p[0] + (p.size() > 1 ? "/" + p[1] : string());
            if (p.size() > 2)
                spec += ":" + p[2];
            args.push_back((key == "COMMON" ? "--common=" : "--libr=") + spec);
        }
    }
    else if (key == "RESLIB" || key == "RESCOM")   // file/access[:apr]
        comma_args(value, key == "RESCOM" ? "rescom" : "reslib", args);
    else
        tkb_error(TKBE_INVALID_KEYWORD, TKB_FATAL, text.c_str());   // E$R29
    return true;
}

// The lines of the command file, one list for each task it builds: "//" ends the options of a task, and the next line starts another
static bool read_task_chunks(const char* path, vector<vector<string>>& chunks, string& err)
{
    FILE* f = filespec_fopen(path);
    if (f == nullptr)
    {
        err = path;
        g_cmderror = TKBE_INDIRECT_OPEN;
        return false;
    }
    string text;
    char buf[4096];
    size_t n;
    while ((n = fread(buf, 1, sizeof(buf), f)) > 0)
        text.append(buf, n);
    fclose(f);

    vector<string> lines;
    {
        string cur;
        for (char c : text)
        {
            if (c == '\n')
            {
                lines.push_back(cur);
                cur.clear();
            }
            else if (c != '\r')
                cur += c;
        }
        if (!cur.empty())
            lines.push_back(cur);
    }

    chunks.clear();
    vector<string> cur;
    bool any = false;
    for (const string& l : lines)
    {
        string t = trim(l);
        cur.push_back(l);
        if (t == "//")
        {
            if (any)
                chunks.push_back(cur);
            cur.clear();
            any = false;
        }
        else if (!t.empty() && t[0] != ';')
            any = true;
    }
    if (any)
        chunks.push_back(cur);
    return true;
}

int tkb_command_file_tasks(const char* path)
{
    vector<vector<string>> chunks;
    string err;
    return read_task_chunks(path, chunks, err) ? (int)chunks.size() : 0;
}

bool tkb_command_file_args(const char* path, vector<string>& args, string& err, int task)
{
    vector<vector<string>> chunks;
    if (!read_task_chunks(path, chunks, err))
        return false;
    if (task < 0 || (size_t)task >= chunks.size())
    {
        err = path;
        g_cmderror = TKBE_COMMAND_SYNTAX;
        return false;
    }
    const vector<string>& lines = chunks[(size_t)task];

    args.clear();
    args.push_back("--target=rsx11m");
    enum { TASKLINE, INPUTS, OPTIONS } state = TASKLINE;
    string pending;       // the task line, and any lines continued with a trailing comma
    string odl;
    bool taskdone = false;
    for (size_t i = 0; i < lines.size() && !taskdone; i++)
    {
        string line = trim(lines[i]);
        if (line.empty())
            continue;
        if (line[0] == ';')
            continue;
        if (line == "//")
            break;
        if (state != OPTIONS && line == "/")
        {
            state = OPTIONS;
            continue;
        }
        if (state == OPTIONS && line == "/")
            break;                                       // the next task: not built here
        if (state == OPTIONS)
        {
            size_t semi = line.find(';');
            if (semi != string::npos)
                line = trim(line.substr(0, semi));
            for (const string& o : split_top(line, '!'))
                if (!option(trim(o), args, err))
                    return false;
            continue;
        }

        // the task command line, and the input lines: file specifications (no comments)
        string list = line;
        while (!list.empty() && list.back() == ',' && i + 1 < lines.size())
            list += trim(lines[++i]);
        if (state == TASKLINE)
        {
            vector<string> parts = split_top(list, '=');
            if (parts.size() != 2)
            {
                err = list;
                g_cmderror = TKBE_COMMAND_SYNTAX;
                return false;
            }
            vector<string> outs = split_top(parts[0], ',');
            const char* defext[3] = { ".TSK", ".MAP", ".STB" };
            for (size_t k = 0; k < outs.size() && k < 3; k++)
            {
                string name;
                vector<string> sws;
                split_switches(outs[k], name, sws);
                if (name.empty())
                    continue;
                if (k == 0)
                    args.push_back("--output=" + output_name(name, defext[k]));
                else if (k == 1)
                    args.push_back("--map");
                else
                {
                    args.push_back("--symbol-table");
                    args.push_back("--stb=" + output_name(name, defext[k]));
                }
                for (const string& sw : sws)
                    if (k == 1 ? !map_switch(sw, args, err) : (k == 0 ? !task_switch(sw, args, err) : false))
                        return false;
            }
            if (outs.size() > 3)
            {
                err = list;
                g_cmderror = TKBE_TOO_MANY_PARAMETERS;
                return false;
            }
            list = parts[1];
            state = INPUTS;
        }
        for (const string& in : split_top(list, ','))
        {
            string name;
            vector<string> sws;
            split_switches(in, name, sws);
            if (name.empty())
                continue;
            bool mp = false;
            for (const string& sw : sws)
                if (sw == "MP")
                    mp = true;
            if (mp)
            {
                odl = name;
                args.push_back("--odl=" + name);
            }
            else
                args.push_back(trim(in));
        }
        if (!odl.empty())
            state = OPTIONS;                              // an overlaid task: the options follow directly (manual 4.4)
    }

    // The supervisor-mode libraries are searched before the libraries given as input, as TKB does with the options it has read by
    // then: their entry points are not pulled into the task from the system library
    // (command order is kept: it is the order of the library descriptors in the label; tsk_assign_library_aprs places them)
    vector<string> suplibs, rest;
    for (const string& a : args)
        (a.compare(0, 9, "--ressup=") == 0 || a.compare(0, 9, "--suplib=") == 0 || a.compare(0, 7, "--libr=") == 0 || a.compare(0, 9, "--reslib=") == 0 ||
         a.compare(0, 9, "--common=") == 0 || a.compare(0, 9, "--rescom=") == 0 ? suplibs : rest).push_back(a);
    if (!suplibs.empty())
    {
        size_t at = rest.size();
        for (size_t k = 0; k < rest.size(); k++)
        {
            if (rest[k].compare(0, 2, "--") == 0)
                continue;
            string u = rest[k];
            for (char& c : u) c = (char)toupper((unsigned char)c);
            if (u.find("/LB") != string::npos)
            {
                at = k;
                break;
            }
        }
        rest.insert(rest.begin() + at, suplibs.begin(), suplibs.end());
        args = rest;
    }
    return true;
}
