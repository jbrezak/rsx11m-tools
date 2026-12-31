#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

SymbolTableEntry* process_pass2_rld_lookup(const uint8_t* data, bool global)
{
    assert(data != nullptr);

    char name[MAX_SYM_LEN];
    rad50name((char *)data, name);

//    string lkname = *((uint32_t*)data);
    string lkname((const char *)name);
    uint16_t lkwd = global ? 0 : (SY_SEC | Globals.SEGNUM);
    uint16_t lkmsk = global ? ~SY_SEC : ~(SY_SEC | SY_SEG);

    int index;
    bool found = symbol_table_lookup(lkname, lkwd, lkmsk, &index);
    if (global && ovl_active() && Globals.FlagRsx)
    {
        const int scoped = overlay_definition(lkname, Globals.SEGNUM);
        if (scoped > 0)
        {
            index = scoped;
            found = true;
        }
        else if (OverlayDefinitions.count(lkname) != 0)
        {
            // The diagnostic was emitted after pass 1. Leave a zero
            // relocation value in the diagnostic image.
            static SymbolTableEntry unresolved = {};
            unresolved = SymbolTable[OverlayDefinitions.at(lkname).front()];
            unresolved.value = 0;
            return &unresolved;
        }
    }
    if (!found && !global)
    {
        lkwd = SY_SEC; // LOOKUP SECTION NAME IN ROOT
        found = symbol_table_lookup(lkname, lkwd, lkmsk, &index);
        if (!found && ovl_active())   // a global section of the task is in the segment of its first declaration
        {
            lkmsk = (uint16_t)~SY_SEC;
            found = symbol_table_lookup(lkname, lkwd, lkmsk, &index);
        }
    }
    if (!found) // MUST FIND IT THIS TIME
        fatal_error("ERR46: Invalid RLD symbol '%s'.\n", lkname.c_str());

    SymbolTableEntry* entry = SymbolTable + index;
    if (global && ovl_active() && Globals.FlagRsx)
    {
        // a symbol defined in an autoloadable segment below this one is reached through this segment's autoload vector
        string tn = lkname;
        while (!tn.empty() && tn.back() == ' ') tn.pop_back();
        const int vec = ovl_find_vector(tn, Globals.SEGNUM);
        if (vec >= 0)
        {
            static SymbolTableEntry vecentry;
            vecentry = *entry;
            vecentry.value = ovl_vector_address(Globals.SEGNUM, vec);
            return &vecentry;
        }
    }
    return entry;
}

