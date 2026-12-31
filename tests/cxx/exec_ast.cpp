// exec::disableAst / enableAst over the resident wrappers (rsxast.mac) alone: for the test that runs them under the emulated executive.
#include <rsx/exec.h>
extern "C" { int rsx_ds(void); int rsx_en(void); }
namespace rsx { namespace exec {
short disableAst() { return (short)rsx_ds(); }
short enableAst() { return (short)rsx_en(); }
} }
