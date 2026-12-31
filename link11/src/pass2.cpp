#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// Prapare SYSCOM area, pass 2 initialization; see LINK6
void process_pass2_init()
{
    mst_table_clear();

    // Allocate space for .SAV file image
    OutputBufferSize = 65536;
    OutputBuffer = (uint8_t*) calloc(OutputBufferSize, 1);
    if (OutputBuffer == nullptr)
        fatal_error("ERR11: Failed to allocate memory for output buffer.\n");
    OutputWritten = (uint8_t*) calloc(OutputBufferSize, 1);
    if (OutputWritten == nullptr)
        fatal_error("ERR11: Failed to allocate memory for output buffer.\n");
    if (Globals.FlagID)
    {
        OutputBufferD = (uint8_t*) calloc(OutputBufferSize, 1);
        OutputWrittenD = (uint8_t*) calloc(OutputBufferSize, 1);
        if (OutputBufferD == nullptr || OutputWrittenD == nullptr)
            fatal_error("ERR11: Failed to allocate memory for output buffer.\n");
    }

    // FORCE BASE OF ZERO FOR VSECT IF ANY
    {
        uint16_t lkwd = (uint16_t)SY_SEC;  // SECTION NAME LOOKUP
        uint16_t lkmsk = (uint16_t)~SY_SEC;  // CARE ABOUT SECTION FLG
        int index;
        if (symbol_table_lookup(RAD50_VSEC, lkwd, lkmsk, &index))
        {
            SymbolTableEntry* entry = SymbolTable + index;
            entry->value = 0;
        }
    }

    // See LINK6\DOCASH
    Globals.LRUNUM = 0; // INIT LEAST RECENTLY USED TIME STAMP
    Globals.BASE = 0;
    //Globals.BITBAD = Globals.LMLPTR + 2 + Globals.STLML * 4;  // START OF SAV FILE MASTER BITMAP IN BLK 0
    //TODO

    // CLEAR & SETUP SYSCOM AREA OF IMAGE FILE

    memset(Globals.BITMAP, 0, sizeof(Globals.BITMAP));
    //Globals.BITMAP = Globals.BITBAD;

    if (!Globals.FlagRsx)
    {
        *((uint16_t*)(OutputBuffer + SysCom_BEGIN)) = Globals.BEGBLK.value; // PROG START ADDR
        //TODO: ARE WE DOING I-D SPACE?

    //    if (Globals.STKBLK[0] != 0)  // GET USER SUPLIED STK SYM ADR, SYMBOL SUPPLIED ?
        if (Globals.STKBLK.symbol.length() != 0)  // GET USER SUPLIED STK SYM ADR, SYMBOL SUPPLIED ?
        {
    //        string lkname = MAKEDWORD(Globals.STKBLK[0], Globals.STKBLK[1]);
            string lkname = Globals.STKBLK.symbol;
            uint16_t lkwd = 0; // MUST BE A GLOBAL SYMBOL
            uint16_t lkmsk = 0; //TODO
            int index;
            if (!symbol_table_lookup(lkname, lkwd, lkmsk, &index))
            {
                fatal_error("ERR32: Stack address undefined or in overlay.\n");  // ERROR IF UNDEF STACK ADR
                //TODO: USE DEFALULT ADR
            }
            NOTIMPLEMENTED
        }
    //    else if (Globals.STKBLK[2] != 0)  // GET USER'S SUPPLIED STK ADR
        else if (Globals.STKBLK.value != 0)  // GET USER'S SUPPLIED STK ADR
        {
            *((uint16_t*)(OutputBuffer + SysCom_STACK)) = Globals.STKBLK.value;
        }
        else
        {
            uint16_t stack = (Globals.SWIT1 & SW_J) ? Globals.DBOTTM : Globals.BOTTOM;
            *((uint16_t*)(OutputBuffer + SysCom_STACK)) = stack;
        }

        uint16_t highlim = (Globals.SWIT1 & SW_J) ? Globals.DHGHLM : Globals.HGHLIM;
        *((uint16_t*)(OutputBuffer + SysCom_HIGH)) = highlim - 2;  // HIGH LIMIT
        if (Globals.SWITCH & SW_K)  // For /K switch STORE IT AT LOC. 56 IN SYSCOM AREA
            *((uint16_t*)(OutputBuffer + SysCom_HIGH + 6)) = Globals.KSWVAL;

        // SYSCOM AREA FOR REL FILE
        if (Globals.SWITCH & SW_R)
        {
            *((uint16_t*)(OutputBuffer + 052)) = Globals.BOTTOM;  // LESS BASE TO GET ACTUAL CODE SIZE
            *((uint16_t*)(OutputBuffer + 054)) = Globals.KSWVAL;  // SIZE OF STACK IN BYTES
            //TODO: SIZE OF /O OVERLAY REGIONS IN BYTES, 0 IF NO OVERLAYS
            *((uint16_t*)(OutputBuffer + 060)) = rad50("REL", nullptr);  // REL FILE ID
            //TODO: RELATIVE BLOCK NUMBER OF START OF RELOCATION INFORMATION
        }
    }

    //TODO: BINOUT REQUESTED?

    // TKB HEADR: the highest virtual address of the task must be inside the partition (PAR=name:base:length). The map is
    // written, the task image is cancelled (CANTSK): "TASK HAS ILLEGAL MEMORY LIMITS" (E$R34, a diagnostic).
    if (Globals.FlagRsx && TaskOpt.parsize > 0)
    {
        const uint32_t tbase = tsk_base();
        const uint32_t top = std::max<uint32_t>(TaskInfo.high[0], Globals.FlagID ? TaskInfo.high[1] : 0);
        if (top > tbase + (uint32_t)TaskOpt.parsize)
        {
            tkb_error(TKBE_MEMORY_LIMITS, TKB_DIAG);   // (the map is written; there is no task image)
            return;
        }
    }

    // Open SAV file for writing
    assert(outfileobj == nullptr);
    outfileobj = fopen(out_name(savfilename).c_str(), "wb");
    if (outfileobj == nullptr)
    {
        if (Globals.FlagRsx)
            tkb_error(TKBE_OPEN_FAILURE, TKB_FATAL, savfilename);   // E$R11
        fatal_error("ERR6: Failed to open %s file, error %d: %s.\n", savfilename, errno, strerror(errno));
    }

    // See LINK6\INITP2
    //TODO: Some code for REL
    Globals.VIRSIZ = 0;
    //TODO: ARE WE DOING I-D SPACE?
    //TODO: /V OVERLAY, OR /XM?
    Globals.SEGBLK = 0;
    //TODO: INIT FOR LIBRARY PROCESSING
    mst_table_clear();  // RESET NUMBER OF ENTRIES IN MODULE SECTION TBL
    Globals.LIBNB = 1;  // INITIAL LIBRARY FILE # FOR LML

    //TODO: FORCE BASE OF ZERO FOR VSECT IF ANY

    if (Globals.FlagID)  // an ID task has no RT-11 system communication area
        memset(OutputBuffer, 0, 0400);
}

