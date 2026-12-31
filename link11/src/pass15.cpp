#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// SEARCH THE ENTRY POINT TABLE FOR A MATCH OF THE INDICATED SYMBOL. See LINK3\EPTSER
const uint16_t* process_pass15_eptsearch(const uint8_t* data, uint16_t eptsize, const string & symbol)
{
    assert(data != nullptr);

    for (uint16_t eptno = 0; eptno < eptsize; eptno++)
    {
        const uint16_t* itemw = (uint16_t*)(data + 8 * eptno);
        if (itemw[0] == 0)
            break;  // IF 0 AT END OF TBL
        if (itemw[2] == 0)
            continue;  // SKIP MODULE NAMES IN EPT, THEY ARE NOT VALID ENTRY POINTS
        string itemnamerad50 = unrad50(MAKEDWORD(itemw[0], itemw[1]));
        if (itemnamerad50 == symbol)  // MATCH
            return itemw;
    }
    return nullptr;
}

// PLACE THE ADDR OF A LIBR SYMBOL INTO THE LML. See LINK3\LMLBLD
void process_pass15_lmlbld(uint16_t blockno, uint16_t offset)
{
    if (LibraryModuleCount >= LibraryModuleListSize)
        fatal_error("ERR22: Library list overflow.\n");

    // SEARCH ALL PREVIOUS LML'S FOR A DUPLICATE
    for (int i = 0; i < LibraryModuleCount; i++)
    {
        const LibraryModuleEntry* lmlentry0 = LibraryModuleList + i;
        if (lmlentry0->libfileno == Globals.LIBNB &&
            lmlentry0->relblockno == (blockno & 077777) && lmlentry0->byteoffset == offset)
            return;  // MATCH, DON'T ADD LML TO LIST
    }

    LibraryModuleEntry* lmlentry = LibraryModuleList + LibraryModuleCount;
    lmlentry->libfileno = Globals.LIBNB;
    lmlentry->relblockno = blockno & 077777;
    lmlentry->byteoffset = offset;
    lmlentry->passno = 0;
    lmlentry->segmentno = 0;  // SET SEGMNT NUMBER TO ZERO=ROOT
    //TODO

    LibraryModuleCount++;
}

// ORDER LIBRARY MODULE LIST. See LINK3\ORLIB
void process_pass15_lmlorder()
{
    if (LibraryModuleCount < 2)
        return;  // NOTHING TO ORDER.  RETURN

    // Find where to start - first not processed
    int kbase = LibraryModuleCount;
    for (int k = 0; k < LibraryModuleCount; k++)
    {
        const LibraryModuleEntry* ek = LibraryModuleList + k;
        if (ek->passno == 0)
        {
            kbase = k;
            break;
        }
    }

    if (kbase == LibraryModuleCount)
        return;  // Nothing to order

    // Sort from kbase to the end of the array
    for (int k = kbase + 1; k < LibraryModuleCount; k++)
    {
        const LibraryModuleEntry* ek = LibraryModuleList + k;
        for (int j = kbase; j < k; j++)
        {
            LibraryModuleEntry* ej = LibraryModuleList + j;
            if (ek->libfileno < ej->libfileno ||
                (ek->libfileno == ej->libfileno && ek->offset() < ej->offset()))
            {
                LibraryModuleEntry etemp = *ek;
                memmove(ej + 1, ej, sizeof(LibraryModuleEntry) * (k - j));
                *ej = etemp;
            }
        }
    }
}

// READ MODULES FROM THE LIBRARY. See LINK3\LIBPRO
void process_pass15_libpro(const SaveStatusEntry* sscur)
{
    assert(sscur != nullptr);
    assert(sscur->data != nullptr);

    Globals.DUPMOD = 0;  // ASSUME THIS IS NOT A DUP MOD

    //printf("      process_pass15_libpro() for library #%d %s\n", (int)Globals.LIBNB, sscur->filename);
    size_t offset = 0;
    for (int i = 0; i < LibraryModuleCount; i++)
    {
        LibraryModuleEntry* lmlentry = LibraryModuleList + i;
        if (lmlentry->libfileno != Globals.LIBNB)
            continue;  // not this library file
        if (lmlentry->offset() == offset)
            continue;  // same offset
        if (lmlentry->passno > 0)
            continue;  // already passed

        offset = lmlentry->offset();
        trace_printf("      Module #%d offset %06o\n", i, (unsigned int)offset);
        while (offset < sscur->filesize)
        {
            uint8_t* data = sscur->data + offset;
            //uint16_t* dataw = (uint16_t*)(data);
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
                break;
            }

            data += blocksize; offset += blocksize;
            data += 1; offset += 1;  // Skip checksum
        }
        lmlentry->passno++;  // Mark as passed
    }
}

