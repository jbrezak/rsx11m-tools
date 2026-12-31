/* rsx_ia is nonzero while an AST routine runs: the AST entry (ast/ast.cpp) sets it, the SEH dispatcher (seh.c) refuses to
 * unwind out of an AST.  A module of its own so that either side can be linked without the other. */
int rsx_ia;
