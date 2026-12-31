#define PARSE__C

#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <ctype.h>

#include "parse.h"                     /* my own definitions */

#include "util.h"
#include "rad50.h"
#include "assemble_globals.h"


/* skipwhite - used everywhere to advance a char pointer past spaces */

char           *skipwhite(
    char *cp)
{
    /* A form feed is white space: library macros (EXEMC's EPKDF$) carry
       lines that hold nothing but one. */
    while (*cp == ' ' || *cp == '\t' || *cp == '\f')
        cp++;
    return cp;
}

/* skipdelim - used everywhere to advance between tokens.  Whitespace
   and one comma are allowed delims. */

char           *skipdelim(
    char *cp)
{
    cp = skipwhite(cp);
    if (*cp == ',')
        cp = skipwhite(cp + 1);
    return cp;
}

/* Parses a string from the input stream. */
/* If not bracketed by <...> or ^/.../, then */
/* the string is delimited by trailing comma or whitespace. */
/* Allows nested <>'s */

char           *getstring(
    char *cp,
    char **endp)
{
    int             len;
    int             start;
    char           *str;

    if (!brackrange(cp, &start, &len, endp)) {
        start = 0;
        len = strcspn(cp, " \t\n,;");
        if (endp)
            *endp = cp + len;
    }

    str = memcheck(malloc(len + 1));
    memcpy(str, cp + start, len);
    str[len] = 0;

    return str;
}

/* get_fspec - read a file specification.

   getstring stops at a comma because a comma separates macro arguments.
   A file specification has no arguments, and a DEC directory or UIC
   clause is written [group,member], so the comma is part of the name:
   reading ".INCLUDE /LB:[11,10]RSXMC/" with getstring handed back
   "/LB:[11", which no host file can ever match.  Everything up to
   whitespace or a comment terminates the spec instead.

   The quoted forms are still honoured -- <...> and ^X both nest -- so
   a spec written .INCLUDE <...> keeps working. */

char           *get_fspec(
    char *cp,
    char **endp)
{
    int             len;
    int             start;
    char           *str;

    if (*cp == '"' && strchr(cp + 1, '"') != NULL) {
        /* .INCLUDE "file": a quoted specification, delimited like the
           slash form.  The quotes are not part of the name. */
        start = 1;
        len = (int) (strchr(cp + 1, '"') - (cp + 1));
        if (endp)
            *endp = cp + len + 2;
        /* Hand it back as /file/ so it is looked up like the slash form:
           beside the including file, then the -I list, then here. */
        str = memcheck(malloc(len + 3));
        str[0] = '/';
        memcpy(str + 1, cp + start, len);
        str[len + 1] = '/';
        str[len + 2] = 0;
        return str;
    } else if (!brackrange(cp, &start, &len, endp)) {
        start = 0;
        len = strcspn(cp, " \t\n;");
        if (endp)
            *endp = cp + len;
    }

    str = memcheck(malloc(len + 1));
    memcpy(str, cp + start, len);
    str[len] = 0;

    return str;
}

/* Get what would be the operation code from the line.  */
/* Used to find the ends of streams without evaluating them, like
   finding the closing .ENDM on a macro definition */

SYMBOL         *get_op(
    char *cp,
    char **endp)
{
    int             local;
    char           *label;
    SYMBOL         *op;

    cp = skipwhite(cp);
    if (EOL(*cp))
        return NULL;

    label = get_symbol(cp, &cp, &local);
    if (label == NULL)
        return NULL;                   /* No operation code. */

    cp = skipwhite(cp);
    if (*cp == ':') {                  /* A label definition? */
        cp++;
        if (*cp == ':')
            cp++;                      /* Skip it */
        free(label);
        label = get_symbol(cp, &cp, NULL);
        if (label == NULL)
            return NULL;
    }

    op = lookup_sym(label, &system_st);
    free(label);

    if (endp)
        *endp = cp;

    return op;
}



/* Does this expression mention a register?  Such an operand ("2+R0") is not
   a valid PDP-11 operand -- the manual defines only Rn, (Rn), (Rn)+, -(Rn)
   and X(Rn) -- but DEC's MACRO folds the expression down and ORs the result
   into the mode field anyway.  Match it, so that listings of macro-generated
   operands agree. */

