// test_lda.cpp : End-to-end tests of PCLINK11 --lda (absolute loader) output.
//
// Each test copies a fixture .obj from data/ (sources: data/*.mac) into a fresh
// temporary directory, runs the linker there, and parses the result.
// The .SAV image of the same object serves as an independent reference: every
// byte loaded by the .LDA must equal the .SAV byte at that address, and the
// .LDA transfer address must equal the .SAV start address (word at 040).

#include <gtest/gtest.h>

#include <sys/wait.h>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace
{

struct LdaBlock
{
    uint16_t addr;
    std::vector<uint8_t> data;
};

struct LdaFile
{
    std::vector<LdaBlock> blocks;  // data blocks, in file order
    uint16_t transfer = 0;         // load address of the final (empty) block
};

void WriteFile(const fs::path& path, const std::vector<uint8_t>& data)
{
    FILE* f = fopen(path.c_str(), "wb");
    fwrite(data.data(), 1, data.size(), f);
    fclose(f);
}

std::vector<uint8_t> ReadFile(const fs::path& path)
{
    std::ifstream f(path, std::ios::binary);
    return std::vector<uint8_t>(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
}

uint16_t Word(const std::vector<uint8_t>& b, size_t at)
{
    return (uint16_t)(b[at] | (b[at + 1] << 8));
}

// Parse and validate absolute loader format: each block is 001 000, byte count
// (header + data), load address, data, checksum byte making the block sum zero.
// The first block with no data holds the transfer address and ends the file.
::testing::AssertionResult ParseLda(const std::vector<uint8_t>& b, LdaFile* out)
{
    size_t pos = 0;
    for (;;)
    {
        if (pos + 6 > b.size())
            return ::testing::AssertionFailure() << "truncated block header at offset " << pos;
        if (b[pos] != 1 || b[pos + 1] != 0)
            return ::testing::AssertionFailure() << "block at offset " << pos << " does not start with 001 000";
        uint16_t count = Word(b, pos + 2);
        uint16_t addr = Word(b, pos + 4);
        if (count < 6)
            return ::testing::AssertionFailure() << "byte count " << count << " < 6 at offset " << pos;
        if (pos + count + 1 > b.size())
            return ::testing::AssertionFailure() << "block at offset " << pos << " runs past end of file";
        uint8_t sum = 0;
        for (size_t i = pos; i <= pos + count; i++)
            sum += b[i];
        if (sum != 0)
            return ::testing::AssertionFailure() << "bad checksum in block at offset " << pos;
        if (count == 6)
        {
            out->transfer = addr;
            if (pos + 7 != b.size())
                return ::testing::AssertionFailure() << (b.size() - pos - 7) << " bytes after the transfer block";
            return ::testing::AssertionSuccess();
        }
        out->blocks.push_back({addr, std::vector<uint8_t>(b.begin() + pos + 6, b.begin() + pos + count)});
        pos += count + 1;
    }
}

class LdaTest : public ::testing::Test
{
protected:
    fs::path dir;

    void SetUp() override
    {
        std::string tmpl = (fs::temp_directory_path() / "pclink11_lda_XXXXXX").string();
        ASSERT_NE(mkdtemp(tmpl.data()), nullptr);
        dir = tmpl;
    }
    void TearDown() override
    {
        if (!HasFailure())
            fs::remove_all(dir);
        else
            std::cerr << "test files kept in " << dir << "\n";
    }

    // Copy data/<name>.obj into the work dir
    void UseFixture(const std::string& name)
    {
        fs::copy_file(fs::path(TEST_DATA_DIR) / (name + ".obj"), dir / (name + ".obj"));
    }

    // Run the linker in the work dir; returns its exit code, output in link.log
    int Link(const std::string& args)
    {
        std::string cmd = "cd '" + dir.string() + "' && '" PCLINK11_EXE "' " + args + " > link.log 2>&1";
        int rc = std::system(cmd.c_str());
        return WIFEXITED(rc) ? WEXITSTATUS(rc) : -1;
    }

    std::string LinkLog()
    {
        auto b = ReadFile(dir / "link.log");
        return std::string(b.begin(), b.end());
    }

    // True if a file with exactly this name (case included) exists in the work dir
    bool HasFile(const std::string& name)
    {
        for (const auto& e : fs::directory_iterator(dir))
            if (e.path().filename() == name)
                return true;
        return false;
    }

    // Link <name>.obj with --lda into <name>.LDA and parse it
    void LinkLda(const std::string& name, LdaFile* lda)
    {
        UseFixture(name);
        ASSERT_EQ(Link(name + ".obj --lda"), 0) << LinkLog();
        ASSERT_TRUE(HasFile(name + ".LDA")) << LinkLog();
        ASSERT_TRUE(ParseLda(ReadFile(dir / (name + ".LDA")), lda));
    }

    // Link <name>.obj (already copied) into <name>.SAV and return the image
    std::vector<uint8_t> LinkSav(const std::string& name)
    {
        EXPECT_EQ(Link(name + ".obj"), 0) << LinkLog();
        return ReadFile(dir / (name + ".SAV"));
    }
};

// ---- Properties every fixture must satisfy ----

class LdaFixtureTest : public LdaTest, public ::testing::WithParamInterface<const char*> {};

TEST_P(LdaFixtureTest, MatchesSavImage)
{
    const std::string name = GetParam();
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda(name, &lda));
    std::vector<uint8_t> sav = LinkSav(name);
    ASSERT_GE(sav.size(), 512u);

    EXPECT_EQ(lda.transfer, Word(sav, 040)) << "transfer address differs from .SAV start address";
    for (const LdaBlock& blk : lda.blocks)
    {
        ASSERT_LE(blk.addr + blk.data.size(), sav.size()) << "block at " << std::oct << blk.addr;
        for (size_t i = 0; i < blk.data.size(); i++)
            ASSERT_EQ(blk.data[i], sav[blk.addr + i]) << "byte at " << std::oct << (blk.addr + i);
    }
}

TEST_P(LdaFixtureTest, BlocksAreOrderedBoundedAndDisjoint)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda(GetParam(), &lda));
    ASSERT_FALSE(lda.blocks.empty());
    for (size_t i = 0; i < lda.blocks.size(); i++)
    {
        EXPECT_FALSE(lda.blocks[i].data.empty());
        EXPECT_LE(lda.blocks[i].data.size(), 0400u);
        if (i > 0)
            EXPECT_GE(lda.blocks[i].addr, lda.blocks[i - 1].addr + lda.blocks[i - 1].data.size());
    }
}

