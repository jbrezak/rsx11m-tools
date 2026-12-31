#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

#include "tkberror.h"

namespace
{
struct Message
{
    int         code;
    const char* format;   // the arguments: %s a name, file or the text of the line printed under the message, %d a count, %o an octal word
};

// ERMSG.MAC; the "%VA" line (the text the error is about) is %s on a line of its own
const Message Messages[] = {
    { 0, "ILLEGAL GET COMMAND LINE ERROR CODE" },
    { 1, "COMMAND SYNTAX ERROR\n%s" },
    { 2, "REQUIRED INPUT FILE MISSING" },
    { 3, "ILLEGAL SWITCH\n%s" },
    { 4, "NO DYNAMIC STORAGE AVAILABLE" },
    { 5, "ILLEGAL ERROR-SEVERITY CODE %o %o %o" },
    { 6, "COMMAND I/O ERROR" },
    { 7, "INDIRECT FILE OPEN FAILURE\n%s" },
    { 8, "INDIRECT COMMAND SYNTAX ERROR\n%s" },
    { 9, "INDIRECT FILE DEPTH EXCEEDED\n%s" },
    { 10, "I/O ERROR ON INPUT FILE %s" },
    { 11, "OPEN FAILURE ON FILE %s" },
    { 12, "SEARCH STACK OVERFLOW ON SEGMENT %s" },
    { 13, "PASS CONTROL STACK OVERFLOW AT SEGMENT %s" },
    { 14, "FILE %s HAS ILLEGAL FORMAT" },
    { 15, "MODULE %s AMBIGUOUSLY DEFINES P-SECTION %s" },
    { 16, "MODULE %s MULTIPLY DEFINES P-SECTION %s" },
    { 17, "MODULE %s MULTIPLY DEFINES XFR ADDR IN SEG %s" },
    { 18, "MODULE %s ILLEGALLY DEFINES XFR ADDR %s %o" },
    { 19, "P-SECTION %s HAS OVERFLOWED" },
    { 20, "MODULE %s AMBIGUOUSLY DEFINES SYMBOL %s" },
    { 21, "MODULE %s MULTIPLY DEFINES SYMBOL %s" },
    { 22, "INSUFFICIENT APRS AVAILABLE TO MAP READ-ONLY ROOT" },
    { 23, "SEGMENT %s HAS ADDRESS OVERFLOW: ALLOCATION DELETED" },
    { 24, "ALLOCATION FAILURE ON FILE %s" },
    { 25, "I/O ERROR ON OUTPUT FILE %s" },
    { 26, "LOAD ADDR OUT OF RANGE IN MODULE %s" },
    { 27, "TRUNCATION ERROR IN MODULE %s" },
    { 28, "%d UNDEFINED SYMBOLS SEGMENT %s" },
    { 29, "INVALID KEYWORD IDENTIFIER\n%s" },
    { 30, "OPTION SYNTAX ERROR\n%s" },
    { 31, "TOO MANY PARAMETERS\n%s" },
    { 32, "ILLEGAL MULTIPLE PARAMETER SETS\n%s" },
    { 33, "INSUFFICIENT PARAMETERS\n%s" },
    { 34, "TASK HAS ILLEGAL MEMORY LIMITS" },
    { 35, "OVERLAY DIRECTIVE HAS NO OPERANDS\n%s" },
    { 36, "ILLEGAL OVERLAY DIRECTIVE\n%s" },
    { 37, "OVERLAY DIRECTIVE SYNTAX ERROR\n%s" },
    { 38, "ROOT SEGMENT IS MULTIPLY DEFINED\n%s" },
    { 39, "LABEL OR NAME IS MULTIPLY DEFINED\n%s" },
    { 40, "NO ROOT SEGMENT SPECIFIED" },
    { 41, "BLANK P-SECTION NAME IS ILLEGAL\n%s" },
    { 42, "ILLEGAL P-SECTION/SEGMENT ATTRIBUTE\n%s" },
    { 43, "ILLEGAL OVERLAY DESCRIPTION OPERATOR\n%s" },
    { 44, "TOO MANY NESTED .ROOT/.FCTR DIRECTIVES\n%s" },
    { 45, "TOO MANY PARENTHESES LEVELS\n%s" },
    { 46, "UNBALANCED PARENTHESES\n%s" },
    { 47, "ILLEGAL BASE OR TOP ADDRESS OFFSET %d" },
    { 48, "ILLEGAL LOGICAL UNIT NUMBER\n%s" },
    { 49, "ILLEGAL NUMBER OF LOGICAL UNITS\n%s" },
    { 51, "ILLEGAL BASE OR TOP BOUNDRY VALUE\n%s" },
    { 52, "ILLEGAL POOL USAGE NUMBER SPECIFIED\n%s" },
    { 53, "ILLEGAL DEFAULT PRIORITY SPECIFIED\n%s" },
    { 54, "ILLEGAL ODT OR TASK VECTOR SIZE" },
    { 55, "ILLEGAL FILENAME\n%s" },
    { 56, "ILLEGAL DEVICE/VOLUME\n%s" },
    { 57, "LOOKUP FAILURE ON FILE %s" },
    { 58, "ILLEGAL DIRECTORY\n%s" },
    { 59, "INCOMPATABLE REFERENCE TO LIBRARY P-SECTION %s" },
    { 60, "ILLEGAL REFERENCE TO LIBRARY P-SECTION %s" },
    { 61, "RESIDENT LIBRARY MEMORY ALLOCATION CONFLICT\n%s" },
    { 62, "LOOKUP FAILURE RESIDENT LIBRARY FILE\n%s" },
    { 64, "ILLEGAL PARTITION/COMMON BLOCK SPECIFIED\n%s" },
    { 65, "NO MEMORY AVAILABLE FOR LIBRARY %s" },
    { 66, "PIC LIBRARIES MAY NOT REFERENCE OTHER LIBRARIES\n%s" },
    { 67, "ILLEGAL APR RESERVATION\n%s" },
    { 68, "I/O ERROR LIBRARY IMAGE FILE\n%s" },
    { 70, "REQUIRED PARTITION NOT SPECIFIED" },
    { 71, "INVALID APR RESERVATION\n%s" },
    { 72, "COMPLEX RELOCATION ERROR-DIVIDE BY ZERO MODULE %s" },
    { 73, "WORK FILE I/O ERROR" },
    { 74, "LOOKUP FAILURE ON SYSTEM LIBRARY FILE" },
    { 75, "UNABLE TO OPEN WORK FILE" },
    { 76, "NO VIRTUAL MEMORY STORAGE AVAILABLE" },
    { 77, "MODULE %s NOT IN LIBRARY" },
    { 78, "INCORRECT LIBRARY MODULE SPECIFICATION\n%s" },
    { 79, "LIBRARY FILE %s HAS INCORRECT FORMAT" },
    { 80, "RESIDENT LIBRARY HAS INCORRECT ADDRESS ALIGNMENT\n%s" },
    { 81, "PARTITION %s HAS ILLEGAL MEMORY LIMITS" },
    { 82, "INVALID PARTITION/COMMON BLOCK SPECIFIED\n%s" },
    { 83, "TASK BUILD ABORTED VIA REQUEST\n%s" },
    { 84, "DISK IMAGE CORE ALLOCATION TOO LARGE\n%s" },
    { 85, "INVALID WINDOW BLOCK SPECIFICATION\n%s" },
    { 86, "TASK REQUIRES TOO MANY WINDOW BLOCKS" },
    { 87, "TASK HAS ILLEGAL PHYSICAL MEMORY LIMITS\n%o %o %o" },
    { 88, "LIBRARY REFERENCES OVERLAID LIBRARY\n%s" },
    { 89, "TASK IMAGE FILE %s IS NON-CONTIGUOUS" },
    { 90, "VIRTUAL SECTION HAS ILLEGAL ADDRESS LIMITS\n%s" },
    { 91, "FILE %s ATTEMPTED TO STORE DATA IN VIRTUAL SECTION" },
    { 92, "RESIDENT LIBRARY MAPPED ARRAY ALLOCATION TOO LARGE\n%s" },
    { 93, "INVALID REFERENCE TO MAPPED ARRAY BY MODULE %s" },
    { 94, "END OF FILE REACHED BEFORE .END IN %s" },
    { 96, "SYMBOL %s NOT FOUND FOR PATCH" },
    { 97, "SEGMENT %s NOT FOUND FOR PATCH" },
    { 98, "SUPERVISOR MODE COMPLETION ROUTINE IS UNDEFINED" },
    { 99, "LIBRARY NOT BUILD AS A SUPERVISOR MODE LIBRARY\n%s" },
    { 100, "SUPERVISOR-MODE LIBRARY REFERENCE ERROR\n%s" },
};

int DiagnosticCount = 0;
}

const char* tkb_error_format(int code)
{
    for (const Message& m : Messages)
        if (m.code == code)
            return m.format;
    return nullptr;
}

int tkb_diagnostic_count()
{
    return DiagnosticCount;
}

int tkb_exit_status()
{
    return DiagnosticCount > 0 ? 2 : 0;
}

void tkb_error(TkbError code, int severity, ...)
{
    const char* format = tkb_error_format(code);
    if (format == nullptr)
        format = "ILLEGAL ERROR-SEVERITY CODE";
    printf("TKB -- *%s*-", severity == TKB_FATAL ? "FATAL" : "DIAG");
    va_list ap;
    va_start(ap, severity);
    vprintf(format, ap);
    va_end(ap);
    printf("\n");
    fflush(stdout);
    if (severity == TKB_FATAL)
        exit(4);
    DiagnosticCount++;
}
