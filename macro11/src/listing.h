
#ifndef LISTING__H
#define LISTING__H

#include "stream2.h"

/*
    format of a listing line
    Interestingly, no instances of this struct are ever created.
    It lives to be a way to layout the format of a list line.
    I wonder if I should have bothered.
*/

typedef struct lstformat {
    char            flag[2];    /* Error flags */
    char            line_number[6];     /* Line number */
    char            pc[8];      /* Location */
    char            words[8][3];        /* three instruction words */
    char            source[1];  /* source line */
} LSTFORMAT;


/* GLOBAL VARIABLES */
#ifndef  LISTING__C
extern int      list_md;        /* option to list macro/rept definition = yes */

extern int      list_me;        /* option to list macro/rept expansion = yes */

extern int      list_bex;       /* option to show binary */

extern int      list_level;     /* Listing control level.  .LIST
                                   increments; .NLIST decrements */

extern int		list_hexout ;      /* show assembled output in hex notation (standard is octal)*/

//extern                               char   *listline;               /* Source lines */

extern FILE    *lstfile;

#endif


void            list_word(
    STREAM *str,
    unsigned addr,
    unsigned value,
    int size,
    char *flags);

/* The location counter of a line that carries a label.  DEC lists a
   label at its address even when the statement after it produces no
   words; see listing.c. */

void            list_label(
    STREAM *str,
    unsigned addr);

void            list_value(
    STREAM *str,
    unsigned word);

/* The transfer address of a .END line.  Unlike list_word and
   list_value it fills no location column; see listing.c. */

void            list_xfer(
    STREAM *str,
    unsigned word,
    char *flags);

void            list_source(
    STREAM *str,
    char *cp);

void            list_flush(
    void);

extern int      report_count;          /* diagnostics printed by report() in the listing pass */

void            report(
    STREAM *str,
    char *fmt,
    ...);


#endif
