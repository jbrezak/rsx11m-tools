// A class without a key function (every virtual function is inline): its virtual table is defined in each translation unit that uses it.
// The class with a key function (Keyed::why, defined elsewhere) has its table in that one unit only.
struct Loose { virtual ~Loose() {} virtual int f() { return 1; } };
struct Keyed { virtual ~Keyed(); virtual int why(); };
void take(Loose *);
void make() { Loose l; take(&l); }
int useKeyed(Keyed *p) { return p->why(); }
