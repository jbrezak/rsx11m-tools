// E4 library module A: the exception classes (key functions) and the throwers.
#include "e4.hpp"

Base::~Base() {}
int Base::why() const { return 1; }
int Derived::why() const { return 2; }
int Mid::why() const { return 3; }
int Leaf::why() const { return 4; }

void e4_throw_derived(int c) { throw Derived(c); }
void e4_throw_leaf(int c) { throw Leaf(c); }
void e4_throw_int(int v) { throw v; }
void e4_throw_str(const char *s) { throw s; }
void e4_throw_ptr(Derived *p) { throw p; }
const void *e4_vtable() { Derived d(0); return *(const void *const *)&d; }