static int tree_has_register(
    EX_TREE *tp)
{
    if (tp == NULL)
        return FALSE;

    switch (tp->type) {
    case EX_SYM:
    case EX_TEMP_SYM:
    case EX_UNDEFINED_SYM:
        return tp->data.symbol != NULL
            && tp->data.symbol->section != NULL
            && tp->data.symbol->section->type == SECTION_REGISTER;

    case EX_COM:
    case EX_NEG:
        return tree_has_register(tp->data.child.left);

    case EX_ADD:
    case EX_SUB:
    case EX_MUL:
    case EX_DIV:
    case EX_AND:
    case EX_OR:
        return tree_has_register(tp->data.child.left)
            || tree_has_register(tp->data.child.right);

    default:
        return FALSE;
    }
}

/* Fold an expression that mentions a register down to a constant.  A register
   contributes its number, so "3+R1" folds to 4.  Returns FALSE if anything
   else is in the tree -- a plain symbol, an undefined symbol -- in which case
   the caller must fall back on a relocatable operand. */

static int fold_reg_value(
    EX_TREE *tp,
    unsigned *out)
{
    unsigned        left, right;

    if (tp == NULL) {
        *out = 0;
        return TRUE;
    }

    switch (tp->type) {
    case EX_LIT:
        *out = tp->data.lit;
        return TRUE;

    case EX_SYM:
    case EX_TEMP_SYM:
    case EX_UNDEFINED_SYM:
        if (!tree_has_register(tp))
            return FALSE;
        *out = tp->data.symbol->value;
        return TRUE;

    case EX_COM:
        if (!fold_reg_value(tp->data.child.left, &left))
            return FALSE;
        *out = ~left;
        return TRUE;

    case EX_NEG:
        if (!fold_reg_value(tp->data.child.left, &left))
            return FALSE;
        *out = (unsigned) -(int) left;
        return TRUE;

    case EX_ADD:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        *out = left + right;
        return TRUE;

    case EX_SUB:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        *out = left - right;
        return TRUE;

    case EX_MUL:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        *out = left * right;
        return TRUE;

    case EX_DIV:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        if (right == 0)
            return FALSE;
        *out = left / right;
        return TRUE;

    case EX_AND:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        *out = left & right;
        return TRUE;

    case EX_OR:
        if (!fold_reg_value(tp->data.child.left, &left)
            || !fold_reg_value(tp->data.child.right, &right))
            return FALSE;
        *out = left | right;
        return TRUE;

    default:
        return FALSE;
    }
}

/* get_mode - parse a general addressing mode. */

