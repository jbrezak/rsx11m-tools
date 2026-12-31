#define _CRT_SECURE_NO_WARNINGS

#include "buildtime.h"
#include "process_internal.h"

// STB subroutine, see LINK5\FBNEW
void process_pass_map_fbnew(uint16_t blocktype)
{
    if (stbfileobj == nullptr)  // IS THERE AN STB FILE?
        return;

    uint16_t* txtblkwp = (uint16_t*)(Globals.TXTBLK);

    if (Globals.TXTLEN > 0)  // Save the previous block
    {
        txtblkwp[1] = Globals.TXTLEN;

        uint8_t chksum = 0;
        for (int i = 0; i < Globals.TXTLEN; i++)  // Calculate checksum
            chksum += Globals.TXTBLK[i];
        Globals.TXTBLK[Globals.TXTLEN] = (256 - chksum) & 0xff;

        fwrite(Globals.TXTBLK, Globals.TXTLEN + 1, 1, stbfileobj);
    }

    memset(Globals.TXTBLK, 0, sizeof(Globals.TXTBLK));
    txtblkwp[0] = 1;
    txtblkwp[1] = 0;
    txtblkwp[2] = blocktype;
    Globals.TXTLEN = 6;
}

// Map processing: see LINK4/MAP
void process_pass_map_init()
{
    // START PROCESSING FOR MAP, AND Q,U,V,Y SWITCHES

    Globals.SEGBAS = 0; // N VALUE (V:N:M) FOR /V REGION FLAG
    Globals.VIRSIZ = 0; // SIZE OF THE LARGEST PARTITION IN /V REGION
    Globals.HIPHYS = 0; // PARTITION EXTENDED ADDR HIGH LIMIT
    Globals.SEGBLK = 0; // BASE OF PREVIOUS XM PARTITION

    // Prepare SAV file name
    if (*savfilename == 0)
    {
        memcpy(savfilename, SaveStatusArea[0].filename, sizeof(savfilename));
        char* pext = strrchr(savfilename, '.');
        if (pext == nullptr)
        {
            pext = savfilename + strlen(savfilename);
            *pext = '.';
        }
        pext++;  // skip the dot
        if (Globals.FlagBIN) {
            *pext++ = 'b'; *pext++ = 'i'; *pext++ = 'n';
        }
        else if (Globals.FlagLDA)
        {
            *pext++ = 'L'; *pext++ = 'D'; *pext++ = 'A';
        }
        else if (Globals.SWITCH & SW_R)
        {
            *pext++ = 'R'; *pext++ = 'E'; *pext++ = 'L';
        }
        else
        {
            *pext++ = 'S'; *pext++ = 'A'; *pext++ = 'V';
        }
        *pext = 0;
    }

    if (Globals.FlagSTB && Globals.FlagRsx)  // the task builder symbol file is written at the end of the map pass
    {
        StbFileName = savfilename;
        size_t dot = StbFileName.find_last_of('.');
        size_t slash = StbFileName.find_last_of("/\\");
        if (dot == string::npos || (slash != string::npos && dot < slash))
            StbFileName += ".STB";
        else
            StbFileName.replace(dot, string::npos, ".STB");
        if (!StbFileOverride.empty())
            StbFileName = StbFileOverride;
    }
    else if (Globals.FlagSTB) // IS THERE AN STB FILE?
    {
        // Prepare STB file name
        char stbfilename[sizeof(savfilename)];
        memcpy(stbfilename, savfilename, sizeof(stbfilename));
        char* pext = strrchr(stbfilename, '.');
        if (pext == nullptr)
        {
            pext = stbfilename + strlen(stbfilename);
            *pext = '.';
        }
        pext++;  // skip the dot
        *pext++ = 'S'; *pext++ = 'T'; *pext++ = 'B';
        *pext++ = 0;

        // Open STB file
        assert(stbfileobj == nullptr);
        stbfileobj = fopen(out_name(stbfilename).c_str(), "wb");
        if (stbfileobj == nullptr)
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_OPEN_FAILURE, TKB_FATAL, stbfilename);   // E$R11
            fatal_error("ERR5: Failed to open %s file, error %d: %s.\n", stbfilename, errno, strerror(errno));
        }
        // Prepare STB buffer
        memset(Globals.TXTBLK, 0, sizeof(Globals.TXTBLK));
        Globals.TXTLEN = 0;
        process_pass_map_fbnew(1/*GSD*/);
        // First GSD entry is the module name
