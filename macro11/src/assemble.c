#define ASSEMBLE__C


#include <ctype.h>
#include <stdlib.h>
#include <string.h>

#include "assemble.h"                  /* my own definitions */

#include "assemble_globals.h"
#include "assemble_aux.h"

#include "util.h"

#include "mlb.h"
#include "object.h"
#include "listing.h"
#include "parse.h"
#include "symbols.h"
#include "extree.h"
#include "macros.h"
#include "rept_irpc.h"

#include "rad50.h"




/* assemble - read a line from the input stack, assemble it. */

/* This function is way way too large, because I just coded most of
   the operation code and pseudo-op handling right in line.  */

/* is_expansion_stream now lives in macros.c, which is where
   expandmacro needs it too. */

/* Read one .PSECT option.  get_symbol() cannot: it clamps a token to
   symbol_len characters, six by default, and "OVR.REL" is seven, so it
   comes back as "OVR.RE" and splits into OVR and RE.  DEC puts no such
   limit on an option name, so read the token here.  issym() holds right
   up to the comma or whitespace that ends it. */

static char *get_psect_option(
    char *cp,
    char **endp)
{
    char           *start;
    char           *out;
    int             len;

    cp = skipwhite(cp);
    start = cp;

    while (issym(*cp))
        cp++;

    len = (int) (cp - start);
    if (len == 0)
        return NULL;

    out = memcheck(malloc(len + 1));
    memcpy(out, start, len);
    out[len] = 0;
    upcase(out);

    if (endp)
        *endp = cp;

    return out;
}

/* One .PSECT option.  DEC splits an option on ".", so "OVR.REL" sets both
   OVR and REL, in the order written: its symbol table for such a section
   reads (RW,D,GBL,REL,OVR) for ".PSECT VDATA,RW,D,GBL,OVR.REL".
   get_symbol() has to keep the "." -- it is a symbol character everywhere
   else, in W.NRID and 10$ and "." itself -- so the split happens here. */

static int psect_option(
    SECTION *sect,
    char *name)
{
    if (strcmp(name, "ABS") == 0) {
        sect->flags &= ~PSECT_REL;      /* Not relative */
        sect->flags |= PSECT_COM;       /* implies common */
    } else if (strcmp(name, "REL") == 0) {
        sect->flags |= PSECT_REL;       /* Is relative */
    } else if (strcmp(name, "SAV") == 0) {
        sect->flags |= PSECT_SAV;       /* Is root */
    } else if (strcmp(name, "CON") == 0) {
        sect->flags &= ~PSECT_COM;      /* Concatenated, the default */
    } else if (strcmp(name, "OVR") == 0) {
        sect->flags |= PSECT_COM;       /* Is common */
    } else if (strcmp(name, "RW") == 0) {
        sect->flags &= ~PSECT_RO;       /* Not read-only */
    } else if (strcmp(name, "RO") == 0) {
        sect->flags |= PSECT_RO;        /* Is read-only */
    } else if (strcmp(name, "I") == 0) {
        sect->flags &= ~PSECT_DATA;     /* Not data */
    } else if (strcmp(name, "D") == 0) {
        sect->flags |= PSECT_DATA;      /* data */
    } else if (strcmp(name, "GBL") == 0) {
        sect->flags |= PSECT_GBL;       /* Global */
    } else if (strcmp(name, "LCL") == 0) {
        sect->flags &= ~PSECT_GBL;      /* Local */
    } else {
        return FALSE;
    }

    return TRUE;
}

