
#ifndef PARSE__H
#define PARSE__H

#include "symbols.h"
#include "assemble_aux.h"              /* ADDR_MODE */


/* A local symbol that belongs to a particular local symbol block, whatever
   block the text is read in.  The ?-dummy labels a macro call generates
   are spelled BLOCKMARK, the block number, BLOCKMARK, then "64$", so that
   they stay apart from the locals in the caller and in the macro body,
   which are all in the caller's block as they are in DEC's MACRO.  See
   expandmacro.  The listing leaves the mark out. */
#define BLOCKMARK '\001'

// is char 'c' part of a symbol?
#define issym(c) (isalpha(c) || isdigit(c) \
		|| (c) == '.' || (c) == '$' \
		|| (symbol_allow_underscores && (c) == '_'))


/* Steps over a BLOCKMARK prefix.  *block is its block number, or -1 if there is none. */
char           *skip_blockmark(
    char *cp,
    int *block);

char           *skipwhite(
    char *cp);
char           *skipdelim(
    char *cp);

SYMBOL         *get_op(
    char *cp,
    char **endp);
char           *getstring(
    char *cp,
    char **endp);
char           *get_fspec(
    char *cp,
    char **endp);
char           *get_symbol(
    char *cp,
    char **endp,
    int *islocal);
int             get_mode(
    char *cp,
    char **endp,
    ADDR_MODE *mode);

EX_TREE        *parse_expr(
    char *cp,
    int undef);
int             parse_float(
    char *cp,
    char **endp,
    int size,
    unsigned *flt);

int             brackrange(
    char *cp,
    int *start,
    int *length,
    char **endp);





#endif
