// The time a link is stamped with (task header date, map headers).  SOURCE_DATE_EPOCH (seconds since 1970, https://reproducible-builds.org/specs/source-date-epoch/)
// fixes it, in UTC, so that the same input gives the same task image anywhere; without it: the clock, in local time as the native TKB does.
#pragma once
#include <cstdlib>
#include <ctime>

inline time_t build_time()
{
    const char* e = getenv("SOURCE_DATE_EPOCH");
    if (e && *e)
    {
        char* end = nullptr;
        long long v = strtoll(e, &end, 10);
        if (end && *end == 0)
            return (time_t)v;
    }
    return time(nullptr);
}

inline struct tm* build_localtime(const time_t* t)
{
    const char* e = getenv("SOURCE_DATE_EPOCH");
    return (e && *e) ? gmtime(t) : localtime(t);
}