// COMPLEX RELOCATION STRING PROCESSING (GLOBAL ARITHMETIC), see LINK7\RLDCPX
uint16_t process_pass2_rld_complex(const SaveStatusEntry* sscur, const uint8_t* &data, uint16_t &offset, uint16_t blocksize, uint16_t addr)
{
    assert(sscur != nullptr);
    assert(data != nullptr);

    bool cpxbreak = false;
    uint16_t cpxresult = 0;
    const int cpxstacksize = 25;  // P5ELM: 48 bytes, 24 items (index 0 is unused here)
    uint16_t cpxstack[cpxstacksize];  memset(cpxstack, 0, sizeof(cpxstack));
    uint16_t cpxstacktop = 0;
    char name[MAX_SYM_LEN];
    while (!cpxbreak && offset < blocksize)
    {
        uint8_t cpxcmd = *data;  data += 1;  offset += 1;
        SymbolTableEntry* cpxentry = nullptr;
        ModuleSectionEntry* mstentry = nullptr;
        uint8_t cpxsect;
        uint16_t cpxval;
        int l;
//        uint32_t cpxname;
        trace_printf("        Complex cmd %03ho %s", (uint16_t)cpxcmd, (cpxcmd > 021) ? "UNKNOWN" : CPXCommandNames[cpxcmd]);
        switch (cpxcmd)
        {
        case CPLX_NOP: // 000:  // NOP
            trace_println();
            break;
        // The operators work on the top two items, TOP = the last pushed, SECOND under it, as in P5ELM:
        // SUB is SECOND - TOP, DIV is SECOND / TOP. Too few items is an illegal format (ILFMT).
#define CPX_NEED(n) if (cpxstacktop < (n)) fatal_error("ERR35: Invalid complex relocation (stack underflow) in %s\n", sscur->filename)
        case CPLX_ADD: // 001:  // ADD -- ADD TOP 2 ITEMS
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = (uint16_t)(cpxstack[cpxstacktop] + cpxstack[cpxstacktop + 1]);
            break;
        case CPLX_SUB: // 002:  // SUBTRACT -- SECOND - TOP
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = (uint16_t)(cpxstack[cpxstacktop] - cpxstack[cpxstacktop + 1]);
            break;
        case CPLX_MUL: // 003:  // MULTIPLY (the low 16 bits are the same signed or not)
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = (uint16_t)(cpxstack[cpxstacktop] * cpxstack[cpxstacktop + 1]);
            break;
        case CPLX_DIV: // 004:  // DIVIDE, see LINK7\CPXDIV: signed, truncating toward zero; by zero a warning and 0 (E$R72)
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            if (cpxstack[cpxstacktop + 1] == 0)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_DIVIDE_BY_ZERO, TKB_DIAG, module_name());
                else
                    printf("WARNING: complex relocation divide by zero in %s\n", sscur->filename);
                cpxstack[cpxstacktop] = 0;
            }
            else
                cpxstack[cpxstacktop] = (uint16_t)((int32_t)(int16_t)cpxstack[cpxstacktop] / (int32_t)(int16_t)cpxstack[cpxstacktop + 1]);
            break;
        case CPLX_AND: // 005:  // AND
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = cpxstack[cpxstacktop] & cpxstack[cpxstacktop + 1];
            break;
        case CPLX_OR: // 006:  // OR
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = cpxstack[cpxstacktop] | cpxstack[cpxstacktop + 1];
            break;
        case CPLX_XOR: // 007:  // XOR
            trace_println();
            CPX_NEED(2);
            cpxstacktop--;
            cpxstack[cpxstacktop] = cpxstack[cpxstacktop] ^ cpxstack[cpxstacktop + 1];
            break;
        case CPLX_NEG: // 010:  // NEGATE TOP ITEM
            trace_println();
            CPX_NEED(1);
            cpxstack[cpxstacktop] = (uint16_t)(0 - cpxstack[cpxstacktop]);
            break;
        case CPLX_COM: // 011:  // COMPLEMENT -- COMPLEMENT TOP ITEM
            trace_println();
            CPX_NEED(1);
            cpxstack[cpxstacktop] = (uint16_t)~cpxstack[cpxstacktop];
            break;
        case CPLX_STORE: // 012:  // STORE NOT DISPLACED: exactly one item must be left
            CPX_NEED(1);
            if (cpxstacktop != 1)
                fatal_error("ERR35: Invalid complex relocation (stack not empty at store) in %s\n", sscur->filename);
            cpxresult = cpxstack[cpxstacktop];
            trace_printf(" %06ho\n", cpxresult);
            cpxbreak = true;
            break;
        case CPLX_STORE_DISP: // 013:  // STORE DISPLACED: relative to the word after the one stored (PC-relative operand)
            CPX_NEED(1);
            if (cpxstacktop != 1)
                fatal_error("ERR35: Invalid complex relocation (stack not empty at store) in %s\n", sscur->filename);
            cpxresult = cpxstack[cpxstacktop] - (uint16_t)(addr + 2);
            trace_printf(" %06ho\n", cpxresult);
            cpxbreak = true;
            break;
        case 014:  // ILLEGAL FORMAT
        case 015:  // ILLEGAL FORMAT
            trace_println();
            fatal_error("ERR35: Invalid complex relocation in %s\n", sscur->filename);
            break;
        case CPLX_GLOBAL: // 016:  // PUSH GLOBAL SYMBOL VALUE
//            cpxname = MAKEDWORD(((uint16_t*)data)[0], ((uint16_t*)data)[1]);
//            printf(" '%s'\n", unrad50(cpxname));
            l = rad50name((char *)data, name);
            trace_printf(" '%s'\n", name);
            cpxentry = process_pass2_rld_lookup(data, true);
            data += l;  offset += l;
//            data += 4;  offset += 4;
            cpxstacktop++;
            if (cpxstacktop >= cpxstacksize)
                fatal_error("ERR35: Complex relocation stack overflow in %s\n", sscur->filename);
            cpxstack[cpxstacktop] = cpxentry->value;
            break;
        case CPLX_REL: // 017:  // PUSH RELOCATABLE VALUE, see LINK7\CPXPRL
            // GET SECTION NUMBER
            cpxsect = *data;  data += 1;  offset += 1;
            cpxval = *((uint16_t*)data);  data += 2;  offset += 2;  // GET OFFSET WITHIN SECTION
            trace_printf(" %03ho %06ho\n", (uint16_t)cpxsect, cpxval);
            // SEE IF SECTION NO. OK
            if (cpxsect >= ModuleSectionCount)
                fatal_error("ERR35: Invalid complex relocation section number in %s\n", sscur->filename);
            mstentry = ModuleSectionTable + (size_t)cpxsect;
            cpxentry = SymbolTable + mstentry->stindex;
            cpxstacktop++;
            if (cpxstacktop >= cpxstacksize)
                fatal_error("ERR35: Complex relocation stack overflow in %s\n", sscur->filename);
            cpxstack[cpxstacktop] = cpxval + cpxentry->value;
            break;
        case CPLX_LIBCONST: // 021:  // PUSH LIBRARY CONSTANT
            trace_println();
            cpxstacktop++;
            if (cpxstacktop >= cpxstacksize)
                fatal_error("ERR35: Complex relocation stack overflow in %s\n", sscur->filename);
            cpxstack[cpxstacktop] = sscur->libraryBias;
            break;
        case CPLX_CONST: // 020:  // PUSH CONSTANT
            cpxval = *((uint16_t*)data);  data += 2;  offset += 2;
            trace_printf(" %06ho\n", cpxval);
            cpxstacktop++;
            if (cpxstacktop >= cpxstacksize)
                fatal_error("ERR35: Complex relocation stack overflow in %s\n", sscur->filename);
            cpxstack[cpxstacktop] = cpxval;
            break;
        default:
            trace_println();
            fatal_error("ERR36: Unknown complex relocation command %03ho in %s\n", (uint16_t)cpxcmd, sscur->filename);
        }
    }
    return cpxresult;
}

