#define _CRT_SECURE_NO_WARNINGS

#include "process_internal.h"

// Write one absolute loader block: 001 000, byte count, load address, data, checksum.
// Byte count covers the 6-byte header plus data; the checksum byte makes the sum of all bytes zero.
static void process_pass2_write_lda_block(uint16_t addr, const uint8_t* data, uint16_t len)
{
    uint16_t count = len + 6;
    uint8_t header[6] =
    {
        1, 0,
        (uint8_t)(count & 0377), (uint8_t)(count >> 8),
        (uint8_t)(addr & 0377), (uint8_t)(addr >> 8)
    };
    uint8_t checksum = 0;
    for (int i = 0; i < 6; i++)
        checksum -= header[i];
    for (int i = 0; i < len; i++)
        checksum -= data[i];

    if (fwrite(header, 1, 6, outfileobj) != 6 ||
        (len > 0 && fwrite(data, 1, len, outfileobj) != len) ||
        fwrite(&checksum, 1, 1, outfileobj) != 1)
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
            fatal_error("ERR6: Failed to write output file.\n");
        }
}

// Write LDA file: one block per run of bytes filled by TXT records (gaps are not loaded,
// so they don't overwrite memory), then an empty block holding the transfer address.
// An odd transfer address (no start given on .END) makes the absolute loader halt.
static void process_pass2_write_lda()
{
    const int maxblock = 0400;  // max data bytes per block
    int addr = 0;
    while (addr < (int)OutputBufferSize)
    {
        if (!OutputWritten[addr])
        {
            addr++;
            continue;
        }
        int len = 0;
        while (addr + len < (int)OutputBufferSize && OutputWritten[addr + len] && len < maxblock)
            len++;
        process_pass2_write_lda_block((uint16_t)addr, OutputBuffer + addr, (uint16_t)len);
        addr += len;
    }
    process_pass2_write_lda_block(Globals.BEGBLK.value, nullptr, 0);
}

