// test_options.cpp : Command line parsing tests for PCLINK11.
//
// Calls the parser in main.cpp directly and checks the resulting globals.
// Errors go through fatal_error(), which prints to stdout and exits with
// EXIT_FAILURE, so they are tested as death tests with stdout sent to stderr.

#include <gtest/gtest.h>

#include <unistd.h>
#include <cstring>
#include <initializer_list>
#include <vector>

#include "main.h"

// Defined in main.cpp, not declared in main.h
void initialize();
void finalize();
void parse_commandline(int argc, char **argv);
extern bool g_okHelpRequested;
extern bool g_okVersionRequested;

namespace
{

class OptionsTest : public ::testing::Test
{
protected:
    void SetUp() override
    {
        initialize();
        g_okHelpRequested = false;
        g_okVersionRequested = false;
        savfilename[0] = 0;
    }
    void TearDown() override
    {
        finalize();
    }

    // Parse a command line; argv[0] is supplied
    static void Parse(std::initializer_list<const char*> args)
    {
        std::vector<std::vector<char>> storage;
        std::vector<char*> argv;
        storage.reserve(args.size() + 1);
        storage.emplace_back(std::vector<char>{'p', 'c', 'l', 'i', 'n', 'k', '1', '1', 0});
        for (const char* a : args)
            storage.emplace_back(std::vector<char>(a, a + strlen(a) + 1));
        for (auto& s : storage)
            argv.push_back(s.data());
        parse_commandline((int)argv.size(), argv.data());
    }

    // For death tests: fatal_error() prints to stdout, death tests match stderr
    static void ParseExpectingError(std::initializer_list<const char*> args)
    {
        fflush(stdout);
        dup2(fileno(stderr), fileno(stdout));
        Parse(args);
    }
};

#define EXPECT_PARSE_ERROR(args, regex) \
    EXPECT_EXIT(ParseExpectingError args, ::testing::ExitedWithCode(EXIT_FAILURE), regex)

// ---- Input files ----

TEST_F(OptionsTest, InputFileIsRecorded)
{
    Parse({"HELLO.OBJ"});
    ASSERT_EQ(SaveStatusCount, 1);
    EXPECT_STREQ(SaveStatusArea[0].filename, "HELLO.OBJ");
}

TEST_F(OptionsTest, SeveralInputFilesKeepOrder)
{
    Parse({"MAIN.OBJ", "SUBS.OBJ"});
    ASSERT_EQ(SaveStatusCount, 2);
    EXPECT_STREQ(SaveStatusArea[0].filename, "MAIN.OBJ");
    EXPECT_STREQ(SaveStatusArea[1].filename, "SUBS.OBJ");
}

TEST_F(OptionsTest, NoInputFileIsAnError)
{
    EXPECT_PARSE_ERROR(({"--lda"}), "Input file not specified");
}

// ---- --lda ----

TEST_F(OptionsTest, LdaIsOffByDefault)
{
    Parse({"HELLO.OBJ"});
    EXPECT_FALSE(Globals.FlagLDA);
    EXPECT_FALSE(Globals.FlagBIN);
}

TEST_F(OptionsTest, LdaSetsFlag)
{
    Parse({"HELLO.OBJ", "--lda"});
    EXPECT_TRUE(Globals.FlagLDA);
    EXPECT_FALSE(Globals.FlagBIN);
}

TEST_F(OptionsTest, LdaWithDashPrefix)
{
    Parse({"HELLO.OBJ", "--lda"});
    EXPECT_TRUE(Globals.FlagLDA);
}

TEST_F(OptionsTest, LdaBeforeInputFile)
{
    Parse({"--lda", "HELLO.OBJ"});
    EXPECT_TRUE(Globals.FlagLDA);
    EXPECT_EQ(SaveStatusCount, 1);
}

TEST_F(OptionsTest, LdaWithExecuteKeepsName)
{
    Parse({"HELLO.OBJ", "--lda", "--output=OUT.LDA"});
    EXPECT_TRUE(Globals.FlagLDA);
    EXPECT_STREQ(savfilename, "OUT.LDA");
}

TEST_F(OptionsTest, LdaAndBinAreMutuallyExclusive)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--lda", "--bin"}), "--bin and --lda are mutually exclusive");
}

