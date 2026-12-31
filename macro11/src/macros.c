
#define MACROS__C


/*
 Dealing with MACROs
*/

#include <stdlib.h>
#include <string.h>
#include <ctype.h>

#include "macros.h"                    /* my own definitions */

#include "util.h"
#include "assemble_globals.h"
#include "assemble_aux.h"
#include "listing.h"
#include "parse.h"
#include "rept_irpc.h"
#include "stream2.h"
#include "symbols.h"


/* Here's where I pretend I'm a C++ compiler.  :-/ */

/* *** derive a MACRO_STREAM from a BUFFER_STREAM with a few other args */


/* macro_stream_delete is called when a macro expansion is
   exhausted.  The unique behavior is to unwind any stacked
   conditionals.  This allows a nested .MEXIT to work.  */

void macro_stream_delete(
    STREAM *str)
{
    MACRO_STREAM   *mstr = (MACRO_STREAM *) str;

    /* Give the caller's local symbol block back.  See expandmacro for
       why the expansion had it moved aside, and why by a shift rather
       than by a number of its own.  This belongs next to the
       conditional stack: both are the caller's state, borrowed for
       the duration of the expansion and handed back here. */

    lsb -= mstr->shift;

    pop_cond(mstr->cond);
    buffer_stream_delete(str);
}

/* is_expansion_stream says whether a line comes from the body of a
   macro or a repeat block rather than from a file.  assemble.c uses it
   to leave expansion lines out of the listing under -d ME; expandmacro
   uses it to tell a nested call from a top-level one.  .IRP and .IRPC
   expand the same way as .MACRO, so they count too. */

STREAM_VTBL     macro_stream_vtbl = {
    macro_stream_delete, buffer_stream_gets, buffer_stream_rewind
};

int is_expansion_stream(
    STREAM_VTBL *vtbl)
{
    return vtbl == &macro_stream_vtbl
        || vtbl == &rept_stream_vtbl
        || vtbl == &irp_stream_vtbl
        || vtbl == &irpc_stream_vtbl;
}

STREAM         *new_macro_stream(
    STREAM *refstr,
    BUFFER *buf,
    MACRO *mac,
    int nargs)
{
    MACRO_STREAM   *mstr = memcheck(malloc(sizeof(MACRO_STREAM))); {
        char           *name = memcheck(malloc(strlen(refstr->name) + 32));

        sprintf(name, "%s:%d->%s", refstr->name, refstr->line, mac->sym.label);
        buffer_stream_construct(&mstr->bstr, buf, name);
        free(name);
    }

    mstr->bstr.stream.vtbl = &macro_stream_vtbl;
    /* .NARG reads this, and the manual (MACRO-11 LR, 7.4.1) says it is
       equated to "the number of arguments in the macro call", so the
       caller counts them and passes the number rather than having it
       recounted here from the list.  The list expandmacro hands over
       has already been padded to one entry per dummy argument, and
       counting that gives the width of the dummy list instead. */

    mstr->nargs = nargs;
    mstr->cond = last_cond;
    mstr->shift = 0;         /* expandmacro sets this when the call
                                shifted the block */
    return &mstr->bstr.stream;
}

/* read_body fetches the body of .MACRO, .REPT, .IRP, or .IRPC into a
   BUFFER. */

void read_body(
    STACK *stack,
    BUFFER *gb,
    char *name,
    int called)
{
    int             nest;

    /* Read the stream in until the end marker is hit */

    /* Note: "called" says that this body is being pulled from a macro
       library, and so under no circumstance should it be listed. */

    nest = 1;
    for (;;) {
        SYMBOL         *op;
        char           *nextline;
        char           *cp;

        nextline = stack_gets(stack);  /* Now read the line */
        if (nextline == NULL) {        /* End of file. */
            report(stack->top, "Macro body not closed\n");
            break;
        }

        /* name is NULL when the caller is expanding rather than
           defining: the .REPT/.IRP/.IRPC callers have nothing to name
           the body after, and macros.c passes the .MACRO label when it
           is reading a definition.  An expansion is governed by ME and
           a definition by MD, so testing list_md for both leaves -d ME
           still listing the body of every repeat block it runs. */

        if (!called
            && (list_level - 1 + (name != NULL ? list_md : list_me)) > 0) {
            list_flush();
            list_source(stack->top, nextline);
        }

        op = get_op(nextline, &cp);

        if (op == NULL) {              /* Not a pseudo-op */
            buffer_append_line(gb, nextline);
            continue;
        }
        if (op->section->type == SECTION_PSEUDO) {
            if (op->value == P_MACRO || op->value == P_REPT || op->value == P_IRP || op->value == P_IRPC)
                nest++;

            if (op->value == P_ENDM || op->value == P_ENDR) {
                /* The nesting count is what ends the body, not the
                   name on the .ENDM.  DEC's "define it once, then
                   redefine it empty" libraries put a same-named
                   .MACRO/.ENDM pair at the end of the body -- BDOFF$,
                   FCSMC$, FDOFF$, NBOFF$ and about sixty others do --
                   so that the second call expands to nothing.  With
                   the name winning here the inner .ENDM closed the
                   outer body a line early, the trailing .ENDM was
                   left as a stray, and every one of those macros
                   lost its real body.  A name that does not match
                   the definition being read is DEC's error A, which
                   this does not report; it still ends the current
                   definition, as the manual says it does. */

                nest--;
            }

            if (nest == 0)
                return;                /* All done. */
        }

        buffer_append_line(gb, nextline);
    }
}