void mark_bitmap_bits(uint16_t addr, uint16_t length)
{
    int block = addr / 512;
    int endblock = (addr + length - 1) / 512;
    //printf("mark_bitmap_bits for blocks %d..%d\n", block, endblock);
    for (; block <= endblock; block++)
    {
        Globals.BITMAP[block / 8] |= (uint8_t)(1 << (7 - block % 8));
    }
}

void process_pass2_dump_txtblk()  // DUMP TEXT SUBROUTINE, see LINK7\TDMP0, LINK7\DMP0
{
    if (Globals.TXTLEN == 0)
        return;

    uint16_t addr = *((uint16_t*)Globals.TXTBLK);  //NOTE: Should be absolute address
    const bool dspace = Globals.FlagID && Globals.TXTSPACE != 0;  // D or both
    const bool ispace = !Globals.FlagID || Globals.TXTSPACE != 1;  // I or both
    uint8_t* src = Globals.TXTBLK + 2;
    if ((uint32_t)addr + Globals.TXTLEN > 65536)
    {
        if (!Globals.FlagRsx)
            fatal_error("ERR36: Text at %06ho, %u bytes, is outside the 64 KB address space\n", addr, (unsigned)Globals.TXTLEN);
        tkb_error(TKBE_LOAD_RANGE, TKB_DIAG, module_name());   // the text is not stored
        return;
    }
    const int tseg = TextImageSegment;
    if (ispace)
    {
        memcpy(ovl_buffer(tseg, 0) + addr, src, Globals.TXTLEN);
        if (tseg == 0)
            memset(OutputWritten + addr, 1, Globals.TXTLEN);
    }
    if (dspace)
    {
        memcpy(ovl_buffer(tseg, 1) + addr, src, Globals.TXTLEN);
        if (tseg == 0)
            memset(OutputWrittenD + addr, 1, Globals.TXTLEN);
    }
    trace_printf("    process_pass2_dump_txtblk() at %04x len %04x data %02x %02x %02x %02x\n", addr, Globals.TXTLEN, src[0], src[1], src[2], src[3]);

    if(addr < Globals.MINADDR) Globals.MINADDR = addr;
    if(addr + Globals.TXTLEN > Globals.MAXADDR) Globals.MAXADDR = addr + Globals.TXTLEN;

    mark_bitmap_bits(addr, Globals.TXTLEN);
    //TODO: if ((Globals.SWITCH & SW_X) != 0)

    if (addr < 0400 && addr + Globals.TXTLEN > 0360 && (Globals.SWITCH & SW_X) != 0)
        Globals.FLGWD |= 02000/*FG.XX*/;  // YES->SET FLAG NOT TO OUTPUT BITMAP

    if (Globals.MBPTR)  // SHOULD THE TXT BE STORED?
        Globals.TXTLEN = 0;  // MARK TXT BLOCK EMPTY, see LINK7\CLRTXL
}