INSTANTIATE_TEST_SUITE_P(Fixtures, LdaFixtureTest,
                         ::testing::Values("hello", "multi", "nostart", "big", "rel"));

// ---- Specific layouts ----

TEST_F(LdaTest, HelloIsOneBlockStartingAt1000)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("hello", &lda));
    ASSERT_EQ(lda.blocks.size(), 1u);
    EXPECT_EQ(lda.blocks[0].addr, 01000);
    EXPECT_EQ(lda.blocks[0].data.size(), 062u);  // code + "Hello, world!" CR LF NUL
    EXPECT_EQ(lda.transfer, 01000);
}

TEST_F(LdaTest, GapsAreNotLoaded)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("multi", &lda));
    ASSERT_EQ(lda.blocks.size(), 2u);

    // vector at 4: .WORD TRAP4,340
    EXPECT_EQ(lda.blocks[0].addr, 4);
    ASSERT_EQ(lda.blocks[0].data.size(), 4u);
    EXPECT_EQ(Word(lda.blocks[0].data, 0), 01632);  // TRAP4
    EXPECT_EQ(Word(lda.blocks[0].data, 2), 0340);

    // code at START; nothing for the .BLKW area 1000-1617
    EXPECT_EQ(lda.blocks[1].addr, 01620);
    EXPECT_EQ(lda.blocks[1].data.size(), 014u);
}

TEST_F(LdaTest, TransferAddressIsEntryNotLoadBase)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("multi", &lda));
    EXPECT_EQ(lda.transfer, 01620);
}

TEST_F(LdaTest, NoStartAddressGivesOddTransfer)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("nostart", &lda));
    EXPECT_EQ(lda.transfer, 1);  // odd: the absolute loader halts instead of starting
    ASSERT_EQ(lda.blocks.size(), 1u);
    EXPECT_EQ(lda.blocks[0].addr, 01000);
    EXPECT_EQ(Word(lda.blocks[0].data, 0), 0);  // HALT
}

TEST_F(LdaTest, LongRunIsSplitIntoBlocks)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("big", &lda));
    ASSERT_EQ(lda.blocks.size(), 2u);
    EXPECT_EQ(lda.blocks[0].addr, 01000);
    EXPECT_EQ(lda.blocks[0].data.size(), 0400u);
    EXPECT_EQ(lda.blocks[1].addr, 01400);
    EXPECT_EQ(lda.blocks[1].data.size(), 0200u);
    EXPECT_EQ(Word(lda.blocks[0].data, 2), 1);      // first .WORD N at 1002
    EXPECT_EQ(Word(lda.blocks[1].data, 0176), 0277); // last .WORD N at 1576
    EXPECT_EQ(lda.transfer, 01000);
}