/* Diagnostic: dumpmacro dumps a macro definition to stdout.
   I used this for debugging; it's not called at all right now, but
   I hate to delete good code. */

void dumpmacro(
    MACRO *mac,
    FILE *fp)
{
    ARG            *arg;

    fprintf(fp, ".MACRO %s ", mac->sym.label);

    for (arg = mac->args; arg != NULL; arg = arg->next) {
        fputs(arg->label, fp);
        if (arg->value) {
            fputc('=', fp);
            fputs(arg->value, fp);
        }
        fputc(' ', fp);
    }
    fputc('\n', fp);

    fputs(mac->text->buffer, fp);

    fputs(".ENDM\n", fp);
}

/* defmacro - define a macro. */
/* Also used by .MCALL to pull macro definitions from macro libraries */

MACRO          *defmacro(
    char *cp,
    STACK *stack,
    int called)
{
    MACRO          *mac;
    ARG            *arg,
                  **argtail;
    char           *label;

    cp = skipwhite(cp);
    label = get_symbol(cp, &cp, NULL);
    if (label == NULL) {
        report(stack->top, "Invalid macro definition\n");
        return NULL;
    }

    /* Allow redefinition of a macro; new definition replaces the old. */
    mac = (MACRO *) lookup_sym(label, &macro_st);
    if (mac) {
        /* Remove from the symbol table... */
        remove_sym(&mac->sym, &macro_st);
        free_macro(mac);
    }

    mac = new_macro(label);

    add_table(&mac->sym, &macro_st);

    argtail = &mac->args;
    cp = skipdelim(cp);

    while (!EOL(*cp)) {
        arg = new_arg();
        arg->locsym = *cp == '?';
        if (arg->locsym) /* special argument flag? */
            cp++;
        arg->label = get_symbol(cp, &cp, NULL);
        if (arg->label == NULL) {
            /* It turns out that I have code which is badly formatted
               but which MACRO.SAV assembles.  Sigh.  */
            /* So, just quit defining arguments. */
            break;
#if 0
            report(str, "Illegal macro argument\n");
            remove_sym(&mac->sym, &macro_st);
            free_macro(mac);
            return NULL;
#endif
        }

        cp = skipwhite(cp);
        if (*cp == '=') {
            /* Default substitution given */
            arg->value = getstring(cp + 1, &cp);
            if (arg->value == NULL) {
                report(stack->top, "Illegal macro argument\n");
                remove_sym(&mac->sym, &macro_st);
                free_macro(mac);
                return NULL;
            }
        }

        /* Append to list of arguments */
        arg->next = NULL;
        *argtail = arg;
        argtail = &arg->next;

        cp = skipdelim(cp);
    }

    /* Read the stream in until the end marker is hit */  {
        BUFFER         *gb;
        int             levelmod = 0;

        gb = new_buffer();

        if (!called && !list_md) {
            list_level--;
            levelmod = 1;
        }

        read_body(stack, gb, mac->sym.label, called);

        list_level += levelmod;

        if (mac->text != NULL)         /* Discard old macro body */
            buffer_free(mac->text);

        mac->text = gb;
    }

    return mac;
}



/* Allocate a new ARG */

ARG            *new_arg(
    void)
{
    ARG            *arg = memcheck(malloc(sizeof(ARG)));

    arg->locsym = 0;
    arg->literal = 0;
    arg->value = NULL;
    arg->next = NULL;
    arg->label = NULL;
    return arg;
}


