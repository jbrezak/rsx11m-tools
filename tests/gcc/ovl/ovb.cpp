#include "ovshape.hpp"
namespace {
class Triangle : public Shape {
public:
    ~Triangle();
    const char *name() const { return "triangle"; }
    int area(int n) const { return n * (n + 1) / 2; }
};
Triangle::~Triangle() {}
}
Shape *makeTriangle() { return new Triangle; }