TEST_F(LdaTest, RelocatableSectionsAreRelocated)
{
    LdaFile lda;
    ASSERT_NO_FATAL_FAILURE(LinkLda("rel", &lda));
    ASSERT_EQ(lda.blocks.size(), 1u);
    EXPECT_EQ(lda.blocks[0].addr, 01000);
    EXPECT_EQ(Word(lda.blocks[0].data, 0), 012701);  // MOV #MSG,R1
    EXPECT_EQ(Word(lda.blocks[0].data, 2), 01006);   // MSG relocated after CODE
    EXPECT_EQ(lda.transfer, 01000);
}

// ---- Output file naming and option interaction ----

TEST_F(LdaTest, ExecuteOptionNamesOutput)
{
    UseFixture("hello");
    ASSERT_EQ(Link("hello.obj --lda --output=out.lda"), 0) << LinkLog();
    EXPECT_TRUE(HasFile("out.lda"));
    EXPECT_FALSE(HasFile("hello.LDA"));
    LdaFile lda;
    EXPECT_TRUE(ParseLda(ReadFile(dir / "out.lda"), &lda));
}

TEST_F(LdaTest, LdaWithBinFailsAndWritesNothing)
{
    UseFixture("hello");
    EXPECT_EQ(Link("hello.obj --lda --bin"), EXIT_FAILURE);
    EXPECT_NE(LinkLog().find("mutually exclusive"), std::string::npos) << LinkLog();
    EXPECT_FALSE(HasFile("hello.LDA"));
    EXPECT_FALSE(HasFile("hello.bin"));
}

TEST_F(LdaTest, BinOutputIsUnchanged)
{
    UseFixture("hello");
    ASSERT_EQ(Link("hello.obj --bin"), 0) << LinkLog();
    std::vector<uint8_t> bin = ReadFile(dir / "hello.bin");
    ASSERT_GE(bin.size(), 4u);
    EXPECT_EQ(Word(bin, 0), 01000);           // load address
    EXPECT_EQ(Word(bin, 2), 062);             // byte count
    EXPECT_EQ(bin.size(), 4u + 062u);
}

TEST_F(LdaTest, TransferOptionOverridesEnd)
{
    UseFixture("hello");
    ASSERT_EQ(Link("hello.obj --lda -t 1004"), 0) << LinkLog();
    LdaFile lda;
    ASSERT_TRUE(ParseLda(ReadFile(dir / "hello.LDA"), &lda));
    EXPECT_EQ(lda.transfer, 01004);

    ASSERT_EQ(Link("hello.obj -t 1004"), 0) << LinkLog();
    EXPECT_EQ(Word(ReadFile(dir / "hello.SAV"), 040), 01004);

    ASSERT_EQ(Link("hello.obj --lda -t 1"), 0) << LinkLog();
    ASSERT_TRUE(ParseLda(ReadFile(dir / "hello.LDA"), &lda));
    EXPECT_EQ(lda.transfer, 1);
}

// ---- Limits ----

// Writes an object module that defines `count` absolute globals (formatted-binary records)
static std::vector<uint8_t> MakeManySymbolsObject(int count)
{
    auto rad50 = [](const std::string& n) {          // six characters -> two words
        const std::string set = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789";
        std::string t = (n + "      ").substr(0, 6);
        std::vector<uint16_t> w;
        for (int i = 0; i < 6; i += 3)
            w.push_back((uint16_t)(set.find(t[i]) * 1600 + set.find(t[i + 1]) * 40 + set.find(t[i + 2])));
        return w;
    };
    std::vector<uint8_t> out;
    auto record = [&out](const std::vector<uint8_t>& data) {
        std::vector<uint8_t> r = {1, 0, (uint8_t)((data.size() + 4) & 0xff), (uint8_t)((data.size() + 4) >> 8)};
        r.insert(r.end(), data.begin(), data.end());
        int sum = 0;
        for (uint8_t b : r) sum += b;
        r.push_back((uint8_t)(-sum));
        out.insert(out.end(), r.begin(), r.end());
    };
    auto entry = [&](std::vector<uint8_t>& d, const std::string& name, uint8_t flags, uint8_t type, uint16_t value) {
        for (uint16_t w : rad50(name)) { d.push_back(w & 0xff); d.push_back(w >> 8); }
        d.push_back(flags);  d.push_back(type);  d.push_back(value & 0xff);  d.push_back(value >> 8);
    };
    const std::string digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
    std::vector<uint8_t> d = {1, 0};
    entry(d, "MANYSY", 0, 0, 0);                      // module name
    entry(d, ". ABS.", 0104, 5, 0);                   // the absolute section the globals belong to
    for (int i = 0; i < count; i++)
    {
        std::string n = "SY";
        for (int k = 3, v = i; k >= 0; k--, v /= 36) n.insert(2, 1, digits[v % 36]);
        entry(d, n, 010, 4, (uint16_t)i);             // global definition, absolute
        if (d.size() >= 2 + 8 * 14)
        {
            record(d);
            d = {1, 0};
        }
    }
    entry(d, ". ABS.", 0, 3, 01000);                   // transfer address
    if (d.size() > 2) record(d);
    record({2, 0});                                   // end of GSD
    record({6, 0});                                   // end of module
    return out;
}