TEST_F(OptionsTest, BinAndLdaAreMutuallyExclusive)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--bin", "--lda"}), "--bin and --lda are mutually exclusive");
}

// ---- Other output options ----

TEST_F(OptionsTest, BinSetsFlag)
{
    Parse({"HELLO.OBJ", "--bin"});
    EXPECT_TRUE(Globals.FlagBIN);
    EXPECT_FALSE(Globals.FlagLDA);
}

TEST_F(OptionsTest, ExecuteSetsOutputName)
{
    Parse({"HELLO.OBJ", "--output=PROG.SAV"});
    EXPECT_STREQ(savfilename, "PROG.SAV");
}

TEST_F(OptionsTest, MapAndSymbolTable)
{
    Parse({"HELLO.OBJ", "--map", "--symbol-table"});
    EXPECT_TRUE(Globals.FlagMAP);
    EXPECT_TRUE(Globals.FlagSTB);
}

TEST_F(OptionsTest, ShortSymbolTable)
{
    Parse({"HELLO.OBJ", "--symbol-table"});
    EXPECT_TRUE(Globals.FlagSTB);
}

TEST_F(OptionsTest, WideMap)
{
    Parse({"HELLO.OBJ", "-w"});
    EXPECT_EQ(Globals.NUMCOL, 6);
}

TEST_F(OptionsTest, NoBitmapAndAlphabetize)
{
    Parse({"HELLO.OBJ", "-x", "-a"});
    EXPECT_TRUE(Globals.SWITCH & SW_X);
    EXPECT_TRUE(Globals.SWITCH & SW_A);
}

// ---- Address options ----

TEST_F(OptionsTest, TransferAddress)
{
    Parse({"HELLO.OBJ", "-t", "1004"});
    EXPECT_TRUE(Globals.SWITCH & SW_T);
    EXPECT_EQ(Globals.BEGBLK.value, 01004);
}

TEST_F(OptionsTest, TransferAddressNeedsValue)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-t"}), "needs a value");
}

TEST_F(OptionsTest, BottomAddress)
{
    Parse({"HELLO.OBJ", "--bottom=2000"});
    EXPECT_TRUE(Globals.SWITCH & SW_B);
    EXPECT_EQ(Globals.BOTTOM, 02000);
    EXPECT_EQ(Globals.DBOTTM, 02000);
}

TEST_F(OptionsTest, BottomAddressMustBeEven)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-b2001"}), "use even address");
}

TEST_F(OptionsTest, StackAddress)
{
    Parse({"HELLO.OBJ", "--stack=776"});
    EXPECT_TRUE(Globals.SWITCH & SW_M);
    EXPECT_EQ(Globals.STKBLK.value, 0776);
}

TEST_F(OptionsTest, StackAddressMustBeEven)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--stack=777"}), "use even address");
}

TEST_F(OptionsTest, HighAddressMustBeEven)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--high=157777"}), "use even address");
}

// ---- Undefined globals ----

TEST_F(OptionsTest, AllowUndefinedIsOffByDefault)
{
    Parse({"HELLO.OBJ"});
    EXPECT_FALSE(Globals.FlagAllowUndef);
    Parse({"HELLO.OBJ", "--allow-undefined"});
    EXPECT_TRUE(Globals.FlagAllowUndef);
}

// ---- Limits ----

TEST_F(OptionsTest, ManyInputFilesAreAccepted)
{
    std::vector<std::string> names;
    for (int i = 0; i < SaveStatusAreaSize; i++)
        names.push_back("M" + std::to_string(i) + ".OBJ");
    std::vector<std::vector<char>> storage;
    std::vector<char*> argv;
    storage.emplace_back(std::vector<char>{'p', 0});
    for (const std::string& n : names)
        storage.emplace_back(std::vector<char>(n.c_str(), n.c_str() + n.size() + 1));
    for (auto& v : storage)
        argv.push_back(v.data());
    parse_commandline((int)argv.size(), argv.data());
    EXPECT_EQ(SaveStatusCount, SaveStatusAreaSize);
    EXPECT_GT(SaveStatusAreaSize, 31);
}

