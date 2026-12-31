// E4: a table of constant data ahead of the exception metadata, so that the type_info and the LSDA tables of the modules linked after
// it sit at high addresses (above 32 KB in a flat task, high in D space with /ID).
#include "e4.hpp"

static const unsigned char pad[PADSIZE] = { 1, 2, 3 };
const void *e4_pad_address() { return pad; }
