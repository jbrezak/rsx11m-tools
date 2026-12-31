// E4 probe: exception types and functions that live in different translation units, one of them in an object library (E4LIB.OLB).
#ifndef E4_HPP
#define E4_HPP

struct Base {                       // the key function (why()) is in e4a.cpp: Base's vtable and type_info are emitted there only
    virtual ~Base();
    virtual int why() const;
    int code;
    explicit Base(int c) : code(c) {}
};
struct Derived : Base {             // type_info in e4a.cpp too; its __si_class_type_info names Base's by pointer
    Derived(int c) : Base(c) {}
    int why() const;
};
struct Mid : Base { Mid(int c) : Base(c) {} int why() const; };
struct Leaf : Mid { Leaf(int c) : Mid(c) {} int why() const; };
struct Two : Derived, Mid {         // two bases: __vmi_class_type_info
    Two(int c) : Derived(c), Mid(c + 1) {}
};

extern int e4_log;                  // counts destructor runs in e4b.cpp
struct Guard { Guard(); ~Guard(); };

void e4_throw_derived(int c);       // throw Derived(c)
void e4_throw_leaf(int c);          // throw Leaf(c): a type three levels below Base
void e4_throw_int(int v);
void e4_throw_str(const char *s);
void e4_throw_ptr(Derived *p);
int e4_in_lib(void (*cb)());        // calls cb inside a frame with a Guard and a catch (...) that rethrows; returns 1 if cb returned
int e4_catch_base(void (*cb)());    // calls cb, catches Base& in this unit, returns its code (-1 if nothing was thrown)
int e4_catch_two(void (*cb)());     // catches Mid& in this unit (a Two thrown by main has Mid as its second base)
const void *e4_vtable();            // the vtable of Derived (emitted with its type_info, next to the key function)
const void *e4_pad_address();       // address of the padding table (to qualify addresses above 32 KB)
#endif
