#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// Map output: see LINK5\MAPHDR
// The program sections for the overlay tables (oracle P3PRE, DSALO): the autoload vectors of every segment, and in the root the
// region, segment and window descriptors. The sizes follow from the vectors and the number of segments.
static void ovl_make_sections()
{
    if (!ovl_tables_active() || !Globals.FlagRsx)
        return;
    SynthSection = true;
    ovl_number_vectors();
    const uint16_t keepseg = Globals.SEGNUM;
    const int nseg = (int)OvlSegments.size();
    const int sgdsize = ovl_descriptor_bytes(Globals.FlagID);
    const bool supervisorVectors = std::any_of(SupLibs.begin(), SupLibs.end(), [](const SupLib& lib) { return lib.vectors; });
    for (int seg = 0; seg < nseg; seg++)
    {
        Globals.SEGNUM = (uint16_t)seg;
        const uint16_t nv = (uint16_t)ovl_vector_count(seg);
        if (Globals.FlagID)
        {
            process_pass1_gsd_item_psecnm("$$ALVI", 0060, (uint16_t)(8 * nv));   // RO,I,LCL,REL,CON
            process_pass1_gsd_item_psecnm("$$ALVD", 0260, (uint16_t)(4 * nv));   // RO,D,LCL,REL,CON
        }
        else
            process_pass1_gsd_item_psecnm("$$ALVC", 0060, (uint16_t)(8 * nv));   // RO,I,LCL,REL,CON as the native TKB, with or without an overlay tree (native wrmd)
        if (supervisorVectors)
            process_pass1_gsd_item_psecnm("$$SLVC", 0060, 0);
        if (seg == 0)
        {
            process_pass1_gsd_item_psecnm("$$RGDS", 0240, 0);
            process_pass1_gsd_item_psecnm("$$SGD0", 0244, 0);
            process_pass1_gsd_item_psecnm("$$SGD1", 0240, ovl_active() ? (uint16_t)(nseg * sgdsize) : (uint16_t)0);   // no overlay tree: the library's descriptors only
            process_pass1_gsd_item_psecnm("$$SGD2", 0244, 0);
            process_pass1_gsd_item_psecnm("$$WNDS", 0240, 0);
        }
    }
    Globals.SEGNUM = keepseg;
    SynthSection = false;
    if (getenv("LINK11_DEBUG_OVL"))
        for (const OvlVector& v : OvlVectors)
            fprintf(stderr, "vector %s seg %d def %d index %d\n", v.name.c_str(), v.seg, v.defseg, v.index);
}

static void place_overlay_global_sections()
{
    if (!ovl_active() || !Globals.FlagRsx)
        return;
    std::map<int, std::vector<size_t>> sections;
    for (size_t i = 0; i < MapContributions.size(); i++)
    {
        const MapContribution& contribution = MapContributions[i];
        const int flags = SymbolTable[contribution.stindex].flags();
        if ((flags & (PSECT_GBL | PSECT_REL)) == (PSECT_GBL | PSECT_REL))
            sections[contribution.stindex].push_back(i);
    }
    std::vector<int> deltas(MapContributions.size());
    for (auto& section : sections)
    {
        auto& contributions = section.second;
        const auto segment = [](size_t i) { return MapModules[MapContributions[i].module].seg; };
        int owner = segment(contributions.front());
        bool shared = false;
        for (size_t i : contributions)
        {
            shared |= segment(i) != segment(contributions.front());
            while (owner > 0 && !ovl_on_path_up(segment(i), owner))
                owner = std::max(0, OvlSegments[(size_t)owner].parent);
        }
        if (!shared || std::none_of(contributions.begin(), contributions.end(), [&](size_t i) { return segment(i) == owner; }))
            continue;
        SymbolTableEntry& entry = SymbolTable[section.first];
        entry.flagseg = (entry.flagseg & ~SY_SEG) | owner;
        OverlaySectionBases.emplace(section.first, 0);
        if ((entry.flags() & 004) != 0)  // OVR contributions all start at zero
            continue;
        // The owner and its ancestors' contributions precede those of disk
        // overlays. Within a segment, retain the module order.
        std::stable_sort(contributions.begin(), contributions.end(), [&](size_t a, size_t b)
        {
            return segment(a) < segment(b);
        });
        unsigned offset = 0;
        for (size_t i : contributions)
        {
            MapContribution& contribution = MapContributions[i];
            deltas[i] = (int)offset - contribution.offset;
            contribution.offset = (uint16_t)offset;
            offset += contribution.size;
        }
    }
    for (const auto& symbol : OverlaySymbolContributions)
        SymbolTable[symbol.first].value += deltas[symbol.second];
    for (const auto& transfer : OverlayTransferContributions)
        transfer.first->value += deltas[transfer.second];
}