void process_pass15_library(const SaveStatusEntry* sscur)
{
    size_t offset = 0;
    while (offset < sscur->filesize - 1)
    {
        uint8_t* data = sscur->data + offset;
        uint16_t* dataw = (uint16_t*)(data);
        if (*dataw != 1)
        {
            // Possibly that is filler at the end of the block
            size_t offsetnext = (offset + 511) & ~511;
            size_t shift = offsetnext - offset;
            data += shift; offset += shift;
            if (offset >= sscur->filesize)
                break;  // End of file
            dataw = (uint16_t*)(data);
            if (*dataw != 1)
                FATAL_FORMAT(sscur->filename, "Unexpected word %06ho at %06ho in %s\n", *dataw, offset, sscur->filename);
        }

        uint16_t blocksize = ((uint16_t*)data)[1];
        uint16_t blocktype = ((uint16_t*)data)[2];

        if (blocktype == 0 || blocktype > 8)
            FATAL_FORMAT(sscur->filename, "Illegal record type %03ho at %06ho in %s\n", blocktype, offset, sscur->filename);
        if (blocktype == OBJ_LIBHDR )  // 7 See LINK3\LIBRA, WE ARE ON PASS 1.5 , SO PROCESS LIBRARIES
        {
            trace_printf("    Block type 7 - TITLIB at %06ho size %06ho\n", (uint16_t)offset, blocksize);
            uint16_t eptsize = *(uint16_t*)(data + L_HEAB);
            trace_printf("      EPT size %06ho bytes, %d. records\n", eptsize, (int)(eptsize / 8));

            //Globals.SVLML = Globals.STLML; // SAVE START OF ALL LML'S FOR THIS LIB
            Globals.FLGWD |= LB_OBJ; // IND LIB FILE TO LINKER
            //TODO: R4 -> 1ST WD OF BUFR & C=0
            if (Globals.SWITCH & SW_I) // ANY /I MODULES?
                Globals.FLGWD |= FG_IP; // SET FLAG INDICATING /I PASS FIRST
            if (Globals.SW_LML) // IS SW.LML SET?
                Globals.SW_LML |= 0100000; // MAKE SURE BIT IS SET, /I TURNS IT OFF
            //Globals.ESZRBA = *(uint16_t*)(data + L_HEAB); // SIZE OF EPT IN BYTES
            Globals.SEGBAS = 0; // SEGBAS->TEMP FOR /X LIB FLAG
            //Globals.ESZRBA = Globals.ESZRBA >> 1; // NOW WORDS
            if (*(uint16_t*)(data + L_HX)) // IS /X SWITCH SET IN LIB. HEADER?
            {
                Globals.SW_LML &= ~0100000; // NO PREPROCESSING ON /X LIBRARIES
                Globals.SEGBAS++; // /X LIBRARY ->SEGBAS=1
                //TODO: WILL  /X EPT FIT IN BUFFER?
            }
            data += L_HEPT; offset += L_HEPT;  // Move to 1ST EPT ENTRY

            // Resolve undefined symbols using EPT
            if (is_any_undefined())  // IF NO UNDEFS, THEN END LIBRARY
            {
                int index = Globals.UNDLST;
                while (index > 0)
                {
                    SymbolTableEntry* entry = SymbolTable + index;

                    if ((entry->status & SY_WK) != 0)  // IS THIS A WEAK SYMBOL? SKIP WEAK SYMBOL
                    {
                        index = entry->nextindex();
                        continue;
                    }

                    if ((entry->status & SY_DUP) != 0)  // IS SYMBOL A DUP SYMBOL?
                    {
                        //TODO: IS SEG NUM FIELD ZERO?
                        index = entry->nextindex();
                        continue;
                    }

                    const uint16_t* itemw = process_pass15_eptsearch(data, eptsize, *entry->name);
                    if (itemw == nullptr)  // CONTINUE THRU UNDEF LIST
                    {
                        index = entry->nextindex();
                        continue;
                    }
                    // THE UNDEFINED SYMBOL HAS BEEN FOUND IN THE CURRENT ENTRY POINT TABLE.
                    uint16_t eptblock = itemw[2];
                    uint16_t eptoffset = itemw[3] & 0777;
                    trace_printf("        Found EPT for '%s' block %06ho offset %06ho\n", entry->unrad50name(), eptblock, eptoffset);
                    // CALL LMLBLD - PLACE MOD ADR IN LML
                    process_pass15_lmlbld(eptblock, eptoffset);
                    //TODO: IS THIS A /I SYMBOL

                    const uint16_t* itemwmod = itemw;
                    for (;;)  // GO SEARCH FOR MODULE NAME
                    {
                        itemwmod -= 4;  // BACK ONE EPT
                        if (itemwmod <= (uint16_t*)data)
                            break;
                        if (itemwmod[2] & 0x8000)  // MODULE NAME?
                            break;
                    }

                    const uint16_t* itemw1 = itemwmod;
                    itemw1 += 4;  // GO TO NEXT SYMBOL
                    //TODO

                    index = entry->nextindex();  // CONTINUE THRU UNDEF LIST
                }
            }

            data += eptsize; offset += eptsize;
            continue;
        }
        else if (blocktype == OBJ_LIBEND)  // 8 // LINK3\ENDLIB
        {
            trace_printf("    Block type 10 - ENDLIB at %06ho size %06ho\n", (uint16_t)offset, blocksize);

            process_pass15_lmlorder();  // ORDER THIS LIBRARY LML
            //print_lml_table();//DEBUG

            Globals.SW_LML &= ~0100000;  // RESET FOR FINAL OBJ. PROCESSING
            Globals.FLGWD &= ~AD_LML;  // CLEAR NEW UNDF FLAG

            // READ MODULES FROM THE LIBRARY
            process_pass15_libpro(sscur);
        }

        data += blocksize; offset += blocksize;
        data += 1; offset += 1;  // Skip checksum
    }
}


