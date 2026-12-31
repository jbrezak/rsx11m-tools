#include "ovshape.hpp"
namespace {
class Square : public Shape {
public:
    ~Square();
    const char *name() const { return "square"; }
    int area(int n) const { return n * n; }
};
Square::~Square() {}
}
Shape *makeSquare() { return new Square; }