TEST_F(LdaTest, TwentyThousandGlobalsLink)
{
    std::vector<uint8_t> obj = MakeManySymbolsObject(20000);
    WriteFile(dir / "many.obj", obj);
    int rc = Link("many.obj --map");
    EXPECT_EQ(rc, 0) << LinkLog().substr(LinkLog().size() > 1500 ? LinkLog().size() - 1500 : 0);
}

// ---- Byte relocation ----

TEST_F(LdaTest, ByteRelocationStoresOneByte)
{
    UseFixture("byterl");
    UseFixture("bytedf");
    EXPECT_EQ(Link("byterl.obj bytedf.obj"), 0) << LinkLog();
    std::vector<uint8_t> sav = ReadFile(dir / "byterl.SAV");
    ASSERT_GT(sav.size(), 01005u);
    EXPECT_EQ(sav[01000], 5);     // .BYTE VAL
    EXPECT_EQ(sav[01001], 1);     // the next byte is untouched
    EXPECT_EQ(sav[01002], 0xff);  // .BYTE BIG, 0777 truncated to its low byte
    EXPECT_EQ(sav[01003], 2);
    EXPECT_EQ(sav[01004], 3);
    EXPECT_NE(LinkLog().find("truncated"), std::string::npos);  // E$R27 in TKB
}

// ---- Location counter in RLD ----

TEST_F(LdaTest, LocationCounterMovesTheFollowingRldEntries)
{
    UseFixture("locdef");  // made by tools/make_locdef_obj.py
    EXPECT_EQ(Link("locdef.obj"), 0) << LinkLog();
    std::vector<uint8_t> sav = ReadFile(dir / "locdef.SAV");
    ASSERT_GT(sav.size(), 01012u);
    EXPECT_EQ(Word(sav, 01000), 01234);  // before any location counter entry
    EXPECT_EQ(Word(sav, 01002), 0);
    EXPECT_EQ(Word(sav, 01004), 01234);  // after LOCDEF 01004
    EXPECT_EQ(Word(sav, 01006), 01234);  // after LOCMOD 01006
}

// ---- Complex relocation operators (semantics from TKB P5ELM) ----

TEST_F(LdaTest, ComplexOperators)
{
    UseFixture("complex");  // made by tools/make_complex_obj.py
    EXPECT_EQ(Link("complex.obj"), 0) << LinkLog();
    std::vector<uint8_t> sav = ReadFile(dir / "complex.SAV");
    ASSERT_GT(sav.size(), 01024u);
    const uint16_t expect[] = { 7, 42, 0177775, 0177775, 0, 0177400, 0177775, 0177777, 0007400, 0177760 };
    for (int i = 0; i < 10; i++)
        EXPECT_EQ(Word(sav, 01000 + 2 * i), expect[i]) << "string " << i;
    EXPECT_NE(LinkLog().find("divide by zero"), std::string::npos);
}

TEST_F(LdaTest, ComplexStackUnderflowIsAnError)
{
    UseFixture("complexbad");
    EXPECT_NE(Link("complexbad.obj"), 0);
    EXPECT_NE(LinkLog().find("stack underflow"), std::string::npos);
}

// ---- Undefined globals ----

TEST_F(LdaTest, UndefinedGlobalIsAnError)
{
    UseFixture("undef");
    EXPECT_EQ(Link("undef.obj"), 2) << LinkLog();
    EXPECT_NE(LinkLog().find("NOWHER"), std::string::npos) << LinkLog();
    EXPECT_NE(LinkLog().find("ERROR: undefined globals"), std::string::npos) << LinkLog();
    EXPECT_EQ(LinkLog().find("SUCCESS"), std::string::npos) << LinkLog();
}

TEST_F(LdaTest, UndefinedGlobalAcceptedWithOption)
{
    UseFixture("undef");
    EXPECT_EQ(Link("undef.obj --allow-undefined"), 0) << LinkLog();
    EXPECT_NE(LinkLog().find("with undefined globals"), std::string::npos) << LinkLog();
}

TEST_F(LdaTest, ResolvedLinkStillSucceeds)
{
    UseFixture("hello");
    EXPECT_EQ(Link("hello.obj"), 0) << LinkLog();
}

}  // namespace