void process_olb_libraries()
{
    int nfiles = SaveStatusCount;  // the library files themselves, before any module entries
    std::vector<Olb> libs(nfiles);
    std::vector<std::vector<uint32_t>> pulled(nfiles);
    bool any = false;
    for (int i = 0; i < nfiles; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;
        if (sscur->isstb)
        {
            any = true;
            continue;
        }
        if (!sscur->isolb)
            continue;
        std::string err;
        if (!olb_open(libs[i], sscur->data, sscur->filesize, err))
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_LIB_FORMAT, TKB_FATAL, sscur->filename);   // E$R79
            fatal_error("ERR23: Bad library %s: %s\n", sscur->filename, err.c_str());
        }
        any = true;
    }
    if (!any)
        return;

    trace_printf("  Native libraries\n");
    // The supervisor-mode libraries are taken together, the RESSUP ones before the SUPLIB ones (native vector order: sshitest), and
    // again after each library, for what the modules it pulled in refer to
    std::vector<int> sup;
    for (int pass = 0; pass < 2; pass++)
        for (int i = 0; i < nfiles; i++)
            if (SaveStatusArea[i].isstb && SaveStatusArea[i].suplib > 0 && SupLibs[SaveStatusArea[i].suplib - 1].system == (pass == 1))
                sup.push_back(i);
    stb_detect_resident(sup);
    bool suptaken = false;
    olb_before_symbol = [&]()
    {
        if (suptaken)
            while (stb_take_supervisors(sup))
                ;
    };
    std::vector<int> searchOrder;
    for (int i = 0; i < nfiles; i++)
        searchOrder.push_back(i);
    if (ovl_active())
        std::stable_sort(searchOrder.begin(), searchOrder.end(), [](int a, int b)
        {
            if (SaveStatusArea[a].nomap != SaveStatusArea[b].nomap)
                return !SaveStatusArea[a].nomap;
            return SaveStatusArea[a].segnum < SaveStatusArea[b].segnum;
        });
    // Search a segment's named libraries in command order. The implicit
    // library pass follows all the named inputs, including /LB: modules.
    for (int i : searchOrder)
    {
        OvlInputOrder = i;
        if (SaveStatusArea[i].isolb)
        {
            SaveStatusEntry* library = SaveStatusArea + i;
            if (ovl_active() && library->nomap)
            {
                // P3LBS's default-library pass searches each overlay in
                // context and may load the same module on disjoint paths.
                for (size_t segment = 0; segment < OvlSegments.size(); segment++)
                {
                    std::vector<uint32_t> local;
                    olb_search_library(libs[i], library, local, (int)segment);
                }
            }
            else
            {
                olb_search_library(libs[i], library, pulled[i], ovl_active() ? library->segnum : -1);
            }
        }
        else if (SaveStatusArea[i].isstb)
        {
            if (SaveStatusArea[i].suplib == 0)
                stb_take_symbols(SaveStatusArea + i);
            else if (!suptaken)
            {
                suptaken = true;
                stb_take_supervisors(sup);
            }
        }
        if (suptaken)
            while (stb_take_supervisors(sup))
                ;
    }
    olb_before_symbol = nullptr;
    if (OvlNamedDescriptors && !TaskOpt.explicitIdent)
        for (const MapModule& module : MapModules)
            if (module.seg == 0 && olb_trim(module.name) == OvlSegments.front().name &&
                module.ident.find_first_not_of(' ') != string::npos)
            {
                *Globals.IDENT = module.ident;
                break;
            }
    if (ovl_tables_active())
        for (int i : sup)
        {
            const SaveStatusEntry& input = SaveStatusArea[i];
            const SupLib& library = SupLibs[input.suplib - 1];
            if (!library.supervisor)
                stb_import_resident(input, library, TaskLibraries[input.suplib - 1]);
        }
    if (!PendingSupervisorVectors.empty())
    {
        std::vector<std::vector<StbVec>> segments(OvlSegments.size());
        for (const PendingSupervisorVector& vector : PendingSupervisorVectors)
            if (!stb_is_defined(vector.symbol.name))
            {
                std::vector<int> where = ovl_reference_segments(vector.symbol.name);
                if (where.empty())
                    where.push_back(0);
                for (int segment : where)
                    segments[(size_t)segment].push_back({ &vector.library, &vector.symbol, vector.base, true });
            }
        for (size_t segment = 0; segment < segments.size(); segment++)
        {
            auto& vectors = segments[segment];
            if (vectors.empty())
                continue;
            std::stable_sort(vectors.begin(), vectors.end(), [segment](const StbVec& a, const StbVec& b)
            {
                if (OvlNamedDescriptors)
                {
                    // BASIC's named RMS startup module precedes the task
                    // objects in the ODL even though the library is read later.
                    auto input = [segment](const string& name)
                    {
                        const auto item = OverlayReferenceInputs.find({ (name + "      ").substr(0, 6), (int)segment });
                        return item == OverlayReferenceInputs.end() ? SaveStatusCapacity : item->second;
                    };
                    const int ai = input(a.sym->name), bi = input(b.sym->name);
                    if (ai != bi)
                        return ai < bi;
                }
                return ovl_reference_order(a.sym->name, (int)segment) < ovl_reference_order(b.sym->name, (int)segment);
            });
            stb_emit_supervisors(vectors, {}, SaveStatusArea[sup[0]].filename,
                                 vectors.front().stb->module.c_str(), (int)segment);
        }
        PendingSupervisorVectors.clear();
    }
}

