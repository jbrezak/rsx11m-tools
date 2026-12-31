// Overlay + exceptions: a throw out of one overlay segment, caught in the root, then the other segments still load and run.
#include <stdio.h>
#include "ovshape.hpp"

void thrower(int *count);        // in the overlay ovc

Shape::~Shape() {}

int main()
{
    int bad = 0, destroyed = 0, caught = 0;
    puts("OVX: start");
    try { thrower(&destroyed); } catch (int e) { caught = e; }
    printf("caught %d destroyed %d\n", caught, destroyed);
    if (caught != 5 || destroyed != 1) bad++;
    Shape *s = makeSquare();                      // another segment loads over the thrower's
    printf("%s %d\n", s->name(), s->area(6));
    if (s->area(6) != 36) bad++;
    delete s;
    try { throw 9; } catch (int e) { caught = e; }
    if (caught != 9) bad++;
    printf("OVX done bad=%d\n", bad);
    return 0;
}
