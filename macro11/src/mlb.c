/* Routines for reading from an RT-11 macro library (like SYSMAC.SML) */

/*
Copyright (c) 2001, Richard Krehbiel
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

o Redistributions of source code must retain the above copyright
  notice, this list of conditions and the following disclaimer.

o Redistributions in binary form must reproduce the above copyright
  notice, this list of conditions and the following disclaimer in the
  documentation and/or other materials provided with the distribution.

o Neither the name of the copyright holder nor the names of its
  contributors may be used to endorse or promote products derived from
  this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
HOLDERS OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS
OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE
USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH
DAMAGE.
*/

#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#include "rad50.h"

#include "stream2.h"

#include "mlb.h"

#include "assemble_globals.h"

#include "macro11.h"

#include "listing.h"

#include "util.h"

int mlb_errors = 0;   /* set when a library that was asked for is missing: macro11 then exits with a failure */

#define WORD(cp) ((*(cp) & 0xff) + ((*((cp)+1) & 0xff) << 8))

/* An LBR module header is written by LBRIN.MAC as one variable-length
   RMS record carrying the module header buffer ($MHBUF in LBRDF.MAC),
   so on disk it is a two-byte byte count followed by the buffer:

        +0   byte count, HS$OBJ/HS$MAC (both 020 octal == 16 bytes)
        +2   $MHST    module status; LBRDLM.MAC INCBs it to mark deleted
        +3   $MHAT    attributes (SS$ selective search, CN$TG contiguous)
        +4   $MOSZ    module size in bytes, a longword, so PDP-11
                      middle-endian puts the significant half at +6
        +8   $MHDA    insertion date, six bytes
        +14  $MHID    type dependent entries, two bytes

   Two bytes of count plus the sixteen of buffer makes eighteen, which
   is what the reader has to step over.  HS$UNI (0100 octal) applies to
   universal modules only; macro and object libraries never see it.
   Verified byte-for-byte against samples/CRYLIB.MLB. */

#define MLB_HDR        18

/* The byte count of the header record itself. */

#define MLB_HDRREC     020

/* LBR numbers its blocks from one, so the relative block stored in a
   table entry is always one greater than the file's zero-based block
   number.  The same bias applies to the MNT's own start block. */

#define LBR_BLOCK(vbn) ((vbn) ? ((vbn) - 1) : 0)

/* BYTEPOS calculates the byte position within the macro libray file.
   I use this to sort the entries by their start position, in order to
   be able to calculate the entries' sizes, which isn't actually
   stored in the directory. */

#define BYTEPOS(rec) (LBR_BLOCK(WORD((rec)+4) & 32767) * 512 \
                      + (WORD((rec)+6) & 511))

extern FILE    *lstfile;

/* System macro libraries.

   LR 7.8 puts the system library last: "For multiple library files,
   the search for the named macros begins with the last such file
   specified.  The files are searched in reverse order ... finishing,
   if necessary, with a search of the system macro library."  These go
   into sysmlbs rather than into mlbs so that they stay out of that
   reverse order, which is why they are a separate array at all.

   The list is PATHSEP-separated, the convention -p already uses for
   MCALL.  A name that will not open is reported and skipped rather
   than fatal.  MACRO11_SYSLIB is an environment default rather than
   part of the command line, and a system library that is not installed
   should not stop an assembly that never reaches an .MCALL needing it;
   -m behaves the same way only because there the user typed the name.

   These deliberately do not go through lib_open_note.  That records
   which libraries satisfied a .LIBRARY declaration, and a system
   library is not one the source asked for. */

void syslib_load(
    char *list)
{
    char           *cp = list;

    while (*cp) {
        char           *end;
        char            name[256];
        size_t          len;
        MLB            *mlb;

        while (*cp == PATHSEP[0] || *cp == ' ' || *cp == '\t')
            cp++;
        if (!*cp)
            break;

        end = strchr(cp, PATHSEP[0]);
        if (end == NULL)
            end = cp + strlen(cp);

        len = end - cp;
        if (len >= sizeof(name))
            len = sizeof(name) - 1;
        memcpy(name, cp, len);
        name[len] = 0;

        if (nr_sysmlbs >= MAX_MLBS) {
            fprintf(stderr,
                    "Too many system macro libraries (max %d)\n",
                    MAX_MLBS);
            break;
        }

        mlb = mlb_open(name);
        if (mlb == NULL) {
            fprintf(stderr,
                    "Unable to open system macro library %s\n", name);
            mlb_errors = 1;
        }
        else
            sysmlbs[nr_sysmlbs++] = mlb;

        cp = end;
    }
}