int get_mode(
    char *cp,
    char **endp,
    ADDR_MODE *mode)
{
    EX_TREE        *value;

    mode->offset = NULL;
    mode->rel = 0;
    mode->type = 0;

    cp = skipwhite(cp);

    /* @ means "indirect," sets bit 3 */
    if (*cp == '@') {
        cp++;
        mode->type |= 010;
    }

    /* Immediate modes #imm and @#imm */
    if (*cp == '#') {
        cp++;
        mode->type |= 027;
        mode->offset = parse_expr(cp, 0);
        if (endp)
            *endp = mode->offset->cp;
        return TRUE;
    }

    /* Check for -(Rn) */

    if (*cp == '-') {
        char           *tcp = skipwhite(cp + 1);

        if (*tcp++ == '(') {
            unsigned        reg;

            /* It's -(Rn) */
            value = parse_expr(tcp, 0);
            reg = get_register(value);
            if (reg == NO_REG || (tcp = skipwhite(value->cp), *tcp++ != ')')) {
                free_tree(value);
                return FALSE;
            }
            mode->type |= 040 | reg;
            if (endp)
                *endp = tcp;
            free_tree(value);
            return TRUE;
        }
    }

    /* Check for (Rn) */
    if (*cp == '(') {
        char           *tcp;
        unsigned        reg;

        value = parse_expr(cp + 1, 0);
        reg = get_register(value);

        if (reg == NO_REG || (tcp = skipwhite(value->cp), *tcp++ != ')')) {
            free_tree(value);
            return FALSE;
        }

        tcp = skipwhite(tcp);
        if (*tcp == '+') {
            tcp++;                     /* It's (Rn)+ */
            if (endp)
                *endp = tcp;
            mode->type |= 020 | reg;
            free_tree(value);
            return TRUE;
        }

        if (mode->type == 010) {       /* For @(Rn) there's an implied 0 offset */
            mode->offset = new_ex_lit(0);
            mode->type |= 060 | reg;
            free_tree(value);
            if (endp)
                *endp = tcp;
            return TRUE;
        }

        mode->type |= 010 | reg;       /* Mode 10 is register indirect as
                                          in (Rn) */
        free_tree(value);
        if (endp)
            *endp = tcp;
        return TRUE;
    }

    /* Modes with an offset */

    mode->offset = parse_expr(cp, 0);

    cp = skipwhite(mode->offset->cp);

    if (*cp == '(') {
        unsigned        reg;

        /* indirect register plus offset */
        value = parse_expr(cp + 1, 0);
        reg = get_register(value);
        if (reg == NO_REG || (cp = skipwhite(value->cp), *cp++ != ')')) {
            free_tree(value);
            return FALSE;              /* Syntax error in addressing mode */
        }

        mode->type |= 060 | reg;

        free_tree(value);

        if (endp)
            *endp = cp;
        return TRUE;
    }

    /* Plain old expression. */

    if (endp)
        *endp = cp;

    /* It might be a register, though. */
    if (mode->offset->type == EX_SYM) {
        SYMBOL         *sym = mode->offset->data.symbol;

        if (sym->section->type == SECTION_REGISTER) {
            free_tree(mode->offset);
            mode->offset = NULL;
            mode->type |= sym->value;
            return TRUE;
        }
    }

    /* An expression that mentions a register is not a legal operand, but DEC
       ORs its folded value into the mode field and emits no extension word.
       A bare expression (MOV 2,R1) is *not* like this -- it stays an address
       -- so the register test has to gate this. */

    if (tree_has_register(mode->offset)) {
        unsigned        value;

        if (fold_reg_value(mode->offset, &value)) {
            mode->type |= value;
            free_tree(mode->offset);
            mode->offset = NULL;
            return TRUE;
        }
    }

    /* It's either 067 (PC-relative) or 037 (absolute) mode, depending */
    /* on user option. */

    if (mode->type & 010) {            /* Have already noted indirection? */
        mode->type |= 067;             /* If so, then PC-relative is the only
                                          option */
        mode->rel = 1;                 /* Note PC-relative */
    } else if (enabl_ama) {            /* User asked for absolute adressing? */
        mode->type |= 037;             /* Give it to him. */
    } else {
        mode->type |= 067;             /* PC-relative */
        mode->rel = 1;                 /* Note PC-relative */
    }

    return TRUE;
}

/* Parse PDP-11 64-bit floating point format. */
/* Give a pointer to "size" words to receive the result. */
/* Note: there are probably degenerate cases that store incorrect
   results.  For example, I think rounding up a FLT2 might cause
   exponent overflow.  Sorry. */
/* Note also that the full 49 bits of precision probably aren't
   available on the source platform, given the widespread application
   of IEEE floating point formats, so expect some differences.  Sorry
   again. */

int parse_float(
    char *cp,
    char **endp,
    int size,
    unsigned *flt)
{
    double          d;          /* value */
    double          frac;       /* fractional value */
    ulong64         ufrac;      /* fraction converted to 49 bit
                                   unsigned integer */
    int             i;          /* Number of fields converted by sscanf */
    int             n;          /* Number of characters converted by sscanf */
    int             sexp;       /* Signed exponent */
    unsigned        exp;        /* Unsigned excess-128 exponent */
    unsigned        sign = 0;   /* Sign mask */

    i = sscanf(cp, "%lf%n", &d, &n);
    if (i == 0)
        return 0;                      /* Wasn't able to convert */

    cp += n;
    if (endp)
        *endp = cp;

    if (d == 0.0) {
        flt[0] = flt[1] = flt[2] = flt[3] = 0;  /* All-bits-zero equals zero */
        return 1;                      /* Good job. */
    }

    frac = frexp(d, &sexp);            /* Separate into exponent and mantissa */
    if (sexp < -128 || sexp > 127)
        return 0;                      /* Exponent out of range. */

    exp = sexp + 128;                  /* Make excess-128 mode */
    exp &= 0xff;                       /* express in 8 bits */

    if (frac < 0) {
        sign = 0100000;                /* Negative sign */
        frac = -frac;                  /* fix the mantissa */
    }

    /* The following big literal is 2 to the 49th power: */
    ufrac = (ulong64) (frac * 72057594037927936.0);     /* Align fraction bits */

    /* Round from FLT4 to FLT2 */
    if (size < 4) {
        ufrac += 0x80000000;           /* Round to nearest 32-bit
                                          representation */

        if (ufrac > 0x200000000000) {  /* Overflow? */
            ufrac >>= 1;               /* Normalize */
            exp--;
        }
    }

    flt[0] = (unsigned) (sign | (exp << 7) | ((ufrac >> 48) & 0x7F));
    if (size > 1) {
        flt[1] = (unsigned) ((ufrac >> 32) & 0xffff);
        if (size > 2) {
            flt[2] = (unsigned) ((ufrac >> 16) & 0xffff);
            flt[3] = (unsigned) ((ufrac >> 0) & 0xffff);
        }
    }

    return 1;
}


