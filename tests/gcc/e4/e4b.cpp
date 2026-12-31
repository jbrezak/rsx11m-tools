// E4 library module B: frames with cleanups and catches that the throw from main passes through.
#include "e4.hpp"

int e4_log;
Guard::Guard() {}
Guard::~Guard() { e4_log++; }

static void pass(void (*cb)()) { Guard g; cb(); }       // not inlined away: the callable is not known here

int e4_in_lib(void (*cb)())
{
    Guard outer;
    try { pass(cb); return 1; }
    catch (...) { e4_log += 100; throw; }               // runs in this unit, rethrows what main threw
}

int e4_catch_base(void (*cb)())
{
    Guard g;
    try { cb(); return -1; }
    catch (Base &b) { return b.code; }                   // catches types whose type_info are in e4a.o and in main's unit
}

int e4_catch_two(void (*cb)())
{
    try { cb(); return -1; }
    catch (Mid &m) { return 1000 + m.code; }
}