// ---- Target ----

TEST_F(OptionsTest, TargetSelectsAllocationRules)
{
    Parse({"HELLO.OBJ"});
    EXPECT_FALSE(Globals.FlagRsx);
    Parse({"HELLO.OBJ", "--target=rsx11m"});
    EXPECT_TRUE(Globals.FlagRsx);
    Parse({"--target", "rt11"});
    EXPECT_FALSE(Globals.FlagRsx);
}

TEST_F(OptionsTest, UnknownTargetIsAnError)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--target=vms"}), "Invalid --target value");
}

// ---- Unix style syntax ----

TEST_F(OptionsTest, ShortFlagsCanBeBundled)
{
    Parse({"HELLO.OBJ", "-mswxa"});
    EXPECT_TRUE(Globals.FlagMAP);
    EXPECT_TRUE(Globals.FlagSTB);
    EXPECT_EQ(Globals.NUMCOL, 6);
    EXPECT_TRUE(Globals.SWITCH & SW_X);
    EXPECT_TRUE(Globals.SWITCH & SW_A);
}

TEST_F(OptionsTest, OutputValueForms)
{
    Parse({"-o", "A.SAV", "HELLO.OBJ"});
    EXPECT_STREQ(savfilename, "A.SAV");
    Parse({"-oB.SAV"});
    EXPECT_STREQ(savfilename, "B.SAV");
    Parse({"--output", "C.SAV"});
    EXPECT_STREQ(savfilename, "C.SAV");
    Parse({"--output=D.SAV"});
    EXPECT_STREQ(savfilename, "D.SAV");
}

TEST_F(OptionsTest, BundledFlagsThenValue)
{
    Parse({"HELLO.OBJ", "-mo", "OUT.SAV"});
    EXPECT_TRUE(Globals.FlagMAP);
    EXPECT_STREQ(savfilename, "OUT.SAV");
}

TEST_F(OptionsTest, OutputNeedsValue)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-o"}), "needs a file name");
}

TEST_F(OptionsTest, FlagRejectsValue)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "--map=1"}), "does not take a value");
}

TEST_F(OptionsTest, SlashIsNotAnOptionPrefix)
{
    Parse({"/tmp/dir/HELLO.OBJ"});
    ASSERT_EQ(SaveStatusCount, 1);
    EXPECT_STREQ(SaveStatusArea[0].filename, "/tmp/dir/HELLO.OBJ");
}

TEST_F(OptionsTest, DoubleDashEndsOptions)
{
    Parse({"--map", "--", "-weird.obj"});
    EXPECT_TRUE(Globals.FlagMAP);
    ASSERT_EQ(SaveStatusCount, 1);
    EXPECT_STREQ(SaveStatusArea[0].filename, "-weird.obj");
}

TEST_F(OptionsTest, NumbersAreOctalHexOrDecimal)
{
    Parse({"HELLO.OBJ", "-t", "1000"});
    EXPECT_EQ(Globals.BEGBLK.value, 01000);
    Parse({"-t", "0x200"});
    EXPECT_EQ(Globals.BEGBLK.value, 0x200);
    Parse({"-t", "512."});
    EXPECT_EQ(Globals.BEGBLK.value, 512);
}

TEST_F(OptionsTest, BadNumberIsAnError)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-t", "89"}), "Invalid value");
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-t", "200000"}), "Invalid value");
}

// ---- Help, version, unknown ----

TEST_F(OptionsTest, HelpNeedsNoInputFile)
{
    Parse({"--help"});
    EXPECT_TRUE(g_okHelpRequested);
}

TEST_F(OptionsTest, VersionNeedsNoInputFile)
{
    Parse({"--version"});
    EXPECT_TRUE(g_okVersionRequested);
}

TEST_F(OptionsTest, UnknownOptionIsAnError)
{
    EXPECT_PARSE_ERROR(({"HELLO.OBJ", "-Z"}), "Unknown command line option '-Z'");
}

}  // namespace
