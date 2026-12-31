// The overlay description reader (odl.cpp)
#include <gtest/gtest.h>

#include "../src/odl.h"

namespace
{

OdlTree parse_ok(const std::string& text)
{
    OdlTree tree;
    OdlError err;
    EXPECT_TRUE(odl_parse(text, tree, err)) << "E" << err.code << " " << err.line;
    return tree;
}

int parse_code(const std::string& text)
{
    OdlTree tree;
    OdlError err;
    return odl_parse(text, tree, err) ? 0 : err.code;
}

}   // namespace

TEST(Odl, RootOnly)
{
    OdlTree t = parse_ok("\t.ROOT\tA-B-C\n\t.END\n");
    ASSERT_EQ(t.segments.size(), 1u);
    EXPECT_FALSE(t.overlaid());
    ASSERT_EQ(t.segments[0].operands.size(), 3u);
    EXPECT_EQ(t.segments[0].operands[1].text, "B");
}

TEST(Odl, ManualTree)   // .ROOT X-(Y,Z-(Z1,Z2)), figure 4-12
{
    OdlTree t = parse_ok(".ROOT X-(Y,Z-(Z1,Z2))\n.END\n");
    ASSERT_EQ(t.segments.size(), 5u);
    EXPECT_EQ(t.segments[0].children.size(), 2u);
    const OdlSegment& z = t.segments[(size_t)t.segments[0].children[1]];
    EXPECT_EQ(z.operands[0].text, "Z");
    EXPECT_EQ(z.children.size(), 2u);
    EXPECT_EQ(t.segments[(size_t)z.children[1]].parent, t.segments[0].children[1]);
}

TEST(Odl, FctrsAreExpandedInPlace)
{
    OdlTree t = parse_ok(".ROOT CNTRL-(AFCTR,BFCTR,C)\nAFCTR: .FCTR A0-(A1,A2-(A21,A22))\nBFCTR: .FCTR B0-(B1,B2)\n.END\n");
    EXPECT_EQ(t.segments.size(), 1u + 5u + 3u + 1u);   // CNTRL, A0 A1 A2 A21 A22, B0 B1 B2, C
    EXPECT_EQ(t.segments[(size_t)t.segments[0].children[0]].operands[0].text, "A0");
}

TEST(Odl, NestedFctrsAndOperandsOfASegment)
{
    OdlTree t = parse_ok(".ROOT RTPTH-*(CONFG,SHRFG)\nRTPTH: .FCTR ROOTFG-ROOTLB\nROOTFG: .FCTR SY:SMB-SY:DISCONN\n"
                         "ROOTLB: .FCTR LB:[1,1]VMLIB/LB:INIDM:EXTSK-LB:NTLM/LB\nCONFG: .FCTR SY:CONNECT\nSHRFG: .FCTR SY:SHOWSHR\n.END\n");
    ASSERT_EQ(t.segments[0].operands.size(), 4u);
    EXPECT_EQ(t.segments[0].operands[2].text, "LB:[1,1]VMLIB/LB:INIDM:EXTSK");
    ASSERT_EQ(t.segments[0].children.size(), 2u);
    EXPECT_TRUE(t.segments[1].autoload);
    EXPECT_TRUE(t.segments[2].autoload);
    EXPECT_FALSE(t.segments[1].resident);
}

TEST(Odl, MarksOnGroupsAndOnNames)
{
    OdlTree t = parse_ok(".NAME BRNCH1\n.NAME BRNCH2,GBL,NODSK\n.NAME BRNCH3\n.ROOT CNTRL-!(BRNCH1-A,*BRNCH2-B,BRNCH3-C)\n.END\n");
    ASSERT_EQ(t.segments.size(), 4u);
    EXPECT_TRUE(t.segments[1].resident);
    EXPECT_FALSE(t.segments[1].autoload);
    EXPECT_TRUE(t.segments[2].autoload);
    EXPECT_EQ(t.segments[2].name, "BRNCH2");
    EXPECT_TRUE(t.segments[2].gbl);
    EXPECT_TRUE(t.segments[2].nodsk);
    EXPECT_FALSE(t.segments[3].gbl);
}

TEST(Odl, AutoloadOnAGroupReachesNestedGroups)   // TKB manual 5.1.1: "including elements within any nested parentheses"
{
    OdlTree t = parse_ok(".ROOT R-*(A-(A1,A2-(A21)),B)\n.END\n");
    ASSERT_EQ(t.segments.size(), 6u);
    for (size_t i = 1; i < t.segments.size(); i++)
        EXPECT_TRUE(t.segments[i].autoload) << i;
    OdlTree u = parse_ok(".ROOT R-(A-(A1),*B-(B1))\n.END\n");   // a mark on a name is only that segment
    EXPECT_FALSE(u.segments[1].autoload);
    EXPECT_FALSE(u.segments[2].autoload);
}