// PROCESS GSD RECORD DURING PASS 2. See LINK7\GSD
void process_pass2_gsd_block(const SaveStatusEntry* sscur, const uint8_t* data)
{
    assert(sscur != nullptr);
    assert(data != nullptr);

    uint16_t blocksize = ((uint16_t*)data)[1]-6;
    int i=0;
//    int itemcount = (blocksize - 6) / 8;
    //printf("    Processing GSD block, %d items\n", itemcount);

//    for (int i = 0; i < itemcount; i++)
    while(i < blocksize)
    {
//        const uint16_t* itemw = (const uint16_t*)(data + 6 + 8 * i);

//        string itemnamerad50 = MAKEDWORD(itemw[0], itemw[1]);
//        int itemtype = (itemw[2] >> 8) & 0xff;
//        int itemflags = (itemw[2] & 0377);
        const uint8_t* itemb = (const uint8_t*)(data + 6 + i);
//        char name[MAX_SYM_LEN];
        gsd_item_t item;
        int item_size = read_gsd_item(itemb, &item);
        uint16_t itemtype = item.type;
        uint16_t itemflags = item.flags;
        string itemnamerad50(item.name);

        i+=item_size;


        trace_printf("      Item '%s' type %d - %s\n", itemnamerad50.c_str(), itemtype, (itemtype > 7) ? "UNKNOWN" : GSDItemTypeNames[itemtype]);
        if (itemtype == GSD_MODNAME)
            CurrentModuleName = itemnamerad50;
        if (itemtype == GSD_PSECT) // 5
        {
            string lkname = itemnamerad50;
            uint16_t lkmsk = (uint16_t)~SY_SEC;  // CARE ABOUT SECTION FLAG
            uint16_t lkwd = (uint16_t)SY_SEC;  // SECTION BIT FOR MATCH
            //TODO: DOES PSECT HAVE SAV ATTRIBUTE?
            if ((itemflags & 0100/*CS$GBL*/) == 0)  // LOCAL OR GLOBAL SECTION ?
            {
                lkmsk = (uint16_t)~(SY_SEC | SY_SEG);  // CARE ABOUT SECTION & SEGMENT #
                if (Globals.FlagRsx)
                    lkwd |= Globals.SEGNUM;
            }
            int index;
            bool isfound = symbol_table_lookup(lkname, lkwd, lkmsk, &index);
            if (!isfound)
                FATAL_FORMAT(sscur->filename, "ERR21: Invalid GSD in %s\n", sscur->filename);

            if (ModuleSectionCount >= ModuleSectionTableSize)
                fatal_error("ERR21: Too many sections in module in %s (maximum %d).\n", sscur->filename, ModuleSectionTableSize);
            ModuleSectionEntry* msentry = ModuleSectionTable + ModuleSectionCount;
            msentry->stindex = (uint16_t)index;
            msentry->size = 0;  // ASSUME CONTRIBUTION OF 0 FOR THIS SECTION
            ModuleSectionCount++;
            SymbolTableEntry* entry = SymbolTable + index;
            const auto base = OverlaySectionBases.find(index);
            if (base != OverlaySectionBases.end())
            {
                const auto record = OverlayPsectRecords.find(itemb);
                if (record != OverlayPsectRecords.end())
                    entry->value = base->second + MapContributions[record->second].offset;
                continue;  // restored to the section base at ENDMOD
            }
            if ((entry->flags() & 4/*CS$ALO*/) != 0)
                continue;  // DON'T UPDATE SECTION BASE IF OVR SECT
//            uint16_t sectsize = itemw[3];
            uint16_t sectsize = item.value;
            //TODO: ROUND ALL SECTIONS EXCEPT "CON" DATA SECTIONS TO WORD BOUNDARIES
            if ((Globals.FlagRsx && !Globals.FlagID && (entry->flags() & 0020/*CS$ACC*/) == 0) || (entry->flags() & 0200/*CS$TYP*/) == 0)
                sectsize = (sectsize + 1) & ~1;
            msentry->size = sectsize;
        }
    }
}