/* The recursive-descent expression parser parse_expr. */

/* This parser was designed for expressions with operator precedence.
   However, MACRO-11 doesn't observe any sort of operator precedence.
   If you feel your source deserves better, give the operators
   appropriate precedence values right here. */

#define ADD_PREC 1
#define MUL_PREC 1
#define AND_PREC 1
#define OR_PREC 1

EX_TREE        *parse_unary(
    char *cp);                  /* Prototype for forward calls */

EX_TREE        *parse_binary(
    char *cp,
    char term,
    int depth)
{
    EX_TREE        *leftp,
                   *rightp,
                   *tp;

    leftp = parse_unary(cp);

    while (leftp->type != EX_ERR) {
        cp = skipwhite(leftp->cp);

        if (*cp == term)
            return leftp;

        switch (*cp) {
        case '+':
            if (depth >= ADD_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, ADD_PREC);
            tp = new_ex_tree();
            tp->type = EX_ADD;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        case '-':
            if (depth >= ADD_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, ADD_PREC);
            tp = new_ex_tree();
            tp->type = EX_SUB;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        case '*':
            if (depth >= MUL_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, MUL_PREC);
            tp = new_ex_tree();
            tp->type = EX_MUL;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        case '/':
            if (depth >= MUL_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, MUL_PREC);
            tp = new_ex_tree();
            tp->type = EX_DIV;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        case '!':
            if (depth >= OR_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, 2);
            tp = new_ex_tree();
            tp->type = EX_OR;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        case '&':
            if (depth >= AND_PREC)
                return leftp;

            rightp = parse_binary(cp + 1, term, AND_PREC);
            tp = new_ex_tree();
            tp->type = EX_AND;
            tp->data.child.left = leftp;
            tp->data.child.right = rightp;
            tp->cp = rightp->cp;
            leftp = tp;
            break;

        default:
            /* Some unknown character.  Let caller decide if it's okay. */

            return leftp;
        }                              /* end switch */
    }                                  /* end while */

    /* Can't be reached except by error. */
    return leftp;
}

/* Whether cp begins with a local symbol, "n$" as LR 3.5 defines it.

   parse_unary needs this and nothing more: a local symbol starts with
   a digit exactly as a number does, so the numeric branch has to
   step aside for one and only one.

   It used to ask get_symbol instead, and get_symbol does not answer
   that question.  It counts a leading digit as two and subtracts one
   for every character that is not a digit, then reports "symbol" for
   anything left at zero or below -- so a token carrying two or more
   non-digits comes back as a symbol whatever it is.  "^X0D76A" has
   two of them, D and A, and so was handed to the symbol path as a
   symbol named 0D76A rather than as the number 55146.  That is the
   "Complex expression cannot be assigned to a symbol" on every T
   constant in md5.mac, and the same for sha1, sha256 and md4.

   A single non-digit happened to work by accident: it leaves the
   count at one, which is the local symbol case, and the missing '$'
   then makes get_symbol give up and return NULL.  "0A478" parses
   today and "0D76A" does not, for no reason anyone can see.

   DEC's own rule is that the first character of a hex literal must
   be a digit -- "^XF8" is invalid, "^X0F8" is what you write -- so
   every literal that reaches here has already passed the isdigit
   test above and is a number unless it is one of these.

   The '$' has to end the token.  "13$4" and "13$AB" are not local
   symbols, and neither is "0D76A". */