// PASS 1.5 SCANS ONLY LIBRARIES
void process_pass15()
{
    Globals.LIBNB = 0;  // RESET LIBRARY FILE #

    for (int i = 0; i < SaveStatusCount; i++)
    {
        SaveStatusEntry* sscur = SaveStatusArea + i;
        assert(sscur->data != nullptr);

        // Skipping non-library files on Pass 1.5
        if (!sscur->islibrary)  // SKIP ALL NON-LIBRARY FILES ON LIBRARY PASS
            continue;

        Globals.LIBNB++;  // BUMP LIBRARY FILE # FOR LML

        for (int j = 1; ; j++)
        {
            Globals.FLGWD &= ~AD_LML;  // CLEAR NEW UNDF FLAG

            trace_printf("  Processing %s (%d), %06o\n", sscur->filename, j, Globals.BASE);
            process_pass15_library(sscur);

            if ((Globals.FLGWD & AD_LML) == 0)  // NEW UNDEF'S ADDED WHILE PROCESSING LIBR ?
                break;
        }
    }

    // Process weak symbols, see LINK3\PASS1\30$
    if (is_any_undefined())  // ARE THERE ANY UNDEFINED GLOBALS LEFT? IF NO then NO WEAK SYMBOLS LEFT
    {
        int index = Globals.UNDLST;
        while (index > 0)
        {
            SymbolTableEntry* entry = SymbolTable + index;
            uint16_t nextindex = entry->nextindex();
            if ((entry->status & SY_WK) != 0)  // GET A WEAK SYMBOL FROM THE UNDEFINED SYMBOL TABLE LIST
            {
                // WE HAVE A WEAK SYMBOL. NOW DEFINE IT WITH ABS VALUE OF 0
                Globals.CSECT = 0;  // ALL WEAK SYMBOLS GO IN . ABS. PSECT
                Globals.BASE = 0;  // CLEAR BASE SINCE WE ARE IN .ABS PSECT
                symbol_table_remove_undefined(index);  // REMOVE ENTRY FROM UNDEFINED LIST
                entry->status &= ~(SY_UDF | SY_WK | 07777);  // CLR SY.UDF+SY.WK+^CSY.ENB
                entry->flagseg = 4 * 0400 | 010/*SY$DEF*/;  // PUT ENTRY TYPE AND FLAG BYTES IN ENTRY
                //TODO: IF INPUT SEG # .NE. SYM SEG # THEN SET EXTERNAL REFERENCE BIT
                //TODO: CLEAR SEGMENT # BITS & SET SEGMENT # WHERE DEFINED
                entry->value = 0;  // VALUE WORD IS 0

                pass1_insert_entry_into_ordered_list(index, entry, true);
                //print_symbol_table();//DEBUG
            }
            index = nextindex;  // GO DO NEXT SYMBOL
        }
    }
}


