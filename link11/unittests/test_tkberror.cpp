#include <gtest/gtest.h>
#include <string.h>

#include "../src/tkberror.h"

// every number of the TKB source (ERMSG.MAC) has its message, and none of the unused numbers has one
TEST(TkbError, Table)
{
    for (int code = 0; code <= 100; code++)
    {
        const bool unused = code == 50 || code == 63 || code == 69 || code == 95;
        EXPECT_EQ(tkb_error_format(code) == nullptr, unused) << code;
    }
    EXPECT_STREQ(tkb_error_format(34), "TASK HAS ILLEGAL MEMORY LIMITS");
    EXPECT_EQ(tkb_diagnostic_count(), 0);
    EXPECT_EQ(tkb_exit_status(), 0);
}