static int is_local_label(
    char *cp)
{
    char           *p = cp;

    if (!isdigit(*p))
        return 0;

    while (isdigit(*p))
        p++;

    if (*p != '$')
        return 0;

    return !issym(p[1]);
}

/* Whether cp begins with a name like 5A$ or 64D$: a digit first, a $ last
   and something other than digits in between.  It is an ordinary symbol, not
   a numeric local one, and DEC's code uses them for labels that must not
   open or close a local symbol block.  A hex literal cannot end in $, so
   this does not disturb "^X0D76A". */

static int is_dollar_name(
    char *cp)
{
    char           *p = cp;
    int             other = 0;

    if (!isdigit(*p))
        return 0;

    while (issym(*p)) {
        if (!isdigit(*p) && *p != '$')
            other = 1;
        p++;
    }

    return other && p[-1] == '$';
}

char           *skip_blockmark(
    char *cp,
    int *block)
{
    *block = -1;
    if (*cp == BLOCKMARK) {
        char           *end;

        *block = (int) strtol(cp + 1, &end, 10);
        if (*end == BLOCKMARK)
            return end + 1;
        *block = -1;
    }
    return cp;
}

/* get_symbol is used all over the place to pull a symbol out of the
   text.  */

char           *get_symbol(
    char *cp,
    char **endp,
    int *islocal)
{
    int             len;
    char           *symcp;
    int             digits = 0;
    int             block;

    cp = skipwhite(cp);                /* Skip leading whitespace */
    cp = skip_blockmark(cp, &block);
    if (block < 0)
        block = lsb;

    if (!issym(*cp))
        return NULL;

    digits = 0;
    if (isdigit(*cp))
        digits = 2;                    /* Think about digit count */

    for (symcp = cp + 1; issym(*symcp); symcp++) {
        if (!isdigit(*symcp))          /* Not a digit? */
            digits--;                  /* Make a note. */
    }

    if (digits == 2)
        return NULL;                   /* Not a symbol, it's a digit string */

    if (endp)
        *endp = symcp;

    len = (int) (symcp - cp);

    /* Now limit length */
    if (len > symbol_len)
        len = symbol_len;

    symcp = memcheck(malloc(len + 1));

    memcpy(symcp, cp, len);
    symcp[len] = 0;
    upcase(symcp);

    if (islocal) {
        *islocal = 0;

        /* Turn to local label format */
        if (digits == 1) {
            if (symcp[len - 1] == '$') {
                char           *newsym = memcheck(malloc(32));  /* Overkill */

                sprintf(newsym, "%ld$%d", strtol(symcp, NULL, 10), block);
                free(symcp);
                symcp = newsym;
                if (islocal)
                    *islocal = SYMBOLFLAG_LOCAL;
            } else {
                free(symcp);
                return NULL;
            }
        }
    } else {
        /* disallow local label format */
        if (isdigit(*symcp)) {
            free(symcp);
            return NULL;
        }
    }

    return symcp;
}

/*
  brackrange is used to find a range of text which may or may not be
  bracketed.
  If the brackets are <>, then nested brackets are detected.
  If the brackets are of the form ^/.../ no detection of nesting is
  attempted.
  Using brackets ^<...< will mess this routine up.  What in the world
  are you thinking?
*/

int brackrange(
    char *cp,
    int *start,
    int *length,
    char **endp)
{
    char            endstr[6];
    int             endlen;
    int             nest;
    int             pos;

    switch (*cp) {
    case '^':
        endstr[0] = cp[1];
        strcpy(endstr + 1, "\n");
        *start = 2;
        endlen = 1;
        break;
    case '<':
        strcpy(endstr, "<>\n");
        endlen = 1;
        *start = 1;
        break;
    default:
        return FALSE;
    }

    cp += *start;

    /* pos walks the scan and len is what the caller gets back.  The
       original loop forgot to step over the delimiter it had just
       matched, so a '<' with nothing between it and the next '<' left
       pos where it was and the scan spun forever; and the two cannot
       be shared, because handing back pos as the length would include
       the closing '>' in the text.  pos ends up one past the closing
       delimiter, so the content is one endlen shorter. */

    pos = 0;
    nest = 1;
    while (nest) {
        int             sublen;

        sublen = strcspn(cp + pos, endstr);
        pos += sublen;
        if (cp[pos] == '\0') {
            /* The line ran out before the range closed.  strcspn
               counts the terminator, so this is the end of the
               string rather than a delimiter.  Take what is left
               instead of looping forever on it. */
            *length = pos;
            if (endp)
                *endp = cp + pos;
            return 1;
        }
        if (cp[pos] == '<')
            nest++;
        else
            nest--;
        pos += endlen;
    }

    *length = pos - endlen;
    if (endp)
        *endp = cp + pos;

    return 1;
}