/* Free a list of args (as for a macro, or a macro expansion) */

static void free_args(
    ARG *arg)
{
    ARG            *next;

    while (arg) {
        next = arg->next;
        if (arg->label) {
            free(arg->label);
            arg->label = NULL;
        }
        if (arg->value) {
            free(arg->value);
            arg->value = NULL;
        }
        free(arg);
        arg = next;
    }
}


/* find_arg - looks for an arg with the given name in the given
   argument list */

static ARG     *find_arg(
    ARG *arg,
    char *name)
{
    for (; arg != NULL; arg = arg->next)
        if (strcmp(arg->label, name) == 0)
            return arg;

    return NULL;
}

/* subst_args - given a BUFFER and a list of args, generate a new
   BUFFER with argument replacement having taken place. */

BUFFER         *subst_args(
    BUFFER *text,
    ARG *args)
{
    char           *in;
    char           *begin;
    BUFFER         *gb;
    char           *label;
    ARG            *arg;

    gb = new_buffer();

    /* Blindly look for argument symbols in the input. */
    /* Don't worry about quotes or comments. */

    for (begin = in = text->buffer; in < text->buffer + text->length;) {
        char           *next;

        if (issym(*in)) {
            label = get_symbol(in, &next, NULL);
            if (label) {
                if ((arg = find_arg(args, label))) {
                    /* An apostrophe may appear before or after the symbol. */
                    /* In either case, remove it from the expansion. */

                    if (in > begin && in[-1] == '\'')
                        in--;          /* Don't copy it. */
                    if (*next == '\'')
                        next++;

                    /* Copy prior characters */
                    buffer_appendn(gb, begin, (int) (in - begin));
                    /* Copy replacement string */
                    buffer_append_line(gb, arg->value);
                    in = begin = next;
                    --in;              /* prepare for subsequent increment */
                }
                free(label);
                in = next;
            } else
                in++;
        } else
            in++;
    }

    /* Append the rest of the text */
    buffer_appendn(gb, begin, (int) (in - begin));

    return gb;                         /* Done. */
}

/* eval_arg - the language allows an argument expression to be given
   as "\expression" which means, evaluate the expression and
   substitute the numeric value in the current radix. */

void eval_arg(
    STREAM *refstr,
    ARG *arg)
{
    /* Check for value substitution */

    if (arg->value[0] == '\\' && !arg->literal) {
        EX_TREE        *value = parse_expr(arg->value + 1, 0);
        unsigned        word = 0;
        char            temp[10];

        if (value->type != EX_LIT) {
            report(refstr, "Constant value required\n");
        } else
            word = value->data.lit;

        free_tree(value);

        /* printf can't do base 2. */
        my_ultoa(word & 0177777, temp, radix);
        free(arg->value);
        arg->value = memcheck(strdup(temp));
    }
}

/* Nested expansions can revisit a block after other blocks were active.
   Keep its allocation cursor until the pass ends rather than restoring an
   old cursor when an expansion returns. */
typedef struct local_cursor {
    int block;
    int next;
    struct local_cursor *link;
} LOCAL_CURSOR;

#define LOCAL_CURSOR_BUCKETS 1024
static LOCAL_CURSOR *local_cursors[LOCAL_CURSOR_BUCKETS];

void reset_macro_local_symbols(void)
{
    int bucket;
    for (bucket = 0; bucket < LOCAL_CURSOR_BUCKETS; bucket++) {
        while (local_cursors[bucket] != NULL) {
            LOCAL_CURSOR *next = local_cursors[bucket]->link;
            free(local_cursors[bucket]);
            local_cursors[bucket] = next;
        }
    }
}

static int next_macro_local_symbol(int block)
{
    LOCAL_CURSOR *cursor;
    unsigned bucket = (unsigned) block % LOCAL_CURSOR_BUCKETS;
    for (cursor = local_cursors[bucket]; cursor != NULL; cursor = cursor->link) {
        if (cursor->block == block)
            break;
    }
    if (cursor == NULL) {
        cursor = memcheck(malloc(sizeof(*cursor)));
        cursor->block = block;
        cursor->next = LOCSYM_FIRST;
        cursor->link = local_cursors[bucket];
        local_cursors[bucket] = cursor;
    }
    if (cursor->next > LOCSYM_MAX)
        cursor->next = LOCSYM_MAX;
    return cursor->next++;
}

