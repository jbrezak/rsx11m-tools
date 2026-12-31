// Overlay bring-up: the root creates a Shape from one overlay, uses it through the vtable, deletes it,
// then does the same with the other overlay.
#include <stdio.h>
#include "ovshape.hpp"

Shape::~Shape() {}

static void use(Shape *s)
{
    printf("%s %d\n", s->name(), s->area(6));
    delete s;
}

int main()
{
    puts("OVL: start");
    use(makeSquare());
    use(makeTriangle());
    use(makeSquare());
    puts("OVL: done");
    return 0;
}