void process_pass2_rld(const SaveStatusEntry* sscur, const uint8_t* data)
{
    assert(sscur != nullptr);
    assert(data != nullptr);

    uint16_t blocksize = ((uint16_t*)data)[1];
    uint16_t offset = 6;  data += 6;
    uint16_t baseaddr = *((uint16_t*)Globals.TXTBLK);
    char name[MAX_SYM_LEN];
    int l;

    // LOCATION COUNTER DEFINITION/MODIFICATION move the address the displacement bytes of the
    // following entries are counted from (CRADR in the TKB source P5ELM). The target is then
    // somewhere in the image, or in the pending text block when that covers it.
    bool locset = false;
    uint16_t locaddr = 0;

    while (offset < blocksize)
    {
        uint8_t command = *data;  data++;  offset++;  // CMD BYTE OF RLD
        uint8_t disbyte = *data;  data++;  offset++;  // DISPLACEMENT BYTE
        uint8_t* dest = Globals.TXTBLK + (disbyte - 2);
        uint16_t addr = baseaddr + (disbyte - 2) - 2;
        if (locset)
        {
            addr = (uint16_t)(locaddr + disbyte - 4);
            if (Globals.TXTLEN > 0 && TextImageSegment == CurrentImageSegment &&
                (!Globals.FlagID || Globals.TXTSPACE == Globals.CURSPACE) && addr >= baseaddr &&
                (uint32_t)addr + 2 <= (uint32_t)baseaddr + Globals.TXTLEN)
                dest = Globals.TXTBLK + 2 + (addr - baseaddr);
            else if ((uint32_t)addr + 2 <= 65536 && OutputBuffer != nullptr)
            {
                // (an absolute target in an ID task is patched in the I image only)
                const bool dsp = Globals.FlagID && Globals.CURSPACE == 1;
                const int rseg = CurrentImageSegment;
                dest = ovl_buffer(rseg, dsp ? 1 : 0) + addr;
                if (rseg == 0)
                    memset((dsp ? OutputWrittenD : OutputWritten) + addr, 1, 2);
            }
            else if (Globals.FlagRsx)
            {
                tkb_error(TKBE_LOAD_RANGE, TKB_DIAG, module_name());   // the value is lost
                static uint8_t scratch[8];
                dest = scratch;
            }
            else
                fatal_error("ERR36: RLD address %06ho outside the image in %s\n", addr, sscur->filename);
        }

        trace_printf("      %06ho RLD type %03ho %s",
               addr, (uint16_t)(command & 0177), ((command & 0177) > 020) ? "UNKNOWN" : RLDCommandNames[command & 0177]);
        uint16_t constdata;
        const bool locentry = (command & 0177) == RLD_LOCDEF || (command & 0177) == RLD_LOCMOD;   // these do not use dest
        const uint16_t wordbefore = locentry ? 0 : *(uint16_t*)dest;  // for a byte RLD, only the low byte is replaced
        if ((command & RLD_BYTE) != 0 && (command & 0177) != RLD_LOCDEF && (command & 0177) != RLD_LOCMOD && (command & 0177) != RLD_LIMITS)
            *(uint16_t*)dest = wordbefore & 0x00ff;  // the neighbouring byte is not part of the value
        switch (command & 0177)
        {
        case RLD_INT: //001:  // INTERNAL REL, see LINK7\RLDIR
            // DIRECT POINTER TO AN ADDRESS WITHIN A MODULE. THE CURRENT SECTION BASE ADDRESS IS ADDED
            // TO A SPECIFIED CONSTANT ANT THE RESULT STORED IN THE IMAGE FILE AT THE CALCULATED ADDRESS
            // (I.E., DISPLACEMENT BYTE ADDED TO VALUE CALCULATED FROM THE LOAD ADDRESS OF THE PREVIOUS TEXT BLOCK).
            //curlocation = Globals.BASE;  // ADD SECTION BASE
            constdata = *((uint16_t*)data);
            trace_printf(" %06ho\n", constdata);
            *((uint16_t*)dest) = constdata + Globals.BASE;
            data += 2;  offset += 2;
            break;
        case RLD_GLOBAL: //002:  // GLOBAL
        case RLD_PSECT: // 012:  // PSECT
            // RELOCATES A DIRECT POINTER TO A GLOBAL SYMBOL. THE VALUE OF THE GLOBAL SYMBOL IS OBTAINED & STORED.
            l = rad50name((char *)data, name);
//            printf(" '%s'\n", unrad50(*((uint32_t*)data)));
            trace_printf(" '%s'\n", name);
            {
                SymbolTableEntry* entry = process_pass2_rld_lookup(data, (command & 010) == 0);
                trace_printf("        Entry '%s' value = %06ho %04X dest = %06ho\n", entry->unrad50name(), entry->value, entry->value, *((uint16_t*)dest));
                if ((command & 0177) == 012)
                    *((uint16_t*)dest) = entry->value;
                else if ((command & 0177) == 002)
                    *((uint16_t*)dest) += entry->value;
            }
//            data += 4;  offset += 4;
            data += l;  offset += l;
            break;
        case RLD_INT_DISP: // 003:  // INTERNAL DISPLACED REL, see LINK7\RLDIDR
            // RELATIVE REFERENCE TO AN ABSOLUTE ADDRESS FROM WITHIN A RELOCATABLE SECTION.
            // THE ADDRESS + 2 THAT THE RELOCATED VALUE IS TO BE WRITTEN INTO IS SUBTRACTED FROM THE SPECIFIED CONSTANT & RESULTS STORED.
            constdata = *((uint16_t*)data);
            trace_printf(" %06ho\n", constdata);
            *((uint16_t*)dest) = constdata - (addr + 2);
            data += 2;  offset += 2;
            break;
        case RLD_GLOBAL_DISP: // 004:  // GLOBAL DISPLACED, see LINK7\RLDGDR
        case RLD_PSECT_DISP:  // 014:  // PSECT DISPLACED
            l = rad50name((char *)data, name);
//            printf(" '%s'\n", unrad50(*((uint32_t*)data)));
            trace_printf(" '%s'\n", name);
            {
                SymbolTableEntry* entry = process_pass2_rld_lookup(data, (command & 010) == 0);
                //printf("        Entry '%s' value = %06ho %04X dest = %06ho\n", entry->unrad50name(), entry->value, entry->value, *((uint16_t*)dest));
                *((uint16_t*)dest) = entry->value - addr - 2;
            }
//            data += 4;  offset += 4;
            data += l;  offset += l;
            break;
        case RLD_GLOBAL_OFFSET: // 005:  // GLOBAL ADDITIVE REL
        case RLD_PSECT_OFFSET:  // 015:  // PSECT ADDITIVE
            // RELOCATED A DIRECT POINTER TO A GLOBAL SYMBOL WITH AN ADDITIVE CONSTANT
            // THE SYMBOL VALUE IS ADDED TO THE SPECIFIED CONSTANT & STORED.
            //curlocation = 0;  // ADD 0 AS CONSTANT
            l = rad50name((char *)data, name);
//            constdata = ((uint16_t*)data)[2];
            constdata = *(uint16_t *)(data + l);
//            printf(" '%s' %06ho\n", unrad50(*((uint32_t*)data)), constdata);
            trace_printf(" '%s' %06ho\n", name, constdata);
            {
                SymbolTableEntry* entry = process_pass2_rld_lookup(data, (command & 010) == 0);
                *((uint16_t*)dest) = entry->value + constdata;
            }
//            data += 6;  offset += 6;
            data += l + 2;  offset += l + 2;
            break;
        case RLD_GLOBAL_OFFSET_DISP: // 006:  // GLOBAL ADDITIVE DISPLACED
        case RLD_PSECT_OFFSET_DISP:  // 016:  // PSECT ADDITIVE DISPLACED
            // RELATIVE REFERENCE TO A GLOBAL SYMBOL WITH AN ADDITIVE CONSTANT.
            // THE GLOBAL VALUE AND THE CONSTANT ARE ADDED. THE ADDRESS + 2 THAT THE RELOCATED VALUE IS
            // TO BE WRITTEN INTO IS SUBTRACTED FROM THE RESULTANT ADDITIVE VALUE & STORED.
            l = rad50name((char *)data, name);
//            constdata = ((uint16_t*)data)[2];
            constdata = *(uint16_t *)(data + l);
//            printf(" '%s' %06ho\n", unrad50(*((uint32_t*)data)), constdata);
            trace_printf(" '%s' %06ho\n", name, constdata);
            {
                SymbolTableEntry* entry = process_pass2_rld_lookup(data, (command & 010) == 0);
                *((uint16_t*)dest) = entry->value + constdata - (addr + 2);
                //TODO: IS SYMBOL IN OVERLAY BY ISOLATING THE SEGMENT #
            }
//            data += 6;  offset += 6;
            data += l + 2;  offset += l + 2;
            break;
        case RLD_LOCDEF: // 007:  // LOCATION COUNTER DEFINITION, see LINK7\RLDLCD
            // DECLARES A CURRENT SECTION & LOCATION COUNTER VALUE
            l = rad50name((char *)data, name);
//            constdata = ((uint16_t*)data)[2];
            constdata = *(uint16_t *)(data + l);
//            printf(" '%s' %06ho\n", unrad50(*((uint32_t*)data)), constdata);
            trace_printf(" '%s' %06ho\n", name, constdata);
            {
                Globals.MBPTR = 0;  // 0 SAYS TO STORE TXT INFO
                SymbolTableEntry* entry = process_pass2_rld_lookup(data, false);
                if ((entry->flags() & 0040/*SY$REL*/) == 0)  // IS SYMBOL ABSOLUTE ?
                {
                    if (*entry->name != RAD50_ABS)  // ARE WE LOOKING AT THE ASECT?
                        Globals.MBPTR = 1;  // SAY NOT TO STORE TXT FOR ABS SECTION
                }
                Globals.BASE = entry->value;  // SET UP NEW SECTION BASE
                // ID task: the space the text goes to; absolute text is in both
                Globals.CURSPACE = (entry->flags() & 0040/*CS$REL*/) == 0 ? 2 : (entry->flags() & 0200/*CS$TYP*/) ? 1 : 0;
                CurrentImageSegment = ovl_active() ?
                    ((entry->flags() & PSECT_REL) != 0 ? entry->flagseg & SY_SEG : Globals.SEGNUM) : 0;
                locaddr = entry->value + constdata;  locset = true;  // CRADR for the entries that follow
                //TODO: ARE WE DOING I-D SPACE?
                //curlocation = constdata + Globals.BASE;  // BASE OF SECTION + OFFSET = CURRENT LOCATION COUNTER
            }
//            data += 6;  offset += 6;
            data += l + 2;  offset += l + 2;
            break;
        case RLD_LOCMOD: // 010:  // LOCATION COUNTER MODIFICATION, see LINK7\RLDLCM
            // THE CURRENT SECTION BASE IS ADDED TO THE SPECIFIED CONSTANT & RESULT IS STORED AS THE CURRENT LOCATION CTR.
            constdata = ((uint16_t*)data)[0];
            trace_printf(" %06ho\n", constdata);
            locaddr = Globals.BASE + constdata;  locset = true;  // BASE OF SECTION + OFFSET = CURRENT LOCATION COUNTER
            data += 2;  offset += 2;
            break;
        case RLD_LIMITS: // 011:  // SET PROGRAM LIMITS, see LINK7\RLDSPL
            trace_println();
            *((uint16_t*)dest) = Globals.BOTTOM;
            *((uint16_t*)dest + 1) = Globals.HGHLIM;
            break;
        case 020:  // RESIDENT LIBRARY ADDITIVE
            constdata = *((uint16_t*)data);
            trace_printf(" %06ho\n", constdata);
            *((uint16_t*)dest) = sscur->libraryBias + constdata;
            data += 2;  offset += 2;
            break;
        case RLD_COMPLEX: // 017:  // COMPLEX RELOCATION STRING PROCESSING (GLOBAL ARITHMETIC)
            trace_println();
            *((uint16_t*)dest) = process_pass2_rld_complex(sscur, data, offset, blocksize, addr);
            break;
        default:
            fatal_error("ERR36: Unknown RLD command: %d in %s\n", (int)command, sscur->filename);
        }

        // BYTE RLD (bit 0200), see IMGOUT in the TKB source P5ELM: store the low byte only, and warn
        // when the value is neither a byte nor a sign extended byte (E$R27, severity warning).
        const uint16_t rldtype = command & 0177;
        if ((command & RLD_BYTE) != 0 && rldtype != RLD_LOCDEF && rldtype != RLD_LOCMOD && rldtype != RLD_LIMITS)
        {
            uint16_t value = *(uint16_t*)dest;
            *(uint16_t*)dest = wordbefore;
            *dest = (uint8_t)value;
            if ((value & 0xff00) != 0 && (int16_t)value != (int16_t)(int8_t)value)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_TRUNCATION, TKB_DIAG, module_name());
                else
                    printf("WARNING: byte relocation value %06ho truncated at %06ho in %s\n", value, addr, sscur->filename);
            }
        }
    }
}


