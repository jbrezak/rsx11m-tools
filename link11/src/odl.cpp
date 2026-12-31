// odl.cpp : reading an overlay description (TKB manual, chapter 4.4)
//
//   .ROOT tree          the tree: X-(Y,Z-(Z1,Z2)); - concatenates, , inside parentheses overlays, * is autoload, ! memory resident
//   label: .FCTR tree   a named piece of a tree, replaced where the label is used
//   .NAME name[,attr]   names a segment (GBL, NODSK, NOGBL, DSK)
//   .PSECT name,attr    places a global program section
//   @file               more ODL text (two levels)
//   .END
#include "odl.h"

#include <cctype>
#include <cstring>
#include <cstdio>
#include <map>
#include <set>

#include "filespec.h"
#include "tkberror.h"

using std::string;
using std::vector;

namespace
{

const int MaxParentheses = 16;   // E$R45
const int MaxNesting = 16;       // E$R44: .FCTR in .FCTR; two levels of @file

struct Token
{
    char   op = 0;       // - , ( ) * ! or 0 for a name
    string text;
};

// the element of a concatenation: a name, or a group of alternatives
struct Seq;
struct Element
{
    bool         group = false;
    string       text;                 // the name
    bool         autoload = false;     // * before it
    bool         resident = false;     // ! before it
    vector<Seq>  alts;                 // the alternatives of a group
};
struct Seq
{
    vector<Element> elements;
};

string upper(string s)
{
    for (char& c : s)
        c = (char)toupper((unsigned char)c);
    return s;
}

string trim(const string& s)
{
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == string::npos)
        return string();
    return s.substr(a, s.find_last_not_of(" \t\r\n") - a + 1);
}

class Reader
{
public:
    Reader(OdlTree& tree, OdlError& err) : tree_(tree), err_(err) {}
    bool run(const string& text);

private:
    OdlTree&  tree_;
    OdlError& err_;
    string    rootargs_;
    string    rootline_;
    bool      haveroot_ = false;
    bool      ended_ = false;
    std::map<string, string> fctrs_;          // label -> the text
    std::map<string, string> fctrlines_;
    struct Name { bool gbl = false, nodsk = false; };
    std::map<string, Name> names_;
    struct Psect { string attributes; };
    std::map<string, Psect> psects_;

    bool fail(int code, const string& line) { err_.code = code; err_.line = line; return false; }
    bool directives(const string& text, int depth);
    bool directive(const string& line, int depth);
    bool tokens(const string& text, const string& line, vector<Token>& out);
    bool parse_seq(const vector<Token>& tk, size_t& at, int level, int fdepth, Seq& seq, const string& line);
    bool parse_tree(const string& text, const string& line, int fdepth, Seq& seq);
    bool factor_has_commas(const string& text, const string& line);
    bool inline_comma_factors(vector<Token>& tk, const string& line);
    bool build(const Seq& seq, int parent, int tree, bool autoload, bool resident, const string& line, int& index, bool inherit = false);
    bool is_name_token(const Token& t) const { return t.op == 0; }
};

bool Reader::tokens(const string& text, const string& line, vector<Token>& out)
{
    size_t i = 0;
    while (i < text.size())
    {
        const char c = text[i];
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n')
        {
            i++;
            continue;
        }
        if (strchr("-,()*!", c) != nullptr)
        {
            Token t;
            t.op = c;
            out.push_back(t);
            i++;
            continue;
        }
        if (strchr("+<>=&|%^~#{}'\"\\?", c) != nullptr)
            return fail(43, line);   // E$R43: an operator that is not part of the language
        Token t;
        while (i < text.size() && strchr("-,()*! \t\r\n", text[i]) == nullptr)
        {
            if (text[i] == '[')   // a UIC: [1,1]
            {
                size_t close = text.find(']', i);
                if (close == string::npos)
                    return fail(37, line);
                t.text += text.substr(i, close - i + 1);
                i = close + 1;
                continue;
            }
            if (strchr("+<>=&|%^~#{}'\"\\?", text[i]) != nullptr)
                return fail(43, line);
            t.text += text[i++];
        }
        out.push_back(t);
    }
    return true;
}

