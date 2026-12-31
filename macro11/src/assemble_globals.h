
#ifndef ASSEMBLE_GLOBALS__H
#define ASSEMBLE_GLOBALS__H


#include "mlb.h"
#include "symbols.h"
#include "extree.h"
//#include "stream2.h"
//#include "object.h"



#define MAX_MLBS 32                    /* number of macro libraries */

/* The local symbol numbers MACRO-11 generates for a macro's "?DUMMY"
   arguments.  LR 3.5 reserves 64$ through 127$ for exactly that and
   tells the writer to use 1$ to 63$ and 128$ upwards.

   Those are guidance, not a bound the assembler enforces.  LR 3.5 says
   a local symbol is "of the form n$, where n is a decimal integer from
   1 to 65535, inclusive" -- 65535 is the only hard limit in the form,
   and 64$ through 127$ is where MACRO-11 starts counting, not where it
   stops.  A block that needs more than the reserved 64 carries on past
   127$; wrapping back to LOCSYM_FIRST redefines what is already
   defined and reports it against a symbol that looks perfectly legal. */

#define LOCSYM_FIRST 64
#define LOCSYM_MAX   65535

#define MAX_CONDS 256
typedef struct cond {
    int             ok;         /* What the condition evaluated to */
    char           *file;       /* What file and line it occurred */
    int             line;
} COND;


#ifndef ASSEMBLE_GLOBALS__C
/* GLOBAL VARIABLES */
extern int      pass;           /* The current assembly pass.  0 = first pass */
extern int      stmtno;         /* The current source line number */
extern int      radix;          /* The current input conversion radix */
extern int      lsb;            /* The current local symbol section identifier */
extern int      enabl_debug;    /* Whether assembler debugging is enabled */

extern int      enabl_ama;      /* When set, chooses absolute (037) versus
                                   PC-relative */
/* (067) addressing mode */
extern int      enabl_lsb;      /* When set, stops non-local symbol
                                   definitions from delimiting local
                                   symbol sections. */

extern int      enabl_gbl;      /* Implicit definition of global symbols */

extern int      suppressed;     /* Assembly suppressed by failed conditional */

extern MLB     *mlbs[MAX_MLBS]; /* macro libraries specified on the command line */
extern int      nr_mlbs;        /* Number of macro libraries */

/* System macro libraries.  LR 7.8 puts these last: the user-supplied
   files are searched in reverse command-line order and only then is
   the system library searched, "finishing, if necessary".  They are a
   separate array rather than extra -m entries because they must not
   take part in that reverse order.  Filled from the MACRO11_SYSLIB
   environment variable, or from -s, which replaces it. */

extern MLB     *sysmlbs[MAX_MLBS];
extern int      nr_sysmlbs;

/* The -I include search path, kept as the PATHSEP-separated string the
   user wrote rather than as a parsed list, because dec_filename is the
   only thing that reads it and it splits the string as it goes.
   Repeated -I options are concatenated with PATHSEP between them, as
   CC does.  MACRO11_INCLUDE supplies the default and any -I replaces
   it, the same arrangement -s and MACRO11_SYSLIB have. */

extern char    *include_path;

extern COND     conds[MAX_CONDS];       /* Stack of recent conditions */
extern int      last_cond;      /* 0 means no stacked cond. */

extern SECTION *sect_stack[32]; /* 32 saved sections */
extern int      sect_sp;        /* Stack pointer */

extern char    *module_name;    /* The module name (taken from the 'TITLE'); */

extern char    *ident;          /* .IDENT name */

extern EX_TREE *xfer_address;   /* The transfer address */

extern SYMBOL  *current_pc;     /* The current program counter */

extern unsigned last_dot_addr;  /* Last coded PC... */
extern SECTION *last_dot_section;       /* ...and it's program section */

/* The following are dummy psects for symbols which have meaning to
   the assembler: */
extern SECTION  register_section;
extern SECTION  pseudo_section; /* the section containing the  pseudo-operations */
extern SECTION  instruction_section;    /* the section containing instructions */
extern SECTION  macro_section;  /* Section for macros */

/* These are real psects that get written out to the object file */
extern SECTION  absolute_section;       /* The default  absolute section */
extern SECTION  blank_section;
extern SECTION *sections[256];  /* Array of sections in the order they were defined */
extern int      sector;         /* number of such sections */

#endif


#endif
