// The overlay structure (ovl.cpp): the numbering of the segments and the autoload vectors
#include <gtest/gtest.h>

#include "../src/ovl.h"

namespace
{
void number(const std::string& text)
{
    OdlTree tree;
    OdlError err;
    ASSERT_TRUE(odl_parse(text, tree, err));
    ovl_number(tree);
}
}   // namespace

TEST(Ovl, NumbersInTreeOrder)
{
    number("\t.ROOT\tA-*(B,C)\n\t.END\n");
    ASSERT_EQ(OvlSegments.size(), 3u);
    EXPECT_TRUE(ovl_active());
    EXPECT_EQ(OvlSegments[0].name, "A");
    EXPECT_EQ(OvlSegments[1].name, "B");       // pre-order: a segment, its children, its next sibling
    EXPECT_EQ(OvlSegments[2].name, "C");
    EXPECT_EQ(OvlSegments[1].parent, 0);
    EXPECT_EQ(OvlSegments[2].parent, 0);
    EXPECT_TRUE(ovl_on_path_up(1, 0));
    EXPECT_FALSE(ovl_on_path_up(1, 2));
}

TEST(Ovl, RootOnlyIsNotActive)
{
    number("\t.ROOT\tA-B\n\t.END\n");
    EXPECT_FALSE(ovl_active());
}

// A task without an ODL that links a resident library built with overlays: the tables are written, nothing else of an
// overlaid task is active (tstrms with DAPRES)
TEST(Ovl, ResidentLibraryGivesTablesWithoutAnOverlayTree)
{
    number("\t.ROOT\tA-B\n\t.END\n");
    EXPECT_FALSE(ovl_tables_active());
    OvlSegments.clear();
    EXPECT_FALSE(ovl_tables_active());
    ovl_root_only("ROOT");
    EXPECT_EQ(OvlSegments.size(), 1u);
    EXPECT_FALSE(ovl_active());
    EXPECT_TRUE(ovl_tables_active());
    ovl_root_only("AGAIN");          // a root already there stays
    EXPECT_EQ(OvlSegments.size(), 1u);
    EXPECT_EQ(OvlSegments[0].name, "ROOT");
    number("\t.ROOT\tA-*(B,C)\n\t.END\n");     // numbering a real tree resets it
    EXPECT_TRUE(ovl_active());
    EXPECT_TRUE(ovl_tables_active());
    OvlSegments.clear();
    OvlResidentLibraries = false;
}

TEST(Ovl, VectorForAutoloadSymbolBelow)
{
    number("\t.ROOT\tA-*(B,C)\n\t.END\n");
    ovl_refer("TWO", 0);
    ovl_refer("ALSO", 0);
    ovl_refer("ONE", 0);
    ovl_define("ONE", 1, true);
    ovl_define("ALSO", 1, true);
    ovl_define("TWO", 2, true);
    ovl_define("THREE", 1, false);            // not autoload: the reference resolves to the real address
    ovl_refer("THREE", 0);
    ovl_number_vectors();
    EXPECT_EQ(ovl_vector_count(0), 3);
    EXPECT_EQ(ovl_vector_count(1), 0);
    EXPECT_GE(ovl_find_vector("ONE", 0), 0);
    EXPECT_GE(ovl_find_vector("TWO", 0), 0);
    EXPECT_EQ(ovl_find_vector("THREE", 0), -1);
    EXPECT_EQ(ovl_find_vector("ONE", 0), 0);  // native SMSRES uses definition order
    EXPECT_EQ(ovl_find_vector("ALSO", 0), 1);
    EXPECT_EQ(ovl_find_vector("TWO", 0), 2);
}

TEST(Ovl, NoVectorAcrossPaths)
{
    number("\t.ROOT\tA-*(B,C)\n\t.END\n");
    ovl_define("X", 1, true);
    ovl_refer("X", 2);                        // a sibling is not on the path through the segment
    EXPECT_EQ(ovl_find_vector("X", 2), -1);
    EXPECT_EQ(ovl_defining_segment("X"), 1);
}

// The native TKB (PRCLM, SUPTST) gives a supervisor-library vector to the root when the root refers to the symbol, otherwise to
// each segment that refers to it: a reference from an overlay is not shared with a sibling through the common ancestor.
TEST(Ovl, SupervisorVectorsInTheSegmentsThatRefer)
{
    ovl_reset_symbols();
    number("\t.ROOT\tA-*(B,C)\n\t.END\n");
    ovl_refer("ONLYB", 1);
    ovl_refer("BOTH", 1);
    ovl_refer("BOTH", 2);
    ovl_refer("INROOT", 2);
    ovl_refer("INROOT", 0);
    EXPECT_EQ(ovl_reference_segments("ONLYB"), (std::vector<int>{ 1 }));
    EXPECT_EQ(ovl_reference_segments("BOTH"), (std::vector<int>{ 1, 2 }));
    EXPECT_EQ(ovl_reference_segments("INROOT"), (std::vector<int>{ 0 }));
    EXPECT_TRUE(ovl_reference_segments("UNSEEN").empty());
    number("\t.ROOT\tA-*(B-*(D,E),C)\n\t.END\n");   // D and E are below B: each segment that refers has its own vector
    ovl_refer("PAR", 1);
    ovl_refer("PAR", 2);
    ovl_refer("PAR", 4);
    EXPECT_EQ(ovl_reference_segments("PAR"), (std::vector<int>{ 1, 2, 4 }));
}
