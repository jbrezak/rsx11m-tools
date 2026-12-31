#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// FORCE0 IS CALLED TO GENERATE THE FOLLOWING WARNING MESSAGE, see LINK3\FORCE0
// ?LINK-W-DUPLICATE SYMBOL "SYMBOL" IS FORCED TO THE ROOT
void pass1_force0(const SymbolTableEntry* entry)
{
    assert(entry != nullptr);

    printf("DUPLICATE SYMBOL \"%s\" IS FORCED TO THE ROOT\n", entry->unrad50name());
}

// LINK3\ORDER, LINK3\ALPHA
void pass1_insert_entry_into_ordered_list(int index, SymbolTableEntry* entry, bool absrel)
{
    assert(index > 0 && index < SymbolTableSize);
    assert(entry != nullptr);

    SymbolTableEntry* sectentry = ASECTentry;
    if (Globals.CSECT > 0)
    {
        sectentry = SymbolTable + Globals.CSECT;
        if (absrel && (sectentry->flags() & 0040) != 0)
            sectentry = ASECTentry;
    }
    assert(sectentry != nullptr);

    SymbolTableEntry* preventry = sectentry;
    bool alphabetize = (Globals.SWITCH & SW_A) != 0;
    for (;;)
    {
        int nextindex = preventry->nextindex();
        if (nextindex == 0)  // end of chain
            break;
        SymbolTableEntry* nextentry = SymbolTable + nextindex;
        if (nextentry->flagseg & SY_SEC)  // next entry is a section
            break;

        if (alphabetize)  // Compare 6-char RAD50 strings
        {
            if(*nextentry->name > *entry->name)
                break;
//            if (LOWORD(nextentry->name) > LOWORD(entry->name))
//                break;
//            if (LOWORD(nextentry->name) == LOWORD(entry->name) && HIWORD(nextentry->name) > HIWORD(entry->name))
//                break;
        }
        else
        {
            if (nextentry->value > entry->value)
                break;
        }

        preventry = nextentry;
    }
    // insert the new entry here
    int fwdindex = preventry->nextindex();
//    preventry->status = (uint16_t) ((preventry->status & 0170000) | index);
//    entry->status = (uint16_t) ((entry->status & 0170000) | fwdindex);
    preventry->status = (uint16_t) ((preventry->status & 0170000));
    preventry->next = index;
    entry->status = (uint16_t) ((entry->status & 0170000));
    entry->next = fwdindex;

}


int read_gsd_item(const u_int8_t *itemw, gsd_item_t *gsd_item)
{
    int i=0;
    char name[MAX_SYM_LEN];
    i += rad50name((char *)itemw, name);
//    int itemtype = (itemw[2] >> 8) & 0xff;
//    int itemflags = (itemw[2] & 0377);
    gsd_item->name = name[0] == 0 ? string("") : string(name);
    gsd_item->flags = itemw[i++];
    gsd_item->type = itemw[i++];
    gsd_item->value = (uint16_t)(itemw[i] + (itemw[i+1] << 8));
    i+=2;
    return i;
}

