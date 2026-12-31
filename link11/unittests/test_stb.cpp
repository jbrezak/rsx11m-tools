// Symbol files: a global reference in an STB (GBLINC=, like .FSRCA in FCSFSL.STB) is kept and given to the task as an undefined reference
#include <gtest/gtest.h>
#include "stb.h"

TEST(Stb, ReferencesSurviveARoundTrip)
{
    Stb stb;
    stb.module = "LIBX";
    stb.symbols.push_back({ "ENTRY", 0100, true });
    stb.symbols.push_back({ "CONST", 012, false });
    stb.references.push_back(".FSRCA");
    std::vector<const StbSymbol*> wanted = { &stb.symbols[0], &stb.symbols[1] };

    std::vector<uint8_t> with, without;
    stb_make_object(stb, wanted, with, true);
    stb_make_object(stb, wanted, without, false);
    EXPECT_GT(with.size(), without.size());

    Stb back;
    std::string err;
    ASSERT_TRUE(stb_parse(with.data(), with.size(), back, err)) << err;
    ASSERT_EQ(back.references.size(), 1u);
    EXPECT_EQ(back.references[0], ".FSRCA");
    EXPECT_EQ(back.symbols.size(), 2u);   // the definitions are not mixed up with the reference

    Stb plain;
    ASSERT_TRUE(stb_parse(without.data(), without.size(), plain, err)) << err;
    EXPECT_TRUE(plain.references.empty());
}