//        uint16_t* txtblkwp = (uint16_t*)(Globals.TXTBLK + Globals.TXTLEN);
//        txtblkwp[0] = LOWORD(Globals.MODNAM);
//        txtblkwp[1] = HIWORD(Globals.MODNAM);
//        txtblkwp[2] = 0; // MODULE NAME
//        txtblkwp[3] = 0;
//        Globals.TXTLEN += 8;
        uint8_t *txtblkbp = Globals.TXTBLK + Globals.TXTLEN;
        const char *name = Globals.MODNAM->c_str();
        *txtblkbp++ = 0xff; *txtblkbp++ = 0xff;
        Globals.TXTLEN +=2;
        while(*name) {
            *txtblkbp++ = *name++;
            Globals.TXTLEN++;
        }
        *txtblkbp++=0;
        Globals.TXTLEN++;

        *txtblkbp++ = 0;
        *txtblkbp++ = 0;
        *txtblkbp++ = 0;
        *txtblkbp++ = 0;
        Globals.TXTLEN +=4;

        if (Globals.IDENT->length() != 0)
        {
//            txtblkwp = (uint16_t*)(Globals.TXTBLK + Globals.TXTLEN);
//            txtblkwp[0] = LOWORD(Globals.IDENT);
//            txtblkwp[1] = HIWORD(Globals.IDENT);
//            txtblkwp[2] = 6 << 8; // IDENT
//            txtblkwp[3] = 0;
//            Globals.TXTLEN += 8;
            txtblkbp = Globals.TXTBLK + Globals.TXTLEN;
            const char *name = Globals.IDENT->c_str();
            *txtblkbp++ = 0xff; *txtblkbp++ = 0xff;
            Globals.TXTLEN +=2;
            while(*name) {
                *txtblkbp++ = *name++;
                Globals.TXTLEN++;
            }
            *txtblkbp++=0;
            Globals.TXTLEN++;

            *txtblkbp++ = 0;
            *txtblkbp++ = 6;
            *txtblkbp++ = 0;
            *txtblkbp++ = 0;
            Globals.TXTLEN +=4;
        }
    }

    uint16_t& bottom = (Globals.SWIT1 & SW_J) ? Globals.DBOTTM : Globals.BOTTOM;
    if (ASECTentry->value > bottom)  // IS "BOTTOM" .GE. SIZE OF ASECT ?
    {
        //TODO: IF /R  GIVE ERROR
        bottom = ASECTentry->value;  // USE SIZE OF ASECT AS BOTTOM ADDRESS
    }
    //TODO: IS PROGRAM OVERLAID?

    //TODO: PROCESS /H SWITCH
    if (Globals.SWITCH & SW_H)
    {
        //TODO
        ASECTentry->value = Globals.HSWVAL;  //TODO: very dumb version
    }

    //TODO: PROCESS /U & /Q SWITCHES

    //TODO: /V AND /R WITH NO /Y HIGH LIMIT ADJUSTMENT

    //TODO: /Q SWITCH PROCESSING

    //TODO: ROUND ALL XM SEGMENTS TO 32. WORDS
}

void process_pass_map_done()
{
    if (Globals.FlagSTB && Globals.FlagRsx && !StbFileName.empty())
        tkbmap_write_stb(StbFileName.c_str());
    if (mapfileobj != nullptr)
    {
        fclose(mapfileobj);  mapfileobj = nullptr;
    }
    if (stbfileobj != nullptr)
    {
        fclose(stbfileobj);  stbfileobj = nullptr;
    }
}

// STB subroutine, see LINK5\FBGEG
void process_pass_map_fbseg(const SymbolTableEntry * entry)
{
    assert(entry != nullptr);

    if (stbfileobj == nullptr)  // IS THERE AN STB FILE?
        return;

    if (Globals.TXTLEN > 40)
        process_pass_map_fbnew(1/*GSD*/);

//    uint16_t* txtblkwp = (uint16_t*)(Globals.TXTBLK + Globals.TXTLEN);
//    txtblkwp[0] = LOWORD(entry->name);  // PUT NAME INTO GSD BLOCK
//    txtblkwp[1] = HIWORD(entry->name);
//    txtblkwp[2] = 0400; // .ASECT (CONTROL SECTION NAME)
//    txtblkwp[3] = entry->value;
//    Globals.TXTLEN += 8;
    uint8_t *txtblkbp = Globals.TXTBLK + Globals.TXTLEN;
    const char *name = entry->name->c_str();
    *txtblkbp++ = 0xff; *txtblkbp++ = 0xff;
    Globals.TXTLEN +=2;
    while(*name) {
        *txtblkbp++ = *name++;
        Globals.TXTLEN++;
    }
    *txtblkbp++=0;
    Globals.TXTLEN++;

    *txtblkbp++ = 0;
    *txtblkbp++ = 1;
    *txtblkbp++ = 0;
    *txtblkbp++ = 0;
    Globals.TXTLEN +=4;

}