// LINK3\TADDR
void process_pass1_gsd_item_taddr(const gsd_item_t *item, const SaveStatusEntry* sscur)
{
    assert(item != nullptr);
    assert(sscur != nullptr);

    // --da: the module named ODT* has the transfer address of the debugging aid; the program keeps its own
    GSDentry& xfr = (Globals.FlagDA && !MapModules.empty() && MapModules.back().name.compare(0, 3, "ODT") == 0) ? Globals.ODTBLK : Globals.BEGBLK;
    if (&xfr == &Globals.BEGBLK && (Globals.SWITCH & SW_T) != 0)
        return;
    if (Globals.FlagRsx && item->value == 1 && (xfr.value & 1) == 0)   // a dummy transfer address (PRCLM XFRADR) after a real one
        return;
    if (Globals.FlagRsx && item->value != 1 && ovl_active() && Globals.SEGNUM != 0)    // E$R18: only the root may have a transfer address; the dummy 1 is legal anywhere
    {
        tkb_error(TKBE_XFR_ILLEGAL, TKB_DIAG, module_name(), item->name.c_str(), (int)item->value);
        return;
    }
    if ((xfr.value & 1) == 0)  // USE ONLY 1ST EVEN ONE ENCOUNTERED
    {
        if (Globals.FlagRsx)   // E$R17: a second module with a transfer address
            tkb_error(TKBE_XFR_MULTIPLE, TKB_DIAG, module_name(), tkbmap_root_name("").c_str());
        return; // WE ALREADY HAVE AN EVEN ONE.  RETURN
    }
    if (Globals.FlagRsx && item->value != 1 && (item->value & 1) != 0)    // E$R18: an odd address
    {
        tkb_error(TKBE_XFR_ILLEGAL, TKB_DIAG, module_name(), item->name.c_str(), (int)item->value);
        return;
    }

//    int i = rad50name((const char *)itemw, tmpname);
//    uint16_t itemval = *(uint16_t *)(itemw + i + 4);

//    string lkname(tmpname);

    uint16_t itemval = item->value;
    string lkname(item->name);

    uint16_t lkmsk = (uint16_t)~SY_SEC; // CARE ABOUT SECTION FLG
    uint16_t lkwd = (uint16_t)SY_SEC; // SECTION NAME LOOKUP IN THE ROOT
    int index;
    bool tfound = false;
    if (ovl_active())      // the section of the module's own segment
        tfound = symbol_table_lookup(lkname, (uint16_t)(lkwd | Globals.SEGNUM), (uint16_t)~(SY_SEC | SY_SEG), &index);
    if (!tfound)
        tfound = symbol_table_lookup(lkname, lkwd, lkmsk, &index);
    if (!tfound)
    {
        if (Globals.FlagRsx)   // E$R18: no such section
        {
            tkb_error(TKBE_XFR_ILLEGAL, TKB_DIAG, module_name(), lkname.c_str(), (int)itemval);
            return;
        }
        fatal_error("ERR31: Transfer address for '%s' undefined or in overlay.\n", lkname.c_str());
    }
    SymbolTableEntry* entry = SymbolTable + index;
    trace_printf("        Entry '%s' %06ho %06ho %06ho segnum %d\n", entry->unrad50name(), entry->flagseg, entry->value, entry->status, (int)Globals.SEGNUM);

    if ((entry->flags() & 040/*CS$REL*/) == 0 ||
        (entry->flags() & 4/*CS$ALO*/) != 0 ||
        entry->value == 0)  // ABS section or OVERLAY SECTION, or CURRENT SIZE IS 0
    {
        xfr.symbol = *entry->name;  // NAME OF THE SECTION
        xfr.flags = entry->flags();
        xfr.code = entry->seg();
        xfr.value = itemval;
        return;
    }

    // MUST SCAN CURRENT MODULE TO FIND SIZE CONTRIBUTION TO
    // TRANSFER ADDR SECTION TO CALCULATE PROPER OFFSET
    size_t offset = 0;
    while (offset < sscur->filesize)
    {
        const uint8_t* data = sscur->data + offset;
        uint16_t blocksize = ((uint16_t*)data)[1];
        if (blocksize == 0)
            break;
        uint16_t blocktype = ((uint16_t*)data)[2];
        if (blocktype == OBJ_GSD) // 1
        {
//            int itemcounttmp = (blocksize - 6) / 8;
//            for (int itmp = 0; itmp < itemcounttmp; itmp++)
            int itmp=0;
            while(itmp < blocksize - 6)
            {

//                const uint16_t* itemwtmp = (const uint16_t*)(data + 6 + 8 * itmp);
                const uint8_t* itemwtmp = (const uint8_t*)(data + 6 + itmp);
                char nametmp[MAX_SYM_LEN];
                gsd_item_t itemtmp;
                itmp += read_gsd_item(itemwtmp, &itemtmp);

                uint16_t itemflagstmp = itemtmp.flags;
                uint16_t itemtypetmp = itemtmp.type;
                uint16_t itemvaltmp = itemtmp.value;

                if ((itemtypetmp == 1/*CSECT*/ || itemtypetmp == 5/*PSECT*/) &&
//                    itemw[0] == itemwtmp[0] && itemw[1] == itemwtmp[1])  // FOUND THE PROPER SECTION
                    item->name == itemtmp.name) // FOUND THE PROPER SECTION
                {
//                    uint16_t itemvaltmp = itemwtmp[3];
                    uint16_t sectsize = (itemvaltmp + 1) & ~1;  // ROUND SECTION SIZE TO WORD BOUNDARY
                    trace_printf("        Item '%s' type %d - CSECT or PSECT size %06ho\n", unrad50(itemwtmp[0], itemwtmp[1]), itemtypetmp, sectsize);
                    int newvalue = entry->value - sectsize + item->value;
                    //TODO: UPDATE OFFSET VALUE
                    //TODO
                    // See LINK3\TADDR\100$
                    xfr.symbol = *entry->name;  // NAME OF THE SECTION
                    xfr.flags = entry->flags();
                    xfr.code = entry->seg();
                    xfr.value = (uint16_t)newvalue /*entry->value*/;  // RELATIVE OFFSET FROM THE SECTION
                    break;
                }
            }
        }
        data += blocksize; offset += blocksize;
        data += 1; offset += 1;  // Skip checksum
    }
}

// GLOBAL SYMBOL. See LINK3\SYMNAM
// A module of the system library: the map does not list its absolute symbols (TKB: SW$MA of the default library) unless they are
// referred to. The overlay run-time data modules (OVDAT, OVRES) are read for the overlay structure, not searched for: all their symbols are listed.
static bool map_is_system_module(const MapModule& m)
{
    if (m.file.compare(0, 7, "SYSLIB.") != 0 && m.file.compare(0, 7, "EXELIB.") != 0)
        return false;
    return m.name.compare(0, 5, "OVDAT") != 0 && m.name.compare(0, 5, "OVRES") != 0;
}