void proccess_pass2_libpa2(const SaveStatusEntry* sscur)
{
    assert(sscur != nullptr);
    assert(sscur->data != nullptr);

    size_t offset = 0;
    for (int i = 0; i < LibraryModuleCount; i++)
    {
        const LibraryModuleEntry* lmlentry = LibraryModuleList + i;
        if (lmlentry->libfileno != Globals.LIBNB)
            continue;  // not this library file
        if (lmlentry->offset() == offset)
            continue;  // same offset

        offset = lmlentry->offset();

        trace_printf("  proccess_pass2_libpa2() #%04d for offset %06o\n", i, (unsigned int)offset);
        while (offset < sscur->filesize)
        {
            uint8_t* data = sscur->data + offset;
            //uint16_t* dataw = (uint16_t*)(data);
            uint16_t blocksize = ((uint16_t*)data)[1];
            uint16_t blocktype = ((uint16_t*)data)[2];

            if (blocktype == 0 || blocktype > 8)
                FATAL_FORMAT(sscur->filename, "Illegal record type at %06ho in %s\n", offset, sscur->filename);
            else if (blocktype == OBJ_GSD)  // START GSD RECORD, see LINK7\GSD
            {
                trace_printf("    Block type 1 - GSD at %06ho size %06ho\n", (uint16_t)offset, blocksize);
                process_pass2_gsd_block(sscur, data);
            }
            else if (blocktype == OBJ_TEXT)  // See LINK7\DMPTXT
            {
                process_pass2_dump_txtblk();

                uint16_t addr = ((uint16_t*)data)[3];
                uint16_t destaddr = addr + Globals.BASE;
                uint16_t datasize = blocksize - 8;
                trace_printf("    Block type 3 - TXT at %06ho size %06ho addr %06ho base %06ho dest %06ho len %06ho\n",
                       (uint16_t)offset, blocksize, addr, Globals.BASE, destaddr, datasize);
                Globals.TXTLEN = datasize;
                assert(datasize <= sizeof(Globals.TXTBLK));
                memcpy(Globals.TXTBLK, data + 6, blocksize - 6);
                //printf(" data %02x %02x %02x %02x\n", data[8 + 0], data[8 + 1], data[8 + 2], data[8 + 3]);

                *((uint16_t*)Globals.TXTBLK) = destaddr;  // ADD BASE TO GIVE ABS LOAD ADDR
                Globals.TXTSPACE = Globals.CURSPACE;
                TextImageSegment = CurrentImageSegment;
            }
            else if (blocktype == OBJ_RLD)  // See LINK7\RLD
            {
                uint16_t base = *((uint16_t*)Globals.TXTBLK);
                trace_printf("    Block type 4 - RLD at %06ho size %06ho base %06ho\n", (uint16_t)offset, blocksize, base);
                process_pass2_rld(sscur, data);
            }
            else if (blocktype == OBJ_ENDMOD)  // MODULE END RECORD, See LINK7\MODND
            {
                //printf("    Block type 6 - ENDMOD at %06ho size %06ho\n", (uint16_t)offset, blocksize);
                process_pass2_dump_txtblk();

                // AT THE END OF EACH MODULE THE BASE ADR OF EACH SECTION IS UPDATED AS DETERMINED BY THE MST.
                for (int m = 0; m < ModuleSectionCount; m++)
                {
                    ModuleSectionEntry* mstentry = ModuleSectionTable + m;
                    SymbolTableEntry* entry = SymbolTable + mstentry->stindex;
                    const auto base = OverlaySectionBases.find(mstentry->stindex);
                    if (base != OverlaySectionBases.end())
                        entry->value = base->second;
                    else
                        entry->value += mstentry->size;
                }
                mst_table_clear();

                break;
            }

            data += blocksize; offset += blocksize;
            data += 1; offset += 1;  // Skip checksum
        }
    }
}

