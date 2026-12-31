// filespec.cpp : see filespec.h

#include "filespec.h"

#include <cctype>
#include <cstdlib>
#include <cstdio>
#include <sys/stat.h>
#include <dirent.h>
#include <vector>

static bool file_exists(const std::string& p)
{
    struct stat st;
    return stat(p.c_str(), &st) == 0 && S_ISREG(st.st_mode);
}

static std::string upper(std::string s) { for (char& c : s) c = (char)toupper((unsigned char)c); return s; }
static std::string lower(std::string s) { for (char& c : s) c = (char)tolower((unsigned char)c); return s; }

bool filespec_is_rsx(const std::string& arg)
{
    if (arg.empty())
        return false;
    if (arg[0] == '[')
        return true;
    // a file switch in upper case (TESTLIB.OLB/LB, X.STB/SS) makes it an RSX specification, with or without a device
    size_t sw = arg.find('/');
    if (sw != std::string::npos && sw > 0 && arg.find('/', sw + 1) == std::string::npos &&
        (arg.compare(sw, 3, "/LB") == 0 || arg.compare(sw, 3, "/SS") == 0))
        return true;
    size_t colon = arg.find(':');
    if (colon == std::string::npos || colon < 2)  // one letter is a drive, not a device
        return false;
    for (size_t i = 0; i < colon; i++)
        if (!(isalnum((unsigned char)arg[i]) || arg[i] == '$' || arg[i] == '_'))
            return false;
    return true;
}

// [g,m] -> "gggmmm"; any other directory name is returned in upper case without the brackets
static std::string uic_key(const std::string& dir)
{
    std::string inner = dir.substr(1, dir.size() - 2);
    size_t comma = inner.find(',');
    if (comma == std::string::npos)
        return std::string();
    std::string g = inner.substr(0, comma), m = inner.substr(comma + 1);
    if (g.empty() || m.empty() || g.size() > 3 || m.size() > 3)
        return std::string();
    for (char c : g + m)
        if (!isdigit((unsigned char)c))
            return std::string();
    return std::string(3 - g.size(), '0') + g + std::string(3 - m.size(), '0') + m;
}

bool filespec_resolve(const std::string& arg, const char* defext, FileSpec& out)
{
    out = FileSpec();
    out.path = arg;
    if (!filespec_is_rsx(arg))
        return true;
    out.rsx = true;

    std::string rest = arg;
    size_t slash = rest.find('/');
    if (slash != std::string::npos)
    {
        std::string sw = rest.substr(slash);
        rest = rest.substr(0, slash);
        size_t pos = 0;
        while (pos < sw.size())
        {
            size_t next = sw.find('/', pos + 1);
            std::string one = sw.substr(pos, next == std::string::npos ? std::string::npos : next - pos);
            std::string u = upper(one);
            if (u == "/LB" || u.compare(0, 4, "/LB:") == 0)
            {
                out.library = true;
                for (size_t p = u.find(':'); p != std::string::npos; )     // /LB:mod1:mod2
                {
                    size_t q = u.find(':', p + 1);
                    std::string m = u.substr(p + 1, q == std::string::npos ? std::string::npos : q - p - 1);
                    if (!m.empty())
                        out.modules.push_back(m.substr(0, 6));  // TKB takes the six RAD50 characters (EABUILD selects EABUIL).
                    p = q;
                }
            }
            else if (u == "/SS")
                out.selective = true;
            else
                out.switches += one;
            if (next == std::string::npos)
                break;
            pos = next;
        }
    }

    std::string device, dir, name = rest;
    size_t colon = name.find(':');
    if (colon != std::string::npos)
    {
        device = upper(name.substr(0, colon));
        name = name.substr(colon + 1);
    }
    if (!name.empty() && name[0] == '[')
    {
        size_t close = name.find(']');
        if (close != std::string::npos)
        {
            dir = name.substr(0, close + 1);
            name = name.substr(close + 1);
        }
    }
    size_t semi = name.find(';');
    if (semi != std::string::npos)
        name = name.substr(0, semi);
    std::string ext;
    size_t dot = name.rfind('.');
    if (dot != std::string::npos)
    {
        ext = name.substr(dot);
        name = name.substr(0, dot);
    }
    if (ext.empty())
        ext = out.library ? ".OLB" : out.selective ? ".STB" : defext;

    std::vector<std::string> dirs;
    if (!device.empty())
    {
        const char* env = getenv(device.c_str());
        if (env == nullptr)
            env = getenv(lower(device).c_str());
        if (env != nullptr && *env != 0)
        {
            std::string e = env;
            for (size_t pos = 0; pos <= e.size(); )
            {
                size_t end = e.find(':', pos);  // a list, like PATH
                if (end == std::string::npos)
                    end = e.size();
                std::string d = e.substr(pos, end - pos);
                if (!d.empty())
                {
                    std::string key = dir.empty() ? std::string() : uic_key(dir);
                    dirs.push_back(d);
                    if (!key.empty())
                        dirs.push_back(d + "/" + key);
                    else if (!dir.empty())
                        dirs.push_back(d + "/" + upper(dir.substr(1, dir.size() - 2)));
                }
                pos = end + 1;
            }
        }
    }
    if (!dir.empty())
    {
        std::string key = uic_key(dir);
        dirs.push_back(key.empty() ? upper(dir.substr(1, dir.size() - 2)) : key);
        if (key.empty())
            dirs.push_back(lower(dir.substr(1, dir.size() - 2)));
    }
    dirs.push_back(std::string());  // the current directory

    for (const std::string& d : dirs)
        for (const std::string& n : { name, lower(name), upper(name) })
            for (const std::string& x : { ext, lower(ext), upper(ext) })
            {
                std::string cand = (d.empty() ? std::string() : d + "/") + n + x;
                if (file_exists(cand))
                {
                    out.path = cand;
                    return true;
                }
            }
    out.path = name + ext;
    return false;
}

FILE* filespec_fopen(const std::string& path)
{
    FILE* f = fopen(path.c_str(), "rb");
    if (f != nullptr || path.empty())
        return f;
    size_t slash = path.find_last_of("/\\");
    std::string dir = slash == std::string::npos ? std::string(".") : path.substr(0, slash == 0 ? 1 : slash);
    std::string leaf = slash == std::string::npos ? path : path.substr(slash + 1);
    DIR* d = opendir(dir.c_str());
    if (d == nullptr)
        return nullptr;
    auto same = [](const std::string& a, const std::string& b)
    {
        if (a.size() != b.size())
            return false;
        for (size_t i = 0; i < a.size(); i++)
            if (tolower((unsigned char)a[i]) != tolower((unsigned char)b[i]))
                return false;
        return true;
    };
    std::string found;
    while (dirent* e = readdir(d))
        if (same(e->d_name, leaf)) { found = e->d_name; break; }
    closedir(d);
    if (found.empty())
        return nullptr;
    return fopen((slash == std::string::npos ? found : path.substr(0, slash + 1) + found).c_str(), "rb");
}