void process_pass1_gsd_item_symnam(const gsd_item_t* item, bool recordXref = true, bool selective = false)
{
    assert(item != nullptr);

    string lkname = item->name;
    uint16_t lkwd = 0;
    uint16_t lkmsk = (uint16_t)~SY_SEC;
    int index;
    bool found;
    if (recordXref && Globals.FlagRsx && Globals.FlagCR && !MapModules.empty() && (Globals.SW_LML & 0100000) == 0)
    {
        const bool odt = Globals.FlagDA && MapModules.back().name.compare(0, 3, "ODT") == 0;
        const bool def = (item->flags & 010) != 0;
        if ((def || !odt) && CurrentModuleName != "GBLREF")
            MapXref[lkname].push_back({ (int)MapModules.size() - 1, def });
    }
    if (selective && (item->flags & 010) != 0)
    {
        int existing;
        if (!symbol_table_lookup(lkname, 0, (uint16_t)~SY_SEC, &existing))
            return;
        const bool unresolvedInSegment = ovl_active() && (item->flags & 040) != 0 &&
            OverlayReferences.count({ lkname, Globals.SEGNUM }) != 0 && overlay_definition(lkname, Globals.SEGNUM) == 0;
        if ((SymbolTable[existing].status & SY_UDF) == 0 && !unresolvedInSegment)
            return;
    }
//    if (itemw[2] & 010/*SY$DEF*/)  // IS SYMBOL DEFINED HERE?
    if (ovl_active() && Globals.FlagRsx && (Globals.SW_LML & 0100000) == 0)
    {
        // overlays: where the symbol is defined and from where it is referred to (the autoload vectors follow from this)
        string tn = lkname;
        while (!tn.empty() && tn.back() == ' ') tn.pop_back();
        if (item->flags & 010/*SY$DEF*/)
        {
            // SY$ATL (PRCLM SYMDCL): a relocatable symbol of an instruction section of an autoloadable segment
            const bool atl = (item->flags & 040) != 0 && OvlSegments[Globals.SEGNUM].autoload &&
                             (SymbolTable[Globals.CSECT].flags() & 0200/*CS$TYP*/) == 0;
            ovl_define(tn, Globals.SEGNUM, atl);
        }
        else
        {
            ovl_refer(tn, Globals.SEGNUM);
            if ((item->flags & 01) == 0)
                OverlayReferences.emplace(std::make_pair(lkname, Globals.SEGNUM), module_name());
        }
    }
    if (item->flags & 010/*SY$DEF*/)  // IS SYMBOL DEFINED HERE?
    {
        if (Globals.SW_LML & 0100000)  // LIBRARY PREPROCESS PASS?
            return;  // IGNORE PREPROCESS PASS DEFS

        if ((Globals.PAS1_5 & 128) != 0 && Globals.SEGNUM == 0) // ROOT DEF?
        {
            found = symbol_table_dlooke(lkname, lkwd, lkmsk, &index);
            SymbolTableEntry* entry = SymbolTable + index;
            if (entry->status & SY_DUP)  // IS IT A DUP SYMBOL?
            {
                symbol_table_delete(index);  // DELETE ALL OTHER COPIES OF SYMBOL
                if (Globals.FlagRsx)
                    tkb_error(TKBE_SYMBOL_MULTIPLE, TKB_DIAG, module_name(), lkname.c_str());
                else
                    fatal_error("ERR70: Duplicate symbol '%s' is defined in non-library.\n", lkname.c_str());
            }
        }
        else  // NOT ROOT, NORMAL LOOKUP
        {
            found = symbol_table_looke(lkname, lkwd, lkmsk, &index);
        }
        if (ovl_active() && Globals.FlagRsx && (item->flags & 040) != 0)
        {
            auto& definitions = OverlayDefinitions[lkname];
            if (!definitions.empty())
            {
                const auto samePath = std::find_if(definitions.begin(), definitions.end(), [](int existing)
                {
                    const int seg = SymbolTable[existing].flagseg & SY_SEG;
                    return SupervisorVectorModule ? seg == Globals.SEGNUM : same_overlay_path(seg, Globals.SEGNUM);
                });
                if (samePath == definitions.end())
                {
                    symbol_table_enter(&index, lkname, Globals.SEGNUM);
                    found = false;
                }
                else
                    index = *samePath;
            }
            if (!found || (SymbolTable[index].status & SY_UDF) != 0)
                definitions.push_back(index);
            if (SupervisorVectorModule)
                OverlayVectorDefinitions.insert(index);
            if (definitions.empty())
                OverlayDefinitions.erase(lkname);
        }
        // LINK3\SYMNAM\100$
        if (!found)  // LINK3\SYMNAM\140$
        {
            SymbolTableEntry* entry = SymbolTable + index;
            entry->flagseg = (entry->flagseg & ~SY_SEG) | Globals.SEGNUM;
            // LINK3\SYMV
            entry->value = item->value + Globals.BASE;
            // The system library is not included in the map (TKB: SW$MA in $DFLBS, PRCLM sets SY$EXC): its absolute
            // symbols are listed only if a module other than the debugging aid refers to them
            if (!MapModules.empty() && (item->flags & 040/*SY$REL*/) == 0 && map_is_system_module(MapModules.back()))
                MapSystemAbsolute.insert(index);
            if (!MapModules.empty() && ((map_is_stb_file(MapModules.back().file) && !MapModules.back().listsyms && !Globals.FlagMA) || (MapModules.back().hidden && !MapModules.back().listsyms)))
                MapHidden.insert(index);

//            pass1_insert_entry_into_ordered_list(index, entry, (itemw[2] & 040) == 0);
            pass1_insert_entry_into_ordered_list(index, entry, (item->flags & 040) == 0);
        }
        else  // OLD SYMBOL, see LINK3\DEFREF
        {
            SymbolTableEntry* entry = SymbolTable + index;
            if ((entry->status & SY_UDF) == 0)  // DEFINED BEFORE?
            {
                // SYMBOL WAS DEFINED BEFORE, ABSOLUTE SYMBOLS WITH SAME VALUE NOT MULTIPLY DEFINED
//                if ((itemw[2] & 040/*SY$REL*/) != 0 || entry->value != itemw[3])
                const bool newsystem = !MapModules.empty() && map_is_system_module(MapModules.back());
                const bool oldsystem = MapSystemAbsolute.count(index) != 0;
                if (Globals.FlagRsx && (item->flags & 040) == 0 && newsystem)
                    ;   // an absolute symbol of the system library never overrides (or conflicts with) the task's own definition (tstrgn IO.RAD)
                else if (Globals.FlagRsx && (item->flags & 040) == 0 && oldsystem)
                {
                    entry->value = item->value + Globals.BASE;   // the task's own definition replaces the system library's
                    MapSystemAbsolute.erase(index);
                }
                else if ((item->flags & 040/*SY$REL*/) != 0 || entry->value != item->value)
                {
                    if (Globals.FlagRsx)
                        tkb_error(TKBE_SYMBOL_MULTIPLE, TKB_DIAG, module_name(), lkname.c_str());
                    else
                        warning_message("ERR24: Multiple definition of symbol '%s'.\n", lkname.c_str());
                }
            }
            else  // DEFINES A REFERENCED SYMBOL, see LINK3\DEFREF\130$
            {
                if (!MapModules.empty() && (item->flags & 040/*SY$REL*/) == 0 && map_is_system_module(MapModules.back()))
                    MapSystemAbsolute.insert(index);
                if (!MapModules.empty() && ((map_is_stb_file(MapModules.back().file) && !MapModules.back().listsyms && !Globals.FlagMA) || (MapModules.back().hidden && !MapModules.back().listsyms)))
                    MapHidden.insert(index);
                symbol_table_remove_undefined(index);  // REMOVE ENTRY FROM UNDEFINED LIST
                entry->status &= ~(SY_UDF | SY_WK | 07777);  // CLR SY.UDF+SY.WK+^CSY.ENB
                if (ovl_active() && Globals.FlagRsx)
                    entry->flagseg = (entry->flagseg & ~SY_SEG) | Globals.SEGNUM;
                //TODO: IF INPUT SEG # .NE. SYM SEG # THEN SET EXTERNAL REFERENCE BIT
                //TODO: CLEAR SEGMENT # BITS & SET SEGMENT # WHERE DEFINED
                entry->value = item->value + Globals.BASE;

                pass1_insert_entry_into_ordered_list(index, entry, (item->flags & 040) == 0);
            }
        }
    }
    else  // Symbol referenced here, not defined here
    {
        if (Globals.SEGNUM == 0) // REFERENCE FROM ROOT?
        {
            found = symbol_table_dlooke(lkname, lkwd, lkmsk, &index);
            SymbolTableEntry* entry = SymbolTable + index;
            if (entry->status & SY_DUP)  // IS IT A DUP SYMBOL?
            {
                if ((entry->status & SY_UDF) == 0)  // IS SYMBOL DEFINED?
                {
                    symbol_table_delete(index);  // DELETE ALL OTHER COPIES OF SYMBOL
                    pass1_force0(entry);
                }
                else
                {
                    entry->status |= SY_IND;  // EXT. REF.
                }
            }
        }
        else // NOT ROOT, NORMAL LOOKUP
        {
            found = symbol_table_looke(lkname, lkwd, lkmsk, &index);
        }
        // LINK3\DOREF - PROCESS SYMBOL REFERENCE
        // the debugging aid is added by the task builder itself: its references do not count for the map (the extended map has them)
        const bool odtmodule = !Globals.FlagMA && Globals.FlagDA && !MapModules.empty() && MapModules.back().name.compare(0, 3, "ODT") == 0;
        if (ovl_active() && !odtmodule && Globals.SEGNUM == 0 && !MapModules.back().hidden)
            RootReferencedSymbols.insert(index);
        if (!found)
        {
            symbol_table_add_undefined(index);
            if (!odtmodule && !MapModules.back().hidden)
                MapReferenced.insert(index);

            SymbolTableEntry* entry = SymbolTable + index;
            if ((item->flags & 1/*SY$WK*/) != 0)  // IS REFERENCE WEAK?
                entry->status |= SY_WK;  // SET WEAK BIT
        }
        else // Symbol is found
        {
            SymbolTableEntry* entry = SymbolTable + index;
            if (!odtmodule && !MapModules.back().hidden)
                MapReferenced.insert(index);
            if ((item->flags & 1/*SY$WK*/) == 0)  // IS THIS A STRONG REFERENCE?
                entry->status &= ~SY_WK;  // YES, SO MAKE SURE WEAK BIT IS CLEARED
            //TODO: GET SYMBOL FLAG WD & ISOLATE SEGMENT #
            //TODO: IF INPUT SEG # .NE. SYM SEG # THEN SET EXTERNAL REFERENCE BIT
            if (Globals.SW_LML & 0100000)  // ARE WE ON LIB. PREPROCESS PASS?
                Globals.FLGWD |= 020/*AD.LML*/;  // IND TO ADD TO LML LATER IF LIBRARY CAUSED A NEW UNDEF SYM
        }
    }
    //TODO
}