/* Names declared by .LIBRARY, kept alongside the names of the libraries
   that -m actually opened.  macro11 searches every opened library for
   every .MCALL, so a .LIBRARY declaration cannot change where a macro
   is found; the only thing it is good for here is telling the user
   which ones they declared without supplying the file.  The declared
   form is RSX-11M's, as in /LB:[1,1]BQTMAC/, so the file name is the
   text after the last : ] or / and the extension is not written. */

#define LIB_MAX     64

static char    *decl_libs[LIB_MAX];
static int     ndecl_libs;
static char    *open_libs[LIB_MAX];
static int     nopen_libs;

/* lib_note records one name declared by .LIBRARY. */
void lib_note(
    char *name)
{
    if (ndecl_libs < LIB_MAX)
        decl_libs[ndecl_libs++] = strdup(name);
}

/* lib_open_note records the file name of a library that was opened. */
static void lib_open_note(
    char *name)
{
    if (nopen_libs < LIB_MAX)
        open_libs[nopen_libs++] = strdup(name);
}

/* lib_check reports declared libraries that no -m supplied.  It is
   called once, after the last pass. */
void lib_check(
    void)
{
    int             i,
                    j;

    for (i = 0; i < ndecl_libs; i++) {
        char           *spec = decl_libs[i];
        char           *base;
        int             found = 0;

        /* Strip the device and directory part: everything up to the last
           :, ] or /.  A logical name such as CRYPTO$LIB: is a device. */
        base = spec;
        for (j = 0; spec[j]; j++)
            if (spec[j] == ']' || spec[j] == '/' || spec[j] == ':')
                base = spec + j + 1;

        for (j = 0; j < nopen_libs; j++) {
            char           *ofile = open_libs[j];
            char           *oname = strrchr(ofile, '/');
            char           *dot;

            oname = oname ? oname + 1 : ofile;
            dot = strrchr(oname, '.');
            if (dot) {
                size_t      n = dot - oname;

                /* the declaration may carry an extension (X11.MLB) */
                char       *bdot = strrchr(base, '.');
                size_t      bn = bdot ? (size_t) (bdot - base) : strlen(base);

                if (bn == n && !strncasecmp(base, oname, n)) {
                    found = 1;
                    break;
                }
            }
        }

        if (!found) {
            report(NULL, ".LIBRARY %s not supplied with -m\n", spec);
            mlb_errors = 1;            /* a missing library fails the assembly */
        }
    }
}

/* compare_position is the qsort callback function that compares byte
   locations within the macro library */
static int compare_position(
    const void *arg1,
    const void *arg2)
{
    const char     *c1 = arg1,
            *c2 = arg2;

    if (BYTEPOS(c1) < BYTEPOS(c2))
        return -1;
    if (BYTEPOS(c1) > BYTEPOS(c2))
        return 1;
    return 0;
}


/* trim removes trailing blanks from a string. */
static void trim(
    char *buf)
{
    char           *cp = buf + strlen(buf);

    while (--cp >= buf && *cp == ' ')
        *cp = 0;
}

/* mlb_open opens a file which is given to be a macro library. */
/* Returns NULL on failure. */

