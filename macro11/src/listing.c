#define LISTING__C

#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include <stdarg.h>

#include "listing.h"                   /* my own definitions */

#include "util.h"
#include "parse.h"                     /* BLOCKMARK */
#include "assemble_globals.h"


/* GLOBAL VARIABLES */

int             list_md = 1;    /* option to list macro/rept definition = yes */

int             list_me = 1;    /* option to list macro/rept expansion = yes */

int             list_bex = 1;   /* option to show binary */

int             list_level = 1; /* Listing control level.  .LIST
                                   increments; .NLIST decrements */

int	   			list_hexout = 0 ;	   /* show assembled output in hex notation (standard is octal)*/


static char    *listline;       /* Source lines */

static char    *binline;        /* for octal expansion */

/* Whether there is an unfinished listing line to write.  list_source
   and list_value start one, list_flush finishes it, and list_fit can
   finish one and start another when a line of object code runs past
   the end of the line.  list_flush has to know, because -d ME turns
   off the listing of a macro expansion: assemble() then saves nothing
   for the body lines, and without this the flush would still emit an
   empty line for each one. */

static int     list_pending;

FILE           *lstfile = NULL;




/* do_list returns TRUE if listing is enabled. */

static int dolist(
    void)
{
    int             ok = lstfile != NULL && pass > 0 && list_level > 0;

    return ok;
}

/* list_source saves a text line for later listing by list_flush */

void list_source(
    STREAM *str,
    char *cp)
{
    if (dolist()) {
        int             len = strcspn(cp, "\n");

        /* Save the line text away for later... */
        if (listline)
            free(listline);
        listline = memcheck(malloc(len + 1));
        memcpy(listline, cp, len);
        listline[len] = 0;
        {
            /* BLOCKMARK, number, BLOCKMARK is for the lexer, not the reader */
            char           *r, *w;

            for (r = w = listline; *r; r++) {
                if (*r == BLOCKMARK) {
                    for (r++; *r && *r != BLOCKMARK; r++) ;
                    if (!*r)
                        break;
                } else
                    *w++ = *r;
            }
            *w = 0;
        }

        if (!binline)
            binline = memcheck(malloc(sizeof(LSTFORMAT) + 16));

        sprintf(binline, "%*s%*d", (int)SIZEOF_MEMBER(LSTFORMAT, flag), "", (int)SIZEOF_MEMBER(LSTFORMAT, line_number),
                str->line);

        list_pending = 1;
    }
}

/* list_flush produces a buffered list line. */

void list_flush(
    void)
{
    if (dolist() && list_pending) {
        padto(binline, offsetof(LSTFORMAT, source));
        fputs(binline, lstfile);
        fputs(listline, lstfile);
        fputc('\n', lstfile);
        listline[0] = 0;
        binline[0] = 0;
        list_pending = 0;
    }
}

/* list_fit checks to see if a word will fit in the current listing
   line.  If not, it flushes and prepares another line. */

static void list_fit(
    STREAM *str,
    unsigned addr)
{
    int             len = strlen(binline);
    size_t          col1 = offsetof(LSTFORMAT, source);
    size_t          col2 = offsetof(LSTFORMAT, pc);

    if (strlen(binline) >= col1) {
        int             offset = offsetof(LSTFORMAT, pc);

        list_flush();
        listline[0] = 0;
        binline[0] = 0;
		if (list_hexout)
			// extension: list binary output in hex notation: 4 digits with suffix "h"
			sprintf(binline, "%*s %5.4Xh", offset, "", addr);
		else
			// standard: list binary output in octal notation
			sprintf(binline, "%*s %6.6o", offset, "", addr);
        padto(binline, offsetof(LSTFORMAT, words));

        /* The flush above emptied the line; this one is the
           continuation of it and still has to be written. */

        list_pending = 1;
    } else if (strlen(binline) <= col2) {
        int flag_size = SIZEOF_MEMBER(LSTFORMAT, flag);
        int linenum_size = SIZEOF_MEMBER(LSTFORMAT, line_number);
		if (list_hexout)
			// extension: list binary output in hex notation:  4 digits with suffix "h"
			sprintf(binline, "%*s%*d %5.4Xh", flag_size, "",
                linenum_size, str->line, addr);
			else
			sprintf(binline, "%*s%*d %6.6o", flag_size, "",
                linenum_size, str->line, addr);
        padto(binline, offsetof(LSTFORMAT, words));
    }
}

/* The location column of a line that carries a label.

   DEC fills it in on every line that has a label, whether or not the
   statement produces any words:

        1106<TAB>003736<TAB><TAB><TAB><TAB>45$:<TAB>.IF NE DEBUG

   A label and a false .IF on the same line still get the address the
   label takes, and an unlabelled .IF gets nothing at all:

          70<TAB><TAB><TAB><TAB><TAB><TAB>.IF NE DEBUG

   macro11 wrote the location only from list_word and list_value, so a
   labelled line that generated nothing came out with the column blank
   and DEC's value missing from it.

   list_fit fills the same field, in the same format, for a line that
   does store a word.  A labelled line that goes on to store one takes
   this field here and then finds list_fit with nothing left to write,
   so it ends up with exactly what it would have had without the call.

   The address is the location counter as it stands when the label is
   parsed, which is the address the label takes: nothing on the line
   has been stored yet. */

