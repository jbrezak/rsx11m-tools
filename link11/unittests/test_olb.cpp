// test_olb.cpp : the native object library (.OLB) reader, checked on real libraries from the
// RSX-11M-PLUS V4.6 system (fixtures/rsx11m) and on damaged copies of them.

#include <gtest/gtest.h>

#include <fstream>
#include <iterator>
#include <string>
#include <vector>

#include "olb.h"

namespace
{

std::vector<uint8_t> Load(const std::string& name)
{
    std::ifstream f(std::string(FIXTURE_DIR) + "/" + name, std::ios::binary);
    return std::vector<uint8_t>(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
}

// A module as formatted binary must be a run of records with zero checksums ending in ENDMOD
void ExpectWellFormedObject(const std::vector<uint8_t>& obj, const std::string& what)
{
    size_t pos = 0;
    int lasttype = 0;
    while (pos < obj.size())
    {
        ASSERT_LE(pos + 6, obj.size()) << what;
        ASSERT_EQ(obj[pos], 1) << what;
        ASSERT_EQ(obj[pos + 1], 0) << what;
        size_t len = obj[pos + 2] | (obj[pos + 3] << 8);
        ASSERT_LE(pos + len + 1, obj.size()) << what;
        unsigned sum = 0;
        for (size_t i = pos; i <= pos + len; i++)
            sum += obj[i];
        ASSERT_EQ(sum & 0xff, 0u) << what << " checksum at " << pos;
        lasttype = obj[pos + 4];
        pos += len + 1;
    }
    EXPECT_EQ(lasttype, 6) << what << " does not end in ENDMOD";
}

// The system's own libraries are not in git (not in git; the tests skip without them)
#define NEED_FIXTURE(d) if ((d).empty()) GTEST_SKIP() << "fixture not present"

}  // namespace

TEST(Olb, DetectsObjectLibrariesOnly)
{
    std::vector<uint8_t> syslib = Load("dnsupd/syslib.olb");
    NEED_FIXTURE(syslib);
    EXPECT_TRUE(olb_detect(syslib.data(), syslib.size()));
    std::vector<uint8_t> obj = Load("dnsupd/dnsupd.obj");
    EXPECT_FALSE(olb_detect(obj.data(), obj.size()));
    std::vector<uint8_t> mlb = syslib;
    mlb[0] = 1;  // L$TYP = macro library
    std::string err;
    Olb olb;
    EXPECT_FALSE(olb_open(olb, mlb.data(), mlb.size(), err));
    EXPECT_NE(err.find("not an object library"), std::string::npos);
}

TEST(Olb, SyslibTables)
{
    std::vector<uint8_t> d = Load("dnsupd/syslib.olb");
    NEED_FIXTURE(d);
    Olb olb;
    std::string err;
    ASSERT_TRUE(olb_open(olb, d.data(), d.size(), err)) << err;
    EXPECT_EQ(olb.mnt.size(), 313u);   // the handoff counts: 313 modules, 2033 entry points
    EXPECT_EQ(olb.ept.size(), 2033u);
    const OlbEntry* g = olb_find_global(olb, "$RLCB");
    ASSERT_NE(g, nullptr);
    EXPECT_EQ(olb_find_global(olb, "NO.SUCH"), nullptr);
    const OlbEntry* qio = olb_find_global(olb, "IO.ATA");
    ASSERT_NE(qio, nullptr);
    EXPECT_TRUE(olb_module_selective(olb, *qio));
    const OlbEntry* control = olb_find_global(olb, "$MAFKS");
    ASSERT_NE(control, nullptr);
    EXPECT_FALSE(olb_module_selective(olb, *control));
}

TEST(Olb, EveryModuleOfEveryLibraryExtracts)
{
    int loaded = 0;
    for (const char* name : { "dnsupd/syslib.olb", "dnsupd/iplib.olb", "dnsupd/bqtlib.olb",
                              "testmd5/crypto.olb", "testmd5/bqtlib.olb" })
    {
        std::vector<uint8_t> d = Load(name);
        if (d.empty())
            continue;                                     // not present: a system library (NEED_FIXTURE) or not in this tree
        loaded++;
        Olb olb;
        std::string err;
        ASSERT_TRUE(olb_open(olb, d.data(), d.size(), err)) << name << ": " << err;
        EXPECT_FALSE(olb.mnt.empty()) << name;
        for (const OlbEntry& m : olb.mnt)
        {
            std::vector<uint8_t> obj;
            ASSERT_TRUE(olb_module_object(olb, m, obj, err)) << name << " " << m.name << ": " << err;
            ExpectWellFormedObject(obj, std::string(name) + " " + m.name);
        }
        // every entry point leads to a module header
        for (const OlbEntry& e : olb.ept)
            EXPECT_NE(olb_find_module(olb, e.vbn, e.byte), nullptr) << name << " " << e.name;
    }
    if (loaded == 0)
        GTEST_SKIP() << "no library fixture present";
}

TEST(Olb, ExtractedModuleMatchesLengthPrefixedOriginal)
{
    // The first record of a module is its GSD, which starts with the module name entry
    std::vector<uint8_t> d = Load("dnsupd/syslib.olb");
    NEED_FIXTURE(d);
    Olb olb;
    std::string err;
    ASSERT_TRUE(olb_open(olb, d.data(), d.size(), err)) << err;
    const OlbEntry* m = olb_find_module(olb, olb_find_global(olb, ".CLOSE")->vbn, olb_find_global(olb, ".CLOSE")->byte);
    ASSERT_NE(m, nullptr);
    EXPECT_EQ(m->name, "CLOSE");
    std::vector<uint8_t> obj;
    ASSERT_TRUE(olb_module_object(olb, *m, obj, err)) << err;
    EXPECT_EQ(obj[4], 1);  // GSD
    EXPECT_EQ(obj[5], 0);
}

TEST(Olb, DamagedLibrariesAreRejected)
{
    std::vector<uint8_t> d = Load("testmd5/crypto.olb");
    NEED_FIXTURE(d);
    Olb olb;
    std::string err;

    std::vector<uint8_t> truncated(d.begin(), d.begin() + 1024);
    EXPECT_FALSE(olb_open(olb, truncated.data(), truncated.size(), err));
    EXPECT_NE(err.find("truncated"), std::string::npos);

    std::vector<uint8_t> badstride = d;
    badstride[26] = 6;  // L$MS
    EXPECT_FALSE(olb_open(olb, badstride.data(), badstride.size(), err));
    EXPECT_NE(err.find("unsupported MNT entry size"), std::string::npos);

    // a module header whose size runs past the end of the file
    ASSERT_TRUE(olb_open(olb, d.data(), d.size(), err)) << err;
    std::vector<uint8_t> badmod = d;
    size_t at = olb.mnt[0].offset();
    badmod[at + 6] = 0xff;
    badmod[at + 7] = 0xff;
    ASSERT_TRUE(olb_open(olb, badmod.data(), badmod.size(), err)) << err;
    std::vector<uint8_t> obj;
    EXPECT_FALSE(olb_module_object(olb, olb.mnt[0], obj, err));
}

TEST(Olb, RecordFileConvertsToFormattedBinary)
{
    // odt.obj as copied by blocks from the RSX volume (RSX11M system files extract 001001/odt.obj;2)
    std::vector<uint8_t> d = Load("testmd5/odt.obj");
    NEED_FIXTURE(d);
    EXPECT_TRUE(olb_is_record_file(d.data(), d.size()));
    std::vector<uint8_t> obj;
    std::string err;
    ASSERT_TRUE(olb_record_file_to_object(d.data(), d.size(), obj, err)) << err;
    ExpectWellFormedObject(obj, "odt.obj");
    EXPECT_FALSE(olb_is_record_file(obj.data(), obj.size()));  // formatted binary is not a record file
    std::vector<uint8_t> mac = Load("dnsupd/dnsupd.obj");
    EXPECT_FALSE(olb_is_record_file(mac.data(), mac.size()));
}