// seq := element ('-' element)*; element := name | marks '(' alt (',' alt)* ')'; a mark before a name belongs to the segment it starts
bool Reader::parse_seq(const vector<Token>& tk, size_t& at, int level, int fdepth, Seq& seq, const string& line)
{
    bool expect = true;   // an element is next
    while (at < tk.size())
    {
        const Token& t = tk[at];
        if (t.op == ')' || t.op == ',')
            break;
        if (!expect)
        {
            if (t.op != '-')
                return fail(37, line);
            at++;
            expect = true;
            continue;
        }
        Element e;
        while (at < tk.size() && (tk[at].op == '*' || tk[at].op == '!'))
        {
            (tk[at].op == '*' ? e.autoload : e.resident) = true;
            at++;
        }
        if (at >= tk.size())
            return fail(37, line);
        if (tk[at].op == '(')
        {
            if (level + 1 > MaxParentheses)
                return fail(45, line);
            at++;
            e.group = true;
            for (;;)
            {
                Seq alt;
                if (!parse_seq(tk, at, level + 1, fdepth, alt, line))
                    return false;
                if (alt.elements.empty())
                    return fail(37, line);
                e.alts.push_back(alt);
                if (at < tk.size() && tk[at].op == ',')
                {
                    at++;
                    continue;
                }
                break;
            }
            if (at >= tk.size() || tk[at].op != ')')
                return fail(46, line);
            at++;
            seq.elements.push_back(e);
        }
        else if (tk[at].op == 0)
        {
            const string name = upper(tk[at].text);
            at++;
            auto f = fctrs_.find(name);
            if (f != fctrs_.end() && tk[at - 1].text.find_first_of(":[]/.") == string::npos)
            {
                if (fdepth + 1 > MaxNesting)
                    return fail(44, line);
                Seq inner;
                if (!parse_tree(f->second, fctrlines_[name], fdepth + 1, inner))
                    return false;
                if (!inner.elements.empty())
                {
                    inner.elements.front().autoload |= e.autoload;
                    inner.elements.front().resident |= e.resident;
                }
                seq.elements.insert(seq.elements.end(), inner.elements.begin(), inner.elements.end());
            }
            else
            {
                e.text = tk[at - 1].text;
                seq.elements.push_back(e);
            }
        }
        else
            return fail(37, line);
        expect = false;
    }
    if (expect && !seq.elements.empty())
        return fail(37, line);   // a hyphen with nothing after it
    return true;
}

// whether the text of a factor has a comma outside parentheses
bool Reader::factor_has_commas(const string& text, const string& line)
{
    vector<Token> tk;
    if (!tokens(text, line, tk))
        return false;
    int depth = 0;
    for (const Token& t : tk)
    {
        if (t.op == '(') depth++;
        else if (t.op == ')') depth--;
        else if (t.op == ',' && depth == 0) return true;
    }
    return false;
}

// A factor whose text has a comma outside parentheses is a text substitution: its name is replaced by the text wherever it stands, so
// the comma separates alternatives of the group (or the trees of .ROOT) that holds the name (iflnrn.odl FILSUB, brubld.bld ZEROS)
bool Reader::inline_comma_factors(vector<Token>& tk, const string& line)
{
    int budget = 200;
    for (size_t i = 0; i < tk.size();)
    {
        if (tk[i].op == 0 && tk[i].text.find_first_of(":[]/.") == string::npos)
        {
            auto f = fctrs_.find(upper(tk[i].text));
            if (f != fctrs_.end() && factor_has_commas(f->second, line))
            {
                if (--budget < 0)
                    return fail(44, line);
                vector<Token> body;
                if (!tokens(f->second, fctrlines_[f->first], body))
                    return false;
                tk.erase(tk.begin() + (long)i);
                tk.insert(tk.begin() + (long)i, body.begin(), body.end());
                continue;   // the text may name such factors itself
            }
        }
        i++;
    }
    return true;
}

bool Reader::parse_tree(const string& text, const string& line, int fdepth, Seq& seq)
{
    vector<Token> tk;
    if (!tokens(text, line, tk))
        return false;
    if (!inline_comma_factors(tk, line))
        return false;
    size_t at = 0;
    if (!parse_seq(tk, at, 0, fdepth, seq, line))
        return false;
    if (at < tk.size())
        return fail(tk[at].op == ')' ? 46 : 37, line);
    return true;
}

