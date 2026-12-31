#include <rsx/base.h>
using namespace rsx;
__attribute__((noinline)) int f(unsigned short used, Size i) { return !(used & (1u << i)); }
__attribute__((noinline)) unsigned g(Size i) { return 1u << i; }
__attribute__((noinline)) unsigned h(unsigned i) { return 1u << i; }
extern "C" void abort() { for(;;){} }
namespace rsx { void fail(const char*) { for(;;){} } }
int main()
{
    if (g(0) != 1) return 1;
    if (g(1) != 2) return 2;
    if (g(2) != 4) return 3;
    if (h(0) != 1) return 4;
    if (f(1, 0) != 0) return 5;
    if (f(1, 1) != 1) return 6;
    if (f(1, 2) != 1) return 7;
    return 0;
}