MLB            *mlb_open(
    char *name)
{
    MLB            *mlb = memcheck(malloc(sizeof(MLB)));
    char           *buff;
    unsigned        entsize;
    unsigned        nr_entries;
    unsigned        start_block;
    int             i;

    mlb->directory = NULL;

    mlb->fp = fopen(name, "rb");
    if (mlb->fp == NULL) {
        mlb_close(mlb);
        return NULL;
    }

    buff = memcheck(malloc(044));      /* Size of MLB library header */

    if (fread(buff, 1, 044, mlb->fp) < 044) {
        mlb_close(mlb);
        free(buff);
        return NULL;
    }

    if (WORD(buff) != 01001) {         /* Is this really a macro library? */
        mlb_close(mlb);                /* Nope. */
        return NULL;
    }

    entsize = WORD(buff + 032);        /* The size of each macro directory
                                          entry */
    nr_entries = WORD(buff + 036);     /* The number of directory entries */
    start_block = WORD(buff + 034);    /* The L$MT block of the directory
                                          (MNT).  LBR counts blocks from
                                          one, so step back one. */

    free(buff);                        /* Done with that header. */

    if (entsize == 0 || nr_entries == 0) {
        mlb_close(mlb);                /* Nothing to read. */
        return NULL;
    }

    /* Allocate a buffer for the disk directory */
    buff = memcheck(malloc(nr_entries * entsize));
    fseek(mlb->fp, LBR_BLOCK(start_block) * 512, SEEK_SET);    /* Go to the directory */

    /* Read the disk directory */
    if (fread(buff, entsize, nr_entries, mlb->fp) < nr_entries) {
        mlb_close(mlb);                /* Sorry, read error. */
        free(buff);
        return NULL;
    }

    /* Shift occupied directory entries to the front of the array
       before sorting */
    {
        int             j;

        for (i = 0, j = nr_entries; i < j; i++) {
            char           *ent1,
                           *ent2;

            ent1 = buff + (i * entsize);
            /* Unused entries have 0177777 0177777 for the RAD50 name,
               which is not legal RAD50. */
            if (WORD(ent1) == 0177777 && WORD(ent1 + 2) == 0177777) {
                while (--j > i
                       && (ent2 = buff + (j * entsize), WORD(ent2) == 0177777 && WORD(ent2 + 2) == 0177777)) ;
                if (j <= i)
                    break;             /* All done. */
                memcpy(ent1, ent2, entsize);    /* Move used entry
                                                   into unused entry's
                                                   space */
                memset(ent2, 0377, entsize);    /* Mark entry unused */
            }
        }

        /* Now i contains the actual number of entries. */

        mlb->nentries = i;

        /* Sort the array by file position */

        qsort(buff, i, entsize, compare_position);

        /* Now, allocate my in-memory directory */
        mlb->directory = memcheck(malloc(sizeof(MLBENT) * mlb->nentries));
        memset(mlb->directory, 0, sizeof(MLBENT) * mlb->nentries);

        /* Build in-memory directory */
        for (j = 0; j < i; j++) {
            char            radname[16];
            char           *ent;

            ent = buff + (j * entsize);

            unrad50(WORD(ent), radname);
            unrad50(WORD(ent + 2), radname + 3);
            radname[6] = 0;

            trim(radname);

            mlb->directory[j].label = memcheck(strdup(radname));
            mlb->directory[j].position = BYTEPOS(ent);
            if (j < i - 1) {
                mlb->directory[j].length = BYTEPOS(ent + entsize) - BYTEPOS(ent);
            } else {
                unsigned long   max;

                /* The last entry has no successor to difference against.
                   Anything past it is free space, so run to end of file;
                   mlb_entry trims to the size the header records. */

                fseek(mlb->fp, 0, SEEK_END);
                max = ftell(mlb->fp);
                mlb->directory[j].length =
                    (max > (unsigned long) mlb->directory[j].position)
                        ? (int) (max - mlb->directory[j].position)
                        : 0;
            }
        }

        free(buff);
    }

    lib_open_note(name);

    /* Done.  Return the struct that represents the opened MLB. */
    return mlb;
}

/* mlb_close discards MLB and closes the file. */
void mlb_close(
    MLB *mlb)
{
    if (mlb) {
        int             i;

        if (mlb->directory) {
            for (i = 0; i < mlb->nentries; i++)
                if (mlb->directory[i].label)
                    free(mlb->directory[i].label);
            free(mlb->directory);
        }
        if (mlb->fp)
            fclose(mlb->fp);

        free(mlb);
    }
}

