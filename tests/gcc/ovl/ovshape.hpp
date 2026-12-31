// Two backends of one abstract class, each in its own overlay segment.
class Shape {
public:
    virtual ~Shape();                       // key function: in ovmain.cpp (the root)
    virtual const char *name() const = 0;
    virtual int area(int n) const = 0;
};
Shape *makeSquare();                        // ova.cpp, overlay SA
Shape *makeTriangle();                      // ovb.cpp, overlay SB