void process_pass2_done()
{
    uint16_t highlim = (Globals.SWIT1 & SW_J) ? Globals.DHGHLM : Globals.HGHLIM;

    if (Globals.FlagLDA)
    {
        process_pass2_write_lda();

        // Done with the LDA file, closing
        fclose(outfileobj);  outfileobj = nullptr;

        return;
    }

    if(Globals.FlagBIN)
    {
        uint16_t len = Globals.MAXADDR - Globals.MINADDR;
        fwrite(&Globals.MINADDR, 1, 2, outfileobj);
        fwrite(&len, 1, 2, outfileobj);
        size_t byteswrit = fwrite(OutputBuffer + Globals.MINADDR, 1, len, outfileobj);
        if (byteswrit != len)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
                fatal_error("ERR6: Failed to write output file.\n");
            }

        // Done with the SAV file, closing
        fclose(outfileobj);  outfileobj = nullptr;

        return;
    }

    Globals.BITMAP[0] |= 128;  // We always use block 1

    // Copy the bitmap to block 0
    if ((Globals.FLGWD & 02000) == 0 && !Globals.FlagID && !Globals.FlagRsx)   // the RT-11 core bitmap at 0360: not in a task image
    {
        int bitstowrite = ((int)highlim + 511) / 512;
        int bytestowrite = (bitstowrite + 7) / 8;
        memcpy(OutputBuffer + SysCom_BITMAP, Globals.BITMAP, bytestowrite);
    }

    if (Globals.FlagRsx)   // ABSPAT=, GBLPAT=: the patches, in the root segment (the segment of the first module)
    {
        string root = tkbmap_root_name("");
        while (!root.empty() && root.back() == ' ') root.pop_back();
        for (const TaskOptions::Patch& p : TaskOpt.patches)
        {
            string seg = p.segment;
            while (!seg.empty() && seg.back() == ' ') seg.pop_back();
            if (seg != root)
            {
                tkb_error(TKBE_PATCH_SEGMENT, TKB_DIAG, seg.c_str());
                continue;
            }
            int32_t address = p.address;
            bool dspace = false;
            if (!p.symbol.empty())
            {
                auto it = TaskSymbols.find(olb_trim(p.symbol));
                if (it == TaskSymbols.end())
                {
                    tkb_error(TKBE_PATCH_SYMBOL, TKB_DIAG, p.symbol.c_str());
                    continue;
                }
                address += it->second.value;
                dspace = it->second.dspace;
            }
            if (address < 0 || (uint32_t)address + 2 * p.values.size() > 65536 || (uint32_t)address < tsk_base())
            {
                tkb_error(TKBE_LOAD_RANGE, TKB_DIAG, root.c_str());
                continue;
            }
            uint8_t* image = (dspace && OutputBufferD != nullptr) ? OutputBufferD : OutputBuffer;
            for (size_t i = 0; i < p.values.size(); i++)
            {
                image[address + 2 * i] = (uint8_t)(p.values[i] & 0xff);
                image[address + 2 * i + 1] = (uint8_t)(p.values[i] >> 8);
            }
        }
    }

    ovl_write_tables();

    if (Globals.FlagRsx)  // the label block group, and the task header at the bottom of the I image
    {
        std::vector<uint8_t> label;
        tsk_build(OutputBuffer, OutputBufferD, savfilename, label);
        if (fwrite(label.data(), 1, label.size(), outfileobj) != label.size())
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
                fatal_error("ERR6: Failed to write output file.\n");
            }
    }

    // Write the SAV file
    size_t bytestowrite = OutputBlockCount == 0 ? 65536 : OutputBlockCount * 512;
    const uint8_t* imagestart = OutputBuffer;
    if (Globals.FlagRsx)  // the file holds the image from the base address of the task
    {
        imagestart = OutputBuffer + tsk_base();
        bytestowrite = (size_t)TaskInfo.blocks[0] * 512;
    }
    size_t byteswrit = fwrite(imagestart, 1, bytestowrite, outfileobj);
    if (byteswrit != bytestowrite)
        {
            if (Globals.FlagRsx)
                tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
            fatal_error("ERR6: Failed to write output file.\n");
        }
    if (Globals.FlagID)  // an ID task: the D image follows the I image
    {
        size_t dbytes = Globals.FlagRsx ? (size_t)TaskInfo.blocks[1] * 512 : (size_t)OutputBlockCountD * 512;
        if (fwrite(OutputBufferD + (Globals.FlagRsx ? tsk_base() : 0), 1, dbytes, outfileobj) != dbytes)
            {
                if (Globals.FlagRsx)
                    tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
                fatal_error("ERR6: Failed to write output file.\n");
            }
    }

    const uint8_t padding[512] = {};
    if (Globals.FlagRsx && ovl_active())   // the segments above the root, in the order of the tree: the I image, then the D image
        for (size_t s = 1; s < OvlSegments.size(); s++)
            for (int sp = 0; sp < (Globals.FlagID ? 2 : 1); sp++)
            {
                const OvlSegment& segment = OvlSegments[s];
                if (segment.top[sp] <= segment.base[sp])
                    continue;
                const size_t bytes = segment.top[sp] - segment.base[sp];
                const size_t pad = (size_t)ovl_blocks((int)s, sp) * 512 - bytes;
                if (fwrite(ovl_buffer((int)s, sp) + segment.base[sp], 1, bytes, outfileobj) != bytes ||
                    fwrite(padding, 1, pad, outfileobj) != pad)
                    {
                        if (Globals.FlagRsx)
                            tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
                        fatal_error("ERR6: Failed to write output file.\n");
                    }
            }

    if (Globals.FlagRsx && TaskOpt.mu)   // the shared region follows all disk overlays
        for (int sp = 0; sp < (Globals.FlagID ? 2 : 1); sp++)
        {
            const size_t bytes = TaskInfo.rosize[sp];
            if (bytes == 0)
                continue;
            const size_t pad = (512 - bytes % 512) % 512;
            if (fwrite((sp == 0 ? OutputBuffer : OutputBufferD) + TaskInfo.robase[sp], 1, bytes, outfileobj) != bytes ||
                fwrite(padding, 1, pad, outfileobj) != pad)
                {
                    if (Globals.FlagRsx)
                        tkb_error(TKBE_OUTPUT_IO, TKB_FATAL, savfilename);   // E$R25
                    fatal_error("ERR6: Failed to write output file.\n");
                }
        }

    // Done with the SAV file, closing
    fclose(outfileobj);  outfileobj = nullptr;
}


/////////////////////////////////////////////////////////////////////////////