// STB subroutine, see LINK5\FBGSD
void process_pass_map_fbgsd(const SymbolTableEntry * entry)
{
    assert(entry != nullptr);

    if (stbfileobj == nullptr)  // IS THERE AN STB FILE?
        return;

    if (Globals.TXTLEN > 40)
        process_pass_map_fbnew(1/*GSD*/);

//    uint16_t* txtblkwp = (uint16_t*)(Globals.TXTBLK + Globals.TXTLEN);
//    txtblkwp[0] = LOWORD(entry->name);  // PUT NAME INTO GSD BLOCK
//    txtblkwp[1] = HIWORD(entry->name);
//    txtblkwp[2] = 4 * 0400 + 0110; // GSD DEFINITION OF ABSOLUTE SYMBOL
//    txtblkwp[3] = entry->value;
//    Globals.TXTLEN += 8;
    uint8_t *txtblkbp = Globals.TXTBLK + Globals.TXTLEN;
    const char *name = entry->name->c_str();
    *txtblkbp++ = 0xff; *txtblkbp++ = 0xff;
    Globals.TXTLEN +=2;
    while(*name) {
        *txtblkbp++ = *name++;
        Globals.TXTLEN++;
    }
    *txtblkbp++=0;
    Globals.TXTLEN++;

    *txtblkbp++ = (4 * 0400 + 0110) & 0xff; // GSD DEFINITION OF ABSOLUTE SYMBOL
    *txtblkbp++ = (4 * 0400 + 0110) >> 8;   // GSD DEFINITION OF ABSOLUTE SYMBOL
    *txtblkbp++ = entry->value & 0xff;
    *txtblkbp++ = entry->value >> 8;
    Globals.TXTLEN +=4;
}

// STB subroutine, see LINK5\ENDSTB
void process_pass_map_endstb()
{
    process_pass_map_fbnew(2/*ENDGSD*/);  // CLOSE FB BLOCK AND START A NEW ONE WHICH IS AN ENDGSD BLOCK

    process_pass_map_fbnew(6/*ENDMOD*/);  // CLOSE THAT, START ANOTHER WHICH IS AN END MODULE BLOCK

    process_pass_map_fbnew(0);  // CLOSE THAT

    if (stbfileobj == nullptr)  // IS THERE AN STB FILE?
        return;

    // Write zeroes till the end of 512-byte file block
    long stblen = ftell(stbfileobj);
    long stbalign = 512 - (stblen % 512);
    if (stbalign != 512)
    {
        memset(Globals.TXTBLK, 0, sizeof(Globals.TXTBLK));
        while (stbalign >= sizeof(Globals.TXTBLK))
        {
            fwrite(Globals.TXTBLK, sizeof(Globals.TXTBLK), 1, stbfileobj);
            stbalign -= sizeof(Globals.TXTBLK);
        }
        if (stbalign > 0)
            fwrite(Globals.TXTBLK, stbalign, 1, stbfileobj);
    }

    // Close STB file
    fclose(stbfileobj);  stbfileobj = nullptr;
}