void process_pass2_file(const SaveStatusEntry* sscur)
{
    assert(sscur != nullptr);
    assert(sscur->data != nullptr);

    Globals.SEGNUM = (uint16_t)sscur->segnum;
    CurrentImageSegment = ovl_active() ? sscur->segnum : 0;
    size_t offset = 0;
    while (offset < sscur->filesize - 1)
    {
        uint8_t* data = sscur->data + offset;
        uint16_t* dataw = (uint16_t*)(data);
        if (*dataw != 1)
        {
            if (*dataw == 0)  // Possibly that is filler at the end of the block
            {
                size_t offsetnext = (offset + 511) & ~511;
                while (offset < sscur->filesize && offset < offsetnext)
                {
                    if (*data != 0) break;
                    data++; offset++;
                }
                if (offset >= sscur->filesize)
                    break;  // End of file
            }
            dataw = (uint16_t*)(data);
            if (*dataw != 1)
                FATAL_FORMAT(sscur->filename, "Unexpected word %06ho at %06ho in %s\n", *dataw, offset, sscur->filename);
        }

        uint16_t blocksize = ((uint16_t*)data)[1];
        uint16_t blocktype = ((uint16_t*)data)[2];

        if (blocktype == 0 || blocktype > 8)
            FATAL_FORMAT(sscur->filename, "ERR4: Illegal record type at %06ho in %s\n", offset, sscur->filename);
        else if (blocktype == OBJ_GSD)  // START GSD RECORD, see LINK7\GSD
        {
            trace_printf("    Block type 1 - GSD at %06ho size %06ho\n", (uint16_t)offset, blocksize);
            process_pass2_gsd_block(sscur, data);
        }
        else if (blocktype == OBJ_TEXT)  // See LINK7\DMPTXT
        {
            process_pass2_dump_txtblk();

            uint16_t addr = ((uint16_t*)data)[3];
            uint16_t destaddr = addr + Globals.BASE;
            uint16_t datasize = blocksize - 8;
            trace_printf("    Block type 3 - TXT at %06ho size %06ho addr %06ho dest %06ho len %06ho\n",
                   (uint16_t)offset, blocksize, addr, destaddr, datasize);
            Globals.TXTLEN = datasize;
            assert(datasize <= sizeof(Globals.TXTBLK));
            memcpy(Globals.TXTBLK, data + 6, blocksize - 6);
            //printf(" data %02x %02x %02x %02x\n", data[8 + 0], data[8 + 1], data[8 + 2], data[8 + 3]);

            *((uint16_t*)Globals.TXTBLK) = destaddr;  // ADD BASE TO GIVE ABS LOAD ADDR
            Globals.TXTSPACE = Globals.CURSPACE;
            TextImageSegment = CurrentImageSegment;
        }
        else if (blocktype == OBJ_RLD)  // See LINK7\RLD
        {
            uint16_t base = *((uint16_t*)Globals.TXTBLK);
            trace_printf("    Block type 4 - RLD at %06ho size %06ho base %06ho\n", (uint16_t)offset, blocksize, base);
            process_pass2_rld(sscur, data);
        }
        else if (blocktype == OBJ_ENDMOD)  // MODULE END RECORD, See LINK7\MODND
        {
            trace_printf("    Block type 6 - ENDMOD at %06ho size %06ho\n", (uint16_t)offset, blocksize);

            process_pass2_dump_txtblk();  // DUMP TXT BLK IF ANY

            // AT THE END OF EACH MODULE THE BASE ADR OF EACH SECTION IS UPDATED AS DETERMINED BY THE MST.
            for (int m = 0; m < ModuleSectionCount; m++)
            {
                ModuleSectionEntry* mstentry = ModuleSectionTable + m;
                SymbolTableEntry* entry = SymbolTable + mstentry->stindex;
                const auto base = OverlaySectionBases.find(mstentry->stindex);
                if (base != OverlaySectionBases.end())
                    entry->value = base->second;
                else
                    entry->value += mstentry->size;
            }
            mst_table_clear();
        }
        else if (blocktype == OBJ_LIBHDR)  // See LINK7\LIBPA2
        {
            trace_printf("    Block type 7 - TITLIB at %06ho size %06ho\n", (uint16_t)offset, blocksize);
            //TODO
            proccess_pass2_libpa2(sscur);
            break;
        }

        data += blocksize; offset += blocksize;
        data += 1; offset += 1;  // Skip checksum
    }
}

// PRODUCE SAVE IMAGE FILE, see LINK7\PASS2
void process_pass2()
{
    Globals.TXTLEN = 0;
    Globals.LIBNB = 0;
    for (int i = 0; i < SaveStatusCount; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;

        if (sscur->isolb || sscur->isstb)
            continue;  // native library, its modules follow as entries of their own
        if (sscur->islibrary)
        {
            if ((Globals.PAS1_5 & 128) == 0)
            {
                Globals.PAS1_5 |= 1;  // LIBRARY PASS REQUIRED
                continue;  // Skip libraries on non-library pass
            }
            Globals.LIBNB++;
        }
        else
        {
            if ((Globals.PAS1_5 & 128) != 0)
                continue;  // Skip non-library on library pass
        }

        trace_printf("  Processing %s %s\n", sscur->filename, sscur->islibrary ? "library" : "");
        process_pass2_file(sscur);
    }
}


