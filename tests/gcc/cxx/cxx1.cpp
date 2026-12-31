// C++ bring-up: one check per language feature the later samples need.
#include <stdio.h>

extern "C" int atexit(void (*)(void));

static int step;
static void note(const char *what) { printf("%d %s\n", ++step, what); }

// 1. global constructor and destructor
struct Global {
    const char *name;
    Global(const char *n) : name(n) { note("global ctor"); }
    ~Global() { note("global dtor"); }
};
static Global g("g");

// 2. virtual dispatch, base pointer and reference
struct Shape {
    virtual int sides() const { return 0; }
    virtual const char *name() const = 0;
    virtual ~Shape() {}
};
struct Tri : Shape { int sides() const { return 3; } const char *name() const { return "tri"; } };
struct Quad : Shape { int sides() const { return 4; } const char *name() const { return "quad"; } };
static int total(const Shape &s) { return s.sides(); }

// 3. template class and function
template <class T> struct Box {
    T v;
    Box(T x) : v(x) {}
    T twice() const { return v + v; }
};
template <class T> T biggest(T a, T b) { return a > b ? a : b; }

// 4. operator overloading
struct V2 {
    int x, y;
    V2(int a, int b) : x(a), y(b) {}
    V2 operator+(const V2 &o) const { return V2(x + o.x, y + o.y); }
    bool operator==(const V2 &o) const { return x == o.x && y == o.y; }
};

int main()
{
    note("main");
    Tri t; Quad q;
    const Shape *shapes[2] = { &t, &q };
    int sum = 0;
    for (int i = 0; i < 2; i++) { sum += total(*shapes[i]); printf("%s %d\n", shapes[i]->name(), shapes[i]->sides()); }
    printf("sides %d\n", sum);

    Box<int> b(21);
    printf("box %d biggest %d\n", b.twice(), biggest(3, 9));

    V2 a(1, 2), c = a + V2(10, 20);
    printf("v2 %d,%d %s\n", c.x, c.y, c == V2(11, 22) ? "equal" : "different");

    Shape *p = new Quad;                 // 5. new / delete through a virtual destructor
    printf("heap %s\n", p->name());
    delete p;
    int *arr = new int[4];
    for (int i = 0; i < 4; i++) arr[i] = i * i;
    printf("arr %d\n", arr[3]);
    delete[] arr;

    note("done");
    return 0;
}