TEST(Odl, PsectDirective)
{
    OdlTree t = parse_ok(".PSECT DATA3,RW,GBL,REL,OVR\n.ROOT CNTRL-DATA3-(A,B)\n.END\n");
    ASSERT_EQ(t.segments[0].operands.size(), 2u);
    EXPECT_EQ(t.segments[0].operands[1].kind, OdlOperand::PSECT);
    EXPECT_EQ(t.segments[0].operands[1].attributes, "RW,GBL,REL,OVR");
}

TEST(Odl, CommentsAndCaseAndTreesAfterTheFctr)
{
    OdlTree t = parse_ok("; a comment\n\t.root\ta-(b,c) ; trailing\nb:\t.fctr\td-e\n.end\n");
    EXPECT_EQ(t.segments.size(), 3u);
    EXPECT_EQ(t.segments[1].operands.size(), 2u);
}

TEST(Odl, CoTrees)
{
    OdlTree t = parse_ok(".ROOT MAIN-(A,B),CO-(C,D)\n.END\n");
    ASSERT_EQ(t.roots.size(), 2u);
    EXPECT_EQ(t.segments[(size_t)t.roots[1]].tree, 1);
}

TEST(Odl, Errors)
{
    EXPECT_EQ(parse_code(".ROOT\n.END\n"), 35);
    EXPECT_EQ(parse_code(".FOO A\n.END\n"), 36);
    EXPECT_EQ(parse_code(".ROOT A-\n.END\n"), 37);
    EXPECT_EQ(parse_code(".ROOT A\n.ROOT B\n.END\n"), 38);
    EXPECT_EQ(parse_code("X: .FCTR A\nX: .FCTR B\n.ROOT X\n.END\n"), 39);
    EXPECT_EQ(parse_code("X: .FCTR A\n.END\n"), 40);
    EXPECT_EQ(parse_code(".PSECT\n.ROOT A\n.END\n"), 35);
    EXPECT_EQ(parse_code(".PSECT D,XX\n.ROOT A\n.END\n"), 42);
    EXPECT_EQ(parse_code(".ROOT A+B\n.END\n"), 43);
    EXPECT_EQ(parse_code("A: .FCTR A-B\n.ROOT A\n.END\n"), 44);
    EXPECT_EQ(parse_code(".ROOT A-(B,C\n.END\n"), 46);
    EXPECT_EQ(parse_code(".ROOT A-(B,C))\n.END\n"), 46);
    EXPECT_EQ(parse_code(".ROOT A-(B)-C\n.END\n"), 37);
}

TEST(Odl, TooManyParenthesesLevels)
{
    std::string deep = ".ROOT A";
    for (int i = 0; i < 17; i++)
        deep += "-(B";
    for (int i = 0; i < 17; i++)
        deep += ")";
    EXPECT_EQ(parse_code(deep + "\n.END\n"), 45);
}

// A factor with commas of its own, used as a whole alternative, is the alternatives of its commas (iflnrn.odl: FILSUB)
TEST(Odl, FactorWithAlternatives)
{
    OdlTree t = parse_ok(".ROOT A-*(X,Y)\nX: .FCTR B,*(C-D)\nY: .FCTR E\n.END\n");
    // A; the group has B, the group (C-D) as a nameless segment's child, and E
    EXPECT_GE(t.segments.size(), 4u);
    EXPECT_EQ(t.segments[0].children.size(), 3u);
}

// A hyphen at the end of a line after a comma goes on in the next line (rmdbld.odl)
TEST(Odl, ContinuationLine)
{
    OdlTree t = parse_ok(".ROOT A-(B,C, -\n D,E)\n.END\n");
    EXPECT_EQ(t.segments[0].children.size(), 4u);
}

// The substitution also holds in the .ROOT list (brubld.bld ZEROS: two co-trees) and after other names of a sequence (hftresodl.bld FCS)
TEST(Odl, FactorWithCommasInRootAndSequence)
{
    OdlTree t = parse_ok(".ROOT R-*(A),Z\nZ: .FCTR Z1-*(B,C),Z2-*(D)\n.END\n");
    EXPECT_EQ(t.roots.size(), 3u);
    OdlTree u = parse_ok(".ROOT R-*(CS-F,U)\nF: .FCTR O-N,G-U1\n.END\n");
    EXPECT_EQ(u.segments[0].children.size(), 3u);
}