// LINK3\CSECNM
void process_pass1_gsd_item_csecnm(const gsd_item_t* item, uint16_t& itemtype, uint16_t& itemflags)
{
    assert(item != nullptr);

    string lkname = item->name;
    //uint16_t lkwd = (uint16_t)SY_SEC;
    //uint16_t lkmsk = (uint16_t)~SY_SEC;
    if (lkname.length() == 0)  // BLANK .CSECT = .PSECT ,LCL,REL,I,CON,RW
    {
    }
    else if (lkname == RAD50_ABS)  // Case 2: ASECT
    {
        //(SWIT1 & SW_J) ?
        // .ASECT = .PSECT . ABS.,GBL,ABS,I,OVR,RW (NON I-D SPACE)
        // .ASECT = .PSECT . ABS.,GBL,ABS,D,OVR,RW (I-D SPACE)
        itemflags |= 0100 + 4;  // CS$GBL+CS$ALO == GBL,OVR
        if (Globals.SWIT1 & SW_J)
            itemtype = 0200;  // CS$TYP == D
    }
    else  // Case 3: named section
    {
        itemflags |= 0100 + 4 + 040;  // CS$GBL+CS$ALO+CS$REL == GBL,OVR,REL
    }
    //TODO: Set flags according to case and process as PSECT
}

// The symbols for the offsets in the task header (TKB: HEADR, $DSW, the FSR pointer, the overlay and vector extensions)
// are TKB's own: the map lists them although nothing refers to them
bool is_task_header_symbol(const string& name)
{
    static const char* names[] = { "$DSW", ".FSRPT", "N.OVPT", "$OTSV", "$VEXT" };
    for (const char* n : names)
        if (name.compare(0, strlen(n), n) == 0 && name.find_first_not_of(' ', strlen(n)) == string::npos)
            return true;
    return false;
}

// EXTSCT=, FMTBUF=, MAXBUF= and the sections TKB extends itself (P4MAL "section modification table"): a CON section grows by the
// extension, an OVR one only if the extension is bigger than it. ACTFIL=n: $$FSR1 grows by (F.BFHD + 512) * n if the task defines F.BFHD,
// and $$DEVT by F.FDB * the number of units.
uint16_t section_extension(const SymbolTableEntry* entry, uint16_t size)
{
    if (!Globals.FlagRsx)
        return size;
    string name = *entry->name;
    while (!name.empty() && name.back() == ' ')
        name.pop_back();
    std::vector<std::pair<string, uint32_t>> list = TaskOpt.extscts;
    auto symbol_extension = [&](const char* symbol, uint32_t add, uint32_t times, const char* section)
    {
        int index;
        if (name == section && symbol_table_lookup(symbol, 0, (uint16_t)~SY_SEC, &index) && (SymbolTable[index].status & SY_UDF) == 0)
        {
            const SymbolTableEntry* s = SymbolTable + index;
            const uint32_t value = (s->flags() & 040) == 0 ? s->value : 2;
            list.push_back({ section, (value + add) * times });
        }
    };
    symbol_extension("F.BFHD", 512, (uint32_t)TaskOpt.actfil, "$$FSR1");
    symbol_extension("F.FDB", 0, (uint32_t)((TaskUnitsOption >= 0) ? TaskUnitsOption : 6), "$$DEVT");
    uint32_t result = size;
    int patch;
    if (name == "$$TSKP" && (entry->flagseg & SY_SEG) == 0 &&
        symbol_table_lookup("$TSKP ", 0, (uint16_t)~SY_SEC, &patch) &&
        (SymbolTable[patch].status & SY_UDF) == 0)
        result += 014;  // P4MAL GPLST: five task parameters and a zero word
    for (const auto& e : list)
        if (e.first == name)
            result = (entry->flags() & 0004/*CS$ALO: OVR*/) ? std::max<uint32_t>(result, e.second) : result + e.second;
    return (uint16_t)std::min<uint32_t>(result, 0177776);
}