void process_pass_map_output_headers()
{
    fprintf(mapfileobj, "PCLINK11 %-8s", APP_VERSION_STRING);
    fprintf(mapfileobj, "\tLoad Map \t");

    time_t curtime = build_time(); // DETERMINE DATE & TIME; see LINK5\MAPHDR
    struct tm * timeptr = build_localtime(&curtime);
    fprintf(mapfileobj, "%s %.2d-%s-%d %.2d:%.2d\n",
            weekday_names[timeptr->tm_wday],
            timeptr->tm_mday, month_names[timeptr->tm_mon], 1900 + timeptr->tm_year,
            timeptr->tm_hour, timeptr->tm_min);

    char savname[sizeof(savfilename)];
    strcpy(savname, savfilename);
    char* pdot = strrchr(savname, '.');
    if (pdot != nullptr) *pdot = 0;
    fprintf(mapfileobj, "%-6s", savname);
    if (pdot != nullptr)
    {
        *pdot = '.';
        fprintf(mapfileobj, "%-4s   ", pdot);
    }

    fprintf(mapfileobj, "\tTitle:\t");
    if (Globals.MODNAM->length() != 0)
    {
//        fprintf(mapfileobj, "%s", unrad50(Globals.MODNAM));
        fprintf(mapfileobj, "%s", Globals.MODNAM->c_str());
    }
    fprintf(mapfileobj, "\tIdent:\t");
//    fprintf(mapfileobj, "%s\t", unrad50(Globals.IDENT));
    fprintf(mapfileobj, "%s\t", Globals.IDENT->c_str());
    if (Globals.SWITCH & SW_H)
        fprintf(mapfileobj, "/H:%06ho", Globals.HSWVAL);

    fprintf(mapfileobj, "\n\n");
    fprintf(mapfileobj, "Section  Addr\tSize");
    //printf("  Section  Addr   Size ");
    for (uint8_t i = 0; i < Globals.NUMCOL; i++)
    {
        fprintf(mapfileobj, "\tGlobal\tValue");
        trace_printf("   Global  Value");
    }
    fprintf(mapfileobj, "\n\n");
    trace_println();
}

// PRINT UNDEFINED GLOBALS IF ANY, see LINK5\DOUDFS
void process_pass_map_output_print_undefined_globals()
{
    process_pass_map_endstb();  // CLOSE OUT THE STB FILE

    int index = Globals.UNDLST;
    if (index == 0)
        return;
    if (Globals.FlagRsx)   // E$R28: n UNDEFINED SYMBOLS SEGMENT root; the symbols are listed (on the terminal unless the map has them)
    {
        int n = 0;
        for (int i = index; i != 0; i = SymbolTable[i].nextindex())
            n++;
        string root = tkbmap_root_name("");
        tkb_error(TKBE_UNDEFINED, TKB_DIAG, n, root.c_str());
    }
    printf("  Undefined globals:\n  ");
    if (Globals.FlagMAP)
        fprintf(mapfileobj, "\nUndefined globals:\n");
    int count = 0;
    while (index != 0)
    {
        if (count > 0 && count % 8 == 0) printf("\n  ");
        SymbolTableEntry* entry = SymbolTable + index;
        printf(" '%s'", entry->unrad50name());
        if (Globals.FlagMAP)
            fprintf(mapfileobj, "%s\n", entry->unrad50name());
        index = entry->nextindex();
        count++;
    }
    println();
}

void process_pass_map_output_sectionline(const SymbolTableEntry* entry, uint16_t baseaddr, uint16_t sectsize)
{
    assert(entry != nullptr);

    // OUTPUT SECTION NAME, BASE ADR, SIZE & ATTRIBUTES
    uint8_t entryflags = entry->flags();
    char bufsize[20];
    sprintf(bufsize, "%06ho = %d.", sectsize, (sectsize + 1) / 2);
    const char* sectaccess = (entryflags & 0020) ? "RO" : "RW";
    const char* secttypedi = (entryflags & 0200) ? "D" : "I";
    const char* sectscope = (entryflags & 0100) ? "GBL" : "LCL";
    const char* sectsav = ((entryflags & 0100) && (entryflags & 010000)) ? ",SAV" : "";
    const char* sectreloc = (entryflags & 0040) ? "REL" : "ABS";
    const char* sectalloc = (entryflags & 0004) ? "OVR" : "CON";
    if (Globals.FlagMAP && !Globals.FlagRsx)
        fprintf(mapfileobj, " %s\t %06ho\t%-16s words  (%s,%s,%s%s,%s,%s)\n",
                (*entry->name != "" /*>= 03100*/) ? entry->unrad50name() : "",
                baseaddr, bufsize, sectaccess, secttypedi, sectscope, sectsav, sectreloc, sectalloc);
    trace_printf("  '%s' %06ho %-16s words  (%s,%s,%s%s,%s,%s)\n",
           (*entry->name != "" /*>= 03100*/) ? entry->unrad50name() : "      ",
           baseaddr, bufsize, sectaccess, secttypedi, sectscope, sectsav, sectreloc, sectalloc);
}