/* parse_unary parses out a unary operator or leaf expression.  */

EX_TREE        *parse_unary(
    char *cp)
{
    EX_TREE        *tp;

    /* Skip leading whitespace */
    cp = skipwhite(cp);

    if (*cp == '%') {                  /* Register notation */
        unsigned        reg;

        cp++;
        reg = strtoul(cp, &cp, 8);
        if (reg > 7)
            return ex_err(NULL, cp);

        /* This returns references to the built-in register symbols */
        tp = new_ex_tree();
        tp->type = EX_SYM;
        tp->data.symbol = reg_sym[reg];
        tp->cp = cp;
        return tp;
    }

    /* Unary negate */
    if (*cp == '-') {
        tp = new_ex_tree();
        tp->type = EX_NEG;
        tp->data.child.left = parse_unary(cp + 1);
        tp->cp = tp->data.child.left->cp;
        return tp;
    }

    /* Unary + I can ignore. */
    if (*cp == '+')
        return parse_unary(cp + 1);

    if (*cp == '^') {
        int             save_radix;

        switch (tolower(cp[1])) {
        case 'c':
            /* ^C, ones complement */
            tp = new_ex_tree();
            tp->type = EX_COM;
            tp->data.child.left = parse_unary(cp + 2);
            tp->cp = tp->data.child.left->cp;
            return tp;
        case 'b':
            /* ^B, binary radix modifier */
            save_radix = radix;
            radix = 2;
            tp = parse_unary(cp + 2);
            radix = save_radix;
            return tp;
        case 'o':
            /* ^O, octal radix modifier */
            save_radix = radix;
            radix = 8;
            tp = parse_unary(cp + 2);
            radix = save_radix;
            return tp;
        case 'd':
            /* ^D, decimal radix modifier */
            save_radix = radix;
            radix = 10;
            tp = parse_unary(cp + 2);
            radix = save_radix;
            return tp;
        case 'x':
            /* An enhancement!  ^X, hexadecimal radix modifier */
            save_radix = radix;
            radix = 16;
            tp = parse_unary(cp + 2);
            radix = save_radix;
            return tp;
        case 'r':
            /* ^R, RAD50 literal */  {
                int             start,
                                len;
                char           *endcp;
                unsigned        value;

                cp += 2;
                if (brackrange(cp, &start, &len, &endcp))
                    value = rad50(cp + start, NULL);
                else
                    value = rad50(cp, &endcp);
                /* ^R takes three characters.  DEC's MACRO takes no more and
                   lets any further RAD50 characters go without a diagnostic:
                   "MOV #^R ABC,R2" assembles to " AB" and passes over the C. */
                while (*endcp != 0 && *endcp != ' ' && strchr("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789$.%", *endcp))
                    endcp++;
                tp = new_ex_lit(value);
                tp->cp = endcp;
                return tp;
            }
        case 'f':
            /* ^F, single-word floating point literal indicator */  {
                unsigned        flt[1];
                char           *endcp;

                if (!parse_float(cp + 2, &endcp, 1, flt)) {
                    tp = ex_err(NULL, cp + 2);
                } else {
                    tp = new_ex_lit(flt[0]);
                    tp->cp = endcp;
                }
                return tp;
            }
        }

        if (ispunct(cp[1])) {
            char           *ecp;

            /* oddly-bracketed expression like this: ^/expression/ */
            tp = parse_binary(cp + 2, cp[1], 0);
            ecp = skipwhite(tp->cp);

            if (*ecp != cp[1])
                return ex_err(tp, ecp);

            tp->cp = ecp + 1;
            return tp;
        }
    }

    /* Bracketed subexpression */
    if (*cp == '<') {
        char           *ecp;

        tp = parse_binary(cp + 1, '>', 0);
        ecp = skipwhite(tp->cp);
        if (*ecp != '>')
            return ex_err(tp, ecp);

        tp->cp = ecp + 1;
        return tp;
    }

    /* Check for ASCII constants */

    if (*cp == '\'') {
        /* 'x single ASCII character */
        cp++;
        tp = new_ex_tree();
        tp->type = EX_LIT;
        tp->data.lit = *cp & 0xff;
        tp->cp = ++cp;
        return tp;
    }

    if (*cp == '\"') {
        /* "xx ASCII character pair */
        cp++;
        tp = new_ex_tree();
        tp->type = EX_LIT;
        tp->data.lit = (cp[0] & 0xff) | ((cp[1] & 0xff) << 8);
        tp->cp = cp + 2;
        return tp;
    }

    /* Numeric constants are trickier than they need to be, */
    /* since local labels start with a digit too. */
    {
        int             mark;
        char           *q = skip_blockmark(cp, &mark);

        if (isdigit(*q)) {
        /* Only a local label gets to keep the token.  See is_local_label
           for why get_symbol's answer will not do here. */

        if (!is_local_label(q) && !is_dollar_name(q)) {
            char           *endcp;
            unsigned long   value;
            int             rad = radix;

            /* Look for a trailing period, to indicate decimal... */
            for (endcp = cp; isdigit(*endcp); endcp++) ;
            if (*endcp == '.')
                rad = 10;

            value = strtoul(cp, &endcp, rad);

            /* strtoul consumes nothing when the first digit is invalid
               for the radix -- an 8 or a 9 under the default octal
               radix, say.  It then leaves endcp at cp, and handing the
               caller a token that spans no text makes any loop over
               the expression spin forever.  Treat it like an illegal
               label: eat the character and report an error. */

            if (endcp == cp) {
                cp++;
                return ex_err(NULL, cp);
            }

            if (*endcp == '.')
                endcp++;

            tp = new_ex_tree();
            tp->type = EX_LIT;
            tp->data.lit = value;
            tp->cp = endcp;

            return tp;
        }
        }
    }

    /* Now check for a symbol */
    {
        char           *label;
        int             local;
        SYMBOL         *sym;

        /* Optimization opportunity: I don't really need to call
           get_symbol a second time. */

        if (!(label = get_symbol(cp, &cp, &local))) {
            cp++;                      /*JH: eat first char of illegal label, else endless loop on implied .WORD */
            tp = ex_err(NULL, cp);     /* Not a valid label. */
            return tp;
        }

        sym = lookup_sym(label, &symbol_st);
        if (sym == NULL) {
            /* A symbol from the "PST", which means an instruction
               code. */
            sym = lookup_sym(label, &system_st);
        }

        if (sym != NULL) {
            tp = new_ex_tree();
            tp->cp = cp;
            tp->type = EX_SYM;
            tp->data.symbol = sym;

            free(label);
            return tp;
        }

        /* The symbol was not found. Create an "undefined symbol"
           reference. */
        sym = memcheck(malloc(sizeof(SYMBOL)));
        sym->label = label;
        sym->flags = SYMBOLFLAG_UNDEFINED | local;
        sym->stmtno = stmtno;
        sym->next = NULL;
        sym->section = &absolute_section;
        sym->value = 0;

        tp = new_ex_tree();
        tp->cp = cp;
        tp->type = EX_UNDEFINED_SYM;
        tp->data.symbol = sym;

        return tp;
    }
}

/*
  parse_expr - this gets called everywhere.  It parses and evaluates
  an arithmetic expression.
*/

EX_TREE        *parse_expr(
    char *cp,
    int undef)
{
    EX_TREE        *expr;
    EX_TREE        *value;

    expr = parse_binary(cp, 0, 0);     /* Parse into a tree */
    value = evaluate(expr, undef);     /* Perform the arithmetic */
    value->cp = expr->cp;              /* Pointer to end of text is part of
                                          the rootmost node  */
    free_tree(expr);                   /* Discard parse in favor of
                                          evaluation */

    return value;
}
