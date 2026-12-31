#define UTIL__C


/* Some generally useful routines */
/* The majority of the non-portable code is in here. */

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
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

#include "util.h"                      /* own defintions */

#ifdef WIN32
#include <sys/types.h>
#include <sys/stat.h>
#define stat _stat
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

/* Sure, the library typically provides some kind of
    ultoa or _ultoa function.  But since it's merely typical
    and not standard, and since the function is so simple,
    I'll write my own.

    It's significant feature is that it'll produce representations in
    any number base from 2 to 36.
*/

char           *my_ultoa(
    unsigned long val,
    char *buf,
    unsigned int base)
{
    static char     digits[] = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
    char           *strt = buf,
            *end;

    do {
        *buf++ = digits[val % base];
        val /= base;
    } while (val != 0);

    *buf = 0;                          /* delimit */
    end = buf + 1;

    /* Now reverse the bytes */

    while (buf > strt) {
        char            temp;

        temp = *--buf;
        *buf = *strt;
        *strt++ = temp;
    }

    return end;
}

/* Ditto my_ultoa.  This actually emits
    a signed representation in other number bases. */

char           *my_ltoa(
    long val,
    char *buf,
    unsigned int base)
{
    unsigned long   uval;

    if (val < 0)
        uval = -val, *buf++ = '-';
    else
        uval = val;

    return my_ultoa(uval, buf, base);
}

/*
  _searchenv is a function provided by the MSVC library that finds
  files which may be anywhere along a path which appears in an
  environment variable.  I duplicate that function for portability.
  Note also that mine avoids destination buffer overruns.

  Note: uses strtok.  This means it'll screw you up if you
  expect your strtok context to remain intact when you use
  this function.
*/

void my_searchenv(
    char *name,
    char *envname,
    char *hitfile,
    int hitlen)
{
    char           *env;
    char           *envcopy;
    char           *cp;

    *hitfile = 0;                      /* Default failure indication */

    /* Note: If the given name is absolute, then don't search the
       path, but use it as is. */

    if (
#ifdef WIN32
           strchr(name, ':') != NULL || /* Contain a drive spec? */
           name[0] == '\\' ||          /* Start with absolute ref? */
#endif
           name[0] == '/') {           /* Start with absolute ref? */
        strncpy(hitfile, name, hitlen); /* Copy to target */
        return;
    }

    env = getenv(envname);
    if (env == NULL)
        return;                        /* Variable not defined, no search. */

    envcopy = strdup(env);             /* strtok destroys it's text
                                          argument.  I don't want the return
                                          value from getenv destroyed. */

    while ((cp = strtok(envcopy, PATHSEP)) != NULL) {
        struct stat     info;
        char           *concat = malloc(strlen(cp) + strlen(name) + 2);

        if (concat == NULL) {
            free(envcopy);
            return;
        }
        strcpy(concat, cp);
        if (concat[strlen(concat) - 1] != '/')
            strcat(concat, "/");
        strcat(concat, name);
        if (!stat(concat, &info)) {
            /* Copy the file name to hitfile.  Assure that it's really
               zero-delimited. */
            strncpy(hitfile, concat, hitlen - 1);
            hitfile[hitlen - 1] = 0;
            free(envcopy);
            return;
        }
    }

    /* If I fall out of that loop, then hitfile indicates no match,
       and return. */
}




/* host_lookup - find FILE in DIR (NULL or "" for the current directory).

   A source says /CRYPTO.INC/ or /LB:[11,10]RSXMC/ and DEC does not care
   about case or a missing .MAC; the host tree is lower case.  Try the name
   as written first, so everything that resolved before resolves to the same
   file, then lower and upper case, and for a name with no extension the same
   three with .MAC added.  Returns a malloc'd path or NULL. */

static char    *host_lookup(
    const char *dir,
    const char *file)
{
    static const char *const adds[] = { "", ".MAC" };
    struct stat     info;
    size_t          dlen = (dir == NULL) ? 0 : strlen(dir);
    size_t          flen = strlen(file);
    int             a, c;
    char           *path = memcheck(malloc(dlen + flen + 8));

    for (a = 0; a < 2; a++) {
        if (a == 1 && strchr(file, '.') != NULL)
            break;
        for (c = 0; c < 3; c++) {
            size_t          i;

            path[0] = 0;
            if (dlen > 0) {
                strcpy(path, dir);
                if (path[dlen - 1] != '/')
                    strcat(path, "/");
            }
            i = strlen(path);
            strcpy(path + i, file);
            if (a == 1) {
                if (c == 1)
                    strcat(path + i, ".mac");
                else
                    strcat(path + i, ".MAC");
            }
            if (c == 1) {
                size_t          k;

                for (k = i; path[k]; k++)
                    path[k] = (char) tolower((unsigned char) path[k]);
            } else if (c == 2) {
                size_t          k;

                for (k = i; path[k]; k++)
                    path[k] = (char) toupper((unsigned char) path[k]);
            }
            if (!stat(path, &info))
                return path;
        }
    }
    free(path);
    return NULL;
}