// the segment: the names before the first group, and the segments of the group after them
bool Reader::build(const Seq& seq, int parent, int tree, bool autoload, bool resident, const string& line, int& index, bool inherit)
{
    index = (int)tree_.segments.size();
    tree_.segments.push_back(OdlSegment());
    tree_.segments[(size_t)index].parent = parent;
    tree_.segments[(size_t)index].tree = tree;
    tree_.segments[(size_t)index].autoload = autoload;
    tree_.segments[(size_t)index].resident = resident;
    if (parent >= 0)
        tree_.segments[(size_t)parent].children.push_back(index);
    bool seen_group = false;
    for (const Element& e : seq.elements)
    {
        if (seen_group)
            return fail(37, line);   // nothing follows a group
        if (e.group)
        {
            seen_group = true;
            for (const Seq& alt : e.alts)
            {
                int child;
                // an autoload indicator on a group marks every element inside it, nested groups included (TKB manual 5.1.1)
                const bool star = inherit || e.autoload || (!alt.elements.empty() && alt.elements.front().autoload);
                const bool excl = e.resident || (!alt.elements.empty() && alt.elements.front().resident);
                if (!build(alt, index, tree, star, excl, line, child, inherit || e.autoload))
                    return false;
            }
            continue;
        }
        const string key = upper(e.text);
        OdlSegment& seg = tree_.segments[(size_t)index];
        auto nm = names_.find(key);
        auto ps = psects_.find(key);
        if (nm != names_.end())
        {
            seg.name = key;
            seg.gbl = nm->second.gbl;
            seg.nodsk = nm->second.nodsk;
        }
        else if (ps != psects_.end())
        {
            OdlOperand op;
            op.kind = OdlOperand::PSECT;
            op.text = key;
            op.attributes = ps->second.attributes;
            seg.operands.push_back(op);
        }
        else
        {
            OdlOperand op;
            op.text = e.text;
            seg.operands.push_back(op);
        }
    }
    return true;
}

bool Reader::directive(const string& raw, int depth)
{
    string line = trim(raw);
    if (line.empty())
        return true;
    if (line[0] == '@')   // more text from a file
    {
        if (depth >= 2)
            return fail(44, raw);
        string name = trim(line.substr(1));
        FileSpec fs;
        filespec_resolve(name, ".ODL", fs);
        string path = fs.path;
        if (path.find('.') == string::npos)
            path += ".ODL";
        FILE* f = filespec_fopen(path);
        if (f == nullptr)
            return fail(11, fs.path);   // E$R11: the file of an @ line cannot be opened
        string text;
        char buf[4096];
        size_t n;
        while ((n = fread(buf, 1, sizeof(buf), f)) > 0)
            text.append(buf, n);
        fclose(f);
        return directives(text, depth + 1);
    }
    // label: .DIRECTIVE arguments
    string label;
    size_t colon = line.find(':');
    size_t dot = line.find('.');
    if (colon != string::npos && (dot == string::npos || colon < dot) && line.find_first_of(" \t") > colon)
    {
        string rest = trim(line.substr(colon + 1));
        if (!rest.empty() && rest[0] == '.')
        {
            label = upper(trim(line.substr(0, colon)));
            line = rest;
        }
    }
    if (line[0] != '.')
        return fail(36, raw);
    size_t sp = line.find_first_of(" \t");
    const string dir = upper(line.substr(0, sp));
    const string args = sp == string::npos ? string() : trim(line.substr(sp));
    if (dir == ".END")
    {
        ended_ = true;
        return true;
    }
    if (dir != ".ROOT" && dir != ".FCTR" && dir != ".NAME" && dir != ".PSECT")
        return fail(36, raw);
    if (args.empty())
        return fail(35, raw);
    if (dir == ".ROOT")
    {
        if (haveroot_)
            return fail(38, raw);
        haveroot_ = true;
        rootargs_ = args;
        rootline_ = raw;
        return true;
    }
    if (dir == ".FCTR")
    {
        if (label.empty())
            return fail(37, raw);
        if (fctrs_.count(label) != 0 || names_.count(label) != 0 || psects_.count(label) != 0)
            return fail(39, raw);
        fctrs_[label] = args;
        fctrlines_[label] = raw;
        return true;
    }
    // .NAME and .PSECT: name,attribute...
    vector<string> parts;
    {
        string cur;
        for (char c : args)
        {
            if (c == ',')
            {
                parts.push_back(trim(cur));
                cur.clear();
            }
            else
                cur += c;
        }
        parts.push_back(trim(cur));
    }
    const string name = upper(parts[0]);
    if (name.empty())
        return fail(dir == ".PSECT" ? 41 : 35, raw);
    if (fctrs_.count(name) != 0 || names_.count(name) != 0 || psects_.count(name) != 0)
        return fail(39, raw);
    if (dir == ".NAME")
    {
        Name n;
        for (size_t k = 1; k < parts.size(); k++)
        {
            const string a = upper(parts[k]);
            if (a == "GBL") n.gbl = true;
            else if (a == "NOGBL") n.gbl = false;
            else if (a == "NODSK") n.nodsk = true;
            else if (a == "DSK") n.nodsk = false;
            else return fail(42, raw);
        }
        names_[name] = n;
        return true;
    }
    static const std::set<string> ok = { "RO", "RW", "I", "D", "GBL", "LCL", "REL", "ABS", "CON", "OVR", "SAV" };
    Psect p;
    for (size_t k = 1; k < parts.size(); k++)
    {
        const string a = upper(parts[k]);
        if (ok.count(a) == 0)
            return fail(42, raw);
        p.attributes += (p.attributes.empty() ? "" : ",") + a;
    }
    psects_[name] = p;
    return true;
}