// Process GSD item PROGRAM SECTION NAME, see LINK3\PSECNM
bool SynthSection = false;   // a section the task builder makes itself (overlay tables): no module contributes to it

void process_pass1_gsd_item_psecnm(const string &sectname, int itemflags, uint16_t sectsize)
{
    Globals.LRUNUM++; // COUNT SECTIONS IN A MODULE

    string lkname = sectname;
    uint16_t lkmsk = (uint16_t)~SY_SEC;
    uint16_t lkwd = (uint16_t)SY_SEC;
    if (itemflags & 1/*CS$SAV*/) // DOES PSECT HAVE SAVE ATTRIBUTE?
        itemflags |= 0100/*CS$GBL*/; // FORCE PSECT TO ROOT VIA GBL ATTRIBUTE
    // (RSX: a local section is qualified by the segment, a global one is common to the task; RT-11 LINK is the other way round)
    if (Globals.FlagRsx ? (itemflags & 0100/*CS$GBL*/) == 0 : (itemflags & 0100/*CS$GBL*/) != 0) // LOCAL OR GLOBAL SECTION ?
    {
        lkmsk = (uint16_t)~(SY_SEC + SY_SEG); // CARE ABOUT SECTION FLG & SEGMENT #
        lkwd |= Globals.SEGNUM; // LOCAL SECTION QUALIFIED BY SEGMENT #
    }

    int index;
    bool isnewentry = !symbol_table_looke(lkname, lkwd, lkmsk, &index);
    SymbolTableEntry* entry = SymbolTable + index;

    if (itemflags & 1/*CS$SAV*/) // DOES PSECT HAVE SAV ATTRIBUTE?
        entry->status |= SY_SAV; // INDICATE SAV ATTRIBUTE IN PSECT ENTRY
    itemflags &= ~(010/*CS$NU*/ | 2/*CS$LIB*/ | 1/*CS$SAV*/); // ALL UNSUPPORTED FLAG BITS
    Globals.CSECT = index;  // PTR TO SYM TBL ENTRY
    if (isnewentry)
    {
        entry->flagseg |= Globals.SEGNUM; // SET SEGMENT # INDEPEND. OF LCL OR GBL
        //TODO: CREATE FORWARD ENTRY # PTR TO NEW NODE
        entry->flagseg |= (itemflags << 8);
        entry->value = 0;  // LENGTH=0 INITIALLY FOR NEW SECTION
    }
    else // AT THIS POINT SYMBOL WAS ALREADY ENTERED INTO SYMBOL TBL; see LINK3\OLDPCT
    {
        uint16_t R2 = ((entry->flagseg >> 8) & 0377) // GET PSECT FLAG BITS IN R2
                & ~(010/*CS$NU*/ | 2/*CS$LIB*/ | 1/*CS$SAV*/); // GET RID OF UNUSED FLAG BITS
        if (Globals.SWIT1 & SW_J) // ARE WE PROCESSING I-D SPACE?
        {
            //TODO
            NOTIMPLEMENTED
        }
        if (R2 != itemflags) // ARE SECTION ATTRIBUTES THE SAME?
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_PSECT_MULTIPLE, TKB_DIAG, module_name(), lkname.c_str());
            else
                fatal_error("ERR10: Conflicting section attributes.\n");
        }
    }

    // CHKRT
    if ((entry->flags() & 0400/*CS$GBL*/) != 0 && entry->seg() != 0)
    {
        NOTIMPLEMENTED;
    }

    // PLOOP and CHKRT
    if (lkname == RAD50_ABS)
        ASECTentry = entry;
    else if (isnewentry && Globals.FlagRsx && ASECTentry != nullptr)
    {
        // TKB allocates PSECTs in RAD50 order of their names (the blank one first, the ASECT before all):
        // put the new section in front of the first section that sorts after it
        auto sectkey = [](const string& n) -> uint32_t {
            string t = (n + "      ").substr(0, 6);  // two RAD50 words, the first one most significant
            return ((uint32_t)rad50(t.c_str(), nullptr) << 16) | rad50(t.c_str() + 3, nullptr);
        };
        uint32_t newkey = sectkey(lkname);
        SymbolTableEntry* prev = ASECTentry;  // the last entry before the next section
        for (;;)
        {
            int nextindex = prev->nextindex();
            if (nextindex == 0)
                break;
            SymbolTableEntry* next = SymbolTable + nextindex;
            if ((next->flagseg & SY_SEC) && sectkey(*next->name) > newkey)
                break;
            prev = next;
        }
        entry->next = prev->nextindex();
        prev->next = index;
    }
    else if (isnewentry)
    {
        SymbolTableEntry* pSect = ASECTentry;
        while (pSect != nullptr)  // find section chain end
        {
//            int nextindex = (pSect->status & 07777);
            int nextindex = pSect->nextindex();
            if (nextindex == 0)  // end of chain
                break;
            pSect = SymbolTable + nextindex;
        }
        if (pSect != nullptr)
        {
            //int sectindex = pSect - SymbolTable;
//            pSect->status |= index;  // set link to the new segment
            pSect->next = index;
        }
    }

    //TODO: primitive version, depends on section flags
    //if ((itemflags & 0040/*CS$REL*/) == 0 || (Globals.SWITCH & SW_X) != 0)
    //    sectsize = 0;
    // TKB (PRCLM, PSTNME) rounds the length of instruction sections only; observed: in a task without /ID a read/write data
    // section is rounded too (testmd5), a read-only one is not (tnc2)
    if ((Globals.FlagRsx && !Globals.FlagID && (itemflags & 0020/*CS$ACC*/) == 0) || (itemflags & 0200/*CS$TYP*/) == 0 || (itemflags & 0004/*CS$ALO*/) != 0)  // INSTRUCTION SECTION? CON SECTION ?
        sectsize = (sectsize + 1) & ~1;  // ROUND SECTION SIZE TO WORD BOUNDARY
    if (!MapModules.empty() && !SynthSection)
    {
        bool overlaid = (itemflags & 0040/*CS$REL*/) == 0 || (itemflags & 4/*CS$ALO*/) != 0;
        MapContributions.push_back({ index, (int)MapModules.size() - 1, (uint16_t)(overlaid ? 0 : entry->value), sectsize });
    }
    if ((itemflags & 0040/*CS$REL*/) == 0)  // ASECT
    {
        if (sectsize > entry->value)  // Size is maximum from all ASECT sections
            entry->value = sectsize;
        Globals.BASE = 0;
    }
    else if (itemflags & 4/*CS$ALO*/)  // OVERLAYED SECTION?
    {
        Globals.BASE = 0;  // OVR PSECT, GBL SYM OFFSET IS FROM START OF SECTION
        if (sectsize > entry->value)  // Size is maximum from all such sections
            entry->value = sectsize;
    }
    else
    {
        Globals.BASE = entry->value;
        entry->value += sectsize;
    }
}
void process_pass1_gsd_item_psecnm(const gsd_item_t* item, int itemflags)
{
    assert(item != nullptr);

    string sectname = item->name;
    uint16_t sectsize = item->value;
    process_pass1_gsd_item_psecnm(sectname, itemflags, sectsize);
}