static int assemble(
    STACK *stack,
    TEXT_RLD *tr)
{
    char           *cp;         /* Parse character pointer */
    char           *opcp;       /* Points to operation mnemonic text */
    char           *ncp;        /* "next" cp */
    char           *label;      /* A label */
    char           *line;       /* The whole line */
    SYMBOL         *op;         /* The operation SYMBOL */
    char           *palcond;    /* Condition fused into a PAL-11R
                                   directive name, or NULL */
    int             local;      /* Whether a label is a local label or
                                   not */

    line = stack_gets(stack);
    if (line == NULL)
        return -1;                     /* Return code for EOF. */

    cp = line;

    /* Frankly, I don't need to keep "line."  But I found it quite
       handy during debugging, to see what the whole operation was,
       when I'm down to parsing the second operand and things aren't
       going right. */

    stmtno++;                          /* Increment statement number */


    /* -e/-d ME says whether the lines a macro or a repeat block
       expands to are listed.  DEC does not list them, so a listing to
       compare against one is run with -d ME; without this the body of
       every expanded macro shows up as extra lines the reference does
       not have.  .IRP and .IRPC expand the same way as .MACRO, so they
       count as expansions too.  The line that invoked the macro is
       still listed -- that is the line this sees first, before the
       stream is pushed. */

    if (list_me || !is_expansion_stream(stack->top->vtbl))
        list_source(stack->top, line);

    if (suppressed) {
        /* Assembly is suppressed by unsatisfied conditional.  Look
           for ending and enabling statements. */

        op = get_op(cp, &cp);          /* Look at operation code */

        /* FIXME: this code will blindly look into .REM commentary and
           find operation codes.  Incidentally, so will read_body. */

        if (op == NULL)
            return 1;                  /* Not found.  Don't care. */
        if (op->section->type != SECTION_PSEUDO)
            return 1;                  /* Not a pseudo-op. */
        switch (op->value) {
        case P_IF:
        case P_IFDF:
            suppressed++;              /* Nested.  Suppressed. */
            break;
        case P_IFTF:
            if (suppressed == 1)       /* Reduce suppression from 1 to 0. */
                suppressed = 0;
            break;
        case P_IFF:
            if (suppressed == 1) {     /* Can reduce suppression from 1 to 0. */
                if (!conds[last_cond].ok)
                    suppressed = 0;
            }
            break;
        case P_IFT:
            if (suppressed == 1) {     /* Can reduce suppression from 1 to 0. */
                if (conds[last_cond].ok)
                    suppressed = 0;
            }
            break;
        case P_ENDC:
            suppressed--;              /* Un-nested. */
            if (suppressed == 0)
                pop_cond(last_cond - 1);        /* Re-enabled. */
            break;
        }
        return 1;
    }

    /* The line may begin with "label<ws>:[:]" */

    palcond = NULL;
    opcp = cp;
    label = get_symbol(cp, &ncp, &local);
    while (label != NULL) {            /* several labels may stand on one line: T1:T2:T3: */
        int             flag = SYMBOLFLAG_PERMANENT | SYMBOLFLAG_DEFINITION | local;
        SYMBOL         *sym;

        ncp = skipwhite(ncp);
        if (*ncp == ':') {             /* Colon, for symbol definition? */
            ncp++;
            /* maybe it's a global definition */
            if (*ncp == ':') {
                flag |= SYMBOLFLAG_GLOBAL;      /* Yes, include global flag */
                ncp++;
            }

            sym = add_sym(label, DOT, flag, current_pc->section, &symbol_st);
            cp = ncp;

            if (sym == NULL)
                report(stack->top, "Illegal symbol definition %s\n", label);

            /* DEC lists the label at its address whether or not the
               statement produces words.  DOT is still the address the
               label takes, because nothing on this line has been
               stored yet. */

            list_label(stack->top, DOT);

            /* A name like 5A$ -- a digit first, a $ last, something other
               than digits between -- is not one of the numeric local
               symbols, but DEC does not let it open a local symbol block
               either: the listings of code that mixes 5$ with 5A$ show
               references to 6$ reaching across a 5A$ label. */
            if (isdigit((unsigned char) label[0]) && label[strlen(label) - 1] == '$')
                local = 1;

            free(label);

            /* See if local symbol block should be incremented */
            if (!enabl_lsb && !local)
                lsb++;

            cp = skipwhite(ncp);
            opcp = cp;
            label = get_symbol(cp, &ncp, &local); /* Now, get what follows */
            continue;
        }
        break;
    }

    /* PSEUDO P_IIF jumps here.  */
  reassemble:
    cp = skipwhite(cp);

    if (EOL(*cp))
        return 1;                      /* It's commentary.  All done. */

    if (label) {                       /* Something looks like a label. */
        /* detect assignment */

        ncp = skipwhite(ncp);          /* The pointer to the text that
                                          follows the symbol */

        if (*ncp == '=') {
            unsigned        flags;
            EX_TREE        *value;
            SYMBOL         *sym;

            cp = ncp;

            /* Symbol assignment. */

            flags = SYMBOLFLAG_DEFINITION | local;
            cp++;
            if (*cp == '=') {
                flags |= SYMBOLFLAG_GLOBAL;     /* Global definition */
                cp++;
            }
            if (*cp == ':') {
                flags |= SYMBOLFLAG_PERMANENT;
                cp++;
            }

            cp = skipwhite(cp);

            value = parse_expr(cp, 0);

            /* Special code: if the symbol is the program counter,
               this is harder. */

            if (strcmp(label, ".") == 0) {
                if (current_pc->section->flags & PSECT_REL) {
                    SYMBOL         *sym;
                    unsigned        offset;

                    /* Express the given expression as a symbol and an
                       offset. The symbol must not be global, the
                       section must = current. */

                    if (!express_sym_offset(value, &sym, &offset)) {
                        report(stack->top, "Illegal ORG\n");
                    } else if ((sym->flags & (SYMBOLFLAG_GLOBAL | SYMBOLFLAG_DEFINITION)) == SYMBOLFLAG_GLOBAL) {
                        report(stack->top, "Can't ORG to external location\n");
                    } else if (sym->flags & SYMBOLFLAG_UNDEFINED) {
                        report(stack->top, "Can't ORG to undefined sym\n");
                    } else if (sym->section != current_pc->section) {
                        report(stack->top, "Can't ORG to alternate section " "(use PSECT)\n");
                    } else {
                        DOT = sym->value + offset;
                        list_value(stack->top, DOT);
                        change_dot(tr, 0);
                    }
                } else {
                    /* If the current section is absolute, the value
                       must be a literal */
                    if (value->type != EX_LIT) {
                        report(stack->top, "Can't ORG to non-absolute location\n");
                        free_tree(value);
                        free(label);
                        return 0;
                    }
                    DOT = value->data.lit;
                    list_value(stack->top, DOT);
                    change_dot(tr, 0);
                }
                free_tree(value);
                free(label);
                return 1;
            }

            /* regular symbols */
            if (value->type == EX_LIT) {
                sym = add_sym(label, value->data.lit, flags, &absolute_section, &symbol_st);
            } else if (value->type == EX_SYM || value->type == EX_TEMP_SYM) {
                sym = add_sym(label, value->data.symbol->value, flags, value->data.symbol->section, &symbol_st);
            } else {
                report(stack->top, "Complex expression cannot be assigned " "to a symbol\n");

                if (!pass) {
                    /* This may work better in pass 2 - something in
                       RT-11 monitor needs the symbol to apear to be
                       defined even if I can't resolve its value. */
                    sym = add_sym(label, 0, SYMBOLFLAG_UNDEFINED, &absolute_section, &symbol_st);
                } else
                    sym = NULL;
            }

            /* DEC leaves the location column of an assignment empty
               and puts the value in the word column, where list_xfer
               writes it.  The marker says the value came from a
               section rather than from a constant, and that is what
               sym->section records: add_sym above put a literal in
               absolute_section and a symbol in the section of the
               symbol it names. */

            if (sym != NULL) {
                if (sym->section == &absolute_section)
                    list_xfer(stack->top, sym->value, "");
                else
                    list_xfer(stack->top, sym->value, "'");
            }

            free_tree(value);
            free(label);

            return sym != NULL;
        }

        /* Try to resolve macro */

        op = lookup_sym(label, &macro_st);
        if (op && op->stmtno < stmtno) {
            STREAM         *macstr;

            free(label);

            macstr = expandmacro(stack->top, (MACRO *) op, ncp);

            stack_push(stack, macstr); /* Push macro expansion
                                          onto input stream */

            return 1;
        }

        /* Try to resolve instruction or pseudo */
        op = lookup_sym(label, &system_st);
        if (op) {
            cp = ncp;

            free(label);               /* Don't need this hanging around anymore */

            switch (op->section->type) {
            case SECTION_PSEUDO:
                switch (op->value) {
                case P_ENDR:
                case P_ENDM:
                case P_SBTTL:
                case P_PAGE:
                case P_LIST:
                case P_NLIST:
                case P_PRINT:
                    return 1;          /* Accepted, ignored.  (An obvious
                                          need: get assembly listing
                                          controls working. ) */

                case P_IDENT:
                    {
                        char            endc[6];
                        int             len;

                        cp = skipwhite(cp);
                        endc[0] = *cp++;
                        endc[1] = '\n';
                        endc[2] = 0;
                        len = (int) strcspn(cp, endc);
                        if (len > 6)
                            len = 6;

                        if (ident)     /* An existing ident? */
                            free(ident);        /* Discard it. */

                        ident = memcheck(malloc(len + 1));
                        memcpy(ident, cp, len);
                        ident[len] = 0;
                        upcase(ident);

                        return 1;
                    }

                case P_RADIX:
                    {
                        int             old_radix = radix;

                        radix = strtoul(cp, &cp, 10);
                        if (radix != 8 && radix != 10 && radix != 16 && radix != 2) {
                            radix = old_radix;
                            report(stack->top, "Illegal radix\n");
                            return 0;
                        }
                        return 1;
                    }

                case P_FLT4:
                case P_FLT2:
                    {
                        int             ok = 1;

                        while (!EOL(*cp)) {
                            unsigned        flt[4];

                            if (parse_float(cp, &cp, (op->value == P_FLT4 ? 4 : 2), flt)) {
                                /* Store the word values */
                                store_word(stack->top, tr, 2, flt[0]);
                                store_word(stack->top, tr, 2, flt[1]);
                                if (op->value == P_FLT4) {
                                    store_word(stack->top, tr, 2, flt[2]);
                                    store_word(stack->top, tr, 2, flt[3]);
                                }
                            } else {
                                report(stack->top, "Bad floating point format\n");
                                ok = 0;
                            }
                            cp = skipdelim(cp);
                        }
                        return ok;
                    }

                case P_ERROR:
                    report(stack->top, "%.*s\n", strcspn(cp, "\n"), cp);
                    return 0;

                /* .SAVE/.RESTORE are a LIFO stack of sections.  main()
                   starts sect_sp at -1 for the empty stack, so .SAVE
                   pushes upward from zero and .RESTORE has to pop back
                   down.  It used to increment as well, which meant the
                   pointer only ever climbed: sixteen balanced pairs
                   ran sect_sp off the end of sect_stack. */

                case P_SAVE:
                    if (sect_sp >= (int) (sizeof(sect_stack) / sizeof(sect_stack[0])) - 1) {
                        report(stack->top, "Section stack overflow on .SAVE\n");
                        return 0;
                    }
                    sect_sp++;
                    sect_stack[sect_sp] = current_pc->section;
                    return 1;

                case P_RESTORE:
                    if (sect_sp < 0) {
                        report(stack->top, "No saved section for .RESTORE\n");
                        return 0;
                    } else {
                        go_section(tr, sect_stack[sect_sp]);
                        sect_sp--;
                    }
                    return 1;

                case P_NARG:
                    {
                        STREAM         *str;
                        MACRO_STREAM   *mstr;
                        int             local;

                        label = get_symbol(cp, &cp, &local);

                        if (label == NULL) {
                            report(stack->top, "Bad .NARG syntax\n");
                            return 0;
                        }

                        /* Walk up the stream stack to find the
                           topmost macro stream */
                        for (str = stack->top; str != NULL && str->vtbl != &macro_stream_vtbl;
                             str = str->next) ;

                        if (!str) {
                            report(str, ".NARG not within macro expansion\n");
                            free(label);
                            return 0;
                        }

                        mstr = (MACRO_STREAM *) str;

                        add_sym(label, mstr->nargs, SYMBOLFLAG_DEFINITION | local, &absolute_section,
                                &symbol_st);
                        free(label);
                        return 1;
                    }

                case P_NCHR:
                    {
                        char           *string;
                        int             local;

                        label = get_symbol(cp, &cp, &local);

                        if (label == NULL) {
                            report(stack->top, "Bad .NCHR syntax\n");
                            return 0;
                        }

                        cp = skipdelim(cp);

                        string = getstring(cp, &cp);

                        add_sym(label, strlen(string), SYMBOLFLAG_DEFINITION | local, &absolute_section,
                                &symbol_st);
                        free(label);
                        free(string);
                        return 1;
                    }

                case P_NTYPE:
                    {
                        ADDR_MODE       mode;
                        int             local;

                        label = get_symbol(cp, &cp, &local);
                        if (label == NULL) {
                            report(stack->top, "Bad .NTYPE syntax\n");
                            return 0;
                        }

                        cp = skipdelim(cp);

                        if (!get_mode(cp, &cp, &mode)) {
                            report(stack->top, "Bad .NTYPE addressing mode\n");
                            free(label);
                            return 0;
                        }

                        add_sym(label, mode.type, SYMBOLFLAG_DEFINITION | local, &absolute_section, &symbol_st);
                        free_addr_mode(&mode);
                        free(label);

                        return 1;
                    }

                /* .LIBRARY declares where .MCALL will look for macros,
                   in RSX-11M's slash-delimited logical-name form, as in
                   .LIBRARY /LB:[1,1]BQTMAC/.  macro11 gets its libraries
                   from -m on the command line and searches all of them
                   for every .MCALL, so there is nowhere here to point
                   the search -- the directive is accepted and the names
                   are only checked against what -m actually registered. */

                case P_LIBRARY:
                    {
                        /* getstring cannot be used here: it stops
                           at a comma, which is inside the UIC of
                           the RSX-11M form /LB:[1,1]BQTMAC/.  The
                           specs are slash delimited, so read them
                           by hand. */

                        cp = skipwhite(cp);
                        while (!EOL(*cp)) {
                            char           *begin;
                            char           *slash;
                            char           *name;

                            if (*cp != '/') {
                                report(stack->top,
                                       "Bad .LIBRARY name, expected /\n");
                                return 0;
                            }
                            begin = ++cp;
                            slash = strchr(cp, '/');
                            if (slash == NULL) {
                                report(stack->top,
                                       "Bad .LIBRARY name, unterminated /\n");
                                return 0;
                            }
                            name = memcheck(malloc(slash - begin + 1));
                            memcpy(name, begin, slash - begin);
                            name[slash - begin] = 0;
                            cp = slash + 1;
                            lib_note(name);
                            free(name);
                            cp = skipdelim(cp);
                        }
                        return 1;
                    }

                case P_INCLUDE:
                    {
                        /* Not getstring: a comma inside a DEC
                           [group,member] clause is part of the file
                           specification, not a field separator. */
                        char           *name = get_fspec(cp, &cp);
                        char           *path;
                        char           *dir;
                        char           *cp2;
                        STREAM         *incl;

                        if (name == NULL) {
                            report(stack->top, "Bad .INCLUDE file name\n");
                            return 0;
                        }

                        /* A DEC file specification is slash delimited
                           and may carry a logical name in front of a
                           colon, as in /CRYPTO$LIB:CRYPTO.INC/.  There
                           is no DCL here to translate it, so look the
                           file up instead.  The stream the directive
                           came from names itself "<file>:<line>-><MAC>"
                           when it is a macro body, so the file part is
                           everything before the first colon. */

                        cp2 = strchr(stack->top->name, ':');
                        if (cp2 != NULL)
                            *cp2 = 0;
                        dir = strrchr(stack->top->name, '/');
                        if (dir != NULL)
                            *dir = 0;
                        path = dec_filename(name, stack->top->name,
                                            include_path);
                        if (cp2 != NULL)
                            *cp2 = ':';
                        if (dir != NULL)
                            *dir = '/';

                        incl = new_file_stream(path == NULL ? name : path);
                        if (incl == NULL) {
                            report(stack->top, "Unable to open .INCLUDE file %s\n", name);
                            free(path);
                            free(name);
                            return 0;
                        }

                        free(path);
                        free(name);

                        stack_push(stack, incl);

                        return 1;
                    }

                case P_REM:
                    {
                        char            quote[4];

                        /* Read and discard lines until one with a
                           closing quote */

                        cp = skipwhite(cp);
                        quote[0] = *cp++;
                        quote[1] = '\n';
                        quote[2] = 0;

                        for (;;) {
                            cp += strcspn(cp, quote);
                            if (*cp == quote[0])
                                break; /* Found closing quote */
                            cp = stack_gets(stack);     /* Read next input line */
                            if (cp == NULL)
                                break; /* EOF */
                        }
                    }
                    return 1;

                case P_IRP:
                    {
                        STREAM         *str = expand_irp(stack, cp);

                        if (str)
                            stack_push(stack, str);
                        return str != NULL;
                    }

                case P_IRPC:
                    {
                        STREAM         *str = expand_irpc(stack, cp);

                        if (str)
                            stack_push(stack, str);
                        return str != NULL;
                    }

                case P_MCALL:
                    {
                        STREAM         *macstr;
                        BUFFER         *macbuf;
                        char           *maccp;
                        int             saveline;
                        MACRO          *mac;
                        int             i;
                        char            macfile[FILENAME_MAX];
                        char            hitfile[FILENAME_MAX];

                        for (;;) {
                            cp = skipdelim(cp);

                            if (EOL(*cp))
                                return 1;

                            label = get_symbol(cp, &cp, NULL);
                            if (!label) {
                                report(stack->top, "Illegal .MCALL format\n");
                                return 0;
                            }

                            /* See if that macro's already defined */
                            if (lookup_sym(label, &macro_st)) {
                                free(label);    /* Macro already
                                                   registered.  No
                                                   prob. */
                                cp = skipdelim(cp);
                                continue;
                            }

                            /* Find the macro in the list of included
                               macro libraries.

                               DEC searches these backwards.  LR 7.8: "For
                               multiple library files, the search for the
                               named macros begins with the last such file
                               specified.  The files are searched in reverse
                               order ... until the required macro definitions
                               are found."  Table 8-2 says the same thing in
                               the /ML description: MACRO-11 "searches the
                               last file specified in the command line first,
                               then moves backwards through the files given."

                               Walking mlbs forwards instead makes the
                               earliest -m win, which is the wrong one
                               whenever two libraries define the same macro.
                               RMSMAC and the RSX system library both define
                               GCMLB$, and they are different macros: the RMS
                               one builds a FAB/RAB/NAM block and emits
                               /SY:CMI.CMD/, the system one calls NMBLK$ and
                               emits .RAD50 /CMI/ and /CMD/.  Picking RMS for
                               SSHMAIN's "CMLB:: GCMLB$ 1,SSH,,CMLUN" is 258
                               bytes where DEC's is 264. */

                            macbuf = NULL;
                            for (i = nr_mlbs - 1; i >= 0; i--)
                                if ((macbuf = mlb_entry(mlbs[i], label)) != NULL)
                                    break;

                            /* ... and only then the system libraries,
                               which are not part of that reverse
                               order.  LR 7.8: "... finishing, if
                               necessary, with a search of the system
                               macro library." */

                            if (macbuf == NULL)
                                for (i = 0; i < nr_sysmlbs; i++)
                                    if ((macbuf =
                                             mlb_entry(sysmlbs[i], label)) !=
                                        NULL)
                                        break;
                            if (macbuf != NULL) {
                                macstr = new_buffer_stream(macbuf, label);
                                buffer_free(macbuf);
                            } else {
                                strncpy(macfile, label, sizeof(macfile));
                                strncat(macfile, ".MAC", sizeof(macfile) - strlen(macfile) - 1);
                                my_searchenv(macfile, "MCALL", hitfile, sizeof(hitfile));
                                if (hitfile[0])
                                    macstr = new_file_stream(hitfile);
                                else
                                    macstr = NULL;
                            }

                            if (macstr != NULL) {
                                for (;;) {
                                    char           *mlabel;

                                    maccp = macstr->vtbl->gets(macstr);
                                    if (maccp == NULL)
                                        break;
                                    mlabel = get_symbol(maccp, &maccp, NULL);
                                    if (mlabel == NULL)
                                        continue;
                                    op = lookup_sym(mlabel, &system_st);
                                    free(mlabel);
                                    if (op == NULL)
                                        continue;
                                    if (op->value == P_MACRO)
                                        break;
                                }

                                if (maccp != NULL) {
                                    STACK           macstack = {
                                        macstr
                                    };
                                    int             savelist = list_level;

                                    saveline = stmtno;
                                    list_level = -1;
                                    mac = defmacro(maccp, &macstack, TRUE);
                                    if (mac == NULL) {
                                        report(stack->top, "Failed to define macro " "called %s\n", label);
                                    }

                                    stmtno = saveline;
                                    list_level = savelist;
                                }

                                macstr->vtbl->delete(macstr);
                            } else {
                                /* Not in any library, and no NAME.MAC.  DEC's
                                   MACRO-11 does not stop at that: a name on
                                   a .MCALL can be a macro that another
                                   library macro defines when it is expanded
                                   -- .MCALL OLRDF$,OLREM$ names OLREM$, which
                                   OLRDF$ defines.  If nothing defines it by
                                   the time it is used, the use is the error. */
                            }

                            free(label);
                        }
                    }
                    return 1;

                case P_MACRO:
                    {
                        MACRO          *mac = defmacro(cp, stack, FALSE);

                        return mac != NULL;
                    }

                case P_MEXIT:
                    {
                        STREAM         *macstr;

                        /* Pop a stream from the input. */
                        /* It must be the first stream, and it must be */
                        /* a macro, rept, irp, or irpc. */
                        macstr = stack->top;
                        if (macstr->vtbl != &macro_stream_vtbl && macstr->vtbl != &rept_stream_vtbl
                            && macstr->vtbl != &irp_stream_vtbl && macstr->vtbl != &irpc_stream_vtbl) {
                            report(stack->top, ".MEXIT not within a macro\n");
                            return 0;
                        }

                        /* and finally, pop the macro */
                        stack_pop(stack);

                        return 1;
                    }

                case P_REPT:
                    {
                        STREAM         *reptstr = expand_rept(stack, cp);

                        if (reptstr)
                            stack_push(stack, reptstr);
                        return reptstr != NULL;
                    }

                case P_ENABL:
                    /* FIXME - add all the rest of the options. */
                    while (!EOL(*cp)) {
                        label = get_symbol(cp, &cp, NULL);
                        if (strcmp(label, "AMA") == 0)
                            enabl_ama = 1;
                        else if (strcmp(label, "LSB") == 0) {
                            enabl_lsb = 1;
                            lsb++;
                        } else if (strcmp(label, "GBL") == 0)
                            enabl_gbl = 1;
                        free(label);
                        cp = skipdelim(cp);
                    }
                    return 1;

                case P_DSABL:
                    /* FIXME Ditto as for .ENABL */
                    while (!EOL(*cp)) {
                        label = get_symbol(cp, &cp, NULL);
                        if (strcmp(label, "AMA") == 0)
                            enabl_ama = 0;
                        else if (strcmp(label, "LSB") == 0)
                            enabl_lsb = 0;
                        else if (strcmp(label, "GBL") == 0)
                            enabl_gbl = 0;
                        free(label);
                        cp = skipdelim(cp);
                    }
                    return 1;

                case P_LIMIT:
                    store_limits(stack->top, tr);
                    return 1;

                case P_TITLE:
                    /* accquire module name */
                    if (module_name != NULL) {
                        free(module_name);
                    }
                    module_name = get_symbol(cp, &cp, NULL);
                    return 1;

                case P_END:
                    /* Accquire transfer address */
                    cp = skipwhite(cp);
                    if (!EOL(*cp)) {
                        if (xfer_address)
                            free_tree(xfer_address);
                        xfer_address = parse_expr(cp, 0);
                    }

                    /* ...and list it.

                       The object module has always carried the address,
                       as the GSD XFER record, but the listing showed
                       nothing at all for the line.  DEC prints

                           2061<TAB><TAB>000000'<TAB><TAB>.END<TAB>START

                       for a symbol, and a bare "000001" with no marker
                       for the default, which is what a .END with no
                       argument gets -- macro11 has defaulted the
                       transfer address to 1 since macro11.c:343, and
                       the SSH KAT listings agree.

                       The two go in different columns, and the tree
                       type is what tells them apart.  evaluate() is
                       not the thing to ask: for a symbol in a
                       relocatable section it hands back a bare EX_SYM
                       rather than a value. */

                    if (xfer_address != NULL) {
                        unsigned xfer;

                        if (express_xfer(xfer_address, &xfer)) {
                            if (xfer_address->type == EX_LIT)
                                list_value(stack->top, xfer);
                            else
                                list_xfer(stack->top, xfer, "'");
                        }
                    }
                    return 1;

                case P_IFPAL:
                    palcond = op->label + 3;        /* past ".IF" */
                    /* Falls into... */

                case P_IFDF:
                    /* Falls into... */
                case P_IIF:
                case P_IF:
                    {
                        EX_TREE        *value;
                        int             ok;
                        int             bad;        /* the line is flagged */

                        if (palcond != NULL) {
                            /* LR 6.9.4: the PAL-11R spellings fuse the
                               condition into the name, so the suffix
                               of op->label is the condition word and
                               the chain below sees exactly what
                               ".IF LT" would have given it.  cp is
                               already on the argument -- it was set
                               to ncp when the directive was resolved.
                               This case must not reach the .IFDF
                               adjustment below, which moves cp
                               expecting the "DF" of ".IFDF" to still
                               be there. */
                            label = memcheck(strdup(palcond));
                        } else {
                            if (op->value == P_IFDF) {
                                opcp = skipwhite(opcp);
                                cp = opcp + 3;      /* Point cp at
                                                       the "DF" or
                                                       "NDF" part */
                            }
                            label = get_symbol(cp, &cp, NULL);  /* Get condition */
                        }
                        if (label == NULL) {
                            /* No condition word at all: DEC reads the
                               rest of the line as an expression and
                               assembles it when it is non-zero.
                               get_symbol returns NULL for a digit
                               string without consuming it, so cp is
                               already on the expression.  An empty
                               label reaches the condition chain
                               below, which has no entry for it. */
                            label = memcheck(strdup(""));
                        }
                        cp = skipdelim(cp);
                        bad = 0;

                        /* LR 6.9.1: "an illegal argument, or a null
                           argument specified in an .IF directive
                           causes that line to be flagged with an
                           error code (A)".  DF, NDF, IDN and DIF
                           cannot do anything without their argument,
                           so a missing one is an error.  B and NB are
                           left alone: an absent macro-type argument
                           is blank, which is what B tests for. */

                        if (strcmp(label, "DF") == 0) {
                            if (EOL(*cp)) {
                                report(stack->top,
                                       "Null argument to .IF DF\n");
                                bad = 1;
                                ok = FALSE;
                            } else {
                                value = parse_expr(cp, 1);
                                cp = value->cp;
                                ok = eval_defined(value);
                                free_tree(value);
                            }
                        } else if (strcmp(label, "NDF") == 0) {
                            if (EOL(*cp)) {
                                report(stack->top,
                                       "Null argument to .IF NDF\n");
                                bad = 1;
                                ok = FALSE;
                            } else {
                                value = parse_expr(cp, 1);
                                cp = value->cp;
                                ok = eval_undefined(value);
                                free_tree(value);
                            }
                        } else if (strcmp(label, "B") == 0) {
                            char           *thing;

                            cp = skipwhite(cp);
                            if (!EOL(*cp))
                                thing = getstring(cp, &cp);
                            else
                                thing = memcheck(strdup(""));
                            ok = (*thing == 0);
                            free(thing);
                        } else if (strcmp(label, "NB") == 0) {
                            char           *thing;

                            cp = skipwhite(cp);
                            if (!EOL(*cp))
                                thing = getstring(cp, &cp);
                            else
                                thing = memcheck(strdup(""));
                            ok = (*thing != 0);
                            free(thing);
                        } else if (strcmp(label, "IDN") == 0 ||
                                   strcmp(label, "DIF") == 0) {
                            char           *thing1,
                                           *thing2;
                            int             idn;

                            /* IDN and DIF differ only in the sense of
                               the comparison, and both need two
                               macro-type arguments.  Comparing what
                               is there against the empty string when
                               the second is missing -- which is what
                               this used to do -- decides the
                               condition from a typo rather than
                               flagging it. */

                            idn = (strcmp(label, "IDN") == 0);
                            thing1 = getstring(cp, &cp);
                            cp = skipdelim(cp);
                            if (EOL(*cp)) {
                                report(stack->top,
                                       "Null argument to .IF %s\n", label);
                                bad = 1;
                                ok = FALSE;
                                thing2 = NULL;
                            } else {
                                int cmp;

                                thing2 = getstring(cp, &cp);
                                cmp = strcmp(thing1, thing2);
                                /* Not "cmp == idn": strcmp returns any
                                   non-zero, not one, so that only
                                   ever held when the two strings
                                   matched and idn was 0 -- which made
                                   DIF agree with IDN. */
                                ok = idn ? (cmp == 0) : (cmp != 0);
                            }
                            free(thing1);
                            if (thing2 != NULL)
                                free(thing2);
                        } else {
                            int             sword;
                            unsigned        uword;
                            EX_TREE        *value = parse_expr(cp, 0);

                            cp = value->cp;

                            /* The condition is not listed.  DEC leaves
                               the location and word columns of a .IF
                               line empty however the condition
                               evaluates, so printing the value of the
                               expression here put a number on every
                               .IF in the listing that the reference
                               does not have -- and for a labelled .IF
                               it put the condition's value where DEC
                               has the address the label takes.

                                  70<TAB><TAB><TAB><TAB><TAB><TAB>.IF NE DEBUG

                               A labelled .IF still gets its address,
                               from list_label above. */

                            if (value->type != EX_LIT) {
                                report(stack->top, "Bad .IF expression\n");
                                free_tree(value);
                                bad = 1;
                                ok = FALSE;     /* Pick something. */
                            } else {
                                /* Convert to signed and unsigned words */
                                sword = value->data.lit & 0x7fff;

                                /* FIXME I don't know if the following
                                   is portable enough.  */
                                if (value->data.lit & 0x8000)
                                    sword |= ~0xFFFF;   /* Render negative */

                                /* Reduce unsigned value to 16 bits */
                                uword = value->data.lit & 0xffff;

                                if (strcmp(label, "EQ") == 0 || strcmp(label, "Z") == 0)
                                    ok = (uword == 0);
                                else if (strcmp(label, "NE") == 0 || strcmp(label, "NZ") == 0)
                                    ok = (uword != 0);
                                else if (strcmp(label, "GT") == 0 || strcmp(label, "G") == 0)
                                    ok = (sword > 0);
                                else if (strcmp(label, "GE") == 0)
                                    ok = (sword >= 0);
                                else if (strcmp(label, "LT") == 0 || strcmp(label, "L") == 0)
                                    ok = (sword < 0);
                                else if (strcmp(label, "LE") == 0)
                                    ok = (sword <= 0);
                                else if (label[0] == 0)
                                    ok = (uword != 0);   /* .IF <expr> */
                                else {
                                    /* The chain used to fall off the
                                       end with ok unassigned, so a
                                       condition it did not know was
                                       decided by the stack junk left
                                       in the variable. */
                                    report(stack->top,
                                           "Bad .IF condition %s\n", label);
                                    bad = 1;
                                    ok = FALSE;
                                }

                                free_tree(value);
                            }
                        }

                        free(label);

                        if (op->value == P_IIF) {
                            stmtno++;  /* the second half is a
                                          separate statement */
                            if (ok) {
                                /* The "immediate if" */
                                /* Only slightly tricky. */
                                cp = skipdelim(cp);
                                label = get_symbol(cp, &ncp, &local);
                                goto reassemble;
                            }
                            /* LR 6.9.3: an unlisted condition test,
                               an illegal argument or a null argument
                               in an .IIF is flagged (A) too. */
                            return bad ? 0 : 1;
                        }

                        push_cond(ok, stack->top);

                        if (!ok)
                            suppressed++;       /* Assembly
                                                   suppressed
                                                   until .ENDC */

                        /* report() printed a diagnostic but the line
                           was still assembled, so nothing above
                           counted it and a source whose only errors
                           were of this kind exited 0 with ***ERROR on
                           stderr.  The block is still pushed, so the
                           matching .ENDC balances; only the return
                           says the line was bad. */
                        return bad ? 0 : 1;
                    }

                case P_IFF:
                    if (last_cond < 0) {
                        report(stack->top, "No conditional block active\n");
                        return 0;
                    }
                    if (conds[last_cond].ok)    /* Suppress if last cond
                                                   is true */
                        suppressed++;
                    return 1;

                case P_IFT:
                    if (last_cond < 0) {
                        report(stack->top, "No conditional block active\n");
                        return 0;
                    }
                    if (!conds[last_cond].ok)   /* Suppress if last cond
                                                   is false */
                        suppressed++;
                    return 1;

                case P_IFTF:
                    if (last_cond < 0) {
                        report(stack->top, "No conditional block active\n");
                        return 0;
                    }
                    return 1;          /* Don't suppress. */

                case P_ENDC:
                    if (last_cond < 0) {
                        report(stack->top, "No conditional block active\n");
                        return 0;
                    }

                    pop_cond(last_cond - 1);
                    return 1;

                /* Padding is a location-counter adjustment and puts
                   nothing in the object module, so there is nothing for
                   the listing to show.  DEC lists neither the address
                   nor a word for it -- ".EVEN" between LTRBF at 013306
                   and VERL at 013310 in SSHMAIN occupies a line with
                   neither column filled, exactly as it does for a no-op
                   .EVEN.  Listing the pad byte instead made the line
                   look as though a zero had been stored, which it has
                   not: store_word is never called here.  .BLKB has the
                   same property and has always been listed bare. */

                /* The pad byte belongs to the section even when nothing
                   follows it: "PRBUF: .BLKB 65. / .EVEN / .END" is a
                   section of 66 bytes (the TKB map of TSTNTPK, VERIFY's
                   DATA), so the size follows DOT as it does for storing. */

                case P_EVEN:
                    if (DOT & 1) {
                        DOT++;
                        change_dot(tr, 0);
                    }
                    return 1;

                case P_ODD:
                    if (!(DOT & 1)) {
                        DOT++;
                        change_dot(tr, 0);
                    }
                    return 1;

                case P_ASECT:
                    go_section(tr, &absolute_section);
                    return 1;

                case P_CSECT:
                case P_PSECT:
                    {
                        SYMBOL         *sectsym;
                        SECTION        *sect;

                        label = get_symbol(cp, &cp, NULL);
                        if (label == NULL)
                            label = memcheck(strdup(""));       /* Allow blank */

                        sectsym = lookup_sym(label, &section_st);
                        if (sectsym) {
                            sect = sectsym->section;
                            free(label);
                        } else {
                            sect = new_section();
                            sect->label = label;
                            sect->flags = 0;
                            sect->pc = 0;
                            sect->size = 0;
                            sect->type = SECTION_USER;
                            sections[sector++] = sect;
                            sectsym = add_sym(label, 0, 0, sect, &section_st);
                        }

                        if (op->value == P_PSECT)
                            sect->flags |= PSECT_REL;
                        else if (op->value == P_CSECT)
                            sect->flags |= PSECT_REL | PSECT_COM | PSECT_GBL;

                        while (cp = skipdelim(cp), !EOL(*cp)) {
                            /* Parse section options */
                            char           *part;
                            int             ok = TRUE;

                            label = get_psect_option(cp, &cp);
                            if (label == NULL) {
                                report(stack->top, "Unknown flag given to " ".PSECT directive\n");
                                return 0;
                            }

                            for (part = label; part != NULL && ok;) {
                                char           *dot = strchr(part, '.');

                                if (dot != NULL)
                                    *dot = 0;

                                ok = psect_option(sect, part);
                                if (!ok) {
                                    report(stack->top, "Unknown flag %s given to " ".PSECT directive\n", part);
                                    break;
                                }

                                part = (dot != NULL) ? dot + 1 : NULL;
                            }

                            free(label);

                            if (!ok)
                                return 0;
                        }

                        go_section(tr, sect);

                        return 1;
                    }                  /* end PSECT code */
                    break;

                case P_WEAK:
                case P_GLOBL:
                    {
                        SYMBOL         *sym;

                        while (!EOL(*cp)) {
                            /* Loop and make definitions for
                               comma-separated symbols */
                            label = get_symbol(cp, &ncp, NULL);
                            if (label == NULL) {
                                report(stack->top, "Illegal .GLOBL/.WEAK " "syntax\n");
                                return 0;
                            }

                            sym = lookup_sym(label, &symbol_st);
                            if (sym) {
                                sym->flags |= SYMBOLFLAG_GLOBAL | (op->value == P_WEAK ? SYMBOLFLAG_WEAK : 0);
                            } else
                                sym = add_sym(label, 0,
                                              SYMBOLFLAG_GLOBAL | (op->value == P_WEAK ? SYMBOLFLAG_WEAK : 0),
                                              &absolute_section, &symbol_st);

                            free(label);
                            cp = skipdelim(ncp);
                        }
                    }
                    return 1;

                case P_WORD:
                    {
                        /* .WORD might be followed by nothing, which
                           is an implicit .WORD 0 */
                        if (EOL(*cp)) {
                            if (DOT & 1) {
                                report(stack->top, ".WORD on odd " "boundary\n");
                                DOT++; /* Fix it, too */
                            }
                            store_word(stack->top, tr, 2, 0);
                            return 1;
                        } else
                            return do_word(stack, tr, cp, 2);
                    }

                case P_BYTE:
                    if (EOL(*cp)) {
                        /* Blank .BYTE.  Same as .BYTE 0 */
                        store_word(stack->top, tr, 1, 0);
                        return 1;
                    } else
                        return do_word(stack, tr, cp, 1);

                case P_BLKW:
                case P_BLKB:
                    {
                        EX_TREE        *value;
                        unsigned        count;
                        char           *arg = skipwhite(cp);

                        /* LR 6.5.3: "These directives should not be
                           used without arguments.  However, if no
                           argument is present, a default value of 1 is
                           assumed."  Figure 6-6 prints bare ".BLKB"
                           lines -- "CHRSAV: .BLKB", "FLAG: .BLKB" -- as
                           ordinary usage, not as an error.

                           Without this the operand-less form went to
                           parse_expr with nothing left on the line,
                           which does not reduce to a literal, and the
                           line was rejected with "Argument to .BLKB/.BLKW
                           must be constant" while reserving nothing at
                           all.  DEC reserves one word, which SHW.LST
                           shows plainly: SSHVCL at 000000, SSHKCL at
                           000002, SSHKSL at 000004, SSHHMK at 000006,
                           SSHSFZ at 000010.

                           This is not a corner of the language nobody
                           uses.  The DCB, SCB and UCB pointers in
                           sshdscr.inc are written this way and 17 of
                           the SSH samples include that file, so every
                           address after them landed short by a word.

                           Blank .BYTE above does the same thing for the
                           same reason, with 0 as its default. */

                        if (EOL(*arg))
                            count = 1;
                        else {
                            value = parse_expr(arg, 0);

                            if (value->type != EX_LIT) {
                                report(stack->top, "Argument to .BLKB/.BLKW "
                                       "must be constant\n");
                                free_tree(value);
                                return 0;
                            }

                            count = value->data.lit;
                            free_tree(value);
                        }

                        list_value(stack->top, DOT);
                        {
                            const unsigned before = DOT;

                            DOT += count * (op->value == P_BLKW ? 2 : 1);
                            /* The PDP-11 address space is 16 bits.  An absolute section that is positioned just below
                               the top (".=177756", as the executive's UCB offset table does) and reserves space across
                               zero must wrap to 0.  Left as 200000 it put bit 16 in every label that follows (U.CCBA
                               and the rest of UCBDF$), and from there into .BLKB counts and ULEN/2 style divisions:
                               PTYINI copied 32812 words per unit instead of 44.  Only a crossing of the 16-bit
                               boundary from below wraps: a negative origin (".=-20.") already counts up through zero
                               in 32 bits. */
                            if (!(current_pc->section->flags & PSECT_REL) && before <= 0xFFFF && DOT > 0xFFFF)
                                DOT &= 0xFFFF;
                        }
                        change_dot(tr, 0);
                        return 1;
                    }

                case P_ASCIZ:
                case P_ASCII:
                    {
                        EX_TREE        *value;

                        do {
                            cp = skipwhite(cp);
                            if (*cp == '<') {
                                /* One bracketed group is exactly one
                                   character.  LR 6.3.4: "A non-printing
                                   character can be expressed only by
                                   enclosing its equivalent octal value
                                   within angle brackets.  Each set of
                                   angle brackets so used represents a
                                   single character."

                                   parse_expr will not do this.  It
                                   parses a whole expression, so
                                   whatever follows the closing '>' gets
                                   folded in when that character happens
                                   to be a binary operator.  ".ASCII
                                   <12>/SSH>/" is exactly that shape: the
                                   '/' that opens the next string is
                                   division at parse.c, the tail is
                                   absorbed into the expression for
                                   <12>, and the line dies with
                                   "Invalid expression".  brackrange
                                   locates the matching '>' first; the
                                   expression is then parsed out of a
                                   copy that stops there. */

                                int             start,
                                                len;
                                char           *endcp;
                                char           *inner;

                                if (!brackrange(cp, &start, &len, &endcp)) {
                                    report(stack->top,
                                           "Illegal .ASCII expression\n");
                                    return 0;
                                }

                                inner = memcheck(malloc(len + 1));
                                memcpy(inner, cp + start, len);
                                inner[len] = 0;

                                value = parse_expr(inner, 0);
                                cp = endcp;
                                store_value(stack, tr, 1, value);
                                free_tree(value);
                            } else if (*cp == '^') {
                                /* A byte value */
                                value = parse_expr(cp, 0);
                                cp = value->cp;
                                store_value(stack, tr, 1, value);
                                free_tree(value);
                            } else {
                                char            quote = *cp++;

                                while (*cp && *cp != '\n' && *cp != quote)
                                    store_word(stack->top, tr, 1, *cp++);
                                cp++;  /* Skip closing quote */
                            }

                            cp = skipwhite(cp);
                        } while (!EOL(*cp));

                        if (op->value == P_ASCIZ) {
                            store_word(stack->top, tr, 1, 0);
                        }

                        return 1;
                    }

                case P_RAD50:
                    if (DOT & 1) {
                        report(stack->top, ".RAD50 on odd " "boundary\n");
                        DOT++;         /* Fix it */
                    }

                    while (!EOL(*cp)) {
                        char            endstr[6];
                        int             len;
                        char           *radstr;
                        char           *radp;

                        endstr[0] = *cp++;
                        endstr[1] = '\n';
                        endstr[2] = 0;

                        len = strcspn(cp, endstr);
                        radstr = memcheck(malloc(len + 1));
                        memcpy(radstr, cp, len);
                        radstr[len] = 0;
                        cp += len;
                        if (*cp && *cp != '\n')
                            cp++;
                        for (radp = radstr; *radp;) {
                            unsigned        rad;

                            rad = rad50(radp, &radp);
                            store_word(stack->top, tr, 2, rad);
                        }
                        free(radstr);

                        cp = skipwhite(cp);
                    }
                    return 1;

                default:
                    report(stack->top, "Unimplemented directive %s\n", op->label);
                    return 0;
                }                      /* end switch (PSEUDO operation) */

            case SECTION_INSTRUCTION:
                {
                    /* The PC must always be even. */
                    if (DOT & 1) {
                        report(stack->top, "Instruction on odd address\n");
                        DOT++;         /* ...and fix it... */
                    }

                    switch (op->flags & OC_MASK) {
                    case OC_NONE:
                        /* No operands. */
                        store_word(stack->top, tr, 2, op->value);
                        return 1;

                    case OC_MARK:
                        /* MARK, EMT, TRAP */  {
                            EX_TREE        *value;
                            unsigned        word;

                            cp = skipwhite(cp);
                            if (*cp == '#')
                                cp++;  /* Allow the hash, but
                                          don't require it */
                            value = parse_expr(cp, 0);
                            if (value->type != EX_LIT) {
                                report(stack->top, "Instruction requires " "simple literal operand\n");
                                word = op->value;
                            } else {
                                word = op->value | value->data.lit;
                            }

                            store_word(stack->top, tr, 2, word);
                            free_tree(value);
                        }
                        return 1;

                    case OC_1GEN:
                        /* One general addressing mode */  {
                            ADDR_MODE       mode;
                            unsigned        word;

                            if (!get_mode(cp, &cp, &mode)) {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                 //           if (op->value == 0100 && (mode.type & 07) == 0) { // Error!!
                            if (op->value == 0100 && (mode.type & 070) == 0) {
                                report(stack->top, "JMP Rn is illegal\n");
                                /* But encode it anyway... */
                            }

                            /* Build instruction word */
                            word = op->value | mode.type;
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &mode, stack->top);
                        }
                        return 1;

                    case OC_2GEN:
                        /* Two general addressing modes */  {
                            ADDR_MODE       left,
                                            right;
                            unsigned        word;

                            if (!get_mode(cp, &cp, &left)) {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                            if (*cp++ != ',') {
                                report(stack->top, "Illegal syntax\n");
                                free_addr_mode(&left);
                                return 0;
                            }

                            if (!get_mode(cp, &cp, &right)) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_addr_mode(&left);
                                return 0;
                            }

                            /* Build instruction word */
                            word = op->value | left.type << 6 | right.type;
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &left, stack->top);
                            mode_extension(tr, &right, stack->top);
                        }
                        return 1;

                    case OC_BR:
                        /* branches */  {
                            EX_TREE        *value;
                            unsigned        offset;

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            /* Relative PSECT or absolute? */
                            if (current_pc->section->flags & PSECT_REL) {
                                SYMBOL         *sym;

                                /* Can't branch unless I can
                                   calculate the offset. */

                                /* You know, I *could* branch
                                   between sections if I feed the
                                   linker a complex relocation
                                   expression to calculate the
                                   offset.  But I won't. */

                                if (!express_sym_offset(value, &sym, &offset)
                                    || sym->section != current_pc->section) {
                                    report(stack->top, "Bad branch target\n");
                                    store_word(stack->top, tr, 2, op->value);
                                    free_tree(value);
                                    return 0;
                                }

                                /* Compute the branch offset and
                                   check for addressability */
                                offset += sym->value;
                                offset -= DOT + 2;
                            } else {
                                if (value->type != EX_LIT) {
                                    report(stack->top, "Bad branch target\n");
                                    store_word(stack->top, tr, 2, op->value);
                                    free_tree(value);
                                    return 0;
                                }

                                offset = value->data.lit - (DOT + 2);
                            }

                            /* Out of range, DEC still assembles the line.

                               LR, "Addressing modes", on the branch
                               instructions: the low-order byte carries
                               an 8-bit signed offset, and a target
                               whose offset falls outside -128..+127
                               "generate[s] an error code (A) in the
                               assembly listing".  Flagged, but still
                               assembled -- and what it fills in is 0377,
                               an offset of -1 rather than nothing.

                               TSTRMSCF.LST shows this on both branch
                               shapes and across every distance in the
                               file.  Nine BCS to F10$..F83$, at byte
                               distances 0472 through 01114, all come out
                               103777 -- that is BCS's 0103400 with 0377
                               ORed into the low byte.  Ten BR to F98$,
                               at distances 0402 through 01214, all come
                               out 000777, the same 0377 ORed into BR's
                               000400.  No formula produces one constant
                               from those distances, so it is the filler
                               DEC uses, not a truncated offset.

                               This used to write 0, which left the
                               offset field clear -- a branch to the
                               instruction after it.  Both are wrong
                               code for a source that will not link;
                               0377 is what DEC wrote. */

                            if (!check_branch(stack, offset, -256, 255))
                                offset = 0777;

                            /* Emit the branch code */
                            offset &= 0777;     /* Reduce to 9 bits */
                            offset >>= 1;       /* Shift to become
                                                   word offset */

                            store_word(stack->top, tr, 2, op->value | offset);

                            free_tree(value);
                        }
                        return 1;

                    case OC_SOB:
                        {
                            EX_TREE        *value;
                            unsigned        reg;
                            unsigned        offset;

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            reg = get_register(value);
                            free_tree(value);
                            if (reg == NO_REG) {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                            cp = skipwhite(cp);
                            if (*cp++ != ',') {
                                report(stack->top, "Illegal syntax\n");
                                return 0;
                            }

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            /* Relative PSECT or absolute? */
                            if (current_pc->section->flags & PSECT_REL) {
                                SYMBOL         *sym;

                                if (!express_sym_offset(value, &sym, &offset)) {
                                    report(stack->top, "Bad branch target\n");
                                    free_tree(value);
                                    return 0;
                                }
                                /* Must be same section */
                                if (sym->section != current_pc->section) {
                                    report(stack->top, "Bad branch target\n");
                                    free_tree(value);
                                    offset = 0;
                                } else {
                                    /* Calculate byte offset */
                                    offset += DOT + 2;
                                    offset -= sym->value;
                                }
                            } else {
                                if (value->type != EX_LIT) {
                                    report(stack->top, "Bad branch " "target\n");
                                    offset = 0;
                                } else {
                                    offset = DOT + 2 - value->data.lit;
                                }
                            }

                            if (!check_branch(stack, offset, 0, 126))
                                offset = 0;

                            offset &= 0177;     /* Reduce to 7 bits */
                            offset >>= 1;       /* Shift to become word offset */
                            store_word(stack->top, tr, 2, op->value | offset | (reg << 6));

                            free_tree(value);
                        }
                        return 1;

                    case OC_ASH:
                        /* First op is gen, second is register. */  {
                            ADDR_MODE       mode;
                            EX_TREE        *value;
                            unsigned        reg;
                            unsigned        word;

                            if (!get_mode(cp, &cp, &mode)) {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                            cp = skipwhite(cp);
                            if (*cp++ != ',') {
                                report(stack->top, "Illegal addressing mode\n");
                                free_addr_mode(&mode);
                                return 0;
                            }
                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            reg = get_register(value);
                            if (reg == NO_REG) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                free_addr_mode(&mode);
                                return 0;
                            }

                            /* Instruction word */
                            word = op->value | mode.type | (reg << 6);
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &mode, stack->top);
                            free_tree(value);
                        }
                        return 1;

                    case OC_JSR:
                        /* First op is register, second is gen. */  {
                            ADDR_MODE       mode;
                            EX_TREE        *value;
                            unsigned        reg;
                            unsigned        word;

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            reg = get_register(value);
                            if (reg == NO_REG) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                return 0;
                            }

                            cp = skipwhite(cp);
                            if (*cp++ != ',') {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                            if (!get_mode(cp, &cp, &mode)) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                return 0;
                            }
                            word = op->value | mode.type | (reg << 6);
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &mode, stack->top);
                            free_tree(value);
                        }
                        return 1;

                    case OC_1REG:
                        /* One register (RTS) */  {
                            EX_TREE        *value;
                            unsigned        reg;

                            value = parse_expr(cp, 0);
                            cp = value->cp;
                            reg = get_register(value);
                            if (reg == NO_REG) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                reg = 0;
                            }

                            store_word(stack->top, tr, 2, op->value | reg);
                            free_tree(value);
                        }
                        return 1;

                    case OC_1FIS:
                        /* One one gen and one reg 0-3 */  {
                            ADDR_MODE       mode;
                            EX_TREE        *value;
                            unsigned        reg;
                            unsigned        word;

                            if (!get_mode(cp, &cp, &mode)) {
                                report(stack->top, "Illegal addressing mode\n");
                                return 0;
                            }

                            cp = skipwhite(cp);
                            if (*cp++ != ',') {
                                report(stack->top, "Illegal addressing mode\n");
                                free_addr_mode(&mode);
                                return 0;
                            }

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            reg = get_register(value);
                            if (reg == NO_REG || reg > 4) {
                                report(stack->top, "Invalid destination register\n");
                                reg = 0;
                            }

                            word = op->value | mode.type | (reg << 6);
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &mode, stack->top);
                            free_tree(value);
                        }
                        return 1;

                    case OC_2FIS:
                        /* One reg 0-3 and one gen */  {
                            ADDR_MODE       mode;
                            EX_TREE        *value;
                            unsigned        reg;
                            unsigned        word;
                            int             ok = 1;

                            value = parse_expr(cp, 0);
                            cp = value->cp;

                            reg = get_register(value);
                            if (reg == NO_REG || reg > 4) {
                                report(stack->top, "Illegal source register\n");
                                reg = 0;
                                ok = 0;
                            }

                            cp = skipwhite(cp);
                            if (*cp++ != ',') {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                return 0;
                            }

                            if (!get_mode(cp, &cp, &mode)) {
                                report(stack->top, "Illegal addressing mode\n");
                                free_tree(value);
                                return 0;
                            }

                            word = op->value | mode.type | (reg << 6);
                            store_word(stack->top, tr, 2, word);
                            mode_extension(tr, &mode, stack->top);
                            free_tree(value);
                        }
                        return 1;

                    default:
                        report(stack->top, "Unimplemented instruction format\n");
                        return 0;
                    }                  /* end(handle an instruction) */
                }
                break;
            }                          /* end switch(section type) */
        }                              /* end if (op is a symbol) */
    }

    /* Only thing left is an implied .WORD directive */
    /*JH: fall through in case of illegal opcode, illegal label! */
    free(label);

    return do_word(stack, tr, cp, 2);
}

/* assemble_stack assembles the input stack.  It returns the error
   count. */

int assemble_stack(
    STACK *stack,
    TEXT_RLD *tr)
{
    int             res;
    int             errcount = 0;

    while ((res = assemble(stack, tr)) >= 0) {
        list_flush();
        if (res == 0)
            errcount++;                   /* Count an error */
    }

    return errcount;
}
