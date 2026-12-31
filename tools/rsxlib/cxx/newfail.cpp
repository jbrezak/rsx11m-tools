// What plain new does when the heap says no, without exceptions (the default): the task ends through rsx::fail ("out of memory").  The
// throwing version is newthrow.cpp; one of the two is linked, the library holds this one.  (The allocation itself is in cxxrt.cpp.)
#include <rsx/new.h>

namespace rsx {
[[noreturn]] void out_of_memory() { fail("out of memory"); }
}