/* mlb_entry returns a BUFFER containing the specified entry from the
   macro library, or NULL if not found.

   The module sits at ent->position: an 18-byte header, then the source
   as a run of variable-length records.  Each is a two-byte length
   followed by that many bytes of one source line, and an odd-length
   line is followed by a single 0 byte so the next record starts on a
   word boundary.  The lines have to be re-joined with newlines here --
   the assembler's line reader needs the boundaries, and the old code
   just dropped every 0 and '\r' and ran the whole module together. */

BUFFER         *mlb_entry(
    MLB *mlb,
    char *name)
{
    int             i;
    MLBENT         *ent;
    BUFFER         *buf;
    char           *bp;
    unsigned char   hdr[MLB_HDR];
    int             reclen;
    int             bodylen;
    int             done;

    for (i = 0; i < mlb->nentries; i++) {
        ent = &mlb->directory[i];
        if (strcmp(mlb->directory[i].label, name) == 0)
            break;
    }

    if (i >= mlb->nentries)
        return NULL;

    /* Allocate a buffer to hold the text.  ent->length is the whole
       record including the header, so the body can never need more. */
    buf = new_buffer();
    buffer_resize(buf, ent->length + 1);        /* Make it large enough */
    bp = buf->buffer;

    fseek(mlb->fp, ent->position, SEEK_SET);

    if (fread(hdr, 1, sizeof(hdr), mlb->fp) != sizeof(hdr)
        || WORD(hdr) != MLB_HDRREC            /* Not a 16-byte header record */
        || hdr[2] != 0                        /* LBRDLM marked it deleted */
        || ent->length <= MLB_HDR) {
        buffer_free(buf);
        return NULL;
    }

    bodylen = WORD(hdr + 6) - MLB_HDR;
    if (bodylen > ent->length - MLB_HDR)
        bodylen = ent->length - MLB_HDR;

    /* Each record contributes reclen bytes of text plus a newline, and
       the buffer was sized from the whole record, so there is always
       room -- but stop if the file is shorter than its header claims. */

    done = 0;
    while (!done && bodylen >= 2) {
        unsigned char   len[2];
        int             n;

        if (fread(len, 1, sizeof(len), mlb->fp) != sizeof(len))
            break;
        reclen = WORD(len);
        if (reclen == 0 || reclen > bodylen - 2)
            break;                            /* Truncated or corrupt */
        if (buf->size - (bp - buf->buffer) < reclen + 2)
            break;                            /* Would overrun the buffer */

        for (n = 0; n < reclen; n++) {
            int             c = fgetc(mlb->fp);

            if (c == EOF)
                break;
            *bp++ = c;
        }
        *bp++ = '\n';                         /* Restore the line break */

        bodylen -= 2 + reclen;
        if (reclen & 1) {                     /* Skip the alignment pad */
            if (fgetc(mlb->fp) == EOF)
                break;
            bodylen--;
        }
    }

    *bp = 0;                                  /* Trailing 0 delim */

    /* Now resize that buffer to the length actually read. */
    buffer_resize(buf, (int) (bp - buf->buffer));

    return buf;
}

/* mlb_extract - walk thru a macro library and store it's contents
   into files in the current directory.

   See, I had decided not to bother writing macro library maintenance
   tools, since the user can call macros directly from the file
   system.  But if you've already got a macro library without the
   sources, you can use this to extract the entries and maintain them
   in the file system from thence forward.
*/

void mlb_extract(
    MLB *mlb)
{
    int             i;
    FILE           *fp;
    BUFFER         *buf;

    for (i = 0; i < mlb->nentries; i++) {
        char            name[32];

        buf = mlb_entry(mlb, mlb->directory[i].label);
        if (buf == NULL) {
            /* Not report(): the -x path runs before either pass, and
               report() suppresses itself unless pass is set. */
            fprintf(stderr, "Can't extract %s\n", mlb->directory[i].label);
            continue;
        }
        sprintf(name, "%s.MAC", mlb->directory[i].label);
        fp = fopen(name, "w");
        if (fp == NULL) {
            buffer_free(buf);
            continue;
        }
        fwrite(buf->buffer, 1, buf->length, fp);
        fclose(fp);
        buffer_free(buf);
    }
}