/* expandmacro - return a STREAM containing the expansion of a macro */

STREAM         *expandmacro(
    STREAM *refstr,
    MACRO *mac,
    char *cp)
{
    ARG            *arg,
                   *args,
                   *macarg;
    char           *label;
    int             nargs;
    int             after_comma;
    int             generated;       /* Did this call use a ?-dummy? */
    STREAM         *str;
    BUFFER         *buf;

    args = NULL;
    arg = NULL;
    after_comma = 0;
    generated = 0;       /* A macro with no dummy arguments never runs
                            the loop that would set it */

    /* Parse the arguments */

    while (!EOL(*cp) || after_comma) {
        char           *nextcp;

        /* One extra iteration per trailing comma, no more.  Without
           this the flag stays set for good and the loop runs on until
           the positional lookup has filled every dummy argument. */

        after_comma = 0;

        /* Check for named argument */
        label = get_symbol(cp, &nextcp, NULL);
        if (label && (nextcp = skipwhite(nextcp), *nextcp == '=') && (macarg = find_arg(mac->args, label))) {
            /* Check if I've already got a value for it */
            if (find_arg(args, label) != NULL) {
                report(refstr, "Duplicate submission of keyword " "argument %s\n", label);
                free(label);
                free_args(args);
                return NULL;
            }

            arg = new_arg();
            arg->label = label;
            nextcp = skipwhite(nextcp + 1);
            arg->literal = (*nextcp != '\\');
            arg->value = getstring(nextcp, &nextcp);
        } else {
            if (label)
                free(label);

            /* Find correct positional argument */

            for (macarg = mac->args; macarg != NULL; macarg = macarg->next) {
                if (find_arg(args, macarg->label) == NULL)
                    break;             /* This is the next positional arg */
            }

            if (macarg == NULL)
                break;                 /* Don't pick up any more arguments. */

            arg = new_arg();
            arg->label = memcheck(strdup(macarg->label));       /* Copy the name */
            arg->literal = (*cp != '\\');
            arg->value = getstring(cp, &nextcp);
        }

        arg->next = args;
        args = arg;

        eval_arg(refstr, arg);         /* Check for expression evaluation */

        cp = skipdelim(nextcp);

        /* A comma separates arguments exactly as it does in a .BYTE or
           .WORD list: the count is one more than the number of commas,
           so a field that ends in a comma still has a final, blank,
           argument after it.  DEC's own listing for a "THREE 1," call
           reports .NARG = 2, and the library code that calls
           "RVP$ #IOSB," depends on it -- the guards in RVP$ test
           "$$$ARG" against the position of each argument, so counting
           one there instead of two is what left SSHKEX two bytes short.

           The blank argument still lands on the same dummy the defaults
           loop below would have filled with "", so only the count moves;
           substitution is unaffected either way. */

        if (EOL(*cp) && *skipwhite(nextcp) == ',')
            after_comma = 1;
    }

    /* Count what the caller actually submitted.  This has to happen
       here: the loop below appends an entry for every dummy argument
       that was not supplied, so the list afterwards is as long as the
       dummy list whatever the call passed. */

    for (nargs = 0, arg = args; arg != NULL; arg = arg->next)
        nargs++;

    /* Now go back and fill in defaults */  {
        for (macarg = mac->args; macarg != NULL; macarg = macarg->next) {
            arg = find_arg(args, macarg->label);
            if (arg == NULL) {
                arg = new_arg();
                arg->label = memcheck(strdup(macarg->label));
                if (macarg->locsym) {
                    char            temp[32];

                    /* Here's where we generate local labels.  LR 3.5
                       reserves 64$ through 127$ for the ones MACRO-11
                       generates itself and tells the writer to use 1$ to
                       63$ and 128$ up, so generation starts there.

                       This used to have a second constraint as well: the
                       number had to stay narrow enough to survive
                       add_sym truncating the mangled name to symbol_len,
                       because get_symbol appends the local symbol block
                       number and a five-digit block pushed the result
                       past the limit, where the definition and the
                       reference stopped matching.  add_sym no longer
                       truncates a local name -- see the note there -- so
                       that constraint is gone.

                       Past 127$ the numbering carries on rather than
                       wrapping.  The reserved range holds 64 numbers,
                       and a block can want more than that: TSTSLH
                       expands a macro carrying two ?-dummy labels 48
                       times with no intervening label, which is 96 in
                       one local symbol block.  Wrapping put the last 32
                       back onto 64$ through 95$, redefining symbols that
                       were already defined, so the diagnostic read
                       "Illegal symbol definition 64$183" and named a
                       symbol that is entirely legal -- sending the
                       reader to look for a duplicate definition when
                       the cause was exhaustion 32 calls earlier.

                       The range is guidance, not a limit the assembler
                       enforces.  LR 3.5's only hard bound is the form
                       itself -- "n is a decimal integer from 1 to 65535"
                       -- and 128$ and up is what it tells a programmer
                       to use, so spilling into it is the same territory
                       a hand-written local symbol would be in anyway. */

                    sprintf(temp, "%c%d%c%d$", BLOCKMARK, lsb + LSB_GEN_SHIFT, BLOCKMARK,
                            next_macro_local_symbol(lsb + LSB_GEN_SHIFT));
                    arg->value = memcheck(strdup(temp));
                    generated = 1;
                } else if (macarg->value) {
                    arg->value = memcheck(strdup(macarg->value));
                } else
                    arg->value = memcheck(strdup(""));

                arg->next = args;
                args = arg;
            }
        }

        /* Move the block out from under the generated symbols.

           LR 7.3.5 says an expansion creates a local symbol block of
           its own -- "the appearance of a label, the .ENABL LSB
           directive, or the .PSECT directive, in the macro expansion
           will create a new local symbol block" -- and that is the
           obvious explanation for TSTSLH.  DEC hands out 64$ and 65$
           on each of 48 TVFY calls, in 48 blocks, so the reserved
           range is never exhausted and the hand-written 90$ and 95$
           at lines 696 and 699 are never in contention with anything.
           macro11 leaves the block alone, so under the .ENABL LSB at
           line 204 all 48 calls spend their 96 numbers in one block,
           and numbers 90 and 95 go to two of the dummies -- which
           turns the source's own 90$: into a redefinition.

           Opening a block per expansion, though, cannot be done by
           moving lsb somewhere new.  A local symbol is bound by the
           name get_symbol mangles it into, "<number>$<lsb>", and a
           forward reference only resolves because symbol_st survives
           from pass 0 into pass 1.  Hand the expansion a block number
           that counts expansions and pass 0 and pass 1 disagree about
           which number that is -- conditional assembly takes
           different branches while symbols are still undefined -- and
           every forward reference in the file stops resolving.  That
           is what TSTMSDS showed: pass 0 bound its generated symbols
           to 64$24, 64$27, 64$30 and pass 1 bound the same five to
           64$14, 64$17, 64$20, and the five "Bad branch target"
           diagnostics were exactly those.

           A shift is a function of where the caller already was, so
           it does not drift.  lsb + LSB_GEN_SHIFT is the same number
           in both passes wherever the caller's lsb is, and the caller
           gets its own back on the way out, which is what keeps a
           top-level local reference from falling out of its block the
           way an expansion that simply moved on would.

           Nested expansions shift again, so a macro inside a macro is
           in a block of its own rather than sharing the outer one's
           shifted block, and macro_stream_delete unwinds them in the
           order they were opened.

           A call that generated no ?-dummy never enters a block that
           is not the caller's, and shifts nothing. */

    }

    buf = subst_args(mac->text, args);

    str = new_macro_stream(refstr, buf, mac, nargs);

    free_args(args);
    buffer_free(buf);

    return str;
}


/* dump_all_macros is a diagnostic function that's currently not
   used.  I used it while debugging, and I haven't removed it. */

static void dump_all_macros(
    void)
{
    MACRO          *mac;
    SYMBOL_ITER     iter;

    for (mac = (MACRO *) first_sym(&macro_st, &iter); mac != NULL; mac = (MACRO *) next_sym(&macro_st, &iter)) {
        dumpmacro(mac, lstfile);

        printf("\n\n");
    }
}


/* Allocate a new macro */

MACRO          *new_macro(
    char *label)
{
    MACRO          *mac = memcheck(malloc(sizeof(MACRO)));

    mac->sym.flags = 0;
    mac->sym.label = label;
    mac->sym.stmtno = stmtno;
    mac->sym.next = NULL;
    mac->sym.section = &macro_section;
    mac->sym.value = 0;
    mac->args = NULL;
    mac->text = NULL;

    return mac;
}

/* free a macro, it's args, it's text, etc. */
void free_macro(
    MACRO *mac)
{
    if (mac->text) {
        free(mac->text);
    }
    free_args(mac->args);
    free_sym(&mac->sym);
}