void list_label(
    STREAM *str,
    unsigned addr)
{
    int             flag_size = SIZEOF_MEMBER(LSTFORMAT, flag);
    int             linenum_size = SIZEOF_MEMBER(LSTFORMAT, line_number);

    if (!dolist() || !list_pending)
        return;

    /* Only the head of the line can be filled in this way.  list_source
       has written the flag and the line number and nothing else could
       have been written before the label is parsed, so a longer field
       means the line is a continuation and its address belongs to the
       line it continues. */

    if (strlen(binline) > offsetof(LSTFORMAT, pc))
        return;

    if (list_hexout)
        // extension: list binary output in hex notation: 4 digits with suffix "h"
        sprintf(binline, "%*s%*d %5.4Xh", flag_size, "",
                linenum_size, str->line, addr);
    else
        // standard: list binary output in octal notation
        sprintf(binline, "%*s%*d %6.6o", flag_size, "",
                linenum_size, str->line, addr);

    padto(binline, offsetof(LSTFORMAT, words));
}

/* list_value is used to show a computed value */

void list_value(
    STREAM *str,
    unsigned word)
{
    /* Same rule as list_word: a value belongs to the line it was
       computed for, and -d ME leaves that line unlisted. */

    if (dolist() && list_pending) {
        int flag_size = SIZEOF_MEMBER(LSTFORMAT, flag);
        int linenum_size = SIZEOF_MEMBER(LSTFORMAT, line_number);

        /* Print the value and go */
        binline[0] = 0;
		if (list_hexout)
			// extension: list binary output in hex notation:  4 digits with suffix "h"
			sprintf(binline, "%*s%*d %5.4Xh", flag_size, "",
                linenum_size, str->line, word & 0177777);
		else
			// standard: list binary output in octal notation
			sprintf(binline, "%*s%*d %6.6o", flag_size, "",
                linenum_size, str->line, word & 0177777);

        list_pending = 1;
    }
}

/* A value that is not an address: the transfer address of a .END line
   when it is a symbol, and the right-hand side of a symbol
   assignment.

   Neither list_value nor list_word can do this.  list_value prints
   in the location column, and list_word routes through list_fit,
   which always prints a location too.  But neither of these stores
   anything into the section, so there is no location counter to show,
   and DEC leaves that column empty:

        2061<TAB><TAB>000000'<TAB><TAB><TAB><TAB>.END<TAB>START
          41<TAB><TAB>000714'<TAB><TAB><TAB>FTMO=DELAY+M.KTMG

   The word goes in the word column, carrying the relocation marker
   when the number came from a section rather than from a constant.
   An absolute one has no such marker -- SSHNET's bare .END lists
   "000001 " in the same column with a blank where the marker would
   be, and so does FLDMATH's "MD4CSZ   = 88.":

          14<TAB><TAB>000130 <TAB><TAB><TAB>MD4CSZ   = 88.

   The caller passes the marker, because which of the two it has is
   something only the caller can tell.

   This is the listing side only.  The object module has always
   carried the address, as the GSD XFER record write_globals emits. */

void list_xfer(
    STREAM *str,
    unsigned word,
    char *flags)
{
    if (dolist() && list_pending) {
        /* Pad straight past the location column instead of filling
           it, then write the word where list_word would have. */

        padto(binline, offsetof(LSTFORMAT, words));

        if (list_hexout)
            sprintf(binline + strlen(binline), "%5.4Xh%1.1s ", word & 0177777, flags);
        else
            sprintf(binline + strlen(binline), "%6.6o%1.1s ", word & 0177777, flags);
    }
}

/* Print a word to the listing file */

void list_word(
    STREAM *str,
    unsigned addr,
    unsigned value,
    int size,
    char *flags)
{
    /* Only a word belonging to a line that is being listed gets
       listed.  -d ME leaves the body of a macro unlisted, and without
       this the words it produced would still start a line of their
       own, with an address and nothing else on it. */

    if (dolist() && list_pending) {
        list_fit(str, addr);
		if (list_hexout) {
			// extension: list binary output in hex notation
			if (size == 1) // 2 digits with suffix "h"
				sprintf(binline + strlen(binline), "   %2.2Xh%1.1s ", value & 0377, flags);
			else // 4 digits with suffix h
				sprintf(binline + strlen(binline), "%5.4Xh%1.1s ", value & 0177777, flags);
		} else {
			// standard: list binary output in octal notation
            if (size == 1)
                sprintf(binline + strlen(binline), "   %3.3o%1.1s ", value & 0377, flags);
            else
                sprintf(binline + strlen(binline), "%6.6o%1.1s ", value & 0177777, flags);
		}
    }
}



/* every diagnostic that report() printed in the listing pass.  Some callers still assemble the line after
   reporting it (a duplicate label, for one), so the per-line failure count misses them; main() adds this to
   the exit decision so ***ERROR on stderr never goes with exit status 0. */
int report_count = 0;

/* reports errors */
void report(
    STREAM *str,
    char *fmt,
    ...)
{
    va_list         ap;
    char           *name = "**";
    int             line = 0;

    if (!pass)
        return;                        /* Don't report now. */

    if (str) {
        name = str->name;
        line = str->line;
    }

    report_count++;
    fprintf(stderr, "%s:%d: ***ERROR ", name, line);
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);

    if (lstfile) {
        fprintf(lstfile, "%s:%d: ***ERROR ", name, line);
        va_start(ap, fmt);
        vfprintf(lstfile, fmt, ap);
        va_end(ap);
    }
}