void process_pass_map_output()
{
    place_overlay_global_sections();
    ovl_make_sections();
    if (Globals.FlagMAP)
    {
        // Prepare MAP file name
        char mapfilename[sizeof(savfilename)] = { 0 };
        memcpy(mapfilename, savfilename, sizeof(mapfilename));
        char* pext = strrchr(mapfilename, '.');
        if (pext == nullptr)
        {
            pext = mapfilename + strlen(mapfilename);
            *pext = '.';
        }
        pext++; *pext++ = 'M'; *pext++ = 'A'; *pext++ = 'P';
        *pext = 0;

        // Open MAP file
        assert(mapfileobj == nullptr);
        mapfileobj = fopen(out_name(mapfilename).c_str(), "wt");
        if (mapfileobj == nullptr)
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_OPEN_FAILURE, TKB_FATAL, mapfilename);   // E$R11
            fatal_error("ERR5: Failed to open file %s, error %d: %s.\n", mapfilename, errno, strerror(errno));
        }
    }

    //Globals.LINLFT = LINPPG;

    if (Globals.FlagRsx && (Globals.SWITCH & SW_B) == 0)   // no -b: the task image starts after its header
        Globals.BOTTOM = Globals.DBOTTM = tsk_first_free();

    const bool rt11map = Globals.FlagMAP && !Globals.FlagRsx;  // the RSX target gets the task builder map, see tkbmap.cpp
    MapSections.clear();  MapSymbols.clear();
    if (rt11map) // OUTPUT THE HEADERS
    {
        process_pass_map_output_headers();
    }

    // RESOLV  SECTION STARTS & GLOBAL SYMBOL VALUES; see LINK5\RESOLV
    uint16_t baseaddr = 0; // ASECT BASE ADDRESS IS 0
    SymbolTableEntry* entry = ASECTentry;
    // (MACRO-11 gives the ASECT of the driver objects, which have no absolute text, the length 177776: not an extent)
    // (the length of the absolute section is not an extent of the task: the first section follows the header and stack, sshdwork)
    uint16_t sectsize = (entry != nullptr && entry->value > 0 && !Globals.FlagRsx) ?
            ((entry->value > Globals.DBOTTM) ? entry->value : Globals.DBOTTM) : Globals.DBOTTM;
    int tabcount = 0;
    uint8_t curflags = 0;
    // ID task (--id): instruction and data sections are allocated in two address spaces. The ASECT and the
    // bottom address are common; the D space starts with the stack (as TKB does).
    uint16_t nextbase[2] = { 0, 0 };
    int curspace = 0;
    bool firstsection = true;
    bool curvirt = false;      // the section is a virtual one (VSECT=): its base is given, it takes no room in the task image
    uint16_t secbase = 0;      // the address of the current section
    // /MU: the read-only sections are allocated apart, at the top APRs of each space (TKB.txt 3.2): the region is as big as the
    // sections, rounded up to disk blocks, and starts at the APR boundary below that
    const bool mu = Globals.FlagRsx && TaskOpt.mu;
    uint32_t rosum[2] = { 0, 0 };
    uint16_t nextro[2] = { 0, 0 };
    uint16_t robase[2] = { 0, 0 };
    uint32_t rosize[2] = { 0, 0 };
    auto rospace = [&](const SymbolTableEntry* e) { return (Globals.FlagID && (e->flags() & 0200)) ? 1 : 0; };
    auto isro = [](const SymbolTableEntry* e)
    {
        return (e->flags() & (PSECT_REL | PSECT_RO)) == (PSECT_REL | PSECT_RO);
    };
    if (mu)
    {
        // P2POP reserves the task's own-mode libraries before SGALO
        // chooses the highest free run of APRs for each read-only region.
        unsigned reserved = 0;
        for (size_t i = 0; i < TaskLibraries.size(); i++)
            if (!SupLibs[i].supervisor)
            {
                const TaskLibrary& library = TaskLibraries[i];
                const unsigned first = library.sa >> 13;
                const unsigned count = ((uint16_t)(library.mxv - library.sa) >> 13) + 1;
                reserved |= ((1u << count) - 1) << first;
            }
        for (const SymbolTableEntry* e = entry; e != nullptr; e = (e->nextindex() == 0) ? nullptr : SymbolTable + e->nextindex())
            if ((e->flagseg & SY_SEC) && isro(e) && (!ovl_active() || (e->flagseg & SY_SEG) == 0))
                rosum[rospace(e)] += (section_extension(e, e->value) + 1) & ~1u;
        for (int sp = 0; sp < 2; sp++)
        {
            // H49.00 smt6 records the D-region length in 64-byte units before disk padding.
            const uint32_t alignment = ovl_active() && sp == 1 ? 64 : 512;
            rosize[sp] = (rosum[sp] + alignment - 1) & ~(alignment - 1);
            const int napr = (int)((rosize[sp] + 017777) / 020000);
            int first = 8 - napr;
            while (first >= 0 && (reserved & (((1u << napr) - 1) << first)) != 0)
                first--;
            if (first < 0)
                tkb_error(TKBE_NO_APRS_RO, TKB_FATAL);
            robase[sp] = (uint16_t)(first * 020000);
            nextro[sp] = robase[sp];
        }
    }
    // The entries in the order they are allocated: with overlays the sections (and the symbols after each) of one segment together,
    // the segments in the order the task builder walks the tree (oracle PCTRL, SGALO)
    std::vector<SymbolTableEntry*> seq;
    std::vector<int> seqseg;
    {
        struct AllocationEntry { SymbolTableEntry* entry; int segment; bool childReadOnly; };
        std::vector<AllocationEntry> chain;
        int groupseg = 0;
        bool childReadOnly = false;
        for (SymbolTableEntry* e = entry; e != nullptr; e = (e->nextindex() == 0) ? nullptr : SymbolTable + e->nextindex())
        {
            if (e->flagseg & SY_SEC)
            {
                groupseg = (e == ASECTentry || !ovl_active()) ? 0 : (int)(e->flagseg & SY_SEG);
                childReadOnly = mu && groupseg > 0 && isro(e);
            }
            chain.push_back({ e, groupseg, childReadOnly });
        }
        // SGALO allocates a disk overlay's writable sections before its read-only sections.
        std::stable_sort(chain.begin(), chain.end(), [](const AllocationEntry& a, const AllocationEntry& b)
        {
            return a.segment != b.segment ? a.segment < b.segment : a.childReadOnly < b.childReadOnly;
        });
        for (const AllocationEntry& allocation : chain)
        {
            seq.push_back(allocation.entry);
            seqseg.push_back(allocation.segment);
        }
    }
    size_t si = 0;
    struct RootState { uint16_t base = 0, sect = 0, next[2] = { 0, 0 }; int space = 0; bool virt = false; } rootstate;
    int allocseg = 0;
    auto segment_base = [&](int segment, int space)
    {
        const int parent = OvlSegments[(size_t)segment].parent;
        if (parent < 0)
        {
            // A null co-tree follows the highest mapped address of the
            // preceding tree (native SMBCLI's DUMCOT).
            uint16_t top = 0;
            for (int i = 0; i < segment; i++)
                top = std::max(top, OvlSegments[(size_t)i].top[space]);
            return (uint16_t)((top + 3) & ~3u);
        }
        // H49.00 includes the shared I region in the virtual limit before a child of the root.
        const uint32_t shared = parent == 0 && space == 0 ? rosize[0] : 0;
        return (uint16_t)((OvlSegments[(size_t)parent].top[space] + shared + 3) & ~3u);
    };
    // the allocation of a segment ends: its top addresses (the first free ones) are where the segments below it start
    auto close_segment = [&](int sg)
    {
        if (!ovl_active())
            return;
        OvlSegment& os = OvlSegments[(size_t)sg];
        if (Globals.FlagID)
        {
            const uint16_t end = baseaddr + (curvirt ? 0 : ((sectsize + 1) & ~1));
            if (!curvirt)
                nextbase[curspace] = end;
            os.top[0] = nextbase[0];
            os.top[1] = nextbase[1];
        }
        else
            os.top[0] = os.top[1] = baseaddr + (curvirt ? 0 : ((sectsize + 1) & ~1));
        if (sg == 0)
        {
            rootstate.base = baseaddr; rootstate.sect = sectsize; rootstate.space = curspace; rootstate.virt = curvirt;
            rootstate.next[0] = nextbase[0]; rootstate.next[1] = nextbase[1];
        }
    };
    while (entry != nullptr)
    {
        if (entry->flagseg & SY_SEC)  // SECTION
        {
            if (tabcount > 0)
            {
                if (rt11map)
                    fprintf(mapfileobj, "\n");
                trace_println();
                tabcount = 0;
            }

            entry->value = baseaddr;
            curvirt = false;
            if (Globals.FlagRsx && !TaskOpt.vsects.empty())
            {
                string secname = *entry->name;
                while (!secname.empty() && secname.back() == ' ') secname.pop_back();
                for (const TaskOptions::VSect& vs : TaskOpt.vsects)
                    if (vs.name == secname)
                    {
                        entry->value = vs.base;     // the program section is at the base of its window, as long as the window
                        if (sectsize < vs.window)
                            sectsize = vs.window;
                        curvirt = true;
                    }
            }
            if (mu && allocseg == 0 && isro(entry))
            {
                const int sp = rospace(entry);
                entry->value = nextro[sp];
                nextro[sp] += (sectsize + 1) & ~1;
                curvirt = true;          // (no room in the read/write image)
            }
            if (Globals.FlagRsx && entry != ASECTentry && (entry->flags() & 0040/*CS$REL*/) == 0)
            {
                // a named absolute program section ($$OVRS of OVRES, $$VMDF of VMDAT) is at 0 and takes no room
                entry->value = 0;
                sectsize = 0;
                curvirt = true;
            }
            secbase = entry->value;
            auto shared = OverlaySectionBases.find((int)(entry - SymbolTable));
            if (shared != OverlaySectionBases.end())
                shared->second = secbase;

            // IS THIS BLANK SECTION 0-LENGTH?
            bool skipsect = ((*entry->name != "" /*>= 03100*/) == 0 && sectsize == 0) && !Globals.FlagRsx;
            curflags = entry->flags();
            if (Globals.FlagRsx)
                MapSections.push_back({ *entry->name, entry->flags(), secbase, sectsize, (int)(entry - SymbolTable),
                                        seqseg[si], shared != OverlaySectionBases.end() });
            if (!skipsect)
            {
                process_pass_map_output_sectionline(entry, secbase, sectsize);

                if ((entry->flags() & 0040) == 0)  // For ABS section only
                    process_pass_map_fbseg(entry);  // PUT NEW SEGMENT INTO STB FILE
            }
        }
        else  // OUTPUT SYMBOL NAME & VALUE, see LINK5\OUTSYM
        {
            //if ((entry->flags() & 0040/*CS$REL*/) != 0)  // IF ABS SYMBOL THEN DON'T ADD BASE
            //TODO
            entry->value += secbase;   // (the address of the section: baseaddr, or the base of a virtual section)
            if (Globals.FlagRsx)
                TaskSymbols[olb_trim(*entry->name)] = { entry->value, Globals.FlagID && (curflags & 0200/*CS$TYP*/) != 0 };
            int symseg = seqseg[si];
            if (ovl_active() && (curflags & 0040/*CS$REL*/) == 0)   // an absolute symbol belongs to the segment of the module that defines it
            {
                string tn = *entry->name;
                while (!tn.empty() && tn.back() == ' ') tn.pop_back();
                const int ds = ovl_defining_segment(tn);
                symseg = ds >= 0 ? ds : 0;
            }
            const bool absoluteHook = ovl_active() && *entry->name == "$FSTIN" &&
                                      !MapSections.empty() && MapSections.back().name == "$$RTS ";
            const bool mapRelocatable = (curflags & 0040/*CS$REL*/) != 0 && !absoluteHook;
            const int symbolIndex = (int)(entry - SymbolTable);
            const bool systemConstant = MapSystemAbsolute.count(symbolIndex) != 0 && !is_task_header_symbol(*entry->name);
            const bool supervisorVector = ovl_active() && !MapSections.empty() && MapSections.back().name == "$$SLVC";
            const bool hidden = MapHidden.count(symbolIndex) != 0;
            const bool leafSystemReference = ovl_active() && systemConstant && !Globals.FlagMA &&
                                             RootReferencedSymbols.count(symbolIndex) == 0;
            const bool referenced = MapReferenced.count(symbolIndex) != 0;
            const auto xref = MapXref.find(*entry->name);
            const bool scopedReference = ovl_active() && xref != MapXref.end() &&
                std::any_of(xref->second.begin(), xref->second.end(), [symseg](const MapRef& ref)
                {
                    const MapModule& module = MapModules[ref.module];
                    return !ref.def && !module.hidden && module.seg == symseg;
                });
            if (Globals.FlagRsx && (!hidden || supervisorVector || (ovl_active() && (referenced || scopedReference))) &&
                (!systemConstant || referenced || scopedReference))
                MapSymbols.push_back({ *entry->name, entry->value, mapRelocatable, 0, symseg,
                                       hidden || leafSystemReference, supervisorVector });
            // the symbol file has the symbols of the task and the system library symbols it refers to (the modules are not hidden from it)
            if (Globals.FlagRsx && Globals.FlagSTB && (MapSystemAbsolute.count((int)(entry - SymbolTable)) == 0 || MapReferenced.count((int)(entry - SymbolTable)) != 0))
                StbSymbols.push_back({ *entry->name, entry->value, mapRelocatable, (int)MapSections.size(), 0, false, false,
                                       MapSystemAbsolute.count((int)(entry - SymbolTable)) != 0 });

            if (tabcount == 0)
            {
                if (rt11map)
                    fprintf(mapfileobj, "\t\t\t");
                trace_printf("                        ");
            }
            if (rt11map)
                fprintf(mapfileobj, "%s\t%06ho\t", entry->unrad50name(), entry->value);
            trace_printf("  %s  %06ho", entry->unrad50name(), entry->value);
            tabcount++;
            if (tabcount >= Globals.NUMCOL)
            {
                if (rt11map)
                    fprintf(mapfileobj, "\n");
                trace_println();
                tabcount = 0;
            }

            process_pass_map_fbgsd(entry);  // GENERATE AN STB ENTRY
        }
        // The next entry in allocation order
        if (++si >= seq.size())
        {
            close_segment(seqseg.empty() ? 0 : seqseg[si - 1]);
            entry = nullptr;
            if (tabcount > 0)
            {
                if (rt11map)
                    fprintf(mapfileobj, "\n");
                trace_println();
            }
            break;
        }
        entry = seq[si];

        if (seqseg[si] != seqseg[si - 1])
        {
            // the first entry of another segment: it starts above its parent (the top of the parent, to a 4 byte boundary)
            close_segment(seqseg[si - 1]);
            const int sg = seqseg[si];
            for (int skipped = allocseg + 1; skipped < sg; skipped++)   // segments without a section of their own
            {
                OvlSegment& empty = OvlSegments[(size_t)skipped];
                for (int sp = 0; sp < 2; sp++)
                    empty.top[sp] = empty.base[sp] = segment_base(skipped, sp);
            }
            allocseg = sg;
            OvlSegment& os = OvlSegments[(size_t)sg];
            for (int sp = 0; sp < 2; sp++)
                os.base[sp] = segment_base(sg, sp);
            nextbase[0] = os.base[0];
            nextbase[1] = os.base[1];
            curspace = Globals.FlagID && (entry->flags() & 0200/*CS$TYP*/) ? 1 : 0;
            baseaddr = nextbase[curspace];
            curvirt = false;
            firstsection = false;
            sectsize = section_extension(entry, entry->value);
        }
        else if (entry->flagseg & SY_SEC)
        {
            //TODO: Check NEW SECTION?
            //TODO: Calculate new baseaddr and sectsize, see LINK5\RES1
            if (Globals.FlagID)
            {
                uint16_t end = baseaddr + (curvirt ? 0 : ((sectsize + 1) & ~1));
                if (firstsection && !curvirt)
                {
                    nextbase[0] = nextbase[1] = end;
                    nextbase[1] += tsk_stack_bytes();  // the stack, 512. words (TKB default)
                    firstsection = false;
                }
                else if (!curvirt)
                    nextbase[curspace] = end;
                curspace = (entry->flags() & 0200/*CS$TYP*/) ? 1 : 0;
                baseaddr = nextbase[curspace];
            }
            else if (!curvirt)
            {
                baseaddr += (sectsize + 1) & ~1;
                if (firstsection && Globals.FlagRsx)
                    baseaddr += tsk_stack_bytes();  // the stack, 512. words (TKB default), above the bottom address
            }
            if (!curvirt)
                firstsection = false;
            sectsize = section_extension(entry, entry->value);
        }
    }
    //TODO: see LINK5\POSTN\10$
    if (ovl_active())
    {
        // the totals are those of the root segment
        baseaddr = rootstate.base; sectsize = rootstate.sect; curspace = rootstate.space; curvirt = rootstate.virt;
        nextbase[0] = rootstate.next[0]; nextbase[1] = rootstate.next[1];
    }
    if (curvirt)
        sectsize = 0;   // (the last section is a virtual one: no room in the image)
    uint16_t totalsize = baseaddr + sectsize;
    if (Globals.FlagID)
    {
        nextbase[curspace] = baseaddr + ((sectsize + 1) & ~1);
        totalsize = nextbase[0];  // the I space; the D space is DHGHLM
        Globals.DHGHLM = nextbase[1];
        OutputBlockCountD = (nextbase[1] + 511) / 512;
    }
    uint16_t blockcount = (totalsize + 511) / 512;
    trace_printf("  Total size %06ho = %u. bytes, %u. blocks\n", totalsize, totalsize, blockcount);
    OutputBlockCount = blockcount;  //HACK for now

    // Print undefined globals, see LINK5\DOUDFS
    process_pass_map_output_print_undefined_globals();

    // OUTPUT TRANSFER ADR & CHECK ITS VALIDITY, see LINK5\DOTADR
    const uint16_t lkmsk = (uint16_t)~(SY_SEC | SY_SEG);
    if ((Globals.SWITCH & SW_T) == 0 && !(Globals.FlagRsx && (TaskOpt.nohdr || tkb_diagnostic_count() > 0) && Globals.BEGBLK.value == 1))
    {
        // An object transfer address is relative to its root segment symbol.
        const uint16_t lkwd = Globals.BEGBLK.code == 4 ? 0 : SY_SEC;
        int index;
        if (!symbol_table_lookup(Globals.BEGBLK.symbol, lkwd, lkmsk, &index))
            fatal_error("ERR31: Transfer address undefined or in overlay.\n");
        Globals.BEGBLK.value += SymbolTable[index].value;
    }
    uint16_t taddr = Globals.BEGBLK.value;
    //TODO: Calculate high limit
    uint16_t highlim = totalsize - 2;
    Globals.HGHLIM = totalsize;
    if (Globals.FlagRsx)   // P5ELM LIMIT: the first free byte above the highest overlay, in D space for /ID
    {
        const int space = Globals.FlagID ? 1 : 0;
        uint16_t high = Globals.FlagID ? nextbase[1] : totalsize;
        if (ovl_active())
            for (const OvlSegment& segment : OvlSegments)
                high = std::max(high, segment.top[space]);
        Globals.HGHLIM = (uint16_t)((high + 3) & ~3u);
    }

    char bufhlim[20];
    sprintf(bufhlim, "%06ho = %d.", highlim, highlim / 2);
    if (rt11map)
        fprintf(mapfileobj, "\nTransfer address = %06ho, High limit = %-16s words\n", taddr, bufhlim);
    trace_printf("  Transfer address = %06ho, High limit = %-16s words\n", taddr, bufhlim);

    if (Globals.FlagRsx)
    {
        TaskMapInfo& info = TaskInfo;
        info = {};
        info.stacklow = Globals.DBOTTM;
        info.stackhigh = (uint16_t)(Globals.DBOTTM + tsk_stack_bytes() - 1);
        info.prgxfr = taddr;
        if (Globals.FlagDA && (Globals.ODTBLK.value & 1) == 0)  // the ODT module's transfer address, resolved like the program's
        {
            int odtindex;
            const uint16_t lkwd = (Globals.ODTBLK.code == 4) ? 0 : SY_SEC;
            if (symbol_table_lookup(Globals.ODTBLK.symbol, lkwd, lkmsk, &odtindex))
                info.odtxfr = (uint16_t)(Globals.ODTBLK.value + SymbolTable[odtindex].value);
        }
        info.high[0] = totalsize;
        info.high[1] = Globals.FlagID ? nextbase[1] : 0;
        for (int sp = 0; sp < 2; sp++)
        {
            info.robase[sp] = robase[sp];
            info.rosize[sp] = rosize[sp];
        }
        const uint16_t tbase = tsk_base();
        const int isize = info.high[0] - tbase;   // (the PAR size of a driver is only in the label)
        info.blocks[0] = (isize + 511) / 512;
        info.blocks[1] = (info.high[1] != 0) ? (info.high[1] - tbase + 511) / 512 : 0;
        if (Globals.FlagMAP)
            tkbmap_write(mapfileobj, info);
    }
}