// PROCESS GSD TYPES, see LINK3\GSD
void process_pass1_gsd_item(gsd_item_t *item, const SaveStatusEntry* sscur)
{
    assert(item != nullptr);
    assert(sscur != nullptr);

    string itemnamerad50 = item->name;
    uint16_t itemflags = item->flags;
    uint16_t itemtype = item->type;
    uint16_t itemval = item->value;
    const bool overlayRuntime = Globals.FlagRsx && ovl_active() &&
                                Globals.SEGNUM == 0 && CurrentModuleName == "OVDAT " &&
                                !MapModules.empty() && MapModules.back().file.compare(0, 7, "SYSLIB.") == 0;

    trace_printf("      Item '%s' type %d - %s", itemnamerad50.c_str(), itemtype, (itemtype > 7) ? "UNKNOWN" : GSDItemTypeNames[itemtype]);
    switch (itemtype)
    {
    case GSD_MODNAME: // 0 - MODULE NAME FROM .TITLE, see LINK3\MODNME
        trace_printf(", base %06o\n", Globals.BASE);
        {
            // for the map: the module and the file it came from (a library module is LIBRARY(MODULE))
            string file = sscur->filename;
            size_t paren = file.find('(');
            if (paren != string::npos) file.resize(paren);
            size_t slash = file.find_last_of("/\\");
            if (slash != string::npos) file.erase(0, slash + 1);
            for (char& c : file) c = (char)toupper((unsigned char)c);
            {
                MapModule mm;
                mm.name = itemnamerad50;
                mm.seg = Globals.SEGNUM;
                CurrentModuleName = itemnamerad50;
                mm.file = file + ";1";
                mm.hidden = sscur->nomap && !Globals.FlagMA;
                mm.listsyms = sscur->mapsyms || file.compare(0, 6, "GBLDEF") == 0;   // (the symbols of the GBLDEF option are listed, the module is not)
                MapModules.push_back(mm);
            }
        }
        if (Globals.MODNAM->length() == 0) {
            *Globals.MODNAM = string(itemnamerad50);
        }
        break;
    case GSD_ISN: // 2 - ISD ENTRY (IGNORED), see LINK3\ISDNAM
//        printf(", ignored\n");
        trace_printf(" flags %03o addr %06ho\n", itemflags, itemval);
        if(Globals.MODNAM->length() != 0) {
            item->name = *Globals.MODNAM + ":" + item->name;
        } else {
            item->name = std::to_string(Globals.SEGNUM + 1) + ":" + item->name;
        }
        process_pass1_gsd_item_symnam(item);
        break;
    case GSD_XFER: // 3 - TRANSFER ADDRESS; see LINK3\TADDR
        trace_printf(" %06ho\n", itemval);
        process_pass1_gsd_item_taddr(item, sscur);
        break;
    case GSD_GLOBAL: // 4 - GLOBAL SYMBOL, see LINK3\SYMNAM
        trace_printf(" flags %03o addr %06ho\n", itemflags, itemval);
        // With the default /-FO, H49 binds OVDAT's fast-map hook to its
        // return instruction instead of loading FSTMAP (TKB help, /FO).
        if (overlayRuntime && itemnamerad50 == "$FSTIN" && (itemflags & 010) == 0)
        {
            if (Globals.FlagCR)
                MapXref[itemnamerad50].push_back({ (int)MapModules.size() - 1, false });
            break;
        }
        process_pass1_gsd_item_symnam(item, true, sscur->selective);
        break;
    case GSD_CSECT: // 1 - CSECT NAME, see LINK3\CSECNM
        trace_printf(" %06ho\n", item->value);
        process_pass1_gsd_item_csecnm(item, itemtype, itemflags);
        process_pass1_gsd_item_psecnm(item, itemflags);
        break;
    case GSD_PSECT: // 5 - PSECT NAME; see LINK3\PSECNM
        trace_printf(" flags %03o maxlen %06ho\n", itemflags, itemval);
        process_pass1_gsd_item_psecnm(item, itemflags);
        if (overlayRuntime && itemnamerad50 == "$$RTS ")
        {
            int index;
            if (!symbol_table_lookup("$FSTIN", 0, (uint16_t)~SY_SEC, &index) ||
                (SymbolTable[index].status & SY_UDF) != 0)
            {
                gsd_item_t returnHook = {};
                returnHook.name = "$FSTIN";
                returnHook.flags = 0150;
                process_pass1_gsd_item_symnam(&returnHook, false);
            }
        }
        break;
    case GSD_IDENT: // 6 - IDENT DEFINITION; see LINK3\PGMIDN
        trace_println();
        if (!MapModules.empty() && MapModules.back().ident.empty())
            MapModules.back().ident = itemnamerad50;
        if (Globals.IDENT->empty() && itemnamerad50.find_first_not_of(' ') != string::npos &&
            (!ovl_active() || Globals.SEGNUM == 0))
            *Globals.IDENT = itemnamerad50;
        break;
    case GSD_VSECT: // 7 - VIRTUAL SECTION; see LINK3\VSECNM
        {
            trace_printf(" size %06ho\n", itemval);
            uint16_t sectsize = itemval;
            // A VIRTUAL SECTION HAS BEEN FOUND WHICH IS PROCESSED SIMILAR TO
            //     .PSECT	. VIR.,RW,D,GBL,REL,CON
            // THE SIZE IS THE NUMBER OF 32 WORD AREAS REQUIRED.  THE SEGMENT # IS DEFINED AS THE ROOT (ZERO).
            // THERE WILL NEVER BE ANY GLOBALS UNDER THIS SECTION AND THE SECTION STARTS AT A BASE OF ZERO.
            itemflags = 0200/*CS$TYP*/ | 0100/*CS$GBL*/ | 040/*CS$REL*/;
            process_pass1_gsd_item_psecnm(RAD50_VSEC, itemflags, 0);
            // IF $VIRSZ ALREADY IN SYM TBL THEN JUST ADD SIZE OF CURRENT VSECT TO IT
            // ELSE ENTER NEW SYMBOL "$VIRSZ" WITH VALUE EQUAL TO CURRENT SIZE.
            string lkname = RAD50_VIRSZ;
            uint16_t lkmsk = (uint16_t)~SY_SEC;
            uint16_t lkwd = 0;
            int index;
            bool isnewentry = !symbol_table_looke(lkname, lkwd, lkmsk, &index);
            SymbolTableEntry* entry = SymbolTable + index;
            if (isnewentry)
            {
                entry->flagseg = 010/*SY$DEF*/ | (4/*GLOBAL SYMBOL*/ << 8);
                entry->value = sectsize;

                pass1_insert_entry_into_ordered_list(index, entry, true);
            }
            else
            {
                entry->value += Globals.BASE;
            }
        }
        break;
    default:
        trace_println();
        FATAL_FORMAT(sscur->filename, "ERR21: Bad GSD type %d found in %s.\n", itemtype, sscur->filename);
    }
}

