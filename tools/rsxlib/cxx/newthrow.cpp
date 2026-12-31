// What plain new does when the heap says no, with exceptions: it throws rsx::BadAlloc (rsx/new.h), as new does in standard C++ with
// std::bad_alloc.  Build with the exception-enabled compiler (-fexceptions -fno-rtti) and link this object before GCC.OLB, so the
// library's newfail is not taken: cxxrt.cpp's plain new, and the tagged forms of tag*.cpp, then throw.  If the constructor of the
// object throws, the compiler calls operator delete (or the tagged one) for the block.  new (rsx::nothrow) still returns 0.
// Needs the exception runtime (tools/rsxlib/eh: frame.c, lsda.c, unwind.c, cxxeh.cpp) in the task like any throw.
#include <rsx/new.h>

namespace rsx {
[[noreturn]] void out_of_memory() { throw BadAlloc(); }
}
