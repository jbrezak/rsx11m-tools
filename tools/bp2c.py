#!/usr/bin/env python3
"""bp2c: BASIC-PLUS-2 to MACRO-11 on the host.

Emits the same threaded code as DEC's `BP2 NAME/MACRO` (each statement is a run of
`OPNAME$ ,operand` words, resolved against BP2OTS.OLB), so the output assembles with
macro11 and links with link11.  The compiler is checked against DEC's own output
(`tests/bp2/gold`), so every construct it supports is one it can prove.

    bp2c.py [-I DIR]... [-o OUT.mac] SOURCE.b2s
"""
import argparse
import os
import re
import sys

# ---------------------------------------------------------------- lexer

KEYWORDS_NOEXPR = set()


class BP2Error(Exception):
    pass


class Tok:
    __slots__ = ("kind", "val", "line")

    def __init__(self, kind, val, line):
        self.kind, self.val, self.line = kind, val, line

    def __repr__(self):
        return "%s:%r" % (self.kind, self.val)


def join_lines(text):
    """logical lines: [(lineno, text)], with & continuations joined and comments removed"""
    out = []
    cur, start = "", 0
    for n, raw in enumerate(text.replace("\r", "").split("\n"), 1):
        line = strip_comment(raw).rstrip()
        cont = line.endswith("&")
        if cont:
            line = line[:-1]
        if not cur:
            start = n
        cur += line if not cur else " " + line.strip()
        if cont:
            continue
        if cur.strip():
            out.append((start, cur))
        cur = ""
    if cur.strip():
        out.append((start, cur))
    return out


def strip_comment(line):
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "!":
            return line[:i]
    return line


TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*"|'(?:[^']|'')*')
  | (?P<num>\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+|\d+)
  | (?P<pct>%[A-Za-z]+)
  | (?P<id>[A-Za-z][A-Za-z0-9_.]*[$%&]?)
  | (?P<op><>|<=|>=|==|\*\*|[-+*/^=<>(),;:\\#])
""", re.X)


def tokenize(lineno, text):
    toks, pos = [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise BP2Error("line %d: bad character %r" % (lineno, text[pos]))
        pos = m.end()
        k = m.lastgroup
        if k == "ws":
            continue
        v = m.group(k)
        if k == "str":
            q = v[0]
            v = v[1:-1].replace(q + q, q)
        elif k == "id":
            v = v.upper()
        elif k == "pct":
            v = v.upper()
        toks.append(Tok(k, v, lineno))
    return toks


# ---------------------------------------------------------------- types / symbols

WORDLIKE = ("WORD", "INTEGER")


TYPEWORDS = ("INTEGER", "WORD", "REAL", "SINGLE", "LONG", "STRING")


def norm_type(t):
    t = t.upper()
    if t in ("INTEGER", "WORD"):
        return "I"
    if t in ("REAL", "SINGLE"):
        return "F"
    if t == "LONG":
        return "L"
    if t == "STRING":
        return "S"
    raise BP2Error("type %s is not supported" % t)


class Var:
    def __init__(self, name, ty, where, index=None, const=None, param=False):
        self.name, self.ty, self.where, self.index = name, ty, where, index
        self.const, self.param = const, param


class Const:
    def __init__(self, ty, val):
        self.ty, self.val = ty, val


# ---------------------------------------------------------------- parser (statements)

class Node:
    def __init__(self, kind, **kw):
        self.kind = kind
        self.__dict__.update(kw)

    def __repr__(self):
        return "Node(%s)" % ", ".join("%s=%r" % kv for kv in self.__dict__.items())


class Parser:
    def __init__(self, toks, line):
        self.t, self.i, self.line = toks, 0, line

    def err(self, msg):
        raise BP2Error("line %d: %s" % (self.line, msg))

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def at(self, val, k=0):
        t = self.peek(k)
        return t is not None and t.kind in ("id", "op") and t.val == val

    def take(self):
        t = self.t[self.i]
        self.i += 1
        return t

    def accept(self, val):
        if self.at(val):
            self.i += 1
            return True
        return False

    def expect(self, val):
        if not self.accept(val):
            self.err("expected %s" % val)

    def done(self):
        return self.i >= len(self.t)

    # expressions: OR < AND < NOT < relational < +- < */ < unary < ^
    def expr(self):
        return self.e_or()

    def e_or(self):
        a = self.e_and()
        while self.at("OR") or self.at("XOR"):
            op = self.take().val
            a = Node("bin", op=op, a=a, b=self.e_and())
        return a

    def e_and(self):
        a = self.e_not()
        while self.at("AND"):
            self.take()
            a = Node("bin", op="AND", a=a, b=self.e_not())
        return a

    def e_not(self):
        if self.accept("NOT"):
            return Node("not", a=self.e_not())
        return self.e_rel()

    def e_rel(self):
        a = self.e_add()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("=", "<>", "<", ">", "<=", ">=", "=="):
            op = self.take().val
            a = Node("rel", op=op, a=a, b=self.e_add())
        return a

    def e_add(self):
        a = self.e_mul()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("+", "-"):
            op = self.take().val
            a = Node("bin", op=op, a=a, b=self.e_mul())
        return a

    def e_mul(self):
        a = self.e_un()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("*", "/"):
            op = self.take().val
            a = Node("bin", op=op, a=a, b=self.e_un())
        return a

    def e_un(self):
        if self.at("-"):
            self.take()
            a = self.e_un()
            if a.kind == "num":
                return Node("num", val=-a.val, real=a.real)
            return Node("neg", a=a)
        if self.at("+"):
            self.take()
            return self.e_un()
        return self.e_pow()

    def e_pow(self):
        a = self.e_prim()
        while self.at("^") or self.at("**"):
            self.take()
            a = Node("bin", op="^", a=a, b=self.e_un())
        return a

    def e_prim(self):
        t = self.peek()
        if t is None:
            self.err("expression expected")
        if t.kind == "num":
            self.take()
            real = "." in t.val or "E" in t.val.upper()
            return Node("num", val=float(t.val) if real else int(t.val), real=real)
        if t.kind == "str":
            self.take()
            return Node("str", val=t.val)
        if t.kind == "op" and t.val == "(":
            self.take()
            e = self.expr()
            self.expect(")")
            return Node("paren", a=e)
        if t.kind == "id":
            self.take()
            args = []
            if self.at("("):
                self.take()
                if not self.at(")"):
                    args.append(self.expr())
                    while self.accept(","):
                        args.append(self.expr())
                self.expect(")")
                return Node("call", name=t.val, args=args)
            return Node("name", name=t.val)
        self.err("unexpected %r" % t.val)


class Source:
    """a source file as logical lines, with %INCLUDE expanded and %IF/%LET evaluated"""

    def __init__(self, path, incdirs, variant=0):
        self.lines = []
        self.incdirs = incdirs
        self.vars = {"VARIANT": variant}
        self.stack = []             # [active, taken, parent_active]
        self.pending_if = None
        self.carry = None
        self.load(path)

    def active(self):
        return all(f[0] for f in self.stack)

    def find(self, name, here):
        base = name.split("]")[-1].split(":")[-1]
        for d in [here] + self.incdirs:
            for cand in (name, base, base.lower(), base.upper()):
                p = os.path.join(d, cand)
                if os.path.isfile(p):
                    return p
        raise BP2Error("%%INCLUDE %s not found" % name)

    def evaluate(self, expr, n):
        e = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)", lambda m: str(self.vars.get(m.group(1).upper(), 0)), expr)
        e = e.replace("%", " ")
        e = re.sub(r"<>", "!=", e)
        e = re.sub(r"(?<![<>=!])=(?!=)", "==", e)
        e = re.sub(r"\bAND\b", " and ", e, flags=re.I)
        e = re.sub(r"\bOR\b", " or ", e, flags=re.I)
        e = re.sub(r"\bNOT\b", " not ", e, flags=re.I)
        if not re.match(r"^[\w\s()<>=!+\-*/]*$", e):
            raise BP2Error("line %d: cannot evaluate %%IF %s" % (n, expr))
        return bool(eval(e, {"__builtins__": {}}, {}))

    def directive(self, n, ln):
        """handle a % directive line; True when consumed"""
        m = re.match(r"^\s*(?:\d+\s+)?%(IF|THEN|ELSE|END\s+%?IF|LET)\b(.*)$", ln, re.I)
        if not m:
            return False
        d, rest = m.group(1).upper().split()[0], m.group(2)
        if d == "IF":
            cond = rest
            then = re.search(r"%THEN\b", cond, re.I)
            if then:
                cond = cond[:then.start()]
            val = self.evaluate(cond, n) if self.active() else False
            self.stack.append([val, val, self.active()])
        elif d == "THEN":
            pass
        elif d == "ELSE":
            f = self.stack[-1]
            f[0] = (not f[1]) and f[2]
        elif d == "END":
            self.stack.pop()
        elif d == "LET" and self.active():
            lm = re.match(r"\s*%([A-Za-z_]\w*)\s*=\s*(.*?)%?\s*$", rest)
            if not lm:
                raise BP2Error("line %d: bad %%LET" % n)
            self.vars[lm.group(1).upper()] = int(self.evaluate(lm.group(2), n)) if not re.match(
                r"^\s*-?\d+\s*$", lm.group(2)) else int(lm.group(2))
        return True

    def load(self, path):
        text = open(path, encoding="latin-1").read()
        here = os.path.dirname(os.path.abspath(path))
        for n, ln in join_lines(text):
            if self.directive(n, ln):
                continue
            if not self.active():
                continue
            m = re.match(r'^\s*(\d+\s+)?%INCLUDE\s+"([^"]+)"', ln, re.I)
            if m:
                if m.group(1) and self.carry is None:
                    self.carry = m.group(1).strip()
                self.load(self.find(m.group(2), here))
                continue
            if self.carry is not None:
                if not re.match(r"^\s*\d", ln):
                    ln = "%s %s" % (self.carry, ln.lstrip())
                self.carry = None
            self.lines.append((n, ln))


# ---------------------------------------------------------------- statements

class Unit:
    def __init__(self, kind, name, ret, params):
        self.kind, self.name, self.ret, self.params = kind, name, ret, params
        self.body = []
        self.first_line = None
        self.end_expr = None


class Stmts:
    """statement list of one unit; blocks are parsed recursively from the logical lines"""

    def __init__(self, lines):
        self.items = []     # (lineno, label or None, [Tok])
        for n, ln in lines:
            m = re.match(r"^\s*(\d+)\s+(.*)$", ln)
            label = None
            if m:
                label, ln = int(m.group(1)), m.group(2)
            elif re.match(r"^\s*\d+\s*$", ln):
                label, ln = int(ln.strip()), ""
            for part in split_stmts(ln):
                am = re.match(r"^\s*([A-Za-z][A-Za-z0-9_.$%]*)\s*:(?!:)\s*(.*)$", part)
                if am and am.group(1).upper() not in ("DEFAULT",):
                    self.items.append((n, label, [Tok("alabel", am.group(1).upper(), n)], part))
                    label, part = None, am.group(2)
                    if not part.strip():
                        continue
                self.items.append((n, label, tokenize(n, part), part))
                label = None
        self.i = 0

    def more(self):
        return self.i < len(self.items)

    def peek(self):
        return self.items[self.i]


def split_stmts(ln):
    """split on backslash outside strings"""
    parts, cur, q = [], "", None
    for c in ln:
        if q:
            cur += c
            if c == q:
                q = None
        elif c in "\"'":
            q = c
            cur += c
        elif c == "\\":
            parts.append(cur)
            cur = ""
        else:
            cur += c
    parts.append(cur)
    return [p for p in parts if p.strip()]


def parse_params(p, line):
    """(WORD, STRING BY DESC, ...) -> [(ty, mode)]"""
    out = []
    p.expect("(")
    while not p.at(")"):
        ty = p.take().val
        mode = None
        while not (p.at(",") or p.at(")")):
            w = p.take().val
            if w == "BY":
                mode = p.take().val
            elif w == "DIM" and p.at("("):
                p.take()
                depth = 1
                while depth:
                    t = p.take().val
                    depth += (t == "(") - (t == ")")
        out.append((norm_type(ty), mode))
        p.accept(",")
    p.expect(")")
    return out


def parse_unit_header(toks, line):
    p = Parser(toks, line)
    if p.accept("PROGRAM"):
        name = p.take().val if not p.done() else "MAIN"
        return Unit("PROGRAM", name, None, [])
    if p.accept("SUB"):
        name = p.take().val
        return Unit("SUB", name, None, parse_header_params(p, line))
    ty = None
    if not p.at("FUNCTION"):
        t0 = p.peek()
        if t0 is None or t0.val not in TYPEWORDS:
            return None
        ty = norm_type(p.take().val)
    if p.accept("FUNCTION"):
        if p.peek(1) is not None and p.peek(1).kind == "id" and p.peek().val in (
                "WORD", "INTEGER", "REAL", "STRING", "LONG", "SINGLE", "DOUBLE", "BYTE"):
            ty = norm_type(p.take().val)
        name = p.take().val
        return Unit("FUNCTION", name, ty or "F", parse_header_params(p, line))
    return None


def parse_header_params(p, line):
    out = []
    if not p.at("("):
        return out
    p.take()
    while not p.at(")"):
        ty = norm_type(p.take().val)
        name = p.take().val
        out.append((name, ty))
        # BY REF / BY VALUE / BY DESC are ignored for definitions
        while p.at("BY") or p.at("REF") or p.at("VALUE") or p.at("DESC"):
            p.take()
        p.accept(",")
    p.expect(")")
    return out


def parse_block(S, stops):
    """statements until one that starts with a keyword in `stops` (not consumed)"""
    out = []
    while S.more():
        n, label, toks, text = S.peek()
        if toks and toks[0].kind == "id" and toks[0].val in stops:
            break
        if toks and toks[0].kind == "id" and toks[0].val == "END" and len(toks) > 1 and ("END " + toks[1].val) in stops:
            break
        S.i += 1
        try:
            node = parse_stmt(S, n, label, toks)
        except BP2Error as e:
            if "[" not in str(e):
                raise BP2Error("%s  [%s]" % (e, text.strip()[:80]))
            raise
        except IndexError:
            raise BP2Error("line %d: statement ends too soon  [%s]" % (n, text.strip()[:80]))
        if label is not None and node is not None and node.kind == "alabel":
            out.append(node)
            out.append(Node("label", n=label, line=n))
            continue
        if label is not None:
            out.append(Node("label", n=label, line=n))
        if node is not None:
            out.append(node)
    return out


def parse_stmt(S, n, label, toks):
    if not toks:
        return None
    if toks[0].kind == "alabel":
        return Node("alabel", name=toks[0].val, line=n)
    p = Parser(toks, n)
    kw = toks[0].val if toks[0].kind == "id" else None
    node = None
    if kw == "IF" and is_block_if(toks):
        p.take()
        cond = p.expr()
        if not p.accept("THEN") and S.more() and S.peek()[2] and S.peek()[2][0].val == "THEN":
            S.i += 1
        then = parse_block(S, ("ELSE", "END IF"))
        els = []
        if S.more() and S.peek()[2][0].val == "ELSE":
            S.i += 1
            els = parse_block(S, ("END IF",))
        if not (S.more() and S.peek()[2][0].val == "END"):
            raise BP2Error("line %d: IF without END IF" % n)
        S.i += 1
        return Node("if", cond=cond, then=then, els=els, line=n)
    if kw == "FOR":
        p.take()
        var = p.take().val
        p.expect("=")
        a = p.expr()
        p.expect("TO")
        b = p.expr()
        step = None
        if p.accept("STEP"):
            step = p.expr()
        body = parse_block(S, ("NEXT",))
        if not S.more():
            raise BP2Error("line %d: FOR without NEXT" % n)
        S.i += 1
        return Node("for", var=var, a=a, b=b, step=step, body=body, line=n)
    if kw == "WHILE":
        p.take()
        cond = p.expr()
        body = parse_block(S, ("NEXT",))
        S.i += 1
        return Node("while", cond=cond, body=body, line=n)
    if kw == "SELECT":
        p.take()
        sel = p.expr()
        cases = []
        while S.more() and S.peek()[2] and S.peek()[2][0].val == "CASE":
            cn, _lb, ct, _tx = S.peek()
            S.i += 1
            cp = Parser(ct, cn)
            cp.take()
            vals = None
            if cp.at("ELSE"):
                cp.take()
            else:
                vals = [cp.expr()]
                while cp.accept(","):
                    vals.append(cp.expr())
            if not cp.done():
                cp.err("unexpected %r" % cp.peek().val)
            cases.append((vals, parse_block(S, ("CASE", "END SELECT"))))
        if not (S.more() and S.peek()[2][0].val == "END"):
            raise BP2Error("line %d: SELECT without END SELECT" % n)
        S.i += 1
        return Node("select", sel=sel, cases=cases, line=n)
    if kw == "DEF":
        p.take()
        ty = "F"
        if p.peek().kind == "id" and p.peek().val in TYPEWORDS:
            ty = norm_type(p.take().val)
        name = p.take().val
        params = []
        if p.accept("("):
            pty = None
            while not p.at(")"):
                t = p.peek()
                if t.kind == "id" and t.val in TYPEWORDS:
                    pty = norm_type(p.take().val)
                    continue
                if pty is None:
                    raise BP2Error("line %d: DEF parameter needs a type" % n)
                params.append((p.take().val, pty))
                p.accept(",")
            p.expect(")")
        if p.accept("="):
            body = [Node("assign", target=Node("name", name=name), e=p.expr(), line=n)]
        else:
            body = parse_block(S, ("END DEF",))
            if not S.more():
                raise BP2Error("line %d: DEF without END DEF" % n)
            etoks = S.peek()[2]
            S.i += 1
            if len(etoks) > 2:
                ep = Parser(etoks, n)
                ep.take()
                ep.take()
                body.append(Node("assign", target=Node("name", name=name), e=ep.expr(), line=n))
        return Node("def", name=name, ty=ty, params=params, body=body, line=n)
    node = parse_simple(p, n)
    if node is not None and not p.done():
        # statement modifier: stmt IF cond / UNLESS cond
        if p.at("IF") or p.at("UNLESS"):
            neg = p.take().val == "UNLESS"
            cond = p.expr()
            node = Node("if", cond=cond if not neg else Node("not", a=cond), then=[node], els=[], line=n, modifier=True)
        elif p.at("WHILE") or p.at("UNTIL"):
            neg = p.take().val == "UNTIL"
            cond = p.expr()
            node = Node("while", cond=cond if not neg else Node("not", a=cond), body=[node], line=n)
        elif p.at("FOR"):
            p.take()
            var = p.take().val
            p.expect("=")
            a = p.expr()
            p.expect("TO")
            b = p.expr()
            step = p.expr() if p.accept("STEP") else None
            node = Node("for", var=var, a=a, b=b, step=step, body=[node], line=n)
        if not p.done():
            p.err("unexpected %r" % p.peek().val)
    return node


def is_block_if(toks):
    """IF cond THEN <end of line>  (or THEN on a line by itself is a block too)"""
    depth = 0
    for i, t in enumerate(toks):
        if t.kind == "op" and t.val == "(":
            depth += 1
        elif t.kind == "op" and t.val == ")":
            depth -= 1
        elif depth == 0 and t.kind == "id" and t.val == "THEN":
            return i == len(toks) - 1
    return True


def parse_simple(p, n):
    t = p.peek()
    kw = t.val if t.kind == "id" else None
    if kw == "REM":
        return None
    if kw in ("COMMON", "MAP"):
        p.take()
        p.expect("(")
        block = p.take().val
        p.expect(")")
        ty = None
        items = []
        while not p.done():
            t2 = p.peek()
            if t2.kind == "id" and t2.val in ("WORD", "INTEGER", "LONG", "REAL", "SINGLE", "DOUBLE", "STRING", "BYTE"):
                ty = norm_type(p.take().val)
            if ty is None:
                raise BP2Error("line %d: %s needs a type" % (n, kw))
            nm = p.take().val
            ln = None
            if p.accept("="):
                lv = p.take().val
                ln = int(lv) if str(lv).isdigit() else lv
            if p.at("("):
                raise BP2Error("line %d: %s arrays are not supported yet" % (n, kw))
            items.append((nm, ln, ty))
            if not p.accept(","):
                break
        return Node("common", block=block, items=items, line=n)
    if kw == "CAUSE":
        p.take()
        p.expect("ERROR")
        return Node("cause", e=p.expr(), line=n)
    if kw == "RESUME":
        p.take()
        if p.done() or p.at("IF") or p.at("UNLESS"):
            return Node("resume", target=None, line=n)
        return Node("resume", target=p.take().val, line=n)
    if kw == "ON" and p.at("ERROR", 1):
        p.take()
        p.take()
        if p.accept("GO") and p.accept("BACK"):
            return Node("onerror", mode="back", target=None, line=n)
        if p.at("TO"):
            p.take()
        elif not p.accept("GOTO"):
            p.err("ON ERROR form not supported")
        t = p.take().val
        if True:
            return Node("onerror", mode="zero" if t == "0" else "goto", target=t, line=n)
        p.err("ON ERROR form not supported")
    if kw in ("DECLARE", "DIM", "EXTERNAL", "OPTION", "MAP", "ON", "WHEN"):
        if kw in ("DECLARE", "DIM"):
            p.take()
            return parse_declare(p, n)
        if kw == "EXTERNAL":
            p.take()
            return parse_external(p, n)
        if kw == "OPTION":
            p.take()
            return Node("option", toks=p.t[1:], line=n) if not skip_all(p) else None
        raise BP2Error("line %d: %s is not supported yet" % (n, kw))
    if kw == "GOSUB":
        p.take()
        return Node("gosub", n=p.take().val, line=n)
    if kw == "GOTO":
        p.take()
        return Node("goto", n=p.take().val, line=n)
    if kw == "RETURN":
        p.take()
        return Node("return", line=n)
    if kw == "OPEN":
        p.take()
        name = p.expr()
        mode = None
        if p.accept("FOR"):
            mode = p.take().val
        p.expect("AS")
        p.accept("FILE")
        p.accept("#")
        fileno = p.expr()
        cl = {}
        while p.accept(","):
            key = p.take().val
            if key in ("ACCESS", "ALLOW", "RECORDTYPE", "MAP"):
                cl[key] = p.take().val
            elif key == "ORGANIZATION":
                org = p.take().val
                sub = None
                if p.peek() is not None and p.peek().kind == "id" and p.peek().val in ("VARIABLE", "FIXED", "STREAM"):
                    sub = p.take().val
                cl[key] = (org, sub)
            elif key in ("RECORDSIZE", "FILESIZE", "EXTENDSIZE", "DEFAULTNAME"):
                cl[key] = p.expr()
            elif key == "USEROPEN":
                cl[key] = p.take().val
            else:
                raise BP2Error("line %d: OPEN clause %s is not supported" % (n, key))
        return Node("open", name=name, mode=mode, fileno=fileno, cl=cl, line=n)
    if kw in ("GET", "PUT"):
        p.take()
        p.accept("#")
        return Node("get" if kw == "GET" else "put", fileno=p.expr(), line=n)
    if kw == "MOVE" and p.at("TO", 1):
        p.take()
        p.take()
        p.accept("#")
        fileno = p.expr()
        p.expect(",")
        return Node("moveto", fileno=fileno, e=p.expr(), line=n)
    if kw == "KILL":
        p.take()
        return Node("kill", e=p.expr(), line=n)
    if kw == "ITERATE":
        p.take()
        return Node("iterate", name=p.take().val, line=n)
    if kw == "CHAIN":
        p.take()
        return Node("chain", e=p.expr(), line=n)
    if kw == "LSET":
        p.take()
        target = p.e_prim()
        p.expect("=")
        return Node("lset", target=target, e=p.expr(), line=n)
    if kw == "RESET":
        p.take()
        p.accept("#")
        return Node("reset", fileno=p.expr(), line=n)
    if kw == "DATA":
        p.take()
        txt = ""
        while not p.done():
            t = p.take()
            txt += '"%s"' % t.val if t.kind == "str" else str(t.val)
        return Node("data", text=txt, line=n)
    if kw == "READ":
        p.take()
        items = [p.e_prim()]
        while p.accept(","):
            items.append(p.e_prim())
        return Node("read", items=items, line=n)
    if kw == "RESTORE":
        p.take()
        return Node("restore", line=n)
    if kw == "RANDOMIZE":
        p.take()
        return Node("randomize", line=n)
    if kw == "MOVE" and p.at("FROM", 1):
        p.take()
        p.take()
        p.accept("#")
        fileno = p.expr()
        p.expect(",")
        target = p.e_prim()
        cnt = None
        if p.accept("="):
            cnt = p.expr()
        return Node("movefrom", fileno=fileno, target=target, cnt=cnt, line=n)
    if kw == "SLEEP":
        p.take()
        return Node("sleep", e=p.expr(), line=n)
    if kw == "CLOSE":
        p.take()
        p.accept("#")
        return Node("close", fileno=p.expr(), line=n)
    if kw == "LINPUT":
        p.take()
        prompt = None
        if p.at("#"):
            p.take()
            fileno = p.expr()
            p.expect(",")
            return Node("linput", fileno=fileno, prompt=None, target=p.e_prim(), line=n)
        pflag = None
        if p.peek().kind == "str" and (p.at(";", 1) or p.at(",", 1)):
            prompt = p.take()
            prompt = Node("str", val=prompt.val)
            pflag = "-1" if p.take().val == ";" else "1"
        return Node("linput", fileno=None, prompt=prompt, pflag=pflag, target=p.e_prim(), line=n)
    if kw == "PRINT":
        p.take()
        items, nl = [], True
        fileno = None
        if p.accept("#"):
            fileno = p.expr()
            if not p.accept(","):
                p.accept(";")
        using = None
        if p.at("USING"):
            p.take()
            using = p.expr()
            if not p.accept(","):
                p.accept(";")
        while not p.done() and not p.at("IF") and not p.at("UNLESS") and not p.at("WHILE") \
                and not p.at("UNTIL") and not p.at("FOR"):
            items.append(p.expr())
            nl = True
            if p.at(";") or p.at(","):
                p.take()
                nl = False
            else:
                break
        if not items and using is None:
            items = [Node("str", val="")]
        return Node("print", items=items, nl=nl, fileno=fileno, using=using, line=n)
    if kw == "EXIT":
        p.take()
        what = p.take().val
        e = None
        if what in ("FUNCTION", "DEF") and not p.done() and not p.at("IF") and not p.at("UNLESS"):
            e = p.expr()
        return Node("exit", what=what, e=e, line=n)
    if kw == "CALL":
        p.take()
        name = p.take().val
        args = []
        if p.accept("("):
            if not p.at(")"):
                args.append(p.expr())
                while p.accept(","):
                    args.append(p.expr())
            p.expect(")")
        return Node("call", name=name, args=args, line=n, stmt=True)
    if kw == "LET":
        p.take()
    if p.peek().kind == "id":
        target = p.e_prim()
        p.expect("=")
        return Node("assign", target=target, e=p.expr(), line=n)
    p.err("statement not recognized")


def skip_all(p):
    p.i = len(p.t)
    return False


def parse_declare(p, n):
    ty = norm_type(p.take().val)
    const = False
    if p.accept("CONSTANT"):
        const = True
    names = []
    dims = {}
    while not p.done():
        name = p.take().val
        val = None
        if p.accept("("):
            ds = [p.expr()]
            while p.accept(","):
                ds.append(p.expr())
            p.expect(")")
            dims[name] = ds
        if p.accept("="):
            val = p.expr()
        names.append((name, val))
        if not p.accept(","):
            break
    return Node("declare", ty=ty, const=const, names=names, dims=dims, line=n)


def parse_external(p, n):
    ty = None
    if not p.at("SUB") and not p.at("FUNCTION"):
        ty = norm_type(p.take().val)
    if not p.at("SUB") and not p.at("FUNCTION"):
        names = [p.take().val]
        while p.accept(","):
            names.append(p.take().val)
        return Node("extvar", ty=ty, names=names, line=n)
    kind = p.take().val
    if p.done():
        raise BP2Error("line %d: EXTERNAL needs a name" % n)
    name = p.take().val
    params = parse_params(p, n) if p.at("(") else []
    return Node("external", ekind=kind, ty=ty, name=name, params=params, line=n)


# ---------------------------------------------------------------- code generation

class Ref:
    """an operand: kind M local word, P parameter, S string slot, D pdata item, I immediate, T text"""
    __slots__ = ("kind", "key", "cmt")

    def __init__(self, kind, key, cmt=""):
        self.kind, self.key, self.cmt = kind, key, cmt


class Gen:
    def __init__(self, unit, opts):
        self.u = unit
        self.opts = opts
        gen = self

        class Syms(dict):
            def __missing__(self, name):
                if not name or not (name[0].isalpha()):
                    raise KeyError(name)
                return gen.implicit(name)
        self.syms = Syms()
        self.words = []         # local word/float slots (name, size)
        self.strs = []          # string slots
        self.pool = []          # pdata items in order of first use: (key, kind, value)
        self.pool_idx = {}
        self.code = []          # (label, op, [Ref|str], comment)
        self.labels = 0
        self.lastline = None
        self.const_int = opts.get("const_int", False)
        self.pending_label = None
        self.exit_label = None
        self.alphas = {}
        self.wcls = []
        self.scls = []
        self.wprio = {}
        self.pre_arr = set()
        self.pre_names = set()
        self.cur_folds, self.prev_folds = [], []
        self.in_cat = False
        self.pre_consts = {}
        self.pre_iconsts = {}
        self.in_def = 0
        self.pre_ext = {}
        self.arrays = []        # declared arrays: dict(name, ty, dims, kind, idx)
        self.ssize = {}         # string slot name -> bytes (arrays)
        self.blocks = {}        # name -> [size, order]
        self.cseq = 0

    # ---- symbols / storage
    def add_param(self, name, ty, n):
        self.syms[name] = Var(name, ty, "P", index=n, param=True)

    def new_word(self, name, ty, cls=2):
        size = 4 if ty in ("F", "L") else 2
        self.words.append((name, size))
        self.wcls.append(cls)
        return len(self.words) - 1

    def implicit(self, name):
        """an undeclared variable takes its type from its suffix: $ string, % integer, else real"""
        ty = "S" if name.endswith("$") else "I" if name.endswith("%") else "F"
        self.declare(name, ty)
        return self.syms[name]

    def declare(self, name, ty, const=None):
        if const is not None:
            self.syms[name] = Var(name, ty, "C", const=const)
        elif ty == "S":
            self.strs.append(name)
            self.scls.append(1)
            self.syms[name] = Var(name, ty, "S", index=len(self.strs) - 1)
        else:
            self.syms[name] = Var(name, ty, "M", index=self.new_word(name, ty, 1))

    ECODE = {"I": 1024, "L": 2048, "F": 6144, "S": 34816}

    def declare_array(self, name, ty, dims):
        ds = []
        for d in dims:
            n = int(d.val) if d.kind == "num" else self.imm_value(d)
            if n is None or n < 0:
                raise BP2Error("array bound of %s is not a constant" % name)
            ds.append(n)
        cnt = 1
        for d in ds:
            cnt *= d + 1
        a = dict(name=name, ty=ty, dims=ds)
        if ty == "S":
            key = "arr:" + name
            self.strs.append(key)
            self.scls.append(0)
            self.ssize[key] = 4 * cnt
            a["kind"], a["idx"] = "S", len(self.strs) - 1
        else:
            self.words.append((name, (4 if ty in ("F", "L") else 2) * cnt))
            self.wcls.append(0)
            a["kind"], a["idx"] = "M", len(self.words) - 1
        self.arrays.append(a)
        self.syms[name] = Var(name, ty, "A", index=len(self.arrays) - 1)

    def arr_ref(self, e):
        v = self.syms[e.name]
        return Ref("R", v.index, e.name + "()")

    def elem_idx(self, e):
        """push the subscripts; returns (array dict, descriptor Ref)"""
        v = self.syms[e.name]
        a = self.arrays[v.index]
        if len(e.args) != len(a["dims"]):
            raise BP2Error("array %s needs %d subscripts" % (e.name, len(a["dims"])))
        for x in e.args:
            if x.kind == "num":
                self.push_int_const(((int(x.val) + 32768) & 0xFFFF) - 32768)
            else:
                self.push_int(x)
        return a, self.arr_ref(e)

    def elem_op(self, a, pre):
        nd = len(a["dims"])
        if a["ty"] == "S":
            if nd != 1:
                raise BP2Error("multi-dimensional string arrays are not supported yet")
            return pre + "RS$M"
        return "%s%d%s$" % (pre, nd, "I" if a["ty"] == "I" else "F")

    def elem_read(self, e):
        a, r = self.elem_idx(e)
        self.emit(self.elem_op(a, "V"), r)
        return "A" if a["ty"] == "S" else a["ty"]

    def tmp_str(self, pre=False):
        self.strs.append(".TMP")
        self.scls.append(0 if pre else 2)
        return Ref("S", len(self.strs) - 1, ".TMP")

    def tmp_word(self, ty="I", pre=False):
        return Ref("M", self.new_word(".TMP", ty, 0 if pre else 2), ".TMP")

    def const_ref(self, kind, val):
        key = (kind, val)
        if key not in self.pool_idx:
            self.pool_idx[key] = len(self.pool)
            self.pool.append(key)
        return Ref("D", self.pool_idx[key], '"%s"' % val[:30] if kind == "S" else "#%s" % (val,))

    INT_SLOTS = {"MID$": (1, 2), "CHR$": (0,), "SPACE$": (0,), "SEG$": (1, 2), "LEFT$": (1,),
                 "RIGHT$": (1,), "STRING$": (0, 1), "INSTR": (0, 2), "FSP$": (0,)}

    def pre_int(self, e):
        """integer value of a constant expression seen by the prepass, or None"""
        if e.kind == "num":
            return ((int(float(e.val)) + 32768) & 0xFFFF) - 32768
        if e.kind == "paren":
            return self.pre_int(e.a)
        if e.kind == "name":
            return self.pre_iconsts.get(e.name)
        if e.kind == "neg":
            v = self.pre_int(e.a)
            return None if v is None else -v
        if e.kind == "bin" and e.op in "+-*":
            a, b = self.pre_int(e.a), self.pre_int(e.b)
            if a is None or b is None:
                return None
            return a + b if e.op == "+" else a - b if e.op == "-" else a * b
        return None

    def const_val(self, e):
        """folded integer value of an all-literal expression (real-literal mode too)"""
        if e.kind == "num":
            return int(float(e.val))
        if e.kind == "name":
            return int(self.syms[e.name].const)
        if e.kind == "paren":
            return self.const_val(e.a)
        if e.kind == "neg":
            return -self.const_val(e.a)
        a, b = self.const_val(e.a), self.const_val(e.b)
        return a + b if e.op == "+" else a - b if e.op == "-" else a * b

    def const_str(self, e):
        """value of a constant string expression (literals, string constants, CR/LF, their sums) or None"""
        if e.kind == "str":
            return e.val
        if e.kind == "paren":
            return self.const_str(e.a)
        if e.kind == "name" and e.name not in self.pre_names:
            return {"CR": "\r", "LF": "\n"}.get(e.name)
        if e.kind == "name":
            return self.pre_consts.get(e.name)
        if e.kind == "bin" and e.op == "+":
            x, y = self.const_str(e.a), self.const_str(e.b)
            return x + y if x is not None and y is not None else None
        return None

    def fold_str(self, e):
        """constant string concatenation is folded at compile time; the pieces are pooled as they are met,
        the folded results one statement later"""
        v = self.const_str(e)
        if v is not None and e.kind == "bin":
            e.kind, e.val = "str", v
            e.folded = True
            return True
        for x in (e.a, e.b):
            if x.kind == "bin" and x.op == "+" and self.fold_str(x):
                self.cur_folds.append(x.val)
        return False

    def lit_chain(self, e):
        """the literal terms of a chain a+b+c... / a*b*c... (three or more), else None"""
        if e.kind != "bin" or e.op not in "+*" or e.a.kind != "bin" or e.a.op != e.op:
            return None

        def flat(x):
            if x.kind == "bin" and x.op == e.op:
                return flat(x.a) + flat(x.b)
            return [x]
        t = flat(e)
        return t if all(x.kind == "num" for x in t) else None

    def all_const(self, e):
        if e.kind == "num":
            return True
        if e.kind == "name":
            v = self.syms.get(e.name)
            return v is not None and v.where == "C" and v.ty == "I" and isinstance(v.const, (int, float))
        if e.kind in ("paren", "neg"):
            return self.all_const(e.a)
        return e.kind == "bin" and e.op in "+-*" and self.all_const(e.a) and self.all_const(e.b)

    def int_slot(self, name, params, i, n):
        if name in self.pre_arr:
            return True
        if params is not None:
            return i < len(params) and params[i][0] == "I"
        if name == "INSTR" and n == 2:
            return False
        return i in self.INT_SLOTS.get(name, ())

    def prepass(self, node):
        """allocate string and real literals in source order, as the DEC compiler does"""
        if isinstance(node, (list, tuple)):
            for x in node:
                self.prepass(x)
        elif isinstance(node, Node):
            if hasattr(node, "line") and node.kind != "bin":
                for v in self.prev_folds:
                    self.const_ref("S", v)
                self.prev_folds, self.cur_folds = self.cur_folds, []
            if node.kind == "declare":
                for nm, val in node.names:
                    if val is not None and val.kind == "str":
                        self.prepass(val)
                    if nm in getattr(node, "dims", {}):
                        self.pre_arr.add(nm)
                    self.pre_names.add(nm)
                    if node.const and val is not None and val.kind == "str":
                        self.pre_consts[nm] = val.val
                    if node.const and val is not None and node.ty == "I":
                        iv = self.pre_int(val)
                        if iv is not None:
                            self.pre_iconsts[nm] = iv
                return
            if node.kind == "external":
                self.pre_ext[node.name] = node.params
                return
            if node.kind == "close" and self.all_const(node.fileno):
                return
            if node.kind in ("common", "extvar"):
                return
            if node.kind == "def":
                self.in_def += 1
                self.prepass(node.body)
                self.in_def -= 1
                return
            if node.kind == "for" and self.const_int and not self.in_def:
                lv = self.pre_int(node.b)
                if lv is not None:
                    self.const_ref("I", lv)
                if node.step is not None:
                    sv = self.pre_int(node.step)
                    if sv not in (None, 1, -1):
                        self.const_ref("I", sv)
            if node.kind == "open" and not self.in_def:
                for e in [node.fileno] + [node.cl[k] for k in ("RECORDSIZE", "FILESIZE", "EXTENDSIZE") if k in node.cl]:
                    iv = self.pre_int(e)
                    if iv is not None:
                        self.const_ref("I", iv)
            if node.kind == "call" and (node.name in self.pre_arr or node.name in self.pre_ext
                                        or node.name in self.INT_SLOTS or node.name in self.SINTR):
                params = self.pre_ext.get(node.name)
                for i, a in enumerate(node.args):
                    if self.all_const(a) and self.int_slot(node.name, params, i, len(node.args)):
                        continue
                    self.prepass(a)
                return
            if node.kind == "bin" and node.op == "+" and not self.in_cat:
                self.in_cat = True
                self.prepass(node.a)
                self.prepass(node.b)
                self.in_cat = False
                if self.fold_str(node):
                    self.cur_folds.append(node.val)
                return
            if node.kind == "name" and node.name in ("CR", "LF") and node.name not in self.pre_names:
                node.kind, node.val = "str", "\r" if node.name == "CR" else "\n"
                self.const_ref("S", node.val)
            elif node.kind == "if" and getattr(node, "modifier", False):
                self.prepass(node.then)
                self.prepass(node.cond)
            elif node.kind == "str":
                self.const_ref("S", node.val)
            elif node.kind == "num" and self.is_real_lit(node):
                self.const_ref("F", float(node.val))
            else:
                for key, v in node.__dict__.items():
                    if key == "fileno" and isinstance(v, Node) and self.all_const(v):
                        continue
                    if isinstance(v, (Node, list, tuple)):
                        self.prepass(v)

    def label(self):
        self.labels += 1
        return "T%d" % self.labels

    # ---- emission
    def emit(self, op, *args, cmt=""):
        if getattr(self, "owed_fln", False) and op not in ("FLN$", None):
            self.owed_fln = False
            self.emit("FLN$", Ref("T", str(self.lastline if self.lastline is not None else 10),
                                  "#%d" % (self.lastline if self.lastline is not None else 10)))
        self.code.append((self.pending_label, op, [a for a in args if not (isinstance(a, Ref) and a.kind == "N")], cmt))
        self.pending_label = None

    def place(self, label):
        self.pending_label = label if self.pending_label is None else self.pending_label + ":" + label

    def var_ref(self, v):
        if v.where == "P":
            return Ref("P", v.index, v.name)
        if v.where == "S":
            return Ref("S", v.index, v.name)
        if v.where == "G":
            return Ref("T", getattr(v, "ref", v.name), v.name)
        if v.where == "K":
            return self.const_ref("C", v.ref)
        return Ref("M", v.index, v.name)

    # ---- types
    def is_real_lit(self, e):
        return e.kind == "num" and (e.real or not self.const_int)

    def fix(self, e):
        """a bare name that is an EXTERNAL function is a call without arguments"""
        if e.kind == "name":
            v = self.syms.get(e.name)
            if v is not None and v.where in ("X", "D"):
                e.kind, e.args = "call", []
            elif v is not None and v.where == "A":
                e.kind, e.args = "elem", []
        elif e.kind == "call":
            v = self.syms.get(e.name)
            if v is not None and v.where == "A":
                e.kind = "elem"
        return e

    def type_of(self, e):
        self.fix(e)
        k = e.kind
        if k == "num":
            return "F" if self.is_real_lit(e) else "I"
        if k == "str":
            return "S"
        if k == "elem":
            return self.syms[e.name].ty
        if k == "paren":
            return self.type_of(e.a)
        if k == "name":
            v = self.syms.get(e.name)
            if v is None:
                if e.name in ("ERR", "ERL", "RECOUNT"):
                    return "I"
                if e.name == "RND":
                    return "F"
                v = self.implicit(e.name)
            return v.ty
        if k == "neg":
            return self.type_of(e.a)
        if k == "not":
            return "I"
        if k == "rel":
            self.implicit_strings(e)
            return "I"
        if k == "bin":
            if e.op in ("AND", "OR", "XOR"):
                return "I"
            self.implicit_strings(e)
            ta, tb = self.type_of(e.a), self.type_of(e.b)
            if "S" in (ta, tb):
                return "S"
            return "F" if "F" in (ta, tb) else "L" if "L" in (ta, tb) else "I"
        if k == "call":
            return self.call_type(e)
        raise BP2Error("cannot type %s" % k)

    INTRINSIC = {"FSP$": "S", "LEN": "I", "ASCII": "I", "INSTR": "I", "MID$": "S", "MID": "S", "CHR$": "S", "EDIT$": "S",
                 "INT": "F", "LEFT$": "S", "RIGHT$": "S", "SEG$": "S", "STR$": "S", "VAL": "F", "ABS": "F",
                 "SGN": "F", "LEFT": "S", "RIGHT": "S", "TRM$": "S", "CVT$$": "S", "SPACE$": "S", "NUM$": "S",
                 "XLATE$": "S", "NUM1$": "S", "STRING$": "S", "ERT$": "S", "REAL": "F", "MOD": "I", "FORMAT$": "S"}

    def undeclared(self, x):
        return x.kind == "name" and x.name not in self.syms and x.name not in ("ERR", "ERL", "RECOUNT", "RND") \
            and x.name not in self.INTRINSIC

    def implicit_strings(self, e):
        """an undeclared name next to a string is an (empty) implicit string"""
        for x, y in ((e.a, e.b), (e.b, e.a)):
            if self.undeclared(x) and not self.undeclared(y):
                try:
                    ty = self.type_of(y)
                except BP2Error:
                    continue
                if ty == "S":
                    x.kind, x.val = "str", ""

    def call_type(self, e):
        if e.name in self.syms and self.syms[e.name].where == "D":
            return self.syms[e.name].ty
        if e.name in self.syms and self.syms[e.name].where == "X":
            return self.syms[e.name].ty
        if e.name in self.INTRINSIC:
            return self.INTRINSIC[e.name]
        raise BP2Error("function %s is not declared" % e.name)

    # ---- expressions: result on the stack (strings: 'A' address or 'S' temporary)
    def simple_operand(self, e):
        """an operand usable directly as a memory/param operand of a two-operand op: (mode, Ref) or None"""
        if e.kind == "paren":
            return self.simple_operand(e.a)
        if e.kind == "name":
            v = self.syms.get(e.name)
            if v and v.where in ("M", "P", "G") and v.ty != "S":
                return ("P" if v.where == "P" else "M", self.var_ref(v))
            if v and v.where == "C" and isinstance(v.const, tuple):
                return None
        return None

    def imm_value(self, e):
        """integer constant value of e or None"""
        if e.kind == "paren":
            return self.imm_value(e.a)
        if e.kind == "num" and not self.is_real_lit(e):
            return ((int(e.val) + 32768) & 0xFFFF) - 32768
        if e.kind == "neg":
            v = self.imm_value(e.a)
            return -v if v is not None else None
        if e.kind == "bin" and e.op in ("+", "-", "*"):
            x, y = self.imm_value(e.a), self.imm_value(e.b)
            if x is not None and y is not None:
                return x + y if e.op == "+" else x - y if e.op == "-" else x * y
        if e.kind == "name":
            v = self.syms.get(e.name)
            if v and v.where == "C" and v.ty == "I":
                return v.const
        return None

    def push(self, e, want=None):
        """push value of e; return type ('I','F','S' address,'T' string temp)"""
        t = self.type_of(e)
        if t == "S":
            return self.push_str(e)
        if t == "F":
            self.push_real(e)
            return "F"
        if t == "L":
            self.push_long(e)
            return "L"
        self.push_int(e)
        if want == "F":
            self.emit("CFI$")
            return "F"
        return "I"

    LOPN = {"+": "AD", "-": "SU", "*": "MU", "/": "DI"}

    def long_const(self, e):
        """folded value of an expression of LONG CONSTANTs and integer literals (at least one LONG), else None"""
        while e.kind == "paren":
            e = e.a
        if e.kind == "name":
            v = self.syms.get(e.name)
            if v is not None and v.where == "C" and v.ty in ("L", "I"):
                return v.const, v.ty == "L"
            return None
        if e.kind == "num" and not self.is_real_lit(e):
            return int(e.val), False
        if e.kind == "neg":
            r = self.long_const(e.a)
            return (-r[0], r[1]) if r else None
        if e.kind == "bin" and e.op in ("+", "-", "*"):
            x, y = self.long_const(e.a), self.long_const(e.b)
            if x and y:
                n = x[0] + y[0] if e.op == "+" else x[0] - y[0] if e.op == "-" else x[0] * y[0]
                return n, x[1] or y[1]
        return None

    def simple_long(self, e):
        while e.kind == "paren":
            e = e.a
        if e.kind == "name":
            v = self.syms.get(e.name)
            if v is not None and v.ty == "L" and v.where in ("M", "G"):
                return self.var_ref(v)
        if e.kind in ("name", "bin", "neg"):
            c = self.long_const(e)
            if c and c[1]:
                n = c[0] & 0xFFFFFFFF
                return self.const_ref("L", n - (1 << 32) if n >= 1 << 31 else n)
        return None

    def push_long(self, e, dest=None):
        self.fix(e)
        while e.kind == "paren":
            e = e.a
            self.fix(e)
        t = self.type_of(e)
        if t == "I":
            self.push_int(e)
            self.emit("CLI$")
            return
        if t == "F":
            self.push_real(e)
            self.emit("CLF$")
            return
        if t != "L":
            raise BP2Error("converting %s to LONG is not supported yet" % t)
        r = self.simple_long(e)
        if r is not None:
            self.emit("MOF$MS", r)
            return
        if e.kind == "call" and self.is_ext_call(e):
            tmp = self.call(e.name, e.args)
            self.emit("MOF$MS", tmp)
            return
        if e.kind == "elem":
            self.elem_read(e)
            return
        if e.kind == "neg":
            self.push_long(e.a)
            self.emit("NGL$SS")
            return
        if e.kind == "bin" and e.op in self.LOPN:
            opc = self.LOPN[e.op]
            sa, sb = self.simple_long(e.a), self.simple_long(e.b)
            same = dest is not None and sa is not None and sa.kind == dest.kind and sa.key == dest.key
            if sb is not None and sa is not None and e.op in "+*" and not same:
                self.push_long(e.b)
                self.emit(opc + "L$MS", sa)
            elif sb is not None and sa is None and e.a.kind == "bin" and self.type_of(e.a) == "L":
                self.push_long(e.a)
                self.push_long(e.b)
                self.emit(opc + "L$SS")
            elif sb is not None and not (e.op == "+" and self.type_of(e.a) != "L" and sb.kind != "D"):
                self.push_long(e.a)
                self.emit(opc + "L$MS", sb)
            elif e.op in "+*" and sa is not None and not same:
                self.push_long(e.b)
                self.emit(opc + "L$MS", sa)
            elif e.op == "+" and not (e.a.kind == "bin" and self.type_of(e.a) == "L"):
                self.push_long(e.b)
                self.push_long(e.a)
                self.emit(opc + "L$SS")
            elif sa is not None and sb is None and e.op in "-/" and not same:
                self.push_long(e.b)
                self.emit("MOF$MS", sa)
                self.emit("SSL$")
                self.emit(opc + "L$SS")
            else:
                self.push_long(e.a)
                self.push_long(e.b)
                self.emit(opc + "L$SS")
            return
        raise BP2Error("LONG expression %s is not supported yet" % e.kind)

    def push_int_const(self, n):
        if n == 0:
            self.emit("CLI$S")
        elif n == 1:
            self.emit("ONI$S")
        else:
            self.emit("MOI$IS", Ref("T", str(n), "#%d" % n))

    def push_int(self, e):
        self.fix(e)
        k = e.kind
        n = self.imm_value(e)
        if n is not None:
            return self.push_int_const(n)
        if k == "paren":
            return self.push_int(e.a)
        if k in ("bin", "neg") and self.type_of(e) == "F":
            self.push_real(e)
            self.emit("CIF$")
            return
        if self.type_of(e) == "L":
            self.push_long(e)
            self.emit("CIL$")
            return
        if k == "rel":
            return self.push_truth(e)
        if k == "name":
            if e.name in ("ERR", "ERL", "RECOUNT") and e.name not in self.syms:
                self.emit("RCT$" if e.name == "RECOUNT" else e.name + "$")
                return
            v = self.syms[e.name]
            self.emit("MOI$PS" if v.where == "P" else "MOI$MS", self.var_ref(v))
            return
        if k == "neg":
            sn = self.simple_operand(e.a) if self.type_of(e.a) == "I" else None
            if sn:
                self.emit("NGI$%sS" % sn[0], sn[1])
            else:
                self.push_int(e.a)
                self.emit("NGI$SS")
            return
        if k == "bin":
            return self.int_binary(e)
        if k == "elem":
            self.elem_read(e)
            return
        if k == "call":
            return self.int_call(e)
        if k == "not":
            self.push_int(e.a)
            self.emit("NOI$S")
            return
        if k == "rel":
            raise BP2Error("a comparison used as a value is not supported yet")
        if k == "num" and not e.real and float(e.val) == int(float(e.val)):
            return self.push_int_const(((int(float(e.val)) + 32768) & 0xFFFF) - 32768)
        raise BP2Error("integer expression %s is not supported" % k)

    OPN = {"+": "AD", "-": "SU", "*": "MU", "/": "DI"}
    LOGIC = {"AND": "AN", "OR": "IO", "XOR": "XO"}

    def int_binary(self, e):
        self.hoist_mods(e)
        op = e.op
        if op in self.LOGIC:
            self.push_int(e.a)
            self.push_int(e.b)
            self.emit(self.LOGIC[op] + "I$")
            return
        if op not in self.OPN:
            raise BP2Error("operator %s is not supported for integers" % op)
        sa = self.simple_operand(e.a)
        na = self.imm_value(e.a)
        if op in "+*" and sa is None and na is not None and self.imm_value(e.b) is None:
            self.push_int(e.b)
            self.emit(self.OPN[op] + "I$IS", Ref("T", str(na), "#%d" % na))
            return
        if op == "+" and na is None and self.imm_value(e.b) is not None and not self.simple_operand(e.a):
            self.push_int(e.a)
            self.push_int_const(self.imm_value(e.b))
            self.emit("ADI$SS")
            return
        sb0 = self.simple_operand(e.b)
        if op == "+" and sa is None and na is None and sb0 and not self.simple_operand(e.a):
            self.push_int(e.a)
            self.emit("MOI$PS" if sb0[0] == "P" else "MOI$MS", sb0[1])
            self.emit("ADI$SS")
            return
        if op in "+*" and sa:
            self.push_int(e.b)
            self.emit(self.OPN[op] + ("I$PS" if sa[0] == "P" else "I$MS"), sa[1])
            return
        if op in "-/" and sa and not (e.b.kind == "num" or self.simple_operand(e.b)):
            self.push_int(e.b)
            self.emit("MOI$PS" if sa[0] == "P" else "MOI$MS", sa[1])
            self.emit("SSI$")
            self.emit(self.OPN[op] + "I$SS")
            return
        self.push_int(e.a)
        self.int_operand(self.OPN[op], e.b)

    def int_operand(self, opc, b):
        """stack = stack OP b"""
        n = self.imm_value(b)
        if n == 1 and opc == "SU":
            self.emit("DCI$S")
            return
        if n is not None:
            self.emit(opc + "I$IS", Ref("T", str(n), "#%d" % n))
            return
        s = self.simple_operand(b)
        if s:
            self.emit(opc + ("I$PS" if s[0] == "P" else "I$MS"), s[1])
            return
        self.push_int(b)
        self.emit(opc + "I$SS")

    def int_call(self, e):
        n, a = e.name, e.args
        if n in self.syms and self.syms[n].where == "D":
            self.def_call(e)
            return
        if self.is_ext_call(e):
            tmp = self.call(n, a)
            if tmp is None:
                raise BP2Error("%s is declared EXTERNAL SUB but is used as a function" % n)
            self.emit("MOI$MS", tmp)
            return
        if n == "MOD":
            a0, b0 = a
            bn, bs = self.imm_value(b0), self.simple_operand(b0)
            if bn is None and not bs:
                raise BP2Error("MOD with a computed divisor is not supported yet")

            def bop(op):
                if bn is not None:
                    self.emit(op + "I$IS", Ref("T", str(bn), "#%d" % bn))
                else:
                    self.emit(op + "I$" + bs[0] + "S", bs[1])
            sa0 = self.simple_operand(a0)
            if sa0:
                again = lambda: self.emit("MOI$%sS" % sa0[0], sa0[1])
                again()
            else:
                tmp = self.tmp_word("I", True)
                self.push_int(a0)
                self.emit("MOI$SM", tmp)
                again = lambda: self.emit("MOI$MS", tmp)
                again()
            bop("DI")
            self.emit("CLI$")
            self.emit("CIL$")
            bop("MU")
            again()
            self.emit("SSI$")
            self.emit("SUI$SS")
            return
        if n in ("INT", "ABS", "SGN", "VAL", "REAL"):
            self.push_real(e)
            self.emit("CIF$")
            return
        if n == "LEN":
            self.str_stack_or_addr(a[0])
            self.emit("LEN$")
        elif n == "ASCII":
            self.str_stack_or_addr(a[0])
            self.emit("ASC$")
        elif n == "INSTR":
            if len(a) == 2:
                self.emit("ONI$S")
                self.str_stack_or_addr(a[0])
                self.str_stack_or_addr(a[1])
            else:
                self.push_int(a[0])
                self.str_stack_or_addr(a[1])
                self.str_stack_or_addr(a[2])
            self.emit("INS$")
        else:
            raise BP2Error("function %s is not supported" % n)

    def push_real(self, e):
        self.fix(e)
        k = e.kind
        if k == "paren":
            return self.push_real(e.a)
        if k == "num":
            if e.val == 0:
                self.emit("CLF$S")
            else:
                self.emit("MOF$MS", self.const_ref("F", float(e.val)))
            return
        if k == "name" and e.name == "RND" and "RND" not in self.syms:
            self.emit("RNF$")
            return
        if k == "name":
            v = self.syms[e.name]
            if v.ty == "I":
                self.push_int(e)
                self.emit("CFI$")
            else:
                self.emit("MOF$PS" if v.where == "P" else "MOF$MS", self.var_ref(v))
            return
        if k == "elem":
            self.elem_read(e)
            if self.syms[e.name].ty == "I":
                self.emit("CFI$")
            return
        if k == "call" and self.is_ext_call(e):
            tmp = self.call(e.name, e.args)
            self.emit("MOF$MS", tmp)
            return
        if k == "call" and e.name in self.syms and self.syms[e.name].where == "D":
            self.def_call(e)
            return
        if k == "call" and e.name == "REAL":
            self.push_float(e.args[0])
            return
        if k == "call" and e.name == "INT":
            self.push(e.args[0], "F")
            self.emit("INF$")
            return
        if k == "call" and e.name in self.FINTR:
            op, kinds = self.FINTR[e.name]
            self.push_args(kinds, e.args, e.name)
            self.emit(op)
            return
        if k == "bin" and e.op in "+*" and (e.a.kind == "bin" and e.a.op == e.op) and self.type_of(e) == "F":
            def flat(x):
                if x.kind == "bin" and x.op == e.op:
                    return flat(x.a) + flat(x.b)
                return [x]
            terms = flat(e)
            if all(t.kind == "num" for t in terms):
                opc = self.OPN[e.op]
                self.emit("MOF$MS", self.const_ref("F", float(terms[1].val)))
                self.emit(opc + "F$MS", self.const_ref("F", float(terms[0].val)))
                for t in terms[2:]:
                    self.emit("MOF$MS", self.const_ref("F", float(t.val)))
                    self.emit(opc + "F$SS")
                return
        if k == "bin" and e.op in self.OPN:
            opc = self.OPN[e.op]
            complex_b = not (e.b.kind == "num" or self.simple_operand(e.b))
            if self.simple_operand(e.a) and complex_b:
                self.push_float(e.b)
                self.push_float(e.a)
                if e.op in "-/":
                    self.emit("SSF$")
                self.emit(opc + "F$SS")
                return
            if e.op == "*" and e.b.kind == "num" and self.is_real_lit(e.b) and self.type_of(e.a) == "I" \
                    and self.imm_value(e.a) is None:
                self.emit("MOF$MS", self.const_ref("F", float(e.b.val)))
                self.push_float(e.a)
                self.emit("MUF$SS")
                return
            if e.op in "+*" and e.a.kind == "num" and e.b.kind == "num":
                self.push_float(e.b)
                self.real_operand(opc, e.a)
                return
            if e.op in "+*" and e.a.kind == "num" and complex_b:
                self.push_float(e.b)
                self.real_operand(opc, e.a)
                return
            if e.op in "+-" and e.b.kind == "num" and self.type_of(e.a) == "I":
                self.push_float(e.a)
                self.emit("MOF$MS", self.const_ref("F", float(e.b.val)))
                self.emit(opc + "F$SS")
                return
            self.push_float(e.a)
            self.real_operand(opc, e.b)
            return
        if k == "neg":
            self.push_real(e.a)
            self.emit("NGF$S")
            return
        raise BP2Error("real expression %s is not supported" % k)

    def push_float(self, e):
        """push e converted to REAL"""
        t = self.type_of(e)
        if t == "F":
            return self.push_real(e)
        if t == "L":
            self.push_long(e)
            self.emit("CFL$")
            return
        self.push_int(e)
        self.emit("CFI$")

    def real_operand(self, opc, b):
        tb = self.type_of(b)
        if tb == "L":
            self.push_long(b)
            self.emit("CFL$")
            self.emit(opc + "F$SS")
            return
        if tb == "I":
            self.push_int(b)
            self.emit("CFI$")
            self.emit(opc + "F$SS")
            return
        if b.kind == "num":
            self.emit(opc + "F$MS", self.const_ref("F", float(b.val)))
            return
        s = self.simple_operand(b) if tb == "F" else None
        if s:
            self.emit(opc + ("F$PS" if s[0] == "P" else "F$MS"), s[1])
            return
        self.push(b, "F")
        self.emit(opc + "F$SS")

    # strings
    def str_addr(self, e):
        """push the address of a string value (a variable, constant or temporary)"""
        k = self.push_str(e)
        if k == "T":
            # a temporary is on the stack already
            return
        return

    def str_arg(self, e):
        """a string operand of an intrinsic: an EXTERNAL result or a temporary is followed by CLI$S"""
        if self.push_str(e) == "T":
            self.emit("CLI$S")

    def str_stack_or_addr(self, e):
        k = self.push_str(e)
        if k == "T" or k == "A":
            self.emit("CLI$S") if k == "T" else None

    def push_str(self, e):
        """returns 'A' if an address was pushed, 'T' if a stack temporary"""
        self.fix(e)
        k = e.kind
        if k == "paren":
            return self.push_str(e.a)
        if k == "str":
            self.emit("RLI$M", self.const_ref("S", e.val))
            return "A"
        if k == "name":
            v = self.syms[e.name]
            if v.where == "C":
                self.emit("RLI$M", self.const_ref("S", v.const))
            else:
                self.emit("RLI$P" if v.where == "P" else "RLI$M", self.var_ref(v))
            return "A"
        if k == "bin" and e.op == "+":
            return self.concat(e)
        if k == "elem":
            self.elem_read(e)
            return "A"
        if k == "call":
            if self.is_ext_call(e):
                tmp = self.call(e.name, e.args)
                self.emit("RLI$M", tmp)
                return "A"
            return self.str_call(e)
        raise BP2Error("string expression %s is not supported" % k)

    def str_kind(self, e):
        self.fix(e)
        while e.kind == "paren":
            e = e.a
            self.fix(e)
        return "A" if e.kind in ("str", "name", "elem") else "T"

    def push_str_t(self, e):
        """push a string operand of a concatenation: an EXTERNAL result is copied to a stack temporary"""
        if self.is_ext_call(e):
            while e.kind == "paren":
                e = e.a
            tmp = self.call(e.name, e.args)
            self.emit("MOS$MS", tmp)
            return "T"
        return self.push_str(e)

    def concat(self, e):
        ka, kb = self.str_kind(e.a), self.str_kind(e.b)
        for x in (e.a, e.b):
            self.fix(x)
        if ka == "T" and e.b.kind == "elem":
            self.push_str_t(e.a)
            self.push_str(e.b)
            self.emit("COS$SA")
        elif ka == "A" and kb == "T":
            self.push_str_t(e.b)
            self.copy_to_stack(e.a)
            self.emit("SSS$")
            self.emit("COS$SS")
        elif ka == "A":
            self.push_str(e.a)
            self.push_str(e.b)
            self.emit("COS$AA")
        elif kb == "A":
            self.push_str_t(e.a)
            self.emit("CLI$S")
            self.push_str(e.b)
            self.emit("COS$AA")
        else:
            self.push_str_t(e.a)
            self.push_str_t(e.b)
            self.emit("COS$SS")
        return "T"

    def copy_to_stack(self, e):
        while e.kind == "paren":
            e = e.a
        if e.kind == "str":
            self.emit("MOS$MS", self.const_ref("S", e.val))
        else:
            v = self.syms[e.name]
            if v.where == "C":
                self.emit("MOS$MS", self.const_ref("S", v.const))
            else:
                self.emit("MOS$PS" if v.where == "P" else "MOS$MS", self.var_ref(v))

    # name: (op, [argument kinds]) -- s string, i word, f real
    SINTR = {"SPACE$": ("SPC$", "i"), "RIGHT$": ("RIT$", "si"), "LEFT$": ("LFT$", "si"), "SEG$": ("SEG$", "sii"),
             "STR$": ("STF$", "f"), "NUM$": ("NMF$", "f"), "TRM$": ("TRM$", "s"), "XLATE$": ("XLT$", "ss"),
             "CHR$": ("CHR$", "i"), "NUM1$": ("N1F$", "f"), "FSP$": ("FIN$", "i"), "STRING$": ("STR$", "ii"), "ERT$": ("ERT$", "i")}
    FINTR = {"VAL": ("VLF$", "s"), "ABS": ("ABF$", "f")}

    def push_args(self, kinds, args, name):
        if len(kinds) != len(args):
            raise BP2Error("%s takes %d arguments" % (name, len(kinds)))
        for k, a in zip(kinds, args):
            if k == "s":
                self.str_arg(a)
            elif k == "i":
                self.push_int(a)
            else:
                self.push_float(a)

    def str_call(self, e):
        n, a = e.name, e.args
        if n in self.syms and self.syms[n].where == "D":
            self.def_call(e)
            return "T"
        if n in ("NUM$", "NUM1$") and self.type_of(a[0]) == "L":
            self.push_long(a[0])
            self.emit("NML$" if n == "NUM$" else "N1L$")
            return "T"
        if n in self.SINTR:
            op, kinds = self.SINTR[n]
            self.push_args(kinds, a, n)
            self.emit(op)
            return "T"
        if n in ("MID$", "MID"):
            self.str_arg(a[0])
            self.push_int(a[1])
            self.push_int(a[2]) if len(a) > 2 else self.emit("MOI$IS", Ref("T", "32767"))
            self.emit("MIS$")
            return "T"
        if n == "FORMAT$":
            if self.type_of(a[0]) == "S":
                self.str_arg(a[0])
                self.push_str(a[1])
                self.emit("FTS$")
            else:
                self.push_int(a[0])
                self.push_str(a[1])
                self.emit("FTI$")
            return "T"
        if n == "CHR$":
            self.push_int(a[0])
            self.emit("CHR$")
            return "T"
        if n == "EDIT$":
            self.str_arg(a[0])
            self.push_int(a[1])
            self.emit("CVT$")
            return "T"
        raise BP2Error("string function %s is not supported" % n)


# ---- statements

INVBR = {"=": "BNE$", "==": "BNE$", "<>": "BEQ$", "<": "BGE$", ">": "BLE$", "<=": "BGT$", ">=": "BLT$"}


def _stmt_gen(cls):
    return cls


class StmtGen(Gen):
    def result_ref(self):
        return Ref("P", 0, self.u.name)

    def dest_ref(self, target):
        if target.kind != "name":
            raise BP2Error("assignment to %s is not supported yet" % target.kind)
        if target.name == self.u.name and self.u.kind == "FUNCTION":
            return self.result_ref(), self.u.ret
        v = self.syms.get(target.name)
        if v is None:
            v = self.implicit(target.name)
        if v.where == "C":
            raise BP2Error("%s is a constant" % target.name)
        return self.var_ref(v), v.ty

    def assign(self, dest, ty, e):
        m = "P" if dest.kind == "P" else "A" if dest.kind == "N" else "M"
        ee0 = e
        while ee0.kind == "paren":
            ee0 = ee0.a
        if ee0.kind in ("bin", "rel"):
            self.hoist_mods(ee0)
        if ty in ("I", "F") and self.is_ext_call(ee0) and self.type_of(ee0) == ty:
            tmp = self.call(ee0.name, ee0.args)
            self.emit(("MOI$M" if ty == "I" else "MOF$M") + m, tmp, dest)
            return
        if ty == "L":
            sl = self.simple_long(ee0)
            if sl is not None:
                self.emit("MOF$M" + m, sl, dest)
            elif ee0.kind == "call" and self.is_ext_call(ee0) and self.type_of(ee0) == "L":
                tmp = self.call(ee0.name, ee0.args)
                self.emit("MOF$MM", tmp, dest)
            else:
                self.push_long(ee0, dest)
                self.emit("MOF$SM", dest)
            return
        if ty == "I":
            et = self.type_of(e)
            n = self.imm_value(e) if et == "I" else None
            if n is not None:
                if n == 0:
                    self.emit("CLI$" + m, dest)
                elif n == 1:
                    self.emit("ONI$" + m, dest)
                elif n == -1:
                    self.emit("NOI$" + m, dest)
                else:
                    self.emit("MOI$I" + m, Ref("T", str(n), "#%d" % n), dest)
                return
            s = self.simple_operand(e) if et == "I" else None
            if s:
                self.emit("MOI$%s%s" % (s[0], m), s[1], dest)
                return
            if et == "I" and e.kind == "bin" and e.op in "+-" and e.a.kind == "name" and e.b.kind == "num" \
                    and e.b.val == 1 and not self.is_real_lit(e.b) and self.same(e.a, dest):
                self.emit(("IC" if e.op == "+" else "DC") + "I$" + m, dest)
                return
            ee = e
            while ee.kind == "paren":
                ee = ee.a
            if dest.kind == "N" and et == "I":
                self.push(e)
                self.emit("MOI$SA")
                return
            if et == "I" and ee.kind == "bin" and ee.op in ("+", "-", "*") and self.type_of(ee.a) == "I" \
                    and self.type_of(ee.b) == "I":
                other = None
                if ee.a.kind == "name" and self.same(ee.a, dest):
                    other = ee.b
                elif ee.op in "+*" and ee.b.kind == "name" and self.same(ee.b, dest):
                    other = ee.a
                nn = so = None
                if other is not None:
                    nn, so = self.imm_value(other), self.simple_operand(other)
                if other is not None and not (ee.op == "*" and nn is None and not so):
                    if ee.op == "*":
                        self.emit("MOI$%sS" % m, dest)
                        if nn is not None:
                            self.emit("MUI$IS", Ref("T", str(nn), "#%d" % nn))
                        else:
                            self.emit("MUI$%sS" % so[0], so[1])
                        self.emit("MOI$S" + m, dest)
                        return
                    opc = "AD" if ee.op == "+" else "SU"
                    if nn is not None:
                        if nn == 1:
                            self.emit(("IC" if opc == "AD" else "DC") + "I$" + m, dest)
                        else:
                            self.emit(opc + "I$I" + m, Ref("T", str(nn), "#%d" % nn), dest)
                    elif so:
                        self.emit("%sI$%s%s" % (opc, so[0], m), so[1], dest)
                    else:
                        self.push_int(other)
                        self.emit("%sI$S%s" % (opc, m), dest)
                    return
            sa_, sb_ = (self.simple_operand(ee.a), self.simple_operand(ee.b)) if ee.kind == "bin" else (None, None)
            if ee.kind == "bin" and ee.op == "+" and et == "I":
                na_, nb_ = self.imm_value(ee.a), self.imm_value(ee.b)
                if sa_ is None and na_ is not None and sb_:
                    sa_ = ("I", Ref("T", str(na_), "#%d" % na_))
                elif sb_ is None and nb_ is not None and sa_:
                    sb_ = ("I", Ref("T", str(nb_), "#%d" % nb_))
            if et == "I" and ee.kind == "bin" and ee.op == "+" and sa_ and sb_ and self.type_of(ee.a) == "I" \
                    and self.type_of(ee.b) == "I" and not (self.same_ref(sa_[1], dest) or self.same_ref(sb_[1], dest)) \
                    and not (dest.cmt == ".TMP" and self.loop_tmp):
                nv = int(sb_[1].key) if sb_[0] == "I" else None
                if nv in (0, 1, -1):
                    self.emit({0: "CLI$", 1: "ONI$", -1: "NOI$"}[nv] + m, dest)
                else:
                    self.emit("MOI$%s%s" % (sb_[0], m), sb_[1], dest)
                self.emit("ADI$%s%s" % (sa_[0], m), sa_[1], dest)
                return
            if et == "I" and ee.kind == "bin" and ee.op == "+" and self.simple_operand(ee.a) \
                    and self.type_of(ee.a) == "I" and self.imm_value(ee.b) is None and not self.simple_operand(ee.b) \
                    and self.type_of(ee.b) == "I":
                self.push_int(ee.b)
                self.emit("MOI$S" + m, dest)
                sa2 = self.simple_operand(ee.a)
                self.emit("ADI$%s%s" % (sa2[0], m), sa2[1], dest)
                return
            if et == "I" and ee.kind == "bin" and ee.op == "+" and self.imm_value(ee.a) is not None \
                    and self.imm_value(ee.b) is None and not self.simple_operand(ee.b) and self.type_of(ee.b) == "I":
                n = self.imm_value(ee.a)
                self.push_int(ee.b)
                self.emit("MOI$S" + m, dest)
                if n == 1:
                    self.emit("ICI$" + m, dest)
                else:
                    self.emit("ADI$I" + m, Ref("T", str(n), "#%d" % n), dest)
                return
            if et == "I" and ee.kind == "bin" and ee.op == "+" and not self.simple_operand(ee.a) \
                    and self.imm_value(ee.a) is None and self.type_of(ee.a) == "I" and self.type_of(ee.b) == "I":
                self.push_int(ee.a)
                self.assign(dest, "I", ee.b)
                self.emit("ADI$S" + m, dest)
                return
            self.push(e)
            if et == "F":
                self.emit("CIF$")
            elif et == "L":
                self.emit("CIL$")
            self.emit("MOI$S" + m, dest)
        elif ty == "F":
            ee = e
            while ee.kind == "paren":
                ee = ee.a
            if ee.kind == "num" and self.is_real_lit(ee):
                if ee.val == 0:
                    self.emit("CLF$" + m, dest)
                else:
                    self.emit("MOF$M" + m, self.const_ref("F", float(ee.val)), dest)
                return
            if ee.kind == "bin" and ee.op in ("+", "*") and ee.a.kind == "name" and self.same(ee.a, dest) \
                    and self.type_of(ee.a) == "F" and self.type_of(ee.b) != "L":
                self.push_float(ee.b)
                self.emit(self.OPN[ee.op] + "F$S" + m, dest)
                return
            sf_ = self.simple_operand(ee) if self.type_of(ee) == "F" else None
            if sf_:
                self.emit("MOF$%s%s" % (sf_[0], m), sf_[1], dest)
                return
            if self.type_of(e) == "L":
                self.push_float(e)
            else:
                self.push(e, "F")
            self.emit("MOF$S" + m, dest)
        elif ty == "S" and dest.kind == "D":
            ee = e
            while ee.kind == "paren":
                ee = ee.a
            if self.is_ext_call(ee):
                tmp = self.call(ee.name, ee.args)
                self.emit("RLI$M", tmp)
            else:
                k = self.push_str(e)
                if k == "T":
                    self.emit("CLI$S")
            self.emit("LSS$AM", dest)
        elif ty == "S":
            k = self.str_kind(e)
            ee = e
            while ee.kind == "paren":
                ee = ee.a
            if ee.kind == "call" and ee.name in self.syms and self.syms[ee.name].where == "X":
                tmp = self.call(ee.name, ee.args)
                self.emit("MOS$M" + m, tmp, dest)
            elif ee.kind == "elem":
                self.push_str(ee)
                self.emit("MOS$A" + m, dest)
            elif k == "A":
                src = self.str_src(e)
                self.emit("MOS$%s%s" % (src[0], m), src[1], dest)
            else:
                self.push_str(e)
                self.emit("MOS$S" + m, dest)
        else:
            raise BP2Error("assignment of type %s is not supported" % ty)

    def same_ref(self, a, b):
        return a.kind == b.kind and a.key == b.key

    def same(self, e, dest):
        v = self.syms.get(e.name)
        return v is not None and self.var_ref(v).kind == dest.kind and self.var_ref(v).key == dest.key

    def str_src(self, e):
        while e.kind == "paren":
            e = e.a
        if e.kind == "str":
            return "M", self.const_ref("S", e.val)
        v = self.syms[e.name]
        if v.where == "C":
            return "M", self.const_ref("S", v.const)
        return ("P" if v.where == "P" else "M"), self.var_ref(v)

    # conditions: branch to `target` when e is false
    LREL = {"=": "LEQ$", "==": "LEQ$", "<>": "LNE$", "<": "LLT$", ">": "LGT$", "<=": "LLE$", ">=": "LGE$"}

    POSBR = {"=": "BEQ$", "==": "BEQ$", "<>": "BNE$", "<": "BLT$", ">": "BGT$", "<=": "BLE$", ">=": "BGE$"}

    def cond_false(self, e, target):
        while e.kind == "paren":
            e = e.a
        if e.kind == "not":
            # branch when the operand is true
            x = e.a
            while x.kind == "paren":
                x = x.a
            if x.kind == "rel":
                self.emit_compare(x)
                self.emit(self.POSBR[x.op], Ref("T", target))
                return
            sm = self.simple_operand(x) if self.type_of(x) == "I" else None
            if sm:
                self.emit("TSI$" + sm[0], sm[1])
                self.emit("BNE$", Ref("T", target))
                return
        if e.kind == "rel":
            self.emit_compare(e)
            self.emit(INVBR[e.op], Ref("T", target))
            return
        sm = self.simple_operand(e) if self.type_of(e) == "I" else None
        cn = self.imm_value(e) if self.type_of(e) == "I" else None
        if cn is not None:
            self.emit("TSI$I", Ref("T", str(cn), "#%d" % cn))
        elif sm:
            self.emit("TSI$" + sm[0], sm[1])
        elif self.type_of(e) == "F" and e.kind == "num":
            self.emit("TSF$M", self.const_ref("F", float(e.val)))
        elif self.type_of(e) == "F" and self.simple_operand(e):
            fs = self.simple_operand(e)
            self.emit("TSF$" + fs[0], fs[1])
        else:
            self.push_truth(e)
            self.emit("TSI$S")
        self.emit("BEQ$", Ref("T", target))

    def push_truth(self, e):
        while e.kind == "paren":
            e = e.a
        if e.kind == "rel":
            self.emit_compare(e)
            self.emit(self.LREL[e.op])
        elif e.kind == "not":
            sm = self.simple_operand(e.a)
            if sm and self.type_of(e.a) == "I":
                self.emit("COI$%sS" % sm[0], sm[1])
            else:
                self.push_truth(e.a)
                self.emit("COI$SS")
        elif e.kind == "bin" and e.op in ("AND", "OR"):
            a0, b0 = e.a, e.b
            while a0.kind == "paren":
                a0 = a0.a
            while b0.kind == "paren":
                b0 = b0.a
            if a0.kind == "name" and self.simple_operand(a0) and b0.kind != "name":
                self.push_truth(e.b)
                self.push_truth(e.a)
            else:
                self.push_truth(e.a)
                self.push_truth(e.b)
            self.emit("ANI$" if e.op == "AND" else "IOI$")
        else:
            self.push_int(e)

    def emit_compare(self, e):
        self.hoist_mods(e)
        ta, tb = self.type_of(e.a), self.type_of(e.b)
        if "L" in (ta, tb) and "S" not in (ta, tb) and "F" not in (ta, tb):
            sa, sb = self.simple_long(e.a), self.simple_long(e.b)
            if sa is not None and sb is not None:
                self.emit("CML$MM", sa, sb)
            elif sa is not None:
                self.push_long(e.b)
                self.emit("CML$MS", sa)
            elif sb is not None:
                self.push_long(e.a)
                self.emit("CML$SM", sb)
            else:
                self.push_long(e.a)
                self.push_long(e.b)
                self.emit("CML$SS")
            return
        if "S" in (ta, tb):
            ka, kb = self.str_kind(e.a), self.str_kind(e.b)
            if ka == "A" and kb == "T":
                # the temporary is computed first, so the operands trade places
                e.a, e.b = e.b, e.a
                e.op = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(e.op, e.op)
                ka, kb = kb, ka
            self.push_str_t(e.a)
            if ka == "T" and kb == "A":
                self.emit("CLI$S")
            self.push_str_t(e.b)
            if ka == "T" and kb == "T":
                self.emit("CLI$S")
                self.emit("MAD$")
            self.emit("CMS$AA")
        elif "F" in (ta, tb):
            self.push_float(e.a)
            nb = e.b
            if nb.kind == "num" and self.is_real_lit(nb):
                self.emit("CMF$SM", self.const_ref("F", float(nb.val)))
            else:
                self.push_float(nb)
                self.emit("CMF$SS")
        else:
            self.int_compare(e.a, e.b)

    def int_compare(self, a, b):
        sa, nb, sb = self.simple_operand(a), self.imm_value(b), self.simple_operand(b)
        if sa and nb is not None:
            self.emit("CMI$%sI" % sa[0], sa[1], Ref("T", str(nb), "#%d" % nb))
        elif sa and sb:
            self.emit("CMI$%s%s" % (sa[0], sb[0]), sa[1], sb[1])
        elif sa and nb is None and not sb:
            self.push_int(b)
            self.emit("CMI$%sS" % sa[0], sa[1])
        else:
            self.push_int(a)
            if nb is not None:
                self.emit("CMI$SI", Ref("T", str(nb), "#%d" % nb))
            elif sb:
                self.emit("CMI$S" + sb[0], sb[1])
            else:
                self.push_int(b)
                self.emit("CMI$SS")

    def block(self, stmts):
        for st in stmts:
            self.stmt(st)

    def stmt(self, st):
        k = st.kind
        if k not in ("declare", "label", "common"):
            self.prealloc(st)
            pass
        if k == "label":
            if getattr(self, "owed_fln", False):
                self.owed_fln = False
                if self.pending_label is not None:
                    self.emit(None)
            self.place("L%d" % st.n)
            self.emit("LIN$", Ref("T", str(st.n), "#%d" % st.n))
            self.lastline = st.n
        elif k == "declare":
            for name, val in st.names:
                if st.const:
                    c = val.val if val.kind in ("num", "str") else self.imm_value(val)
                    if c is None and st.ty == "I" and self.all_const(val):
                        c = self.const_val(val)
                    self.declare(name, st.ty, c)
                    if st.ty == "S":
                        self.const_ref("S", c)
                elif name in st.dims:
                    self.declare_array(name, st.ty, st.dims[name])
                else:
                    self.declare(name, st.ty)
        elif k == "def":
            self.def_stmt(st)
        elif k == "common":
            blk = self.blocks.setdefault(st.block, [0, len(self.blocks)])
            for nm, ln, ty in st.items:
                if isinstance(ln, str):
                    cv = self.syms.get(ln)
                    if cv is None or cv.where != "C":
                        raise BP2Error("COMMON length %s is not a constant" % ln)
                    ln = cv.const
                if ty == "S":
                    if ln is None:
                        raise BP2Error("COMMON string %s needs a length" % nm)
                    size = ln + (ln & 1)
                    v = Var(nm, "S", "K")
                    v.ref = (st.block, blk[0], ln, self.cseq)
                    self.cseq += 1
                else:
                    size = 4 if ty in ("F", "L") else 2
                    v = Var(nm, ty, "G")
                    v.ref = "%s+%d" % (st.block, blk[0])
                self.syms[nm] = v
                blk[0] += size
        elif k == "extvar":
            for nm in st.names:
                self.syms[nm] = Var(nm, st.ty, "G")
        elif k == "external":
            old = self.syms.get(st.name)
            if old is None or old.where not in ("P", "R"):
                self.syms[st.name] = Var(st.name, st.ty, "X", const=(st.ekind, st.params))
        elif k == "assign":
            self.fix(st.target)
            if st.target.kind == "elem":
                a, r = self.elem_idx(st.target)
                self.emit(self.elem_op(a, "A"), r)
                self.assign(Ref("N", 0), a["ty"], st.e)
            else:
                dest, ty = self.dest_ref(st.target)
                self.assign(dest, ty, st.e)
        elif k == "if":
            end = self.label()
            lazy = getattr(self, "pending_loop_label", None)
            if lazy:
                self.loop_ends = getattr(self, "loop_ends", {})
                self.loop_ends[lazy] = None
                self.pending_loop_label = None
            if st.els:
                els = self.label()
                self.cond_false(st.cond, els)
                self.block(st.then)
                used_end = not (st.then and st.then[-1].kind in ("exit", "goto"))
                if used_end:
                    self.emit("BRA$", Ref("T", end))
                self.place(els)
                self.block(st.els)
                if st.els and st.els[-1].kind == "select":
                    self.owed_fln = False
                if used_end:
                    self.place(end)
            else:
                self.cond_false(st.cond, end)
                self.block(st.then)
                if st.then and st.then[-1].kind == "select":
                    self.owed_fln = False
                self.place(end)
            if lazy and isinstance(self.loop_ends.get(lazy), list) and self.loop_ends[lazy]:
                self.place(self.loop_ends[lazy][0])
        elif k == "for":
            self.for_loop(st)
        elif k == "while":
            top, end = self.label(), self.label()
            self.take_loop_label(end, top)
            self.place(top)
            self.fln()
            self.cond_false(st.cond, end)
            self.block(st.body)
            self.emit("BRA$", Ref("T", top))
            self.place(end)
            self.fln()
        elif k == "gosub":
            self.emit("GSU$", self.target(st.n))
        elif k == "goto":
            self.emit("BRA$", self.target(st.n))
        elif k == "alabel":
            self.place(self.alpha(st.name))
            self.owed_fln = True
            self.pending_loop_label = st.name
        elif k == "cause":
            self.push_int(st.e)
            self.emit("CER$")
        elif k == "resume":
            if st.target is None:
                self.emit("RSU$")
            else:
                self.emit("RSM$", self.target(st.target))
        elif k == "onerror":
            if st.mode == "goto":
                self.emit("OEG$", self.target(st.target))
            elif st.mode == "zero":
                self.emit("OEA$")
            else:
                self.emit("OGB$", Ref("E", 0))
        elif k == "return":
            self.emit("REG$")
        elif k == "print":
            self.print_stmt(st)
        elif k == "open":
            self.open_stmt(st)
        elif k == "get" or k == "put":
            self.push_int(st.fileno)
            self.emit("LGN$" if k == "get" else "LPN$", Ref("T", "0"))
        elif k == "select":
            self.select_stmt(st)
        elif k == "data":
            if getattr(self, "data_text", None) is not None:
                raise BP2Error("more than one DATA statement is not supported yet")
            self.data_text = st.text
        elif k == "restore":
            self.emit("RST$")
        elif k == "randomize":
            self.emit("RNZ$")
        elif k == "read":
            self.emit("IRD$")
            for it in st.items:
                self.fix(it)
                if it.kind == "elem":
                    a, r = self.elem_idx(it)
                    self.emit(self.elem_op(a, "A"), r)
                    ty = a["ty"]
                else:
                    dest, ty = self.dest_ref(it)
                    self.emit("RLI$P" if dest.kind == "P" else "RLI$M", dest)
                self.emit("IV%s$A" % {"I": "I", "F": "F", "S": "S"}[ty])
            self.emit("EOL$")
        elif k == "movefrom":
            self.push_int(st.fileno)
            self.emit("IMF$")
            tmp = None
            if st.cnt is not None:
                if st.cnt.kind != "name" or st.cnt.name != "RECOUNT":
                    raise BP2Error("MOVE FROM with a computed length is not supported yet")
                self.emit("RCT$")
                tmp = self.tmp_word("I")
                self.emit("MOI$SM", tmp)
            dest, ty = self.dest_ref(st.target)
            self.emit("RLI$P" if dest.kind == "P" else "RLI$M", dest)
            if tmp is not None:
                self.emit("MOI$MS", tmp)
            self.emit("FMS$" if tmp is not None else "MFS$")
            self.emit("EOL$")
        elif k == "moveto":
            self.push_int(st.fileno)
            self.emit("IMT$")
            self.push_str(st.e)
            self.emit("MTS$")
            self.emit("EOL$")
        elif k == "kill":
            if self.push_str_t(st.e) == "T":
                self.emit("CLI$S")
            self.emit("KIL$")
        elif k == "iterate":
            self.emit("BRA$", Ref("T", self.loop_tops[st.name]))
        elif k == "chain":
            self.push_str(st.e)
            self.emit("CLI$S")
            self.emit("CHN$")
        elif k == "reset":
            self.push_int(st.fileno)
            self.emit("RSR$")
        elif k == "lset":
            dest, ty = self.dest_ref(st.target)
            if ty != "S":
                raise BP2Error("LSET needs a string")
            if self.push_str_t(st.e) == "T":
                self.emit("CLI$S")
            self.emit("LSS$AM", dest)
        elif k == "sleep":
            self.push_int(st.e)
            self.emit("SLP$")
        elif k == "close":
            self.push_int(st.fileno)
            self.emit("RCL$")
        elif k == "linput":
            if st.fileno is None:
                self.emit("CLI$S")
                self.emit("LIS$")
                if st.prompt is not None:
                    self.emit("ILI$")
                    self.push_str(st.prompt)
                    self.emit("PVS$AI", Ref("T", st.pflag, "#" + st.pflag))
            else:
                self.push_int(st.fileno)
                self.emit("LIS$")
            self.fix(st.target)
            if st.target.kind == "elem":
                a, r = self.elem_idx(st.target)
                self.emit(self.elem_op(a, "A"), r)
            else:
                self.push_str(st.target)
            self.emit("IVS$A")
            self.emit("EOL$")
        elif k == "exit":
            self.exit_stmt(st)
        elif k == "call":
            self.call_stmt(st)
        elif k == "option":
            pass
        else:
            raise BP2Error("statement %s is not supported" % k)

    def drop_unused(self):
        """DEC allocates no storage for a declared variable that is never referenced"""
        used = {"M": set(), "S": set()}
        for _, op, args, _c in self.code:
            for r in args:
                if isinstance(r, Ref) and r.kind in used:
                    used[r.kind].add(r.key)
                elif isinstance(r, Ref) and r.kind == "R":
                    a = self.arrays[r.key]
                    used[a["kind"]].add(a["idx"])
        for kind, items, attr, cl in (("M", self.words, "words", self.wcls), ("S", self.strs, "strs", self.scls)):
            remap, keep = {}, []
            live = [i for i in range(len(items)) if i in used[kind]]
            live.sort(key=lambda i: (cl[i], i))
            for i in live:
                remap[i] = len(keep)
                keep.append(items[i])
            setattr(self, attr, keep)
            for a in self.arrays:
                if a["kind"] == kind and a["idx"] in remap:
                    a["new"] = remap[a["idx"]]
            done = set()
            for _, op, args, _c in self.code:
                for r in args:
                    if isinstance(r, Ref) and r.kind == kind and id(r) not in done:
                        done.add(id(r))
                        r.key = remap[r.key]
        for v in self.syms.values():
            pass

    def alpha(self, name):
        if name not in self.alphas:
            self.alphas[name] = self.label()
        return self.alphas[name]

    def target(self, t):
        """a GOTO/GOSUB/RESUME/ON ERROR target: a line number or a label name"""
        if re.match(r"^\d+$", t):
            return Ref("T", "L%d" % int(t))
        return Ref("T", self.alpha(t))

    def fln(self):
        self.owed_fln = False
        n = self.lastline if self.lastline is not None else 10
        self.emit("FLN$", Ref("T", str(n), "#%d" % n))

    def for_loop(self, st):
        v = self.syms[st.var]
        dest = self.var_ref(v)
        m = "P" if dest.kind == "P" else "M"
        step = self.imm_value(st.step) if st.step is not None else 1
        if step == 0:
            raise BP2Error("a STEP of zero is not supported")
        lc, sc = self.imm_value(st.b), self.imm_value(st.a)
        if step is None:
            return self.for_loop_var_step(st, dest, m, lc)
        if lc is not None:
            lim = self.const_ref("I", lc)
        else:
            lim = getattr(st, "limtmp", None)
            if lim is None:
                lim = self.tmp_word("I", True)
                self.wcls[lim.key] = 1
            self.assign_loop_tmp(lim, st.b)
        self.assign(dest, "I", st.a)
        top, nxt, end = self.label(), self.label(), self.label()
        self.take_loop_label(end, nxt)
        if lc is not None and sc is not None:
            if (step > 0 and sc > lc) or (step < 0 and sc < lc):
                raise BP2Error("a loop that never runs is not supported yet")
        else:
            if lc is not None:
                self.emit("CMI$%sI" % m, dest, Ref("T", str(lc), "#%d" % lc))
            else:
                self.emit("CMI$%sM" % m, dest, lim)
            self.emit("BGT$" if step > 0 else "BLT$", Ref("T", end))
        self.place(top)
        self.fln()
        self.block(st.body)
        self.place(nxt)
        self.fln()
        if step == 1:
            self.emit("NII$" + m, dest, lim, Ref("T", top))
            self.emit("DCI$" + m, dest)
        elif step == -1:
            self.emit("NDI$" + m, dest, lim, Ref("T", top))
            self.emit("ICI$" + m, dest)
        else:
            self.emit("NVI$" + m, self.const_ref("I", step), dest, lim, Ref("T", top))
            self.emit("SUI$I" + m, Ref("T", str(step), "#%d" % step), dest)
        self.place(end)
        self.fln()

    loop_tmp = False

    def assign_loop_tmp(self, tmp, e):
        """FOR limits and steps are built on the stack and moved into their temporary"""
        self.loop_tmp = True
        try:
            self.assign(tmp, "I", e)
        finally:
            self.loop_tmp = False

    def for_loop_var_step(self, st, dest, m, lc):
        """FOR with a STEP that is not a constant: the step and a variable limit live in temporaries,
        the loop variable starts at start-step, and NVI$ adds the step and tests the sign at run time"""
        stp = getattr(st, "steptmp", None)
        if stp is None:
            stp = self.tmp_word("I", True)
            self.wcls[stp.key] = 1
        if lc is not None:
            lim = self.const_ref("I", lc)
        else:
            lim = getattr(st, "limtmp", None)
            if lim is None:
                lim = self.tmp_word("I", True)
                self.wcls[lim.key] = 1
        self.assign_loop_tmp(stp, st.step)
        if lc is None:
            self.assign_loop_tmp(lim, st.b)
        self.assign(dest, "I", st.a)
        top, nxt, end = self.label(), self.label(), self.label()
        self.take_loop_label(end, nxt)
        self.emit("SUI$M" + m, stp, dest)
        self.emit("NVI$" + m, stp, dest, lim, Ref("T", top))
        self.emit("BRA$", Ref("T", end))
        self.place(top)
        self.fln()
        self.block(st.body)
        self.place(nxt)
        self.fln()
        self.emit("NVI$" + m, stp, dest, lim, Ref("T", top))
        self.emit("SUI$M" + m, stp, dest)
        self.place(end)
        self.fln()

    def open_stmt(self, st):
        cl = st.cl
        w1 = {None: 0, "INPUT": 2, "OUTPUT": 1}[st.mode]
        w2 = w3 = rtype = 0
        if "ORGANIZATION" in cl:
            org, sub = cl["ORGANIZATION"]
            if org != "SEQUENTIAL":
                raise BP2Error("ORGANIZATION %s is not supported" % org)
            w1 |= 512
            if sub == "VARIABLE":
                w2 |= 512
            elif sub == "FIXED":
                w2 |= 256
            elif sub:
                raise BP2Error("ORGANIZATION SEQUENTIAL %s is not supported" % sub)
        w2 |= {None: 0, "READ": 3, "APPEND": 5}[cl.get("ACCESS")]
        w3 = {None: 0, "READ": 3, "MODIFY": 1}[cl.get("ALLOW")]
        rtype = {None: 0, "NONE": 3, "ANY": 4}[cl.get("RECORDTYPE")]

        def value(e):
            n = self.imm_value(e)
            if n is None and self.all_const(e):
                n = ((self.const_val(e) + 32768) & 0xFFFF) - 32768
            if n is not None:
                return self.const_ref("I", n)
            sm = self.simple_operand(e)
            if sm and sm[0] == "P":
                tmp = self.tmp_word("I", True)
                self.emit("MOI$PM", sm[1], tmp)
                return tmp
            if sm:
                return sm[1]
            raise BP2Error("OPEN needs a constant or simple variable here")
        fileref = value(st.fileno)
        rs = value(cl["RECORDSIZE"]) if "RECORDSIZE" in cl else "0"
        fs = value(cl["FILESIZE"]) if "FILESIZE" in cl else "0"
        ext = value(cl["EXTENDSIZE"]) if "EXTENDSIZE" in cl else "0"
        ee = st.name
        while ee.kind == "paren":
            ee = ee.a
        if ee.kind == "str":
            nameref = self.const_ref("S", ee.val)
        elif ee.kind == "name" and self.syms[ee.name].where in ("S", "K"):
            nameref = self.var_ref(self.syms[ee.name])
        elif ee.kind == "name" and self.syms[ee.name].where == "C" and self.syms[ee.name].ty == "S":
            nameref = self.const_ref("S", self.syms[ee.name].const)
        else:
            nameref = self.tmp_str(True)
            if ee.kind == "name" and self.syms[ee.name].ty == "S":
                src = self.str_src(ee)
                self.emit("MOS$%sM" % src[0], src[1], nameref)
            else:
                self.push_str(ee)
                self.emit("MOS$SM", nameref)
        defname = "0"
        if "DEFAULTNAME" in cl:
            de = cl["DEFAULTNAME"]
            while de.kind == "paren":
                de = de.a
            if de.kind == "str":
                defname = self.const_ref("S", de.val)
            elif de.kind == "name" and self.syms[de.name].where in ("S", "K"):
                defname = self.var_ref(self.syms[de.name])
            elif de.kind == "name" and self.syms[de.name].where == "C" and self.syms[de.name].ty == "S":
                defname = self.const_ref("S", self.syms[de.name].const)
            else:
                defname = self.tmp_str(True)
                if de.kind == "name" and self.syms[de.name].ty == "S":
                    src = self.str_src(de)
                    self.emit("MOS$%sM" % src[0], src[1], defname)
                else:
                    self.push_str(de)
                    self.emit("MOS$SM", defname)
        mapname, maplen = "0", "0"
        if "MAP" in cl:
            mapname = cl["MAP"]
            if mapname not in self.blocks:
                raise BP2Error("MAP %s is not defined" % mapname)
            maplen = self.tmp_word()
            self.emit("MOI$IM", Ref("T", str(self.blocks[mapname][0]), "#%d" % self.blocks[mapname][0]), maplen)
        ops = [w1, w2, w3, rtype, fileref, nameref, mapname, rs, maplen, fs, 0, 0, 0, 0, 0, defname, ext,
               cl.get("USEROPEN", 0)]
        ops = [o if isinstance(o, Ref) else Ref("T", str(o)) for o in ops]
        self.emit("ROP$", *ops)

    def alloc_defs(self, body):
        """DEF parameters and results get the highest storage, last DEF first"""
        defs = [st for st in body if st.kind == "def"]
        for st in body:
            if st.kind == "external" and st.name not in self.syms:
                self.syms[st.name] = Var(st.name, st.ty, "X", const=(st.ekind, st.params))
        for st in body:
            if st.kind == "declare" and st.const and st.ty != "S":
                for name, val in st.names:
                    c = val.val if val.kind == "num" else self.imm_value(val)
                    if c is None and st.ty == "I" and self.all_const(val):
                        c = self.const_val(val)
                    if c is not None and name not in self.syms:
                        self.declare(name, st.ty, c)
        for st in reversed(defs):
            st.saved = []
            self.find_fors(st.body, st)
            st.pvars = []
            for nm, pt in reversed(st.params):
                st.pvars.append(self.def_var(nm, pt))
            st.rvar = self.def_var(st.name, st.ty)
        self.defs_seen = {st.name: st for st in defs}

    def find_fors(self, nodes, st):
        """the argument and loop-limit temporaries of a DEF body are allocated with the DEF and are
        saved and restored around each call"""
        for n in nodes:
            if not isinstance(n, Node):
                continue
            before = len(self.words)
            self.prealloc(n, True)
            for k in range(before, len(self.words)):
                if self.words[k][0] == ".TMP" and self.words[k][1] == 2:
                    st.saved.append(Ref("M", k, ".TMP"))
            if n.kind == "for" and n.step is not None and self.imm_value(n.step) is None:
                tmp = self.tmp_word("I", True)
                n.steptmp = tmp
                st.saved.append(tmp)
            if n.kind == "for" and self.imm_value(n.b) is None:
                tmp = self.tmp_word("I", True)
                n.limtmp = tmp
                st.saved.append(tmp)
            for key in ("body", "then", "els"):
                sub = getattr(n, key, None)
                if isinstance(sub, list):
                    self.find_fors(sub, st)
            for _vals, body in getattr(n, "cases", []) or []:
                self.find_fors(body, st)

    def def_var(self, name, ty):
        if ty == "S":
            self.strs.append(name)
            self.scls.append(0)
            return Var(name, "S", "S", index=len(self.strs) - 1)
        return Var(name, ty, "M", index=self.new_word(name, ty, 0))

    def def_stmt(self, st):
        skip, endl = self.label(), self.label()
        fl = "F%d" % self.labels
        self.emit("BRA$", Ref("T", skip))
        self.place(fl)
        pairs = []
        for v in st.pvars:
            pairs += [Ref("T", "6" if v.ty == "S" else "4" if v.ty in ("L", "F") else "2"), self.var_ref(v)]
        if pairs:
            first = pairs[0]
            tjk = len(self.code)
            fsz = str(int(first.key) + 512 * len(st.saved))
            self.emit("TJK$", Ref("T", "1\t,%s" % fsz), *(pairs[1:] + [Ref("T", "0")]))
        else:
            tjk = len(self.code)
            self.emit("TJK$", Ref("T", "1"), Ref("T", str(512 * len(st.saved)), "#0"))
        outer_levels, self.def_levels = getattr(self, "def_levels", []), []
        for t in reversed(st.saved):
            self.emit("MOI$MS", t)
        self.emit("OGS$", Ref("T", endl))
        res = self.var_ref(st.rvar)
        if st.ty == "S":
            self.emit("CLF$S")
            self.emit("MOS$SM", res)
        elif st.ty == "F":
            self.emit("CLF$M", res)
        else:
            self.emit("CLI$M", res)
        self.fln()
        saved_def = (getattr(self, "cur_def", None), getattr(self, "cur_def_exit", None))
        self.cur_def, self.cur_def_exit = st, None
        saved = {}
        for v in list(st.pvars) + [st.rvar]:
            saved[v.name] = self.syms.get(v.name)
            self.syms[v.name] = v
        self.block(st.body)
        for k2, v in saved.items():
            if v is None:
                del self.syms[k2]
            else:
                self.syms[k2] = v
        if self.cur_def_exit is not None:
            self.place(self.cur_def_exit)
            self.fln()
        self.cur_def, self.cur_def_exit = saved_def
        self.ndefs = getattr(self, "ndefs", 0) + 1
        level = self.ndefs
        self.def_levels = outer_levels
        if level != 1:
            lab, op, args, cm = self.code[tjk]
            if pairs:
                args[0] = Ref("T", "%d\t,%s" % (level, fsz))
            else:
                args[0] = Ref("T", str(level))
        self.place(endl)
        for t in st.saved:
            self.emit("MOI$SM", t)
        if pairs:
            self.emit("USE$", Ref("T", pairs[0].key), *(pairs[1:] + [Ref("T", "0")]))
        self.emit("EDS$M" if st.ty == "S" else "EDF$M" if st.ty == "F" else "EDI$M", res)
        self.place(skip)
        self.fln()
        self.syms[st.name] = Var(st.name, st.ty, "D", const=(fl, [v.ty for v in reversed(st.pvars)], level))

    def def_call(self, e):
        v = self.syms[e.name]
        fl, ptys, lvl = v.const
        if getattr(self, "def_levels", None) is not None:
            self.def_levels.append(lvl)
        for a, pty in zip(e.args, ptys):
            if pty == "S":
                ee = a
                while ee.kind == "paren":
                    ee = ee.a
                if ee.kind in ("str", "name"):
                    src = self.str_src(ee)
                    self.emit("MOS$%sS" % src[0], src[1])
                else:
                    self.push_str(ee)
            elif pty == "F":
                self.push_float(a)
            elif pty == "L":
                self.push_long(a)
            else:
                self.push_int(a)
        self.emit("DCL$", Ref("T", fl))

    def print_stmt(self, st):
        if st.fileno is not None:
            self.push_int(st.fileno)
        else:
            self.emit("CLI$S")
        if getattr(st, "using", None) is not None:
            if self.push_str(st.using) == "T":
                self.emit("CLI$S")
            self.emit("IPU$")
            for it in st.items:
                t = self.type_of(it)
                if t == "S":
                    if self.push_str(it) == "T":
                        self.emit("CLI$S")
                    self.emit("PUS$A")
                elif t == "F":
                    self.push(it, "F")
                    self.emit("PUF$S")
                else:
                    self.push_int(it)
                    self.emit("PUI$S")
            self.emit("EPU$", Ref("T", "0" if st.nl else "-1", "#0" if st.nl else "#-1"))
            return
        self.emit("IPT$")
        items = st.items
        if not items:
            items = [Node("str", val="")]
        for i, it in enumerate(items):
            last = i == len(items) - 1
            flag = Ref("T", "0" if last and st.nl else "-1", "#0" if last and st.nl else "#-1")
            t = self.type_of(it)
            if t == "S":
                if self.is_ext_call(it):
                    self.push_str_t(it)
                    self.emit("CLI$S")
                    self.emit("PVS$AI", flag)
                    continue
                self.push_str(it)
                if self.str_kind(it) == "T":
                    self.emit("CLI$S")
                self.emit("PVS$AI", flag)
            elif t == "F":
                self.push(it, "F")
                self.emit("PVF$SI", flag)
            elif t == "L":
                self.push_long(it)
                self.emit("PVL$SI", flag)
            else:
                self.push_int(it)
                self.emit("PVI$SI", flag)
        self.emit("EOL$")

    def select_stmt(self, st):
        sty = self.type_of(st.sel)
        if sty == "S":
            tmp = self.tmp_str()
            self.scls[tmp.key] = 1
            self.assign(tmp, "S", st.sel)
        else:
            tmp = self.tmp_word("I", True)
            self.wcls[tmp.key] = 1
            self.assign(tmp, "I", st.sel)
        end = self.label()
        for vals, body in st.cases:
            nxt = self.label()
            blab = self.label()
            if vals is None:
                self.place(blab)
                self.fln()
            else:
                for i, v in enumerate(vals):
                    last = i == len(vals) - 1
                    if sty == "S":
                        self.emit("RLI$M", tmp)
                        self.push_str(v)
                        self.emit("CMS$AA")
                    else:
                        n = self.imm_value(v)
                        if n is not None:
                            self.emit("CMI$MI", tmp, Ref("T", str(n), "#%d" % n))
                        else:
                            sm = self.simple_operand(v)
                            if sm:
                                self.emit("CMI$M" + sm[0], tmp, sm[1])
                            else:
                                self.push_int(v)
                                self.emit("CMI$MS", tmp)
                    self.emit("BNE$" if last else "BEQ$", Ref("T", nxt if last else blab))
                self.place(blab)
                self.fln()
            self.block(body)
            self.emit("BRA$", Ref("T", end))
            self.place(nxt)
        self.place(end)
        self.owed_fln = True

    def take_loop_label(self, end, cont=None):
        name = getattr(self, "pending_loop_label", None)
        if name:
            self.loop_ends = getattr(self, "loop_ends", {})
            self.loop_ends[name] = end
            self.loop_tops = getattr(self, "loop_tops", {})
            self.loop_tops[name] = cont
        self.pending_loop_label = None

    def exit_stmt(self, st):
        if st.what == "DEF":
            if st.e is not None:
                self.assign(self.var_ref(self.syms[self.cur_def.name]), self.cur_def.ty, st.e)
            if self.cur_def_exit is None:
                self.cur_def_exit = self.label()
            self.emit("BRA$", Ref("T", self.cur_def_exit))
            return
        if st.what in getattr(self, "loop_ends", {}):
            tgt = self.loop_ends[st.what]
            if tgt is None or isinstance(tgt, list):
                if tgt is None:
                    tgt = self.loop_ends[st.what] = []
                if not tgt:
                    tgt.append(self.label())
                self.emit("BRA$", Ref("T", tgt[0]))
                return
            self.emit("BRA$", Ref("T", tgt))
            return
        if st.what == "PROGRAM":
            if self.exit_label is None:
                self.exit_label = self.label()
            self.emit("BRA$", Ref("T", self.exit_label))
        elif st.what in ("FUNCTION", "SUB"):
            if st.e is not None:
                self.assign(self.result_ref(), self.u.ret, st.e)
            if self.exit_label is None:
                self.exit_label = self.label()
            self.emit("BRA$", Ref("T", self.exit_label))
        else:
            raise BP2Error("EXIT %s is not supported" % st.what)

    def call_stmt(self, st):
        self.call(st.name, st.args, stmt=True)

    BLOCKATTRS = ("then", "els", "body")

    def hoist_mods(self, node, root=None):
        """a MOD() operand of a larger expression is evaluated first into a temporary"""
        if not isinstance(node, Node):
            return
        for key in ("e", "a", "b"):
            v = getattr(node, key, None)
            while isinstance(v, Node) and v.kind == "paren":
                v = v.a
            if isinstance(v, Node) and v.kind == "call" and v.name == "MOD" and "MOD" not in self.syms \
                    and v is not root and not getattr(v, "root", False):
                v.root = True
                self.int_call(v)
                tmp = self.tmp_word("I", True)
                self.emit("MOI$SM", tmp)
                nm = ".MOD%d" % len(self.words)
                self.syms[nm] = Var(nm, "I", "M", index=tmp.key)
                setattr(node, key, Node("name", name=nm))

    def prealloc(self, node, words_only=False):
        """argument temporaries of EXTERNAL calls are allocated left to right, outer call first"""
        if isinstance(node, (list, tuple)):
            for x in node:
                self.prealloc(x, words_only)
            return
        if not isinstance(node, Node):
            return
        self.fix(node)
        if node.kind == "call" and node.name in self.syms and self.syms[node.name].where == "X":
            _ek, params = self.syms[node.name].const
            for i, a in enumerate(node.args):
                self.prealloc(a, words_only)
                pty, mode = params[i] if params and i < len(params) else ("I", None)
                if getattr(node, "stmt", False) and self.syms[node.name].ty is not None:
                    mode = None
                if words_only and pty == "S":
                    continue
                if getattr(a, "fixed", False):
                    continue
                if self.needs_pretmp(a, pty, mode):
                    a.pretmp = self.tmp_str(True) if pty == "S" else self.tmp_word(pty, True)
                    a.fixed = words_only
            return
        for key, v in list(node.__dict__.items()):
            if key not in self.BLOCKATTRS and isinstance(v, (Node, list, tuple)):
                self.prealloc(v, words_only)

    def needs_pretmp(self, a, pty, mode):
        self.fix(a)
        if a.kind == "elem" and not a.args:
            return False
        if pty == "S":
            ee = a
            while ee.kind == "paren":
                ee = ee.a
            return not (ee.kind == "name" and ee.name in self.syms and
                        self.syms[ee.name].where in ("M", "P", "S", "G", "K") and self.syms[ee.name].ty == "S")
        if mode == "VALUE":
            return False
        t = self.type_of(a)
        return not (t == pty and self.simple_operand(a))

    def temp_for(self, ty):
        return self.tmp_str() if ty == "S" else self.tmp_word(ty)

    def push_arg(self, a, pty, mode):
        """push one actual argument of an EXTERNAL routine"""
        t = self.type_of(a)
        if a.kind == "elem" and not a.args:
            ar = self.arrays[self.syms[a.name].index]
            for _ in ar["dims"]:
                self.emit("CLI$S")
            self.emit(self.elem_op(ar, "A"), self.arr_ref(a))
            return
        if pty == "S":
            ee = a
            while ee.kind == "paren":
                ee = ee.a
            if ee.kind == "elem":
                self.push_str(ee)
                tmp = getattr(a, "pretmp", None) or self.tmp_str(True)
                self.emit("MOS$AM", tmp)
                self.emit("RLI$M", tmp)
            elif ee.kind == "name" and self.syms[ee.name].where in ("M", "P", "S", "G", "K") and \
                    self.syms[ee.name].ty == "S":
                if mode == "REF":
                    src = self.str_src(ee)
                    self.emit("RSI$" + src[0], src[1])
                else:
                    self.push_str(ee)
            elif ee.kind in ("str", "name"):
                tmp = getattr(a, "pretmp", None) or self.tmp_str(True)
                src = self.str_src(ee)
                self.emit("MOS$%sM" % src[0], src[1], tmp)
                self.emit("RLI$M", tmp)
            elif self.is_ext_call(ee):
                while ee.kind == "paren":
                    ee = ee.a
                tmp = getattr(a, "pretmp", None) or self.tmp_str(True)
                rt = self.call(ee.name, ee.args)
                self.emit("MOS$MM", rt, tmp)
                self.emit("RLI$M", tmp)
            else:
                k = self.push_str(ee)
                tmp = getattr(a, "pretmp", None) or self.tmp_str(True)
                self.emit("MOS$SM", tmp)
                self.emit("RLI$M", tmp)
            return
        if mode == "VALUE":
            if pty == "F":
                self.push_float(a)
            else:
                self.push_int(a)
            return
        src = self.simple_operand(a) if t == pty else None
        if src:
            self.emit("RLI$" + src[0], src[1])
            return
        tmp = getattr(a, "pretmp", None) or self.tmp_word(pty, True)
        if pty == "I" and self.all_const(a):
            n = ((self.const_val(a) + 32768) & 0xFFFF) - 32768
            if n in (0, 1, -1):
                self.emit({0: "CLI$M", 1: "ONI$M", -1: "NOI$M"}[n], tmp)
            else:
                self.emit("MOI$IM", Ref("T", str(n), "#%d" % n), tmp)
            self.emit("RLI$M", tmp)
            return
        self.assign(tmp, pty, a)
        self.emit("RLI$M", tmp)

    def call(self, name, args, stmt=False):
        """CALL/function call of an EXTERNAL routine; returns the result temporary (or None).
        A function named in a CALL statement discards its result: DEC passes no result slot and
        every argument by reference, whatever the declared mode."""
        ext = self.syms.get(name)
        if ext is None or ext.where != "X":
            raise BP2Error("routine %s is not declared EXTERNAL" % name)
        ekind, params = ext.const
        if len(args) != len(params) and params:
            raise BP2Error("%s takes %d arguments, %d given" % (name, len(params), len(args)))
        n = 0
        for i in reversed(range(len(args))):
            pty, mode = params[i] if params else ("I", None)
            if stmt and ext.ty is not None:
                mode = None
            self.push_arg(args[i], pty, mode)
            n += 1
        tmp = None
        if ext.ty is not None and not stmt:
            tmp = self.temp_for(ext.ty)
            self.emit("RLI$M", tmp)
            n += 1
        self.emit("CAL$", Ref("T", str(n), "#%d" % n), Ref("T", name))
        return tmp

    def is_ext_call(self, e):
        self.fix(e)
        while e.kind == "paren":
            e = e.a
            self.fix(e)
        return e.kind == "call" and e.name in self.syms and self.syms[e.name].where == "X"


# ---------------------------------------------------------------- module text

PSECTS = """\t.PSECT\t$CODEI,RO,I,LCL,REL,CON
$CODEI:
\t.PSECT\t$CODE,RO,D,LCL,REL,CON
$CODE:
\t.PSECT\t$IDATA,RW,D,LCL,REL,CON
$IDATA:
\t.PSECT\t$PDATA,RO,D,LCL,REL,CON
$PDATA:
\t.PSECT\t$ARRAY,RW,D,LCL,REL,CON
$ARRAY:
\t.PSECT\t$TDATA,RW,D,LCL,REL,CON
$TDATA:
\t.PSECT\t$STRNG,RW,D,LCL,REL,CON
$STRNG:
\t.PSECT\t$FLAGR,RW,D,GBL,REL,CON
$FLAGR:
\t.PSECT\t$FLAGS,RW,D,GBL,REL,CON
$FLAGS:\t.BLKW\t1
\t.PSECT\t$FLAGT,RW,D,GBL,REL,CON
$FLAGT:
"""

MAINPSECTS = """\t.PSECT\t$$BP2,RW,D,GBL,REL,OVR
$$BP2:
\t$OTSVA==$$BP2
\t.PSECT\t$ICIO0,RW,D,GBL,REL,OVR
\t.GLOBL $ICIO0
\t.PSECT\t$ICIO1,RW,D,GBL,REL,OVR
$ICIO1:\t.BLKW\t4
\t.WORD\t$BOUTP\t\t; OUTPUT
\t.BLKW\t3
\t.WORD\t$BINPT\t\t; INPUT
\t.BLKW\t3
\t.WORD\t$BOP\t\t; BLOCK OPEN
\t.BLKW\t3
\t.WORD\t$BCL\t\t; BLOCK CLOSE
\t.BLKW\t3
\t.WORD\t$BREAD\t\t; BLOCK GET
\t.BLKW\t3
\t.WORD\t$BREAD\t\t; BLOCK GET
\t.BLKW\t3
\t.WORD\t$BOUTP\t\t; BLOCK PUT
\t.BLKW\t3
\t.WORD\t$BOUTP\t\t; BLOCK PUT
\t.BLKW\t23
\t.WORD\tULK$\t\t; UNLOCK
\t.BLKW\t7
"""


def pdp_float(x):
    import struct
    if x == 0:
        return 0, 0
    b = struct.unpack("<I", struct.pack("<f", x))[0]
    sign, exp, frac = b >> 31, (b >> 23) & 0xFF, b & 0x7FFFFF
    e = exp + 2
    return (sign << 15) | (e << 7) | (frac >> 16), frac & 0xFFFF


def prune_pool(g):
    """DEC emits no pdata for a literal that no instruction ends up using"""
    used = set()
    for _lab, _op, args, _c in g.code:
        for a in args:
            if isinstance(a, Ref) and a.kind == "D":
                used.add(a.key)
    keep = [i for i, (k, v) in enumerate(g.pool) if i in used or k != "S" or v == ""]
    if len(keep) == len(g.pool):
        return
    remap = {old: new for new, old in enumerate(keep)}
    seen = set()
    for _lab, _op, args, _c in g.code:
        for a in args:
            if isinstance(a, Ref) and a.kind == "D" and id(a) not in seen:
                seen.add(id(a))
                a.key = remap[a.key]
    g.pool = [g.pool[i] for i in keep]


def render(g, unit, title, ident, uses_io, endlab_override=None):
    prune_pool(g)
    nres = 1 if unit.kind == "FUNCTION" else 0
    nparam = nres + len(unit.params)
    # locals
    L = sum(sz for _, sz in g.words)
    base = 2 * nparam
    offs, acc = [], 0
    for _, sz in g.words:
        acc += sz
        offs.append(base + L - acc)
    nstr = len(g.strs)
    ssz = [g.ssize.get(nm, 4) for nm in g.strs]
    stroff = [sum(ssz[k + 1:]) for k in range(nstr)]
    sbytes = sum(ssz)
    # pdata layout: reverse order of first use
    sizes = []
    for kind, val in g.pool:
        sizes.append(2 if kind == "I" else 4 if kind in ("F", "C", "L") else 4 + (len(val) + 1) // 2 * 2)
    rank = {"I": 0, "F": 1, "L": 1, "S": 2, "C": 3}
    order = sorted(range(len(g.pool)), key=lambda i: (rank[g.pool[i][0]],
                                                      g.pool[i][1][3] if g.pool[i][0] == "C" else -i))
    live = [i for i, ar in enumerate(g.arrays) if "new" in ar]
    asz = sum(2 * (3 + len(g.arrays[i]["dims"])) for i in live)
    dt = getattr(g, "data_text", None)
    dwords = []
    if dt is not None:
        b = (dt + (" " if len(dt) % 2 else "")).encode("latin-1")
        dwords = ["\t.WORD\t%d" % (b[j] | (b[j + 1] << 8)) for j in range(0, len(b), 2)]
    paddr, a = {}, 2 * len(dwords)
    abase = None
    for i in order:
        if g.pool[i][0] == "C" and abase is None:
            abase = a
            a += asz
        paddr[i] = a
        a += sizes[i]
    if abase is None:
        abase = a
        a += asz
    pd, cd, cdb = list(dwords), [], []
    for i in order:
        kind, val = g.pool[i]
        if kind == "C":
            cd += ["\t.WORD\t%s+%d" % (val[0], val[1]), "\t.WORD\t%d" % val[2]]
            cdb.append((val[0], ["\t.WORD\t%s+%d" % (val[0], val[1]), "\t.WORD\t%d" % val[2]]))
        elif kind == "I":
            pd.append("\t.WORD\t%d" % (val & 0xFFFF))
        elif kind == "L":
            pd += ["\t.WORD\t%d" % (val & 0xFFFF), "\t.WORD\t%d" % ((val >> 16) & 0xFFFF)]
        elif kind == "F":
            w1, w2 = pdp_float(val)
            pd += ["\t.WORD\t%d" % w1, "\t.WORD\t%d" % w2]
        else:
            if val:
                pd += ["\t.WORD\t$PDATA+%d" % (paddr[i] + 4), "\t.WORD\t%d" % len(val)]
                b = val.encode("latin-1")
                for j in range(0, len(b), 2):
                    pd.append("\t.WORD\t%d" % (b[j] | ((b[j + 1] << 8) if j + 1 < len(b) else 0)))
            else:
                pd += ["\t.WORD\t0", "\t.WORD\t0"]

    # array descriptors follow the pool and the COMMON string descriptors
    adesc, ad, pos = {}, [], abase
    for i in reversed(live):
        ar = g.arrays[i]
        adesc[i] = pos
        ptr = ("$IDATA+%d" % offs[ar["new"]]) if ar["kind"] == "M" else ("$STRNG+%d" % stroff[ar["new"]])
        words = [str(len(ar["dims"])), str(g.ECODE[ar["ty"]])] + [str(d + 1) for d in reversed(ar["dims"])] + [ptr]
        ad += ["\t.WORD\t%s" % w if not w.startswith("$") else "\t%s" % w for w in words]
        pos += 2 * len(words)

    def txt(r):
        if isinstance(r, str):
            return r
        if r.kind == "T":
            return r.key
        if r.kind == "E":
            return endlab
        if r.kind == "P":
            return "$IDATA+%d" % r.key
        if r.kind == "M":
            return "$IDATA+%d" % offs[r.key]
        if r.kind == "S":
            return "$STRNG+%d" % stroff[r.key]
        if r.kind == "R":
            return "$PDATA+%d" % (adesc[r.key] + 4)
        if r.kind == "D":
            return "$PDATA+%d" % paddr[r.key]
        raise BP2Error("bad operand")

    out = ["\t.TITLE\t%s" % title, "\t.IDENT\t/%s/" % ident, "\t.RADIX\t10"]
    out.append(PSECTS.rstrip("\n"))
    if unit.kind == "PROGRAM":
        out.append(MAINPSECTS.rstrip("\n"))
    blocks = sorted(g.blocks.items(), key=lambda kv: kv[1][1])
    for bn, _bv in blocks:
        out += ["\t.PSECT\t%s,RW,D,GBL,REL,OVR" % bn, "%s:" % bn]
    out.append("\t.PSECT\t$PDATA")
    out += pd
    if blocks or ad:
        if ad:
            out.append("\t.PSECT\t$PDATA")
            out += ad
        for bn, bv in blocks:
            mine = [x for x in cdb if x[0] == bn]
            if mine:
                out.append("\t.PSECT\t$PDATA")
                for _bn, lines in mine:
                    out += lines
            out += ["\t.PSECT\t%s" % bn, "\t.BLKW\t%d" % ((bv[0] + 1) // 2)]
    out += ["\t.PSECT\t$STRNG"]
    if nstr:
        out.append("\t.BLKW\t%d" % (sbytes // 2))
    out += ["\t.PSECT\t$ARRAY", "\t.PSECT\t$IDATA"]
    if nparam + L // 2:
        out.append("\t.BLKW\t%d" % (nparam + L // 2))
    if unit.kind == "PROGRAM":
        out += [";", "; LINE TABLE", ";", "\t.PSECT\t$$BP2 ", "\t.WORD\t0", "\t.BLKW\t400"]
    out += ["", "", "", "", "\t.PSECT\t$CODEI"]
    name6 = (unit.name + "      ")[:6]
    if unit.kind == "PROGRAM":
        out += ["\tMOV\tR4,-(SP)", "\tMOV\t#$CODE,R4", "\tJMP\t$INITM", "\t.PSECT\t$CODE ", "\t.WORD\t10$", "\t.LIMIT",
                "\t.WORD\t$$BP2", "\t.WORD\t$FLAGR,$FLAGT-$FLAGR", "\t.WORD\t0", "\t.WORD\t$ICIO1", "\t.WORD\t0"]
    else:
        out += ["%s::" % unit.name, "\tMOV\tR4,-(SP)", "\tMOV\t#$CODE,R4", "\tJMP\t$INITS", "\t.PSECT\t$CODE ",
                "\t.WORD\t10$", "\t.WORD\t$FLAGS", "\t.WORD\t$IDATA,%d" % nparam, "\t.WORD\t0"]
    out += ["10$:\t.WORD\t20$", "\t.WORD\t$PDATA,$PDATA+%d" % (2 * len(dwords)), "\t.WORD\t$IDATA+%d,%d" % (base, L // 2),
            "\t.WORD\t$STRNG,%d" % (sbytes // 2), "\t.WORD\t$TDATA,$ARRAY,0", "\t.ASCII\t/%s/" % name6, "20$:"]
    endlab = "T%d" % (g.labels + 1)
    if unit.kind != "PROGRAM":
        out.append("\tOGS$\t,%s" % endlab)
    out.append("")
    for label, op, args, cmt in g.code:
        pre = "%s:" % label if label else ""
        if op is None:
            out.append(pre)
            continue
        if not args:
            out.append("%s\t%s" % (pre, op))
            continue
        out.append("%s\t%s\t,%s" % (pre, op, txt(args[0])))
        for r in args[1:]:
            out.append("\t\t %s" % txt(r))
    return out, endlab, txt


def compile_file(path, incdirs, variant=0):
    src = Source(path, incdirs, variant)
    title, ident = None, None
    lines = []
    for n, ln in src.lines:
        m = re.match(r'^\s*(?:\d+\s+)?%(TITLE|IDENT)\s+"([^"]*)"', ln, re.I)
        if m:
            if m.group(1).upper() == "TITLE":
                title = m.group(2)
            else:
                ident = m.group(2)
            continue
        lines.append((n, ln))
    S = Stmts(lines)
    if not S.more():
        raise BP2Error("empty source")
    n0, label0, toks0, _t0 = S.peek()
    unit = parse_unit_header(toks0, n0)
    implicit = unit is None
    if implicit:
        base = re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(os.path.basename(path))[0]).upper()[:6]
        unit = Unit("PROGRAM", base, None, [])
    else:
        S.i += 1
    stops = ("END FUNCTION", "END SUB", "END PROGRAM", "END")
    body = parse_block(S, stops)
    end_expr = None
    end_label = None
    if S.more():
        _, end_label, et, _t = S.peek()
        S.i += 1
        p = Parser(et, 0)
        p.take()
        if not p.done():
            what = p.take().val
            if what == "FUNCTION" and not p.done():
                end_expr = p.expr()
    if label0 is not None and not implicit:
        body.insert(0, Node("label", n=label0, line=n0))
    opts = {"const_int": False}
    for st in body:
        if st.kind == "option":
            t = [x.val for x in st.toks]
            if t[:2] == ["CONSTANT", "TYPE"] and "INTEGER" in t:
                opts["const_int"] = True
    g = StmtGen(unit, opts)
    nres = 1 if unit.kind == "FUNCTION" else 0
    if unit.kind == "FUNCTION":
        g.syms[unit.name] = Var(unit.name, unit.ret, "R")
    for i, (pn, pt) in enumerate(unit.params):
        g.add_param(pn, pt, 2 * (i + nres))
    segs, cur = [], []
    for st in body:
        if st.kind == "label" and cur:
            segs.append(cur)
            cur = []
        cur.append(st)
    if cur:
        segs.append(cur)
    segs.sort(key=lambda sg: sg[0].n if sg[0].kind == "label" else -1)
    body = [st for sg in segs for st in sg]
    g.alloc_defs(body)
    g.prepass(body)
    for v in g.prev_folds + g.cur_folds:
        g.const_ref("S", v)
    g.prev_folds, g.cur_folds = [], []
    g.block(body)
    if end_expr is not None:
        g.assign(g.result_ref(), unit.ret, end_expr)
    def end_line():
        if end_label is not None:
            if g.pending_label is not None:
                g.emit(None)
            g.place("L%d" % end_label)
            g.emit("LIN$", Ref("T", str(end_label), "#%d" % end_label))
        else:
            g.fln()
    if unit.kind == "PROGRAM":
        g.place(g.exit_label or g.label())
        end_line()
        g.emit("END$")
    elif g.exit_label:
        g.place(g.exit_label)
        end_line()
    elif end_label is not None:
        end_line()
    # fix the end label name: the generator allocates it last
    g.drop_unused()
    endlab = g.label()
    if unit.kind != "PROGRAM":
        g.place(endlab)
        g.emit("SBE$", Ref("T", "$FLAGS"), Ref("T", "$STRNG"), Ref("T", str(sum(g.ssize.get(nm, 4) for nm in g.strs) // 4)))
    nm = (title or unit.name)
    t6 = unit.name if unit.kind == "PROGRAM" else (title or unit.name)
    out, _, _ = render_final(g, unit, (unit.name if unit.kind != "PROGRAM" else unit.name)[:6], endlab, ident or "")
    return "\n".join(out) + "\n\t.END" + ("\t$CODEI" if unit.kind == "PROGRAM" else "") + "\n"


def render_final(g, unit, title, endlab, ident):
    # render() computes the OGS$ label itself; make it agree with the label used for SBE$
    old = g.labels
    g.labels = int(endlab[1:]) - 1
    out, _, txt = render(g, unit, title, (ident + "      ")[:6] if ident else "", True)
    g.labels = old
    return out, endlab, txt


def main(argv=None):
    ap = argparse.ArgumentParser(description="BASIC-PLUS-2 to threaded-code MACRO-11")
    ap.add_argument("source")
    ap.add_argument("-I", dest="inc", action="append", default=[])
    ap.add_argument("-o", dest="out")
    ap.add_argument("--variant", type=int, default=0, help="the /VARIANT:n value (%%VARIANT)")
    a = ap.parse_args(argv)
    try:
        text = compile_file(a.source, a.inc, a.variant)
    except BP2Error as e:
        sys.stderr.write("bp2c: %s\n" % e)
        return 1
    if a.out:
        open(a.out, "w").write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