void process_pass1_gsd_block(const SaveStatusEntry* sscur, const uint8_t* data)
{
    assert(sscur != nullptr);
    assert(data != nullptr);

    uint16_t blocksize = ((uint16_t*)data)[1]-6;
//    int itemcount = (blocksize - 6) / 8;
    //printf("    Processing GSD block, %d items\n", itemcount);

//    for (int i = 0; i < itemcount; i++)
    const uint8_t *itemb = data + 6;
    for(int i=0; i<blocksize; )
    {
        char name[MAX_SYM_LEN];
        gsd_item_t item;
        int item_size = read_gsd_item(itemb + i, &item);
        if (ovl_active() && Globals.FlagRsx && item.type == GSD_GLOBAL && (item.flags & 010) == 0)
        {
            const int input = sscur->namedLibraryInput != 0 ? sscur->namedLibraryInput :
                              (int)(sscur - SaveStatusArea) + 1;
            auto key = std::make_pair(item.name, (int)Globals.SEGNUM);
            auto result = OverlayReferenceInputs.emplace(key, input);
            if (!result.second)
                result.first->second = std::min(result.first->second, input);
        }

        const size_t contributions = MapContributions.size();
        GSDentry& transfer = Globals.FlagDA && CurrentModuleName.compare(0, 3, "ODT") == 0 ?
            Globals.ODTBLK : Globals.BEGBLK;
        const bool transferUnset = (transfer.value & 1) != 0;
        memcpy(Globals.TXTBLK, itemb + i, item_size);
        process_pass1_gsd_item(&item, sscur);
        if (ovl_active() && Globals.FlagRsx)
        {
            if (item.type == GSD_PSECT && MapContributions.size() > contributions)
                OverlayPsectRecords.emplace(itemb + i, contributions);
            if (item.type == GSD_GLOBAL && (item.flags & 050) == 050 && !MapContributions.empty() &&
                MapContributions.back().module == (int)MapModules.size() - 1)
            {
                int index;
                if (MapContributions.back().stindex == Globals.CSECT &&
                    symbol_table_lookup(item.name, Globals.SEGNUM, (uint16_t)~(SY_SEC | SY_SEG), &index))
                    OverlaySymbolContributions.emplace(index, MapContributions.size() - 1);
            }
            if (item.type == GSD_XFER && transferUnset && (transfer.value & 1) == 0)
            {
                for (size_t n = MapContributions.size(); n > 0; --n)
                {
                    const MapContribution& c = MapContributions[n - 1];
                    if (c.module != (int)MapModules.size() - 1)
                        break;
                    if (*SymbolTable[c.stindex].name == item.name)
                    {
                        OverlayTransferContributions.emplace(&transfer, n - 1);
                        break;
                    }
                }
            }
        }
        i += item_size;
    }

}