bool Reader::directives(const string& text, int depth)
{
    size_t pos = 0;
    while (pos <= text.size() && !ended_)
    {
        size_t eol = text.find('\n', pos);
        string line = text.substr(pos, eol == string::npos ? string::npos : eol - pos);
        pos = eol == string::npos ? text.size() + 1 : eol + 1;
        const size_t semi = line.find(';');
        if (semi != string::npos)
            line.erase(semi);
        // a line that ends in a hyphen after a comma or an opening parenthesis goes on in the next one (rmdbld.odl: "...RMMPS, -" then
        // "NTMPS,POMPS)"); any other trailing hyphen is the sequence operator with nothing after it (E37)
        for (;;)
        {
            size_t end = line.find_last_not_of(" \t\r");
            if (end == string::npos || line[end] != '-' || pos > text.size())
                break;
            const size_t before = line.find_last_not_of(" \t", end == 0 ? 0 : end - 1);
            if (end == 0 || before == string::npos || (line[before] != ',' && line[before] != '('))
                break;
            line.erase(end);
            size_t eol2 = text.find('\n', pos);
            string more = text.substr(pos, eol2 == string::npos ? string::npos : eol2 - pos);
            pos = eol2 == string::npos ? text.size() + 1 : eol2 + 1;
            const size_t semi2 = more.find(';');
            if (semi2 != string::npos)
                more.erase(semi2);
            line += " " + more;
        }
        if (!directive(line, depth))
            return false;
    }
    return true;
}

bool Reader::run(const string& text)
{
    if (!directives(text, 0))
        return false;
    tree_.ended = ended_;
    if (!haveroot_)
        return fail(40, string());
    // the trees: .ROOT may name several, separated by commas outside parentheses (the main tree and the co-trees)
    vector<Token> tk;
    if (!tokens(rootargs_, rootline_, tk))
        return false;
    if (!inline_comma_factors(tk, rootline_))
        return false;
    size_t at = 0;
    int treeno = 0;
    for (;;)
    {
        Seq seq;
        if (!parse_seq(tk, at, 0, 0, seq, rootline_))
            return false;
        if (seq.elements.empty())
            return fail(37, rootline_);
        int idx;
        if (!build(seq, -1, treeno, false, false, rootline_, idx))
            return false;
        tree_.roots.push_back(idx);
        treeno++;
        if (at < tk.size() && tk[at].op == ',')
        {
            at++;
            continue;
        }
        break;
    }
    if (at < tk.size())
        return fail(tk[at].op == ')' ? 46 : 37, rootline_);
    return true;
}

}   // namespace

bool odl_parse(const std::string& text, OdlTree& tree, OdlError& err)
{
    tree = OdlTree();
    err = OdlError();
    Reader reader(tree, err);
    return reader.run(text);
}

bool odl_read(const std::string& path, OdlTree& tree)
{
    FileSpec fs;
    filespec_resolve(path, ".ODL", fs);
    string name = fs.path;
    FILE* f = filespec_fopen(name);
    if (f == nullptr && name.find('.') == string::npos)
        f = filespec_fopen(name + ".ODL");
    if (f == nullptr)
        tkb_error(TKBE_LOOKUP_FAILURE, TKB_FATAL, path.c_str());
    string text;
    char buf[4096];
    size_t n;
    while ((n = fread(buf, 1, sizeof(buf), f)) > 0)
        text.append(buf, n);
    fclose(f);
    OdlError err;
    if (!odl_parse(text, tree, err))
    {
        if (err.code == 40)
            tkb_error(TKBE_NO_ROOT, TKB_FATAL);
        tkb_error((TkbError)err.code, TKB_FATAL, err.line.c_str());
    }
    if (!tree.ended)
        tkb_error(TKBE_EOF_BEFORE_END, TKB_FATAL, path.c_str());   // E$R94
    return true;
}