/* dec_filename - turn a DEC slash-delimited file specification into
   something the host can open.

   MACRO-11 on RSX-11M writes file names as RMS logical names wrapped in
   slashes, so a source says .INCLUDE /CRYPTO$LIB:CRYPTO.INC/ or
   .INCLUDE /SSHSES.INC/.  Note that my_searchenv treats a leading '/'
   as an absolute path and hands it straight to fopen, which is why both
   of those used to fail: on the host they are not absolute at all.

   There is no DCL here to translate a logical name, so resolve the file
   part instead, trying in turn

       the directory named by an environment variable of the logical
           name, if the user set one -- the same trick -p uses to put
           MCALL on the search path
       the directory of the file the directive came from
       each directory on the -I search path, in the order given
       the current directory

   and return the first one that exists.  dir and inclist may be NULL.
   The return value is malloc'd, or NULL if spec is not a
   slash-delimited name.

   inclist is the -I list, PATHSEP-separated as CC takes it, and it
   sits where the compiler puts -I for a quoted include: after the
   directory of the file doing the including, before the current
   directory.  Putting it earlier would let a -I directory shadow an
   include that already resolves, which is a change to assemblies that
   work today rather than a fix for ones that do not. */

char           *dec_filename(
    char *spec,
    char *dir,
    char *inclist)
{
    struct stat     info;
    char           *begin;
    char           *end;
    char           *inner;
    char           *colon;
    char           *file;
    char           *path;
    char            var[128];
    size_t          len;
    size_t          i;

    if (spec[0] != '/')
        return NULL;

    begin = spec + 1;
    end = strrchr(begin, '/');
    len = end == NULL ? strlen(begin) : (size_t) (end - begin);
    if (len == 0)
        return NULL;

    /* Take a copy of the inside of the slashes.  file is a pointer
       into it rather than a separate allocation, so it has to be
       terminated: left alone it would still run up to the closing
       slash, and "/TMP/CRYPTO.INC/" is a directory, not a file. */

    inner = memcheck(malloc(len + 1));
    memcpy(inner, begin, len);
    inner[len] = 0;
    begin = inner;

    /* Drop a [group,member] directory clause.  RMS writes a system
       file as LB:[11,10]RSXMC, where the brackets say which directory
       to look in and are not part of the file name.  There is no DCL
       here to resolve them to a host directory either, so what is
       left to search for is the file name alone.  The device in front
       of the colon is kept: the split below already treats it as an
       ordinary logical name. */

    {
        char           *lb;
        char           *rb;

        lb = strchr(begin, '[');
        if (lb != NULL && (rb = strchr(lb, ']')) != NULL) {
            size_t          tail = strlen(rb + 1);

            memmove(lb, rb + 1, tail + 1);
            len -= (size_t) (rb + 1 - lb);
        }
    }

    /* Split LOGICAL:FILE at the first colon; a bare /FILE/ has none. */

    colon = NULL;
    for (i = 0; i < len; i++)
        if (begin[i] == ':') {
            colon = begin + i;
            break;
        }

    if (colon == NULL) {
        file = begin;
    } else {
        char           *env;

        file = colon + 1;
        len -= (size_t) (file - begin);

        /* getenv is case sensitive on POSIX, DEC names are not. */

        for (i = 0; begin + i < colon && i < sizeof(var) - 1; i++)
            var[i] = (char) toupper((unsigned char) begin[i]);
        var[i] = 0;

        env = getenv(var);
        if (env != NULL && env[0] != 0) {
            path = host_lookup(env, file);
            if (path != NULL) {
                free(inner);
                return path;
            }
        }
    }

    if (dir != NULL && dir[0] != 0) {
        path = host_lookup(dir, file);
        if (path != NULL) {
            free(inner);
            return path;
        }
    }

    /* The -I search path.  PATHSEP-separated the way CC takes it, each
       directory tried in the order given, and an empty entry -- a
       repeated separator or a trailing one -- is skipped rather than
       read as the current directory. */

    if (inclist != NULL) {
        char           *cp = inclist;

        while (*cp != 0) {
            char           *end;
            size_t          dlen;

            end = strchr(cp, PATHSEP[0]);
            dlen = end == NULL ? strlen(cp) : (size_t) (end - cp);

            if (dlen > 0) {
                char           *one = memcheck(malloc(dlen + 1));

                memcpy(one, cp, dlen);
                one[dlen] = 0;
                path = host_lookup(one, file);
                free(one);
                if (path != NULL) {
                    free(inner);
                    return path;
                }
            }

            if (end == NULL)
                break;
            cp = end + 1;
        }
    }

    path = host_lookup(NULL, file);
    free(inner);
    return path;
}


/* memcheck - crash out if a pointer (returned from malloc) is NULL. */

void           *memcheck(
    void *ptr)
{
    if (ptr == NULL) {
        fprintf(stderr, "Out of memory.\n");
        exit(EXIT_FAILURE);
    }

    return ptr;
}

/* upcase turns a string to upper case */

void upcase(
    char *str)
{
    while (*str) {
        *str = toupper(*str);
        str++;
    }
}

/* padto adds blanks to the end of a string until it's the given
   length. */

void padto(
    char *str,
    int to)
{
    int             needspace = to - strlen(str);

    str += strlen(str);
    while (needspace > 0)
        *str++ = ' ', needspace--;
    *str = 0;
}