void process_pass1_file(SaveStatusEntry* sscur)
{
    assert(sscur != nullptr);
    assert(sscur->data != nullptr);

    if (stb_is_name(sscur->filename))
    {
        sscur->isstb = true;  // symbol definitions: taken by process_olb_libraries(), in command order with the libraries
        trace_printf("  Symbol file %s%s\n", sscur->filename, sscur->selective ? " (selective)" : "");
        return;
    }

    if (olb_detect(sscur->data, sscur->filesize))
    {
        sscur->isolb = true;  // native library: modules are pulled on demand by process_olb_libraries()
        trace_printf("  Library %s\n", sscur->filename);
        return;
    }

    trace_printf("  Processing %s\n", sscur->filename);
    Globals.SEGNUM = (uint16_t)sscur->segnum;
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
            FATAL_FORMAT(sscur->filename, "Illegal record type at %06ho in %s\n", offset, sscur->filename);
        else if (blocktype == OBJ_GSD)  // 1 - START GSD RECORD, see LINK3\GSD
        {
            trace_printf("    Block type 1 - GSD at %06ho size %06ho\n", (uint16_t)offset, blocksize);
            process_pass1_gsd_block(sscur, data);
        }
        else if (blocktype == OBJ_ENDMOD)  // 6 - MODULE END, see LINK3\MODND
        {
            //printf("    Block type 6 - ENDMOD at %06ho size %06ho\n", (uint16_t)offset, blocksize);
            if (Globals.HGHLIM < Globals.LRUNUM)
                Globals.HGHLIM = Globals.LRUNUM;
            Globals.LRUNUM = 0;
            //TODO
        }
        else if (blocktype == OBJ_LIBHDR)  // 7 - See LINK3\LIBRA
        {
            uint16_t libver = ((uint16_t*)data)[3];
            if (libver < L_HVER)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_LIB_FORMAT, TKB_FATAL, sscur->filename);   // E$R79
                fatal_error("ERR23: Old library format (%03ho) in %s\n", libver, sscur->filename);
            }
            sscur->islibrary = true;
            Globals.PAS1_5 |= 1;  // ALSO SAY LIBRARY FILE PROCESSING REQUIRED
            break;  // Skipping library files on Pass 1
        }

        data += blocksize; offset += blocksize;
        data += 1; offset += 1;  // Skip checksum
    }
}

// PASS1: GSD PROCESSING, see LINK3\PASS1
void process_pass1()
{
    RootReferencedSymbols.clear();
    OverlayDefinitions.clear();
    OverlayReferences.clear();
    OverlayReferenceInputs.clear();
    OverlayPsectRecords.clear();
    OverlaySymbolContributions.clear();
    OverlayTransferContributions.clear();
    OverlaySectionBases.clear();
    // PROCESS FORMATTED BINARY RECORDS, see LINK3\PA1
    int inputs = SaveStatusCount;   // the modules a library gives are processed when they are taken
    bool object_seen = false;
    for (int i = 0; i < inputs; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;

        if (Globals.FlagRsx && !TaskOpt.cmprt.empty() && !object_seen && olb_detect(sscur->data, sscur->filesize))
        {
            // CMPRT=: the completion routine comes from a library named before any object, and stands before the library
            if (olb_take_early(sscur, TaskOpt.cmprt))
            {
                inputs++;
                i++;
                sscur = SaveStatusArea + i;
            }
        }
        OvlInputOrder = i;
        process_pass1_file(sscur);
        if (!sscur->nomap && !sscur->isolb && !sscur->isstb)
            object_seen = true;
    }
    if (ovl_active() && Globals.IDENT->empty())
    {
        // PCTRL starts with the root. Our object scan can encounter a child
        // first, but its IDENT only wins if earlier segments have none.
        const MapModule* first = nullptr;
        for (const MapModule& module : MapModules)
            if (module.ident.find_first_not_of(' ') != string::npos && (first == nullptr || module.seg < first->seg))
                first = &module;
        if (first != nullptr)
            *Globals.IDENT = first->ident;
    }
}


// END PASS ONE PROCESSING; see LINK4\ENDP1
void process_pass1_endp1()
{
    std::map<int, std::vector<string>> missing;
    for (const auto& reference : OverlayReferences)
    {
        const int definition = overlay_definition(reference.first.first, reference.first.second);
        if (definition < 0)
            tkb_error(TKBE_SYMBOL_AMBIGUOUS, TKB_DIAG, reference.second.c_str(), reference.first.first.c_str());
        else if (definition == 0 && OverlayDefinitions.count(reference.first.first) != 0)
            missing[reference.first.second].push_back(reference.first.first);
    }
    for (const auto& segment : missing)
    {
        tkb_error(TKBE_UNDEFINED, TKB_DIAG, (int)segment.second.size(), OvlSegments[(size_t)segment.first].name.c_str());
        for (const string& symbol : segment.second)
            printf("   '%s'\n", symbol.c_str());
    }

    {
        // NOW LOOKUP IN SYMBOL TABLE FOR THE VIRTUAL SECTION, IF IT IS THERE
        // ZERO IT'S VALUE WORD(INDICATES SIZE OF SECTION) SO DOES NOT
        // CONTRIBUTE TO SIZE OF PROGRAM DURING MAP PASS
        uint16_t lkwd = (uint16_t)SY_SEC;  // SECTION NAME LOOKUP
        uint16_t lkmsk = (uint16_t)~SY_SEC;  // CARE ABOUT SECTION FLG
        int index;
        if (symbol_table_lookup(RAD50_VSEC, lkwd, lkmsk, &index))
        {
            SymbolTableEntry* entry = SymbolTable + index;
            entry->value = 0;
        }
    }

    if (ASECTentry == nullptr)  //HACK: add default ABS section if we still don't have one
    {
        // Enter ABS section into the symbol table
        uint16_t lkwd = (uint16_t)SY_SEC;
        uint16_t lkmsk = (uint16_t)~SY_SEC;
        int index;
        symbol_table_dlooke(RAD50_ABS, lkwd, lkmsk, &index);
        ASECTentry = SymbolTable + index;
        ASECTentry->flagseg |= (0100/*CS$GBL*/ | 04/*CS$ALO*/) << 8;
    }
}


